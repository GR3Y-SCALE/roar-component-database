/* RECD viewer prototype: plain JS over window.RECD_DATA (see data.js). */
(() => {
  "use strict";

  const DATA = window.RECD_DATA;
  const PARTS = DATA.parts;
  const PROJECTS = DATA.projects;
  const partById = new Map(PARTS.map(p => [p.id, p]));
  const projectById = new Map(PROJECTS.map(p => [p.id, p]));
  const CLASS_ORDER = ["Active", "Discrete", "Passive", "Connector", "Electromechanical", "Other"];
  const SEL_KEY = "recd-selection-v1";
  const OLD_KEYS = ["roar-selection-v1", "roar-bom-v1"];   // earlier prototype names for the same data

  const state = {
    query: [],               // parsed search-box tokens: { raw, start, end, term }
    categories: new Set(),   // keys like "Active|Power"
    projects: new Set(),
    priceMin: null,
    priceMax: null,
    inStock: false,
    mozzOnly: false,
    selectedOnly: false,
    groupBy: "project",      // "project" | "none"
    sort: { key: "type", dir: 1 },
    collapsed: new Set(),
    panel: null,             // null | { kind: "part", id, from? } | { kind: "selection" }
    sel: { lines: new Map(), sets: 1, name: "" },   // lines: part id -> qty per board; sets = boards
  };

  const $ = sel => document.querySelector(sel);
  const el = {
    search: $("#search"),
    suggest: $("#search-suggest"),
    facetType: $("#facet-type"),
    facetProject: $("#facet-project"),
    priceMin: $("#price-min"),
    priceMax: $("#price-max"),
    priceNote: $("#price-qty-note"),
    inStock: $("#in-stock"),
    mozzOnly: $("#mozz-only"),
    mozzCount: $("#mozz-count"),
    clear: $("#clear-filters"),
    count: $("#result-count"),
    toggleAll: $("#toggle-all"),
    chips: $("#active-chips"),
    head: $("#parts-head"),
    body: $("#parts-body"),
    empty: $("#empty"),
    drawer: $("#drawer"),
    drawerContent: $("#drawer-content"),
    backdrop: $("#drawer-backdrop"),
    filters: $("#filters"),
    filtersToggle: $("#filters-toggle"),
    selOpen: $("#sel-open"),
    helpOpen: $("#help-open"),
    selCount: $("#sel-count"),
    selBar: $("#sel-bar"),
    selSummary: $("#sel-summary"),
    selOnly: $("#sel-only"),
    selBarActions: $("#sel-bar-actions"),
    toast: $("#toast"),
  };

  // ---------- helpers ----------
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const catKey = p => `${p.class}|${p.category}`;
  const classRank = c => { const i = CLASS_ORDER.indexOf(c); return i < 0 ? CLASS_ORDER.length : i; };
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  function unitPrice(part, qty) {
    const breaks = part.digikey?.price_breaks;
    if (!breaks || !breaks.length) return null;
    let price = breaks[0][1];
    for (const [q, p] of breaks) if (qty >= q) price = p;
    return price;
  }
  function currentBreakQty(part, qty) {
    const breaks = part.digikey?.price_breaks || [];
    let at = breaks.length ? breaks[0][0] : null;
    for (const [q] of breaks) if (qty >= q) at = q;
    return at;
  }
  const money = n => (n == null ? "—" : "$" + (n < 1 ? n.toFixed(3) : n.toFixed(2)));
  const total = n => (n == null ? "—" : "$" + n.toFixed(2));
  const int = n => Number(n).toLocaleString();
  const digikeyUrl = pn => `https://www.digikey.com/en/products/result?keywords=${encodeURIComponent(pn)}`;
  const fpName = fp => (fp || "").split(":").pop();
  const readPositiveInt = v => { const n = Math.floor(Number(v)); return n >= 1 ? n : null; };

  let toastTimer = null;
  function toast(msg) {
    el.toast.textContent = msg;
    el.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.toast.hidden = true; }, 3200);
  }

  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch { /* fall back below */ }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
    document.body.append(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    ta.remove();
    return ok;
  }

  // ---------- selection state ----------
  function loadSelection() {
    try {
      let raw = localStorage.getItem(SEL_KEY);
      for (const k of OLD_KEYS) if (!raw) raw = localStorage.getItem(k);
      const saved = JSON.parse(raw || "null");
      if (!saved) return;
      for (const [id, q] of saved.lines || []) {
        const n = readPositiveInt(q);
        if (partById.has(id) && n) state.sel.lines.set(id, n);
      }
      state.sel.sets = readPositiveInt(saved.sets) || 1;
      if (typeof saved.name === "string") state.sel.name = saved.name;
    } catch { /* storage blocked or bad JSON: start with nothing selected */ }
  }
  function saveSelection() {
    try {
      localStorage.setItem(SEL_KEY, JSON.stringify({ lines: [...state.sel.lines], sets: state.sel.sets, name: state.sel.name }));
    } catch { /* storage blocked: the selection just won't survive a reload */ }
  }
  function setSelected(id, on, qtyPerSet = 1) {
    if (on) { if (!state.sel.lines.has(id)) state.sel.lines.set(id, Math.max(1, qtyPerSet)); }
    else state.sel.lines.delete(id);
    saveSelection();
  }
  function selLine(id, perBoard) {
    const p = partById.get(id);
    const qty = perBoard * state.sel.sets;
    const unit = unitPrice(p, qty);
    const stock = p.digikey?.stock;
    // unknown stock (not fetched yet) isn't counted as short
    return { id, p, perBoard, qty, unit, ext: unit == null ? null : unit * qty, short: stock != null && stock < qty };
  }
  function selSummary() {
    const lines = [...state.sel.lines].map(([id, q]) => selLine(id, q));
    let sum = 0, pcs = 0, unpriced = 0, short = 0;
    for (const l of lines) {
      pcs += l.qty;
      if (l.ext == null) unpriced++; else sum += l.ext;
      if (l.short) short++;
    }
    return { lines, sum, pcs, unpriced, short };
  }

  // ---------- filtering ----------
  const Q = window.RecdQuery.create({
    parts: PARTS, projects: PROJECTS, classOrder: CLASS_ORDER, unitPrice,
    isSelected: id => state.sel.lines.has(id),
  });
  function setQuery(str) { state.query = Q.parse(str); }

  function matches(part, except) {
    for (const tok of state.query) if (tok.term && !Q.matches(tok.term, part)) return false;
    if (state.selectedOnly && !state.sel.lines.has(part.id)) return false;
    if (except !== "mozz" && state.mozzOnly && !part.mozz_choice) return false;
    if (except !== "category" && state.categories.size && !state.categories.has(catKey(part))) return false;
    if (except !== "project" && state.projects.size && !part.usage.some(u => state.projects.has(u.project))) return false;
    const p1 = unitPrice(part, 1);
    if (state.priceMin != null && (p1 == null || p1 < state.priceMin)) return false;
    if (state.priceMax != null && (p1 == null || p1 > state.priceMax)) return false;
    if (state.inStock && !(part.digikey?.stock > 0)) return false;
    return true;
  }

  function sorted(list) {
    const { key, dir } = state.sort;
    const val = {
      mpn: p => p.mpn.toLowerCase(),
      type: p => [classRank(p.class), p.category.toLowerCase(), p.mpn.toLowerCase()],
      stock: p => p.digikey?.stock ?? -1,
      price: p => unitPrice(p, 1) ?? Infinity,
    }[key];
    return [...list].sort((a, b) => {
      const va = val(a), vb = val(b);
      if (Array.isArray(va)) {
        for (let i = 0; i < va.length; i++) {
          if (va[i] < vb[i]) return -dir;
          if (va[i] > vb[i]) return dir;
        }
        return 0;
      }
      return va < vb ? -dir : va > vb ? dir : 0;
    });
  }

  // ---------- facets ----------
  function renderFacets() {
    // Type: classes with their categories; counts ignore the type filter itself
    const pool = PARTS.filter(p => matches(p, "category"));
    const byClass = new Map();
    for (const p of PARTS) {
      if (!byClass.has(p.class)) byClass.set(p.class, new Map());
      const cats = byClass.get(p.class);
      if (!cats.has(p.category)) cats.set(p.category, 0);
    }
    for (const p of pool) {
      const cats = byClass.get(p.class);
      cats.set(p.category, cats.get(p.category) + 1);
    }
    const classes = [...byClass.keys()].sort((a, b) => classRank(a) - classRank(b));
    el.facetType.innerHTML = classes.map(cls => {
      const cats = [...byClass.get(cls).entries()].sort((a, b) => a[0].localeCompare(b[0]));
      const keys = cats.map(([c]) => `${cls}|${c}`);
      const nOn = keys.filter(k => state.categories.has(k)).length;
      const clsCount = cats.reduce((s, [, n]) => s + n, 0);
      return `<div class="facet-class">
        <label class="check ${clsCount ? "" : "is-empty"}">
          <input type="checkbox" data-class="${esc(cls)}" ${nOn === keys.length ? "checked" : ""} data-indeterminate="${nOn > 0 && nOn < keys.length}">
          ${esc(cls)} <span class="count">${clsCount}</span>
        </label>
        <div class="facet-children">
          ${cats.map(([c, n]) => `<label class="check ${n ? "" : "is-empty"}">
            <input type="checkbox" data-cat="${esc(`${cls}|${c}`)}" ${state.categories.has(`${cls}|${c}`) ? "checked" : ""}>
            ${esc(c)} <span class="count">${n}</span></label>`).join("")}
        </div>
      </div>`;
    }).join("");
    el.facetType.querySelectorAll("[data-indeterminate='true']").forEach(i => { i.indeterminate = true; });

    // Projects: counts ignore the project filter itself
    const ppool = PARTS.filter(p => matches(p, "project"));
    el.facetProject.innerHTML = PROJECTS.map(pr => {
      const n = ppool.filter(p => p.usage.some(u => u.project === pr.id)).length;
      return `<label class="check ${n ? "" : "is-empty"}">
        <input type="checkbox" data-project="${esc(pr.id)}" ${state.projects.has(pr.id) ? "checked" : ""}>
        ${esc(pr.name)} <span class="count">${n}</span></label>`;
    }).join("");

    el.priceNote.textContent = "(qty 1)";
    el.mozzCount.textContent = PARTS.filter(p => p.mozz_choice && matches(p, "mozz")).length;
  }

  // ---------- chips ----------
  function renderChips() {
    const chips = [];
    if (state.selectedOnly) chips.push({ label: "Selected only", clear: () => { state.selectedOnly = false; } });
    if (state.mozzOnly) chips.push({ label: "Mozz's choice", clear: () => { state.mozzOnly = false; el.mozzOnly.checked = false; } });
    // one chip per typed term; removing it removes the term from the search box
    for (const tok of state.query) {
      if (!tok.term) continue;
      chips.push({
        label: Q.label(tok.term), query: true, bad: tok.term.kind === "bad",
        clear: () => {
          el.search.value = state.query.filter(x => x !== tok).map(x => x.raw).join(" ");
          setQuery(el.search.value);
        },
      });
    }
    // a whole class selected collapses to one chip ("Active"), otherwise one chip per category
    const covered = new Set();
    for (const cls of new Set(PARTS.map(p => p.class))) {
      const keys = [...new Set(PARTS.filter(p => p.class === cls).map(catKey))];
      if (keys.length > 1 && keys.every(k => state.categories.has(k))) {
        keys.forEach(k => covered.add(k));
        chips.push({ label: cls, clear: () => keys.forEach(k => state.categories.delete(k)) });
      }
    }
    for (const k of state.categories) {
      if (!covered.has(k)) chips.push({ label: k.split("|")[1], clear: () => state.categories.delete(k) });
    }
    for (const id of state.projects) chips.push({ label: projectById.get(id)?.name ?? id, clear: () => state.projects.delete(id) });
    if (state.priceMin != null || state.priceMax != null) {
      const lo = state.priceMin != null ? money(state.priceMin) : "$0";
      const hi = state.priceMax != null ? money(state.priceMax) : "any";
      chips.push({ label: `${lo} – ${hi}`, clear: () => { state.priceMin = state.priceMax = null; el.priceMin.value = el.priceMax.value = ""; } });
    }
    if (state.inStock) chips.push({ label: "In stock", clear: () => { state.inStock = false; el.inStock.checked = false; } });
    el.chips.innerHTML = chips.map((c, i) => `<button type="button" class="chip${c.bad ? " chip-bad" : ""}" data-chip="${i}"
      title="${c.bad ? "This term wasn't understood, so it's ignored" : c.query ? "From the search box" : ""}">${esc(c.label)} <span aria-hidden="true">×</span><span class="visually-hidden">Remove filter</span></button>`).join("");
    el.chips.querySelectorAll("[data-chip]").forEach(b => b.addEventListener("click", () => { chips[+b.dataset.chip].clear(); render(); }));
  }

  // ---------- table ----------
  function columns() {
    const grouped = state.groupBy === "project";
    return [
      { label: "", pickAll: !grouped },
      { label: "Part", sort: "mpn" },
      { label: "Type", sort: "type" },
      { label: "Footprint" },
      grouped ? { label: "On board" } : { label: "Used in" },
      { label: "Stock", sort: "stock", num: true },
      { label: "Unit price", sort: "price", num: true },
      { label: "DigiKey" },
      { label: "Library" },
    ];
  }

  function renderHead(visible) {
    const cols = columns();
    const nSel = visible.filter(p => state.sel.lines.has(p.id)).length;
    el.head.innerHTML = `<tr>${cols.map(c => {
      if (c.pickAll) {
        const all = visible.length > 0 && nSel === visible.length;
        return `<th><div class="pick-wrap"><label class="pick" title="Select every listed part">
          <input type="checkbox" id="pick-all" ${all ? "checked" : ""} ${visible.length ? "" : "disabled"}>
          <span class="visually-hidden">Select every listed part</span></label></div></th>`;
      }
      if (!c.sort) return `<th class="${c.num ? "num" : ""}">${esc(c.label)}</th>`;
      const active = state.sort.key === c.sort;
      const arrow = active ? (state.sort.dir > 0 ? "▲" : "▼") : "▲";
      return `<th class="${c.num ? "num" : ""}" aria-sort="${active ? (state.sort.dir > 0 ? "ascending" : "descending") : "none"}">
        <button type="button" class="sort ${active ? "is-active" : ""}" data-sort="${c.sort}">${esc(c.label)} <span class="arrow">${arrow}</span></button></th>`;
    }).join("")}</tr>`;

    const pickAll = el.head.querySelector("#pick-all");
    if (pickAll) {
      pickAll.indeterminate = nSel > 0 && nSel < visible.length;
      pickAll.addEventListener("change", () => {
        visible.forEach(p => setSelected(p.id, pickAll.checked, 1));
        render();
      });
    }
    el.head.querySelectorAll("[data-sort]").forEach(b => b.addEventListener("click", () => {
      const key = b.dataset.sort;
      state.sort = state.sort.key === key ? { key, dir: -state.sort.dir } : { key, dir: 1 };
      render();
    }));
    return cols.length;
  }

  function cellsCommon(p, pickQty) {
    const thumbSrc = p.previews?.thumb || p.previews?.footprint;
    const on = state.sel.lines.has(p.id);
    return {
      pick: `<td><div class="pick-wrap">
          <label class="pick" data-stop title="${on ? "Deselect" : "Select"}">
            <input type="checkbox" data-pick="${esc(p.id)}" data-pick-qty="${pickQty}" ${on ? "checked" : ""}>
            <span class="visually-hidden">Select ${esc(p.mpn)}</span>
          </label>
          <div class="thumb">${thumbSrc ? `<img src="${esc(thumbSrc)}" alt="">` : ""}</div>
        </div></td>`,
      part: `<td class="part-cell"><div class="mpn">${esc(p.mpn)}</div><div class="mfr">${esc(p.manufacturer)}</div><div class="desc" title="${esc(p.description)}">${esc(p.description)}</div></td>`,
      type: `<td><span class="type-tag" title="${esc(p.class)}">${esc(p.category)}</span><div class="cls">${esc(p.class)}</div></td>`,
      fp: `<td><span class="fp mono" title="${esc(p.footprint)}">${esc(fpName(p.footprint))}</span></td>`,
      stock: (() => {
        const s = p.digikey?.stock;
        if (s == null) return `<td class="num muted">—</td>`;
        return `<td class="num ${s > 0 ? "stock-ok" : "stock-none"}">${s > 0 ? int(s) : "Out of stock"}</td>`;
      })(),
      price: `<td class="num">${money(unitPrice(p, 1))}</td>`,
      dk: p.digikey?.pn
        ? `<td class="dk"><a href="${digikeyUrl(p.digikey.pn)}" target="_blank" rel="noopener" data-stop title="${esc(p.digikey.pn)}">${esc(p.digikey.pn)}</a><span class="pack">${esc(p.digikey.packaging || "")}</span></td>`
        : `<td class="muted">—</td>`,
      lib: `<td><div class="lib">
          <span class="badge ${p.library?.symbol ? "on" : ""}" title="Symbol">SYM</span>
          <span class="badge ${p.library?.footprint ? "on" : ""}" title="Footprint">FP</span>
          <span class="badge ${p.library?.model3d ? "on" : ""}" title="3D model">3D</span>
          ${p.library?.zip
            ? `<a class="zip" href="${esc(p.library.zip)}" data-stop title="Download library zip" aria-label="Download library zip">⤓</a>`
            : `<span class="zip is-off" title="Library zip not built yet" aria-label="Library zip not built yet">⤓</span>`}
        </div></td>`,
    };
  }

  const rowOpen = p => `<tr class="part-row${state.sel.lines.has(p.id) ? " is-picked" : ""}${p.mozz_choice ? " is-mozz" : ""}" data-part="${esc(p.id)}" tabindex="0">`;

  function partRowGrouped(p, usage) {
    const c = cellsCommon(p, usage.qty);
    return `${rowOpen(p)}
      ${c.pick}${c.part}${c.type}${c.fp}
      <td class="onboard"><div class="mono">${esc(usage.refs)}</div><div class="muted">×${usage.qty}/board</div></td>
      ${c.stock}${c.price}
      ${c.dk}${c.lib}
    </tr>`;
  }

  function partRowFlat(p) {
    const c = cellsCommon(p, 1);
    const used = p.usage.map(u => `<span class="tag">${esc(projectById.get(u.project)?.name ?? u.project)} ×${u.qty}</span>`).join("");
    return `${rowOpen(p)}
      ${c.pick}${c.part}${c.type}${c.fp}
      <td><div class="used-in">${used}</div></td>
      ${c.stock}${c.price}
      ${c.dk}${c.lib}
    </tr>`;
  }

  function renderBody(visible, nCols) {
    let html = "";
    const groupsShown = [];

    if (state.groupBy === "project") {
      for (const pr of PROJECTS) {
        if (state.projects.size && !state.projects.has(pr.id)) continue;
        const rows = visible
          .map(p => ({ p, u: p.usage.find(u => u.project === pr.id) }))
          .filter(r => r.u);
        if (!rows.length) continue;
        groupsShown.push(pr.id);
        const collapsed = state.collapsed.has(pr.id);
        const nSel = rows.filter(r => state.sel.lines.has(r.p.id)).length;
        html += `<tr class="group-row"><td colspan="${nCols}"><div class="group-head">
          <label class="pick" title="Select this project's listed parts, at their per-board quantities">
            <input type="checkbox" data-group-pick="${esc(pr.id)}" ${nSel === rows.length ? "checked" : ""} data-indeterminate="${nSel > 0 && nSel < rows.length}">
            <span class="visually-hidden">Select every listed ${esc(pr.name)} part</span>
          </label>
          <button type="button" class="group-toggle" data-group-id="${esc(pr.id)}" aria-expanded="${!collapsed}">
            <svg class="chev" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 4l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>
            <span class="group-name">${esc(pr.name)}</span>
            <span class="group-meta">${esc(pr.repo)} / ${esc(pr.path)} · ${plural(rows.length, "part")}</span>
          </button></div></td></tr>`;
        if (!collapsed) html += rows.map(({ p, u }) => partRowGrouped(p, u)).join("");
      }
    } else {
      html = visible.map(partRowFlat).join("");
    }

    el.body.innerHTML = html;
    el.empty.hidden = visible.length > 0;
    el.empty.textContent = PARTS.length ? "No parts match these filters." : "No parts in the database yet.";
    el.count.textContent = plural(visible.length, "part") +
      (state.groupBy === "project" ? ` across ${plural(groupsShown.length, "project")}` : "");
    el.body.querySelectorAll("[data-indeterminate='true']").forEach(i => { i.indeterminate = true; });

    // expand / collapse all
    el.toggleAll.hidden = state.groupBy !== "project" || !groupsShown.length;
    const allCollapsed = groupsShown.length > 0 && groupsShown.every(id => state.collapsed.has(id));
    el.toggleAll.textContent = allCollapsed ? "Expand all" : "Collapse all";
    el.toggleAll.onclick = () => {
      if (allCollapsed) groupsShown.forEach(id => state.collapsed.delete(id));
      else groupsShown.forEach(id => state.collapsed.add(id));
      render();
    };
  }

  // one set of delegated listeners for the table body (it is re-rendered often)
  el.body.addEventListener("change", e => {
    const t = e.target;
    if (t.dataset.pick) {
      setSelected(t.dataset.pick, t.checked, readPositiveInt(t.dataset.pickQty) || 1);
      render();
    } else if (t.dataset.groupPick) {
      const pr = t.dataset.groupPick;
      PARTS.filter(p => matches(p)).forEach(p => {
        const u = p.usage.find(x => x.project === pr);
        if (u) setSelected(p.id, t.checked, u.qty);
      });
      render();
    }
  });
  el.body.addEventListener("click", e => {
    const toggle = e.target.closest(".group-toggle");
    if (toggle) {
      const id = toggle.dataset.groupId;
      state.collapsed.has(id) ? state.collapsed.delete(id) : state.collapsed.add(id);
      render();
      return;
    }
    if (e.target.closest("[data-stop]")) return;
    const row = e.target.closest(".part-row");
    if (row) openPanel({ kind: "part", id: row.dataset.part });
  });
  el.body.addEventListener("keydown", e => {
    const row = e.target.closest(".part-row");
    if (row && e.target === row && e.key === "Enter") openPanel({ kind: "part", id: row.dataset.part });
  });

  // ---------- actions on the selection (same buttons in the bar and the panel) ----------
  function actionsHtml(where) {
    const ids = [...state.sel.lines.keys()];
    const withZip = ids.filter(id => partById.get(id)?.library?.zip).length;
    const libsWhy = withZip ? "" : "Library zips aren't built yet, so there's nothing to bundle.";
    return `
      ${where === "bar" ? `<button type="button" class="act" data-action="edit">Edit selection</button>` : ""}
      <button type="button" class="act act-primary" data-action="export-bom">Export BOM</button>
      <button type="button" class="act" data-action="order-list" aria-disabled="true"
        title="Not built yet"
        data-why="Order list isn't built yet. Later it will check packaging, minimums and stock, then give you a list to upload to DigiKey yourself.">
        <span class="x-mark" aria-hidden="true">✕</span> Order list</button>
      <button type="button" class="act" data-action="libraries" ${libsWhy ? `aria-disabled="true" data-why="${esc(libsWhy)}"` : ""}
        title="${libsWhy ? "Library zips not built yet" : "Download the selected parts' libraries"}">Download libraries</button>
      <details class="menu ${where === "bar" ? "menu-up" : ""}">
        <summary class="act">Copy ▾</summary>
        <div class="menu-list">
          <div class="menu-label">Manufacturer part numbers</div>
          <button type="button" data-action="copy" data-field="mpn" data-sep="line">One per line</button>
          <button type="button" data-action="copy" data-field="mpn" data-sep="comma">Comma-separated</button>
          <div class="menu-label">DigiKey part numbers</div>
          <button type="button" data-action="copy" data-field="dk" data-sep="line">One per line</button>
          <button type="button" data-action="copy" data-field="dk" data-sep="comma">Comma-separated</button>
        </div>
      </details>
      <button type="button" class="act act-quiet" data-action="clear">Clear</button>`;
  }

  function runAction(action, opts = {}) {
    const s = selSummary();
    switch (action) {
      case "edit": openPanel({ kind: "selection" }); break;
      case "export-bom": downloadCsv(s); break;
      case "libraries": toast("Bundling libraries needs the server; not in this prototype."); break;
      case "copy": {
        const dk = opts.field === "dk";
        const comma = opts.sep === "comma";
        const vals = s.lines.map(l => (dk ? l.p.digikey?.pn : l.p.mpn)).filter(Boolean);
        const skipped = s.lines.length - vals.length;
        if (!vals.length) { toast("None of the selected parts has a DigiKey part number."); break; }
        const preview = vals.slice(0, 3).join(", ") + (vals.length > 3 ? ", …" : "");
        copyText(vals.join(comma ? ", " : "\n")).then(ok => toast(ok
          ? `Copied ${plural(vals.length, dk ? "DigiKey part number" : "part number")}, ${comma ? "comma-separated" : "one per line"}: ${preview}` +
            (skipped ? ` (${skipped} without a DigiKey PN skipped)` : "")
          : "Couldn't reach the clipboard from this page."));
        break;
      }
      case "clear":
        if (confirm("Clear the selection?")) { state.sel.lines.clear(); saveSelection(); render(); }
        break;
    }
  }

  document.addEventListener("click", e => {
    // close any open Copy menu when clicking elsewhere
    document.querySelectorAll("details.menu[open]").forEach(d => { if (!d.contains(e.target)) d.removeAttribute("open"); });
    const b = e.target.closest("[data-action]");
    if (!b) return;
    b.closest("details")?.removeAttribute("open");
    if (b.getAttribute("aria-disabled") === "true") { toast(b.dataset.why || "Not available yet."); return; }
    runAction(b.dataset.action, b.dataset);
  });

  // ---------- selection bar + header button ----------
  function liftHelpButton() {
    const h = el.selBar.hidden ? 0 : el.selBar.offsetHeight;
    document.body.style.setProperty("--sel-bar-space", `${h}px`);
  }
  window.addEventListener("resize", liftHelpButton);
  function renderSelBar() {
    const n = state.sel.lines.size;
    el.selCount.textContent = n;
    el.selCount.classList.toggle("is-zero", n === 0);
    el.selBar.hidden = n === 0;
    document.body.classList.toggle("has-sel", n > 0);
    liftHelpButton();
    if (!n) return;
    const s = selSummary();
    el.selSummary.innerHTML = `<strong>${n} selected</strong> · ${int(s.pcs)} pcs` +
      (state.sel.sets > 1 ? ` (${plural(state.sel.sets, "board")})` : "") +
      ` · <strong>${total(s.sum)}</strong>${s.unpriced ? " + unpriced" : ""}`;
    el.selOnly.setAttribute("aria-pressed", String(state.selectedOnly));
    el.selBarActions.innerHTML = actionsHtml("bar");
    liftHelpButton();
  }

  // ---------- side panel: part details or the selection ----------
  function partPanelHtml(p, from) {
    const dk = p.digikey;
    const on = state.sel.lines.has(p.id);
    const line = on ? selLine(p.id, state.sel.lines.get(p.id)) : null;
    const at = line ? currentBreakQty(p, line.qty) : null;

    const breaks = (dk?.price_breaks || []).map(([q, pr]) =>
      `<tr class="${q === at ? "is-current" : ""}"><td class="num">${int(q)}</td><td class="num">${money(pr)}</td><td class="num">${total(pr * q)}</td></tr>`).join("");
    const used = p.usage.map(u => {
      const pr = projectById.get(u.project);
      return `<tr><td>${esc(pr?.name ?? u.project)}<div class="muted">${esc(pr ? `${pr.repo} / ${pr.path}` : "")}</div></td>
        <td class="mono">${esc(u.refs)}</td><td class="num">${u.qty}</td></tr>`;
    }).join("");

    return `
      ${from === "selection" ? `<a href="#" class="back-link" data-back-sel>← Back to selection</a>` : ""}
      <div class="drawer-head">
        <div>
          <h2 id="drawer-title">${p.mozz_choice ? `<span class="mozz-mark" title="Mozz's choice">${esc(p.mpn)}</span>` : esc(p.mpn)}</h2>
          <div class="mfr">${p.manufacturer ? `${esc(p.manufacturer)} · ` : ""}<span class="type-tag">${esc(p.class)} › ${esc(p.category)}</span></div>
        </div>
        <button type="button" class="drawer-close" data-close aria-label="Close">×</button>
      </div>
      <p class="desc-full">${esc(p.description)}</p>

      <div class="previews">
        <figure class="preview" style="margin:0"><div class="frame">${p.previews?.symbol ? `<img src="${esc(p.previews.symbol)}" alt="Schematic symbol for ${esc(p.mpn)}">` : ""}</div><figcaption class="mono">${esc(p.symbol)}</figcaption></figure>
        <figure class="preview" style="margin:0"><div class="frame">${p.previews?.footprint ? `<img src="${esc(p.previews.footprint)}" alt="Footprint for ${esc(p.mpn)}">` : ""}</div><figcaption class="mono">${esc(fpName(p.footprint))}</figcaption></figure>
      </div>

      <div class="actions">
        ${dk?.pn ? `<a class="primary" href="${digikeyUrl(dk.pn)}" target="_blank" rel="noopener">View on DigiKey ↗</a>` : ""}
        ${p.datasheet ? `<a href="${esc(p.datasheet)}" target="_blank" rel="noopener">Datasheet ↗</a>` : ""}
        <button type="button" data-toggle-sel="${esc(p.id)}" data-key="toggle-sel">${on ? "✓ Selected · deselect" : "Select"}</button>
        ${p.library?.zip ? `<a href="${esc(p.library.zip)}">Download library zip</a>` : `<button type="button" disabled title="Library zip not built yet">Download library zip</button>`}
      </div>

      ${p.notes ? `<h3>Notes</h3><div class="note">${esc(p.notes)}</div>` : ""}

      ${dk ? `
      <h3>Where to get it · DigiKey</h3>
      <dl class="kv">
        <dt>DigiKey PN</dt><dd class="mono">${esc(dk.pn)}</dd>
        <dt>Packaging</dt><dd>${esc(dk.packaging || "—")}</dd>
        <dt>Stock</dt>${dk.stock == null ? `<dd class="muted">Not fetched yet</dd>`
          : `<dd class="${dk.stock > 0 ? "stock-ok" : "stock-none"}">${dk.stock > 0 ? int(dk.stock) + " available" : "Out of stock"}</dd>`}
        ${line ? `<dt>In your selection</dt><dd>${int(line.qty)} pcs → ${money(line.unit)} each, <strong>${total(line.ext)}</strong></dd>` : ""}
      </dl>
      ${breaks ? `<table class="mini" style="margin-top:10px">
        <thead><tr><th class="num">Qty</th><th class="num">Unit price</th><th class="num">Ext. price</th></tr></thead>
        <tbody>${breaks}</tbody>
      </table>` : ""}
      <div class="sample-note">${dk.fetched_at ? `Fetched ${esc(new Date(dk.fetched_at).toLocaleString())}` : dk.stock == null && !breaks ? "Stock and prices not fetched from DigiKey yet" : "Fetch date unknown"}${DATA.sample ? " · sample values, not live DigiKey data" : ""}</div>` : ""}

      <h3>Used in</h3>
      <table class="mini">
        <thead><tr><th>Project</th><th>Refs</th><th class="num">Per board</th></tr></thead>
        <tbody>${used}</tbody>
      </table>

      <h3>Library</h3>
      <dl class="kv">
        <dt>Symbol</dt><dd><span class="mono">${esc(p.symbol)}</span><div class="muted">${esc(p.library?.symbol || "missing")}</div></dd>
        <dt>Footprint</dt><dd><span class="mono">${esc(p.footprint)}</span><div class="muted">${esc(p.library?.footprint || "missing")}</div></dd>
        <dt>3D model</dt><dd>${p.library?.model3d ? "Yes" : "No"}</dd>
        <dt>Zip</dt><dd>${p.library?.zip ? "Ready" : "Not built yet"}</dd>
      </dl>
    `;
  }

  function selectionPanelHtml() {
    const s = selSummary();
    const head = `
      <div class="drawer-head">
        <div class="grow">
          <h2 id="drawer-title">Selection</h2>
          <input class="sel-name" data-key="sel-name" data-sel-name type="text" placeholder="Untitled selection" value="${esc(state.sel.name)}" aria-label="Selection name (used for export file names)">
        </div>
        <button type="button" class="drawer-close" data-close aria-label="Close">×</button>
      </div>`;
    if (!s.lines.length) {
      return head + `<p class="sel-empty">Nothing selected. Tick parts in the table to select them. Ticking a project's header selects all of its listed parts at their per-board quantities.</p>`;
    }
    const rows = s.lines.map(l => `
      <tr data-sel-line="${esc(l.id)}">
        <td><a href="#" class="mpn${l.p.mozz_choice ? " mozz-mark" : ""}" data-open-part="${esc(l.id)}"${l.p.mozz_choice ? ` title="Mozz's choice"` : ""}>${esc(l.p.mpn)}</a>
          <div class="muted">${esc(l.p.manufacturer)}${l.p.digikey?.pn ? ` · <span class="mono">${esc(l.p.digikey.pn)}</span>` : ""}</div></td>
        <td class="num"><input type="number" min="1" step="1" value="${l.perBoard}" data-line-qty="${esc(l.id)}" data-key="qty-${esc(l.id)}" aria-label="Quantity per board of ${esc(l.p.mpn)}"></td>
        <td class="num" data-cell="qty">${int(l.qty)}</td>
        <td class="num" data-cell="stock"></td>
        <td class="num" data-cell="unit">${money(l.unit)}</td>
        <td class="num" data-cell="ext">${total(l.ext)}</td>
        <td><button type="button" class="icon-btn" data-remove="${esc(l.id)}" aria-label="Deselect ${esc(l.p.mpn)}" title="Deselect">×</button></td>
      </tr>`).join("");
    return head + `
      <div class="sel-controls">
        <label>Boards <input type="number" min="1" step="1" value="${state.sel.sets}" data-sel-sets data-key="sel-sets"></label>
        <span class="muted">Quantities are per board. Totals, price breaks and exports use per board × boards.</span>
      </div>
      <table class="mini sel-table">
        <thead><tr><th>Part</th><th class="num">Per board</th><th class="num">Total</th><th class="num">Stock</th><th class="num">Unit</th><th class="num">Ext.</th><th><span class="visually-hidden">Deselect</span></th></tr></thead>
        <tbody>${rows}</tbody>
        <tfoot><tr><td colspan="5" data-cell="foot-label"></td><td class="num" data-cell="foot-total"></td><td></td></tr></tfoot>
      </table>
      <div class="note sel-warn" data-cell="warn" hidden></div>
      <div class="sel-actions panel-actions">${actionsHtml("panel")}</div>
      <div class="sample-note">Export BOM gives a CSV with line, manufacturer, MPN, DigiKey PN, description, qty per board, boards, total qty, unit and ext. price, and datasheet.${DATA.sample ? " Prices are sample values." : ""}</div>`;
  }

  // update the panel's numbers in place, so typing in a qty box keeps focus
  function refreshSelNumbers() {
    const s = selSummary();
    for (const l of s.lines) {
      const tr = el.drawerContent.querySelector(`[data-sel-line="${CSS.escape(l.id)}"]`);
      if (!tr) continue;
      tr.querySelector('[data-cell="qty"]').textContent = int(l.qty);
      tr.querySelector('[data-cell="unit"]').textContent = money(l.unit);
      tr.querySelector('[data-cell="ext"]').textContent = total(l.ext);
      const st = tr.querySelector('[data-cell="stock"]');
      const stock = l.p.digikey?.stock;
      st.textContent = stock == null ? "—" : int(stock);
      st.classList.toggle("short", l.short);
      st.title = l.short ? `Short: need ${int(l.qty)}` : "";
    }
    const foot = el.drawerContent.querySelector('[data-cell="foot-label"]');
    if (foot) foot.textContent = `Total · ${plural(s.lines.length, "line")} · ${int(s.pcs)} pcs`;
    const ft = el.drawerContent.querySelector('[data-cell="foot-total"]');
    if (ft) ft.textContent = total(s.sum) + (s.unpriced ? " + unpriced" : "");
    const warn = el.drawerContent.querySelector('[data-cell="warn"]');
    if (warn) {
      warn.hidden = !s.short;
      warn.textContent = s.short ? `${plural(s.short, "line")} can't be filled from DigiKey stock at this quantity.` : "";
    }
    renderSelBar();
  }

  const CHEATS = [
    ["stock>0 AND is:mozz", "terms stack; AND is optional"],
    ["active:motor-driver", "class:category"],
    ["active:power,interface", "either category"],
    ["!passive", "hide a class. ! flips any term"],
    ["mfr:texas", "manufacturer"],
    ["project:enc", "used in a project"],
    ["fp:soic", "footprint contains"],
    ["is:mozz", "Mozz's choice (also is:selected, is:instock)"],
    ["price<1", "unit price at qty 1. < <= > >= = all work"],
    ["stock>100", "DigiKey stock"],
    ['"half duplex"', "exact phrase"],
  ];
  function helpPanelHtml() {
    return `
      <div class="drawer-head">
        <div><h2 id="drawer-title">Search tricks</h2></div>
        <button type="button" class="drawer-close" data-close aria-label="Close">×</button>
      </div>
      <div class="cheat">
        <p class="muted">Type these into search. Tab finishes the word for you. Anything else is a plain text search. Click one to try it.</p>
        <table class="mini">
          <tbody>${CHEATS.map(([q, what]) => `<tr><td><button type="button" class="try" data-try="${esc(q)}">${esc(q)}</button></td><td>${esc(what)}</td></tr>`).join("")}</tbody>
        </table>
      </div>`;
  }

  function renderPanel() {
    if (!state.panel) return;
    const focusKey = document.activeElement?.dataset?.key;
    const isSel = state.panel.kind === "selection";
    const isHelp = state.panel.kind === "help";
    if (isSel) {
      el.drawerContent.innerHTML = selectionPanelHtml();
      refreshSelNumbers();
    } else if (isHelp) {
      el.drawerContent.innerHTML = helpPanelHtml();
    } else {
      const p = partById.get(state.panel.id);
      if (!p) { closePanel(); return; }
      el.drawerContent.innerHTML = partPanelHtml(p, state.panel.from);
    }
    el.drawer.classList.toggle("is-wide", isSel);
    el.drawer.classList.add("is-open");
    el.drawer.setAttribute("aria-hidden", "false");
    el.backdrop.hidden = false;
    history.replaceState(null, "", isSel ? "#selection" : isHelp ? "#help" : `#part=${encodeURIComponent(state.panel.id)}`);
    const again = focusKey && el.drawerContent.querySelector(`[data-key="${CSS.escape(focusKey)}"]`);
    (again || el.drawerContent.querySelector("[data-close]")).focus();
  }

  let returnFocus = null;
  function openPanel(panel) {
    hideSuggest();
    if (!state.panel) returnFocus = document.activeElement;
    state.panel = panel;
    renderPanel();
  }
  function closePanel() {
    if (!state.panel) return;
    state.panel = null;
    el.drawer.classList.remove("is-open");
    el.drawer.setAttribute("aria-hidden", "true");
    el.backdrop.hidden = true;
    history.replaceState(null, "", location.pathname + location.search);
    if (returnFocus && document.contains(returnFocus)) returnFocus.focus();
    returnFocus = null;
  }

  // panel listeners (delegated; content is re-rendered). Shared actions go through the document listener.
  el.drawerContent.addEventListener("click", e => {
    const t = e.target.closest("button, a");
    if (!t || t.dataset.action) return;
    if (t.matches("[data-close]")) closePanel();
    else if (t.matches("[data-try]")) {
      el.search.value = t.dataset.try + " ";
      setQuery(el.search.value);
      closePanel();
      render();
      el.search.focus();
      updateSuggest();
    }
    else if (t.matches("[data-back-sel]")) { e.preventDefault(); openPanel({ kind: "selection" }); }
    else if (t.matches("[data-open-part]")) { e.preventDefault(); openPanel({ kind: "part", id: t.dataset.openPart, from: "selection" }); }
    else if (t.matches("[data-toggle-sel]")) {
      const id = t.dataset.toggleSel;
      setSelected(id, !state.sel.lines.has(id), 1);
      render();
    } else if (t.matches("[data-remove]")) { setSelected(t.dataset.remove, false); render(); }
  });
  el.drawerContent.addEventListener("input", e => {
    const t = e.target;
    if (t.matches("[data-sel-name]")) { state.sel.name = t.value; saveSelection(); return; }
    const n = readPositiveInt(t.value);
    if (!n) return;   // ignore blanks while typing; leaving the box restores the last good value
    if (t.matches("[data-sel-sets]")) state.sel.sets = n;
    else if (t.matches("[data-line-qty]")) state.sel.lines.set(t.dataset.lineQty, n);
    else return;
    saveSelection();
    refreshSelNumbers();
  });
  el.drawerContent.addEventListener("focusout", e => {
    const t = e.target;
    if (t.matches("[data-sel-sets]")) t.value = state.sel.sets;
    else if (t.matches("[data-line-qty]")) t.value = state.sel.lines.get(t.dataset.lineQty) ?? t.value;
  });

  // ---------- BOM export ----------
  function csvCell(v) {
    let s = String(v ?? "");
    if (typeof v === "string" && /^[=+\-@]/.test(s)) s = "'" + s;   // keep spreadsheets from reading text as a formula
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  }
  function downloadCsv(s) {
    const rows = [["Line", "Manufacturer", "MPN", "DigiKey PN", "Description", "Qty per board", "Boards", "Total qty", "Unit price", "Ext price", "Datasheet"]];
    s.lines.forEach((l, i) => rows.push([
      i + 1, l.p.manufacturer, l.p.mpn, l.p.digikey?.pn ?? "", l.p.description,
      l.perBoard, state.sel.sets, l.qty,
      l.unit == null ? "" : l.unit.toFixed(l.unit < 1 ? 3 : 2), l.ext == null ? "" : l.ext.toFixed(2),
      l.p.datasheet ?? "",
    ]));
    const csv = rows.map(r => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
    const slug = state.sel.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
    const now = new Date();
    const date = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = `${slug ? `${slug}-` : ""}bom-${date}.csv`;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  // ---------- wiring ----------
  function render() {
    if (!state.sel.lines.size) state.selectedOnly = false;
    const visible = sorted(PARTS.filter(p => matches(p)));
    renderFacets();
    renderChips();
    const n = renderHead(visible);
    renderBody(visible, n);
    renderSelBar();
    document.querySelectorAll(".segmented [data-group]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.group === state.groupBy)));
    if (state.panel) renderPanel();
  }

  // ---------- search box: filter language + autocomplete ----------
  const sug = { items: [], active: -1, token: null, bang: "" };

  function tokenAtCaret() {
    const v = el.search.value;
    const caret = el.search.selectionStart ?? v.length;
    return window.RecdQuery.tokenize(v).find(t => t.start <= caret && caret <= t.end) || { raw: "", start: caret, end: caret };
  }
  function hideSuggest() {
    el.suggest.hidden = true;
    sug.items = []; sug.active = -1;
    el.search.setAttribute("aria-expanded", "false");
    el.search.removeAttribute("aria-activedescendant");
  }
  function updateSuggest() {
    if (document.activeElement !== el.search) return hideSuggest();
    const tok = tokenAtCaret();
    let raw = tok.raw, bang = "";
    if (raw.startsWith("!")) { bang = "!"; raw = raw.slice(1); }
    let items = [], title = "";
    if (!el.search.value.trim()) {
      items = Q.examples.map(([value, label]) => ({ value, label, example: true }));
      title = "Filter syntax · pick one to try it";
    } else if (raw && !raw.startsWith('"')) {
      items = Q.suggest(raw);
    }
    if (!items.length) return hideSuggest();
    Object.assign(sug, { items, active: -1, token: tok, bang });
    el.suggest.innerHTML = (title ? `<div class="suggest-title">${esc(title)}</div>` : "") + items.map((it, i) => `
      <div class="suggest-item" role="option" id="sug-${i}" data-i="${i}" aria-selected="false">
        <code>${esc((it.example ? "" : bang) + it.value)}</code>
        <span class="suggest-label">${esc(it.label)}</span>
        ${it.count != null ? `<span class="suggest-count">${plural(it.count, "part")}</span>` : ""}
      </div>`).join("");
    el.suggest.hidden = false;
    el.search.setAttribute("aria-expanded", "true");
  }
  function moveActive(d) {
    const n = sug.items.length;
    // n items plus "nothing highlighted" (-1) make n + 1 positions to cycle through
    sug.active = ((sug.active + 1 + d + n + 1) % (n + 1)) - 1;
    el.suggest.querySelectorAll(".suggest-item").forEach((node, i) => {
      node.classList.toggle("is-active", i === sug.active);
      node.setAttribute("aria-selected", String(i === sug.active));
      if (i === sug.active) node.scrollIntoView({ block: "nearest" });
    });
    if (sug.active >= 0) el.search.setAttribute("aria-activedescendant", `sug-${sug.active}`);
    else el.search.removeAttribute("aria-activedescendant");
  }
  function acceptSuggestion(i) {
    const it = sug.items[i];
    if (!it) return;
    const v = el.search.value;
    let caret;
    if (it.example) {
      el.search.value = it.value + " ";
      caret = el.search.value.length;
    } else {
      const t = sug.token;
      const ins = sug.bang + it.value + (it.template ? "" : " ");
      const rest = it.template ? v.slice(t.end) : v.slice(t.end).replace(/^\s+/, "");
      el.search.value = v.slice(0, t.start) + ins + rest;
      caret = t.start + ins.length;
    }
    el.search.setSelectionRange(caret, caret);
    setQuery(el.search.value);
    render();
    updateSuggest();
  }

  el.search.addEventListener("input", () => { setQuery(el.search.value); render(); updateSuggest(); });
  // the page focuses search on load without popping the examples open; a click or Tab still shows them
  let quietFocus = false;
  el.search.addEventListener("focus", () => { if (quietFocus) { quietFocus = false; return; } updateSuggest(); });

  // typing anywhere outside a text field (and with no panel open) goes straight into search
  const TEXT_INPUTS = new Set(["text", "search", "number", "email", "url", "tel", "password", "date", "time"]);
  const isTextField = t => t && (t.isContentEditable || t.tagName === "TEXTAREA" || t.tagName === "SELECT" ||
    (t.tagName === "INPUT" && TEXT_INPUTS.has(t.type)));
  document.addEventListener("keydown", e => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    if (e.key.length !== 1 || e.key === " ") return;   // printable characters only; Space still toggles checkboxes
    if (state.panel || isTextField(e.target)) return;
    e.preventDefault();
    el.search.focus();
    el.search.value += e.key;
    const end = el.search.value.length;
    el.search.setSelectionRange(end, end);
    setQuery(el.search.value);
    render();
    updateSuggest();
  });
  el.search.addEventListener("click", updateSuggest);
  el.search.addEventListener("blur", hideSuggest);
  el.search.addEventListener("keyup", e => { if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) updateSuggest(); });
  el.search.addEventListener("keydown", e => {
    if (el.suggest.hidden) return;
    if (e.key === "ArrowDown") { e.preventDefault(); moveActive(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); moveActive(-1); }
    else if (e.key === "Enter" && sug.active >= 0) { e.preventDefault(); acceptSuggestion(sug.active); }
    else if (e.key === "Tab" && !sug.items[0]?.example) { e.preventDefault(); acceptSuggestion(Math.max(0, sug.active)); }
    else if (e.key === "Escape") { e.stopPropagation(); hideSuggest(); }
  });
  // mousedown (not click) so the input keeps focus
  el.suggest.addEventListener("mousedown", e => {
    e.preventDefault();
    const item = e.target.closest(".suggest-item");
    if (item) acceptSuggestion(+item.dataset.i);
  });

  el.facetType.addEventListener("change", e => {
    const t = e.target;
    if (t.dataset.cat) {
      t.checked ? state.categories.add(t.dataset.cat) : state.categories.delete(t.dataset.cat);
    } else if (t.dataset.class) {
      const keys = [...new Set(PARTS.filter(p => p.class === t.dataset.class).map(catKey))];
      keys.forEach(k => (t.checked ? state.categories.add(k) : state.categories.delete(k)));
    }
    render();
  });
  el.facetProject.addEventListener("change", e => {
    const id = e.target.dataset.project;
    if (!id) return;
    e.target.checked ? state.projects.add(id) : state.projects.delete(id);
    render();
  });

  const readPrice = input => (input.value === "" ? null : Math.max(0, Number(input.value)));
  el.priceMin.addEventListener("input", () => { state.priceMin = readPrice(el.priceMin); render(); });
  el.priceMax.addEventListener("input", () => { state.priceMax = readPrice(el.priceMax); render(); });
  el.inStock.addEventListener("change", () => { state.inStock = el.inStock.checked; render(); });
  el.mozzOnly.addEventListener("change", () => { state.mozzOnly = el.mozzOnly.checked; render(); });


  document.querySelectorAll(".segmented [data-group]").forEach(b => b.addEventListener("click", () => {
    state.groupBy = b.dataset.group;
    render();
  }));

  el.clear.addEventListener("click", () => {
    el.search.value = ""; setQuery("");
    state.categories.clear(); state.projects.clear();
    state.priceMin = state.priceMax = null; el.priceMin.value = el.priceMax.value = "";
    state.inStock = false; el.inStock.checked = false;
    state.mozzOnly = false; el.mozzOnly.checked = false;
    state.selectedOnly = false;
    render();
  });

  // Filters button: hides/shows the sidebar on desktop (remembered), opens/closes it on phones
  const narrow = window.matchMedia("(max-width: 860px)");
  let filtersHidden = false;
  try { filtersHidden = localStorage.getItem("recd-filters-hidden") === "1"; } catch { /* default: shown */ }
  function syncFilters() {
    document.body.classList.toggle("filters-hidden", filtersHidden);
    const shown = narrow.matches ? el.filters.classList.contains("is-open") : !filtersHidden;
    el.filtersToggle.setAttribute("aria-expanded", String(shown));
    el.filtersToggle.title = shown ? "Hide filters" : "Show filters";
  }
  el.filtersToggle.addEventListener("click", () => {
    if (narrow.matches) el.filters.classList.toggle("is-open");
    else {
      filtersHidden = !filtersHidden;
      try { localStorage.setItem("recd-filters-hidden", filtersHidden ? "1" : "0"); } catch { /* not remembered */ }
    }
    syncFilters();
  });
  narrow.addEventListener("change", syncFilters);
  syncFilters();

  el.selOnly.addEventListener("click", () => { state.selectedOnly = !state.selectedOnly; render(); });
  el.selOpen.addEventListener("click", () => openPanel({ kind: "selection" }));
  el.helpOpen.addEventListener("click", () => openPanel({ kind: "help" }));
  el.backdrop.addEventListener("click", closePanel);
  document.addEventListener("keydown", e => { if (e.key === "Escape") closePanel(); });

  $("#sample-pill").hidden = !DATA.sample;

  loadSelection();
  render();

  const partHash = location.hash.match(/^#part=(.+)$/);
  const startPanel = partHash ? { kind: "part", id: decodeURIComponent(partHash[1]) }
    : location.hash === "#selection" ? { kind: "selection" }
    : location.hash === "#help" ? { kind: "help" } : null;
  if (startPanel) {
    el.drawer.classList.add("no-anim");
    openPanel(startPanel);
    requestAnimationFrame(() => requestAnimationFrame(() => el.drawer.classList.remove("no-anim")));
  } else if (window.matchMedia("(pointer: fine)").matches) {
    // desktop: cursor starts in search, so typing just works (skipped on touch so no keyboard pops up)
    quietFocus = true;
    el.search.focus({ preventScroll: true });
  }
})();
