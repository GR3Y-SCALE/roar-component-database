/*
 * Search-box filter language: parsing, matching, chip labels and autocomplete.
 *
 *   active:motor-driver      class:category (category may be a prefix or a comma list)
 *   active    !active        a whole class, or everything except it
 *   !term                    negates any term
 *   mfr:texas  project:enc  fp:soic  type:power
 *   is:mozz  is:selected  is:instock
 *   price<1  stock>100       operators < <= > >= =  (price is the qty-1 unit price;
 *                            price:<1 and "stock > 100" work too)
 *   "half duplex"            exact phrase; any other word is plain text search
 *
 * Terms are ANDed; typing AND between them is optional. Matching ignores case, spaces and punctuation in names, so
 * motor-driver, motor_driver and motordriver all mean the same thing.
 */
window.RecdQuery = (() => {
  "use strict";

  const norm = s => String(s ?? "").toLowerCase().replace(/[^a-z0-9]/g, "");
  const slug = s => String(s ?? "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

  // split on whitespace, keeping "quoted phrases" (even unfinished ones) together
  function tokenize(str) {
    const out = [];
    const re = /!?"[^"]*"?|\S+/g;
    let m;
    while ((m = re.exec(str))) out.push({ raw: m[0], start: m.index, end: m.index + m[0].length });
    return out;
  }

  const KEYS = {
    type: "type", cat: "type", category: "type",
    mfr: "mfr", manufacturer: "mfr", maker: "mfr",
    project: "project", proj: "project",
    fp: "fp", footprint: "fp",
    is: "is",
    price: "price", stock: "stock",
  };
  const IS = { mozz: "Mozz's choice", selected: "Selected", instock: "In stock" };
  const OPS = { "<": (a, b) => a < b, "<=": (a, b) => a <= b, ">": (a, b) => a > b, ">=": (a, b) => a >= b, "=": (a, b) => a === b };

  const EXAMPLES = [
    ["stock>0 AND is:mozz", "Mozz's choice, in stock"],
    ["active:motor-driver", "Active parts that are motor drivers"],
    ["!passive", "Hide passive parts"],
    ["is:mozz", "Mozz's choice"],
    ["mfr:texas", "Manufacturer starts with…"],
    ["project:enc", "Used in a project"],
    ["fp:soic", "Footprint contains…"],
    ["price<1", "Unit price under $1 (qty 1)"],
    ["stock>100", "DigiKey stock over 100"],
    ['"half duplex"', "Exact phrase"],
  ];

  function create({ parts, projects, classOrder, isSelected, unitPrice }) {
    const classes = [...new Set([...classOrder, ...parts.map(p => p.class)])];
    const classByNorm = new Map(classes.map(c => [norm(c), c]));
    const catsByClass = new Map();
    for (const p of parts) {
      if (!catsByClass.has(p.class)) catsByClass.set(p.class, new Set());
      catsByClass.get(p.class).add(p.category);
    }
    const projectById = new Map(projects.map(p => [p.id, p]));
    const manufacturers = [...new Set(parts.map(p => p.manufacturer).filter(Boolean))].sort();

    const hayCache = new WeakMap();
    const hay = p => {
      if (!hayCache.has(p)) {
        hayCache.set(p, [p.mpn, p.manufacturer, p.description, p.category, p.class, p.footprint,
          p.digikey?.pn, p.mozz_choice ? "mozz's choice" : ""].join(" ").toLowerCase());
      }
      return hayCache.get(p);
    };
    const list = v => v.split(",").map(norm).filter(Boolean);

    // one term -> object, or null while it's still being typed (a lone "!", "price:<", "mfr:")
    function parseTerm(raw) {
      let s = raw, neg = false;
      if (s.startsWith("!")) { neg = true; s = s.slice(1); }
      if (!s) return null;
      if (s.startsWith('"')) {
        const text = s.replace(/^"|"$/g, "").toLowerCase().trim();
        return text ? { raw, neg, kind: "text", text } : null;
      }
      const lower = s.toLowerCase();
      if (!neg && (lower === "and" || lower === "&&")) return null;   // optional joiner; terms are ANDed anyway
      const cmp = lower.match(/^(price|stock)(<=|>=|<|>|=)(.*)$/);
      if (cmp) {
        if (!cmp[3]) return null;
        const num = cmp[3].match(/^\d+(?:\.\d+)?$/);
        return num ? { raw, neg, kind: cmp[1], op: cmp[2], n: Number(num[0]) } : { raw, neg, kind: "bad" };
      }
      const colon = lower.indexOf(":");
      if (colon > 0) {
        const key = lower.slice(0, colon), val = s.slice(colon + 1);
        const cls = classByNorm.get(norm(key));
        if (cls) return { raw, neg, kind: "class", cls, cats: list(val) };
        const k = KEYS[key];
        if (k === "price" || k === "stock") {
          if (!val || /^(<=|>=|<|>|=)$/.test(val)) return null;
          const m = val.match(/^(<=|>=|<|>|=)?(\d+(?:\.\d+)?)$/);
          return m ? { raw, neg, kind: k, op: m[1] || "=", n: Number(m[2]) } : { raw, neg, kind: "bad" };
        }
        if (k === "is") {
          if (!val) return null;
          const flags = list(val);
          return flags.length && flags.every(f => IS[f]) ? { raw, neg, kind: "is", flags } : { raw, neg, kind: "bad" };
        }
        if (k) {
          const vals = list(val);
          return vals.length ? { raw, neg, kind: k, vals, shown: val } : null;
        }
        // unknown key: treat the whole thing as text, so "package_so:soic" still searches footprints
      }
      if (/^[a-z]+$/.test(lower) && classByNorm.has(lower)) return { raw, neg, kind: "class", cls: classByNorm.get(lower), cats: [] };
      return { raw, neg, kind: "text", text: lower };
    }

    function test(t, p) {
      switch (t.kind) {
        case "class": return p.class === t.cls && (!t.cats.length || t.cats.some(c => norm(p.category).startsWith(c)));
        case "type": return t.vals.some(v => norm(p.class).startsWith(v) || norm(p.category).startsWith(v));
        case "mfr": {
          const words = String(p.manufacturer || "").split(/[\s,.&-]+/).map(norm);
          return t.vals.some(v => norm(p.manufacturer).startsWith(v) || words.some(w => w.startsWith(v)));
        }
        case "project": return p.usage.some(u => t.vals.some(v =>
          norm(u.project).startsWith(v) || norm(projectById.get(u.project)?.name).startsWith(v)));
        case "fp": return t.vals.some(v => norm(p.footprint).includes(v));
        case "is": return t.flags.every(f =>
          f === "mozz" ? !!p.mozz_choice : f === "selected" ? isSelected(p.id) : p.digikey?.stock > 0);
        case "price":
        case "stock": {
          const x = t.kind === "price" ? unitPrice(p, 1) : p.digikey?.stock;
          return x != null && OPS[t.op](x, t.n);
        }
        case "text": return hay(p).includes(t.text);
        default: return true;
      }
    }
    const matches = (t, p) => (t.kind === "bad" ? true : t.neg ? !test(t, p) : test(t, p));

    // "stock > 100" -> "stock>100" so spaced comparisons still read as one term
    const tidy = str => str.replace(/\b(price|stock)\s*(<=|>=|<|>|=)\s*(?=\d)/gi, "$1$2");
    const parse = str => tokenize(tidy(str)).map(tok => ({ ...tok, term: parseTerm(tok.raw) }));

    function catName(cls, c) {
      return [...(catsByClass.get(cls) || [])].find(name => norm(name).startsWith(c)) ?? c;
    }
    function label(t) {
      if (t.kind === "bad") return `${t.raw} (not understood)`;
      const not = t.neg ? "not " : "";
      switch (t.kind) {
        case "class": return not + (t.cats.length ? `${t.cls} › ${t.cats.map(c => catName(t.cls, c)).join(" or ")}` : t.cls);
        case "type": return `${not}type: ${t.shown}`;
        case "mfr": return `${not}maker: ${t.shown}`;
        case "project": return `${not}project: ${t.shown}`;
        case "fp": return `${not}footprint: ${t.shown}`;
        case "is": return not + t.flags.map(f => IS[f]).join(" + ");
        case "price": return `${not}price ${t.op} $${t.n}`;
        case "stock": return `${not}stock ${t.op} ${t.n}`;
        default: return `${not}“${t.text}”`;
      }
    }

    // autocomplete vocabulary, built from what's actually in the data
    const vocab = [];
    for (const cls of classes) {
      if (!catsByClass.has(cls)) continue;
      vocab.push({ value: slug(cls), label: `All ${cls.toLowerCase()} parts` });
      for (const cat of [...catsByClass.get(cls)].sort()) vocab.push({ value: `${slug(cls)}:${slug(cat)}`, label: `${cls} › ${cat}` });
    }
    for (const pr of projects) vocab.push({ value: `project:${pr.id}`, label: `Used in ${pr.name}` });
    for (const m of manufacturers) vocab.push({ value: `mfr:${slug(m)}`, label: m });
    for (const [f, name] of Object.entries(IS)) vocab.push({ value: `is:${f}`, label: name });
    vocab.push({ value: "price<", label: "Unit price below… (type a number)", template: true });
    vocab.push({ value: "stock>", label: "DigiKey stock above… (type a number)", template: true });

    function suggest(prefix, limit = 8) {
      const p = prefix.toLowerCase();
      if (!p) return [];
      const scored = [];
      for (const v of vocab) {
        const after = v.value.slice(v.value.indexOf(":") + 1);
        const rank = v.value.startsWith(p) ? 0 : (v.value.includes(":") && after.startsWith(p)) ? 1 : -1;
        if (rank < 0) continue;
        const term = v.template ? null : parseTerm(v.value);
        scored.push({ ...v, rank, count: term ? parts.filter(x => test(term, x)).length : null });
      }
      return scored.sort((a, b) => a.rank - b.rank).slice(0, limit);
    }

    return { parse, matches, label, suggest, examples: EXAMPLES };
  }

  return { create, tokenize };
})();
