#!/usr/bin/env python3
"""RECD extractor: KiCad projects in git -> an RECD import bundle (recd.json + preview SVGs).

    python3 extractor/recd_extract.py extractor/perseus-v3.toml -o import/perseus-v3

Each project is read from a git ref with `git archive`, so the checkout's working tree and branch are
never touched. kicad-cli does the KiCad work: the XML netlist gives every component with its fields,
and symbol/footprint previews come from the symbols embedded in the schematic and the footprint libraries.

What counts as one part: components with the same MPN, or failing that the same DigiKey part number
family (cut tape, tape & reel and Digi-Reel PNs of one part are one family). A part needs an MPN or a
DigiKey PN to be included; everything else is listed in the report as skipped.

Standard library only, plus kicad-cli and git on PATH.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recd_digikey  # noqa: E402

KICAD_SHARE = Path("/usr/share/kicad")
CLASSES = ("Active", "Discrete", "Passive", "Connector", "Electromechanical", "Other")


# ---------------------------------------------------------------- small helpers

def norm(s: str) -> str:
    """Uppercase alphanumerics only, for comparing part numbers and field names."""
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:120] or "part"


def natural_key(ref: str):
    m = re.match(r"^(.*?)(\d+)$", ref)
    return (m.group(1), int(m.group(2))) if m else (ref, -1)


def compress_refs(refs) -> str:
    """["U1","U2","U3","U7","U8"] -> "U1–U3, U7, U8"."""
    by_prefix = defaultdict(list)
    loose = []
    for r in refs:
        m = re.match(r"^(.*?)(\d+)$", r)
        if m:
            by_prefix[m.group(1)].append(int(m.group(2)))
        else:
            loose.append(r)
    out = []
    for prefix in sorted(by_prefix, key=lambda p: min(by_prefix[p])):
        nums = sorted(set(by_prefix[prefix]))
        run = [nums[0]]
        for n in nums[1:] + [None]:
            if n is not None and n == run[-1] + 1:
                run.append(n)
                continue
            if len(run) >= 3:
                out.append(f"{prefix}{run[0]}–{prefix}{run[-1]}")
            else:
                out.extend(f"{prefix}{x}" for x in run)
            if n is not None:
                run = [n]
    return ", ".join(out + sorted(loose))


DK_SUFFIX = [
    (re.compile(r"^(.+?)(CT)-ND$"), "Cut tape"),
    (re.compile(r"^(.+?)(TR)-ND$"), "Tape & reel"),
    (re.compile(r"^(.+?)(DKR)-ND$"), "Digi-Reel"),
    (re.compile(r"^(.+)-1-ND$"), "Cut tape"),
    (re.compile(r"^(.+)-2-ND$"), "Tape & reel"),
    (re.compile(r"^(.+)-6-ND$"), "Digi-Reel"),
]


def dk_family(pn: str) -> tuple[str, str | None]:
    """DigiKey PN -> (family, packaging). 296-DRV8874PWPRCT-ND and 296-DRV8874PWPRTR-ND are one family."""
    pn = pn.strip().upper()
    for rx, packaging in DK_SUFFIX:
        m = rx.match(pn)
        if m:
            return m.group(1), packaging
    return pn.removesuffix("-ND"), None


def looks_like_pn(value: str) -> bool:
    """True for things like DRV8874PWPR or ABM8-272-T3; false for 10k, 100nF, 4.7uF, GREEN, ~."""
    v = (value or "").strip()
    if not v or " " in v or len(v) < 5:
        return False
    if re.fullmatch(r"[\d.]+\s*[pnuµmkKMR]?[FHΩR]?\w{0,3}", v):
        return False
    return bool(re.search(r"[A-Za-z]", v) and re.search(r"\d", v))


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


# ---------------------------------------------------------------- KiCad files

def match_paren(text: str, i: int) -> int:
    """Index of the ')' closing the '(' at text[i], skipping quoted strings."""
    depth, in_str, esc = 0, False, False
    for j in range(i, len(text)):
        c = text[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j
    raise ValueError("unbalanced parentheses")


def embedded_symbols(sch_files) -> dict[str, str]:
    """lib_id -> the (symbol ...) block from the schematics' lib_symbols cache."""
    out = {}
    for f in sch_files:
        text = f.read_text(encoding="utf-8")
        start = text.find("(lib_symbols")
        if start < 0:
            continue
        end = match_paren(text, start)
        i = start + 1
        while True:
            i = text.find("(symbol ", i, end)
            if i < 0:
                break
            j = match_paren(text, i)
            m = re.match(r'\(symbol "((?:[^"\\]|\\.)*)"', text[i:i + 300])
            if m and m.group(1) not in out:
                out[m.group(1)] = text[i:j + 1]
            i = j + 1
    return out


def lib_table(path: Path, project_dir: Path) -> dict[str, Path]:
    """Nickname -> library path from a sym-lib-table or fp-lib-table. Fixes the stray-space and
    absolute-path problems these projects have; entries that still don't resolve are left out."""
    out = {}
    if not path.exists():
        return out
    for name, uri in re.findall(r'\(name "([^"]*)"\)\s*\(type "[^"]*"\)\s*\(uri "([^"]*)"\)', path.read_text()):
        uri = uri.replace("${KIPRJMOD} /", "${KIPRJMOD}/").replace("${KIPRJMOD}", str(project_dir))
        p = Path(uri)
        if not p.exists():
            # absolute paths from someone's machine: try the same file in the shared libraries folder
            alt = project_dir.parent / "libraries" / p.name
            p = alt if alt.exists() else p
        if p.exists() and name not in out:
            out[name] = p
    return out


def footprint_model_exists(mod_text: str, project_dir: Path) -> bool:
    for path in re.findall(r'\(model "([^"]+)"', mod_text):
        path = re.sub(r"\$\{KICAD\d*_3DMODEL_DIR\}", str(KICAD_SHARE / "3dmodels"), path)
        path = path.replace("${KIPRJMOD}", str(project_dir))
        if Path(path).exists():
            return True
        # KiCad falls back from .wrl to .step and back, so check the other extension too
        for ext in (".step", ".stp", ".wrl"):
            if Path(path).with_suffix(ext).exists():
                return True
    return False


# ---------------------------------------------------------------- reading a project

@dataclass
class Comp:
    project: str
    ref: str
    value: str
    footprint: str
    lib_id: str
    datasheet: str
    description: str
    fields: dict
    dnp: bool
    excluded: bool   # exclude_from_bom
    mpn: str = ""
    manufacturer: str = ""
    dk_pn: str = ""
    fixes: list = field(default_factory=list)   # what the config's [[fix]] entries changed


@dataclass
class Project:
    id: str
    name: str
    ref: str | None
    dir: str
    schematic: str
    root: Path = None            # extracted hardware/ folder for this ref
    sym_libs: dict = field(default_factory=dict)
    fp_libs: dict = field(default_factory=dict)
    symbols: dict = field(default_factory=dict)
    commit: str = ""

    @property
    def project_dir(self) -> Path:
        return self.root / self.dir


def field_lookup(aliases: dict[str, list[str]]):
    table = {norm(name): key for key, names in aliases.items() for name in names}

    def lookup(fields: dict) -> dict:
        out = {}
        for name, value in fields.items():
            key = table.get(norm(name))
            value = (value or "").strip()
            if key and value and value != "~" and key not in out:
                out[key] = value
        return out
    return lookup


def read_netlist(xml_path: Path, project: Project, lookup) -> list[Comp]:
    root = ET.parse(xml_path).getroot()
    comps = []
    for c in root.iter("comp"):
        ls = c.find("libsource")
        fields = {f.get("name"): (f.text or "") for f in c.iter("field")}
        props = {p.get("name") for p in c.iter("property")}
        comp = Comp(
            project=project.id, ref=c.get("ref"),
            value=(c.findtext("value") or "").strip(),
            footprint=(c.findtext("footprint") or "").strip(),
            lib_id=f"{ls.get('lib')}:{ls.get('part')}" if ls is not None else "",
            datasheet=(c.findtext("datasheet") or "").strip(),
            description=(c.findtext("description") or "").strip(),
            fields=fields, dnp="dnp" in props, excluded="exclude_from_bom" in props,
        )
        f = lookup(fields)
        comp.mpn = f.get("mpn", "")
        comp.manufacturer = f.get("manufacturer", "")
        dk = f.get("digikey", "")
        if not dk and f.get("supplier_pn"):
            supplier = f.get("supplier", "")
            if supplier.lower().replace("-", "") == "digikey" or f["supplier_pn"].upper().endswith("-ND"):
                dk = f["supplier_pn"]
        comp.dk_pn = dk.upper()
        comps.append(comp)
    return comps


def checkout(repo: Path, project: Project, workdir: Path) -> None:
    """Extract the ref's hardware/ folder (the project plus the shared libraries) into workdir."""
    top = project.dir.split("/")[0]
    if project.ref:
        dest = workdir / slug(project.ref)
        if not dest.exists():
            dest.mkdir(parents=True)
            archive = subprocess.run(["git", "-C", str(repo), "archive", project.ref, top],
                                     check=True, capture_output=True)
            subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)
        project.commit = run(["git", "-C", str(repo), "rev-parse", "--short", project.ref]).stdout.strip()
        project.root = dest
    else:
        project.root = repo
        project.commit = "working tree"


# ---------------------------------------------------------------- hand fixes

FIXABLE = {"mpn": "mpn", "manufacturer": "manufacturer", "digikey": "dk_pn", "value": "value"}


def apply_fixes(comps: list[Comp], fixes: list[dict]) -> list[str]:
    """Apply the config's [[fix]] entries: corrections to schematic data that hasn't been fixed at the
    source. Each matches components by `when` (project + refs, and/or a DigiKey PN). Returns warnings."""
    warnings = []
    for n, fx in enumerate(fixes, 1):
        when = fx.get("when", {})
        refs, dk, project = set(when.get("refs", [])), when.get("digikey", "").upper(), when.get("project")
        if not refs and not dk:
            warnings.append(f"[[fix]] #{n}: `when` needs refs or digikey")
            continue
        hits = [c for c in comps if (project is None or c.project == project)
                and (not refs or c.ref in refs) and (not dk or c.dk_pn == dk)]
        changed = False
        for c in hits:
            for key, attr in FIXABLE.items():
                new = fx[key].upper() if key == "digikey" and key in fx else fx.get(key)
                if key in fx and getattr(c, attr) != new:
                    old = getattr(c, attr)
                    setattr(c, attr, new)
                    c.fixes.append(f"{c.ref} {key} was {old or 'blank'}")
                    changed = True
        if not changed:
            warnings.append(f"[[fix]] #{n} ({when}) " + ("changes nothing" if hits else "matches no components")
                            + ": fixed in the schematic already? Then delete it.")
    return warnings


# ---------------------------------------------------------------- classification

def classify(c: Comp) -> tuple[str, str]:
    """(class, category) from the symbol, footprint and value, with the reference prefix as a fallback."""
    ref = re.match(r"^[A-Za-z]*", c.ref).group(0).upper()
    lib, _, sym = c.lib_id.partition(":")
    sym_l, lib_l, fp_l = sym.lower(), lib.lower(), c.footprint.lower()
    text = f"{c.lib_id} {c.value} {c.description} {c.footprint}".lower()

    if "ws2812" in text or "sk6812" in text:
        return "Active", "Addressable LED"
    if lib_l == "resistor" or (lib == "Device" and re.match(r"r(_|$)", sym_l)) or ref in ("R", "RSHUNT"):
        return "Passive", "Resistor"
    if lib_l == "capacitor" or (lib == "Device" and re.match(r"c(p|_|$)", sym_l)) or ref == "C":
        return "Passive", "Capacitor"
    if lib == "Device" and re.match(r"l(_|$)", sym_l) or ref == "L":
        return "Passive", "Inductor"
    if "fuse" in sym_l or ref == "F":
        return "Passive", "Fuse"
    if "crystal" in sym_l or "resonator" in sym_l or ref == "Y":
        return "Passive", "Crystal"
    if sym_l.startswith("led") or lib == "LED":
        return "Discrete", "LED"
    if any(k in text for k in ("tvs", "esd", "rclamp", "sm712", "pesd", "power_protection")):
        return "Discrete", "TVS / ESD"
    if (lib == "Device" and sym_l.startswith("d")) or lib.startswith("Diode") or ref == "D":
        return "Discrete", "Diode"
    if lib.startswith("Transistor_FET") or ref == "Q":
        return "Discrete", "MOSFET" if "fet" in text else "Transistor"
    if lib.startswith("Connector") or "connector" in lib_l or ref in ("J", "P", "CN"):
        for keys, cat in ((("usb",), "USB"), (("m8_", "m12_", "_m8", "tensility", "circular"), "Circular"),
                          (("jst",), "JST"), (("de9", "d-sub", "dsub", "a-df"), "D-sub"),
                          (("xt30", "xt60", "xt90", "amass"), "Power"),
                          (("terminal", "anytek", "conn_oq"), "Terminal block"),
                          (("pinheader", "pin_header"), "Pin header")):
            if any(k in fp_l for k in keys):   # the footprint says more than the symbol name does
                return "Connector", cat
        return "Connector", "Other"
    if lib.startswith("Switch") or ref in ("SW", "RST", "BOOT", "RUN", "S"):
        return "Electromechanical", "DIP switch" if "dip" in text or "lpst" in text else "Switch"
    if lib.startswith("MCU"):
        return "Active", "Microcontroller"
    if lib.startswith("Memory"):
        return "Active", "Memory"
    if lib.startswith("Regulator") or ref == "VR":
        return "Active", "Power"
    if "motor" in lib_l:
        return "Active", "Motor driver"
    if lib.startswith("RF_Module"):
        return "Active", "RF module"
    if lib.startswith("Interface") or any(k in text for k in ("tcan", "can transceiver", "rs485", "rs-485")):
        return "Active", "Interface"
    if any(k in text for k in ("sensor", "magnetic", "angle", "as5600")):
        return "Active", "Sensor"
    if ref in ("U", "IC", "A"):
        return "Active", "IC"
    return "Other", "Other"


# ---------------------------------------------------------------- grouping into parts

@dataclass
class Part:
    key: str
    comps: list = field(default_factory=list)
    mpn: str = ""
    mpn_source: str = ""         # "schematic", "other board", "value in DigiKey PN", "value"
    notes: list = field(default_factory=list)


# Symbol libraries whose symbols are generic (Conn_01x02, SW_DIP_x04, R...), so a Value equal to the
# symbol name says nothing about the part.
GENERIC_LIBS = {"Device", "Connector", "Connector_Generic", "Connector_Generic_MountingPin", "Switch", "Jumper",
                "Mechanical", "power", "Graphic", "Simulation_SPICE"}


def value_is_part_number(c: Comp) -> bool:
    """A Value like LTC4368CMS-1-PBF on a symbol of the same name is the MPN in all but field name."""
    lib, _, sym = c.lib_id.partition(":")
    return looks_like_pn(c.value) and lib not in GENERIC_LIBS and norm(c.value) == norm(sym)


def group_parts(comps: list[Comp], report) -> list[Part]:
    """Decide each component's MPN and merge components into parts."""
    # MPNs that some board records for a DigiKey family, so boards that only list the DK PN can borrow it
    family_mpn = {}
    for c in comps:
        if c.dk_pn and c.mpn:
            family_mpn.setdefault(dk_family(c.dk_pn)[0], c.mpn)

    parts: dict[str, Part] = {}
    for c in comps:
        fam = dk_family(c.dk_pn)[0] if c.dk_pn else ""
        if c.mpn:
            mpn, source = c.mpn, "schematic"
        elif fam in family_mpn:
            mpn, source = family_mpn[fam], "other board"
        elif c.dk_pn and looks_like_pn(c.value) and norm(c.value) in norm(c.dk_pn):
            mpn, source = c.value, "value in DigiKey PN"
        elif value_is_part_number(c):
            mpn, source = c.value, "value"
        else:
            mpn, source = "", ""
        if not mpn and not c.dk_pn:
            report["skipped"].append((c, "no MPN or DigiKey PN"))
            continue
        key = "mpn:" + norm(mpn) if mpn else "dk:" + fam
        part = parts.setdefault(key, Part(key=key))
        part.comps.append(c)
        if mpn and (not part.mpn or (source == "schematic" and part.mpn_source != "schematic")):
            part.mpn, part.mpn_source = mpn, source
    return list(parts.values())


def package_of(footprint: str) -> str:
    """Footprint name without pad-variant suffixes: R_0603_1608Metric_Pad0.98x0.95mm_HandSolder -> R_0603_1608Metric."""
    name = footprint.split(":")[-1]
    name = re.sub(r"(_Pad[\d.]+x[\d.]+mm)?(_HandSolder)?$", "", name)
    return re.sub(r"_small$", "", name)


def describe(cs, main, cls, cat, footprint) -> str:
    """A one-line description. Symbol descriptions that are really part numbers, '~' or the generic
    'Generic connector ... script generated' text are passed over."""
    def useful(d):
        return d and d != "~" and " " in d.strip() and "script generated" not in d and not d.lower().startswith("generic connector")
    description = most_common(c.description for c in cs if useful(c.description))
    size = re.search(r"_(\d{4})_\d{4}Metric", footprint)
    package = size.group(1) if size else package_of(footprint)
    if cls == "Passive":
        value = most_common(c.value for c in cs if c.value not in ("", "~") and " " not in c.value) or main.value
        # "Capacitor 100n 50V 0603" -> "100n 50V": the type and package are added separately
        value = re.sub(rf"^(resistor|capacitor|inductor|fuse)\s+|\s+{re.escape(package)}$", "", value, flags=re.I).strip()
        extra = [value, main.fields.get("Value 2", ""), main.fields.get("Value 3", ""), package]
        return ", ".join([description or cat] + [x for x in extra if x and x != "~" and x.lower() not in (description or "").lower()])
    if not description:
        description = f"{cat} connector, {package}" if cls == "Connector" else (main.value if main.value != "~" else package)
    return description


def most_common(values):
    values = [v for v in values if v]
    return Counter(values).most_common(1)[0][0] if values else ""


def build_part(part: Part, projects: dict[str, Project]) -> dict:
    cs = sorted(part.comps, key=lambda c: (c.project, natural_key(c.ref)))
    main = max(cs, key=lambda c: (bool(c.mpn), bool(c.dk_pn), bool(c.datasheet.startswith("http"))))
    notes = part.notes

    if part.mpn:
        mpn = part.mpn.strip()
        if re.search(r"\s", mpn):
            tidy = next((c.value for c in cs if norm(c.value) == norm(mpn) and not re.search(r"\s", c.value)), None)
            if tidy:
                notes.append(("spelling", f"The schematic MPN has a stray space ({mpn})."))
                mpn = tidy
        if part.mpn_source in ("value in DigiKey PN", "value"):
            notes.append(("mpn-from-value", "No MPN field: the MPN is the Value field. Check the orderable suffix."))
    else:
        values = [c.value for c in cs if c.value not in ("", "~")]
        mpn = most_common(values) or (dks[0] if (dks := sorted({c.dk_pn for c in cs if c.dk_pn})) else "?")
        notes.append(("mpn-missing", "No MPN in the schematic, so the MPN column shows the " +
                      ("Value field." if values else "DigiKey PN.") + " The DigiKey API can fill it in."))

    # values that look like part numbers but disagree with the MPN
    if part.mpn:
        odd = sorted({(c.ref, c.value) for c in cs if looks_like_pn(c.value)
                      and norm(c.value) not in norm(mpn) and norm(mpn) not in norm(c.value)})
        if odd:
            notes.append(("value-mismatch", "Value disagrees with the MPN on " + ", ".join(f"{r} ({v})" for r, v in odd) + "."))
    mpns = sorted({c.mpn.strip() for c in cs if c.mpn and norm(c.mpn) != norm(mpn)})
    if mpns:
        notes.append(("spelling", "Other MPN spellings in the schematics: " + ", ".join(mpns) + "."))

    fps = Counter(c.footprint for c in cs if c.footprint)
    footprint = fps.most_common(1)[0][0] if fps else ""
    packages = defaultdict(list)
    for c in cs:
        if c.footprint:
            packages[package_of(c.footprint)].append(c.ref)
    if len(packages) > 1:
        notes.append(("footprints", "Footprints differ: " + "; ".join(
            f"{pkg} ({compress_refs(refs)})" for pkg, refs in packages.items()) + "."))

    dks = sorted({c.dk_pn for c in cs if c.dk_pn})
    digikey = None
    if dks:
        by_pack = {pn: dk_family(pn)[1] for pn in dks}
        pn = next((p for p in dks if by_pack[p] == "Cut tape"), dks[0])
        digikey = {"pn": pn, "packaging": by_pack[pn]}
        if len(dks) > 1:
            notes.append(("dk-pns", "DigiKey PNs in the schematics: " + ", ".join(
                f"{p} ({', '.join(sorted({projects[c.project].id for c in cs if c.dk_pn == p}))})" for p in dks) + "."))
        elif by_pack[pn] == "Tape & reel":
            notes.append(("tr-only", "Only a tape & reel DigiKey PN in the schematic; cut tape is what you'd buy for a prototype run."))

    cls, cat = classify(main)
    description = describe(cs, main, cls, cat, footprint)
    usage = []
    for pid in projects:
        mine = [c for c in cs if c.project == pid]
        if mine:
            usage.append({"project": pid, "refs": compress_refs([c.ref for c in mine]), "qty": len(mine)})

    datasheet = next((c.datasheet for c in cs if c.datasheet.lower().startswith(("http://", "https://"))), None)
    pid = slug(mpn) if part.mpn else "dk-" + slug(part.key.removeprefix("dk:"))
    out = {
        "id": pid,
        "mpn": mpn,
        "manufacturer": most_common(c.manufacturer for c in cs),
        "class": cls,
        "category": cat,
        "description": description,
        "symbol": main.lib_id,
        "footprint": footprint,
        "datasheet": datasheet,
        "usage": usage,
        "digikey": digikey,
        "_main": main,
        "_mpn_source": part.mpn_source,
        "_notes": notes,            # (tag, text); DigiKey enrichment can drop the ones it resolves
        "_overridden": set(),
    }
    fixed = [f for c in cs for f in c.fixes]
    if fixed:
        notes.append(("fixed", "Hand-fixed in the RECD config, the schematic still differs: " + "; ".join(fixed) + "."))
    return out


OVERRIDABLE = ("mpn", "manufacturer", "class", "category", "description", "datasheet", "mozz_choice")


def apply_overrides(part: dict, ov: dict) -> None:
    """[parts.<id>] settings from the config. They win over both the schematics and DigiKey."""
    for k in OVERRIDABLE:
        if k in ov:
            part[k] = ov[k]
            part["_overridden"].add(k)
    if ov.get("notes"):
        part["_notes"].insert(0, ("config", ov["notes"]))
    if ov.get("digikey") is False:
        # recorded as the schematic has it, on purpose: no lookup, and no nudge to pin down the MPN
        part["_no_digikey"] = True
        part["_notes"][:] = [(t, x) for t, x in part["_notes"] if t != "mpn-from-value"]


def finish(part: dict) -> dict:
    """Drop the working fields and join the notes."""
    part["notes"] = " ".join(text for _, text in part.pop("_notes"))
    for k in ("_mpn_source", "_overridden", "_no_digikey"):
        part.pop(k, None)
    return part


# ---------------------------------------------------------------- previews and library info

class Previews:
    def __init__(self, out_dir: Path, tmp: Path):
        self.out = out_dir / "previews"
        self.tmp = tmp
        self.sym_lib_version = re.search(r"\(version (\d+)\)",
                                         (KICAD_SHARE / "symbols/Device.kicad_sym").read_text()[:200]).group(1)
        self.cache = {}

    def symbol(self, project: Project, lib_id: str, dest: str) -> str | None:
        key = ("sym", project.id, lib_id)
        if key in self.cache:
            return self._copy(self.cache[key], dest)
        block = project.symbols.get(lib_id)
        if not block:
            return None
        name = lib_id.split(":", 1)[-1]
        block = block.replace(f'(symbol "{lib_id}"', f'(symbol "{name}"', 1)
        work = self.tmp / f"sym-{len(self.cache)}"
        work.mkdir()
        lib = work / "one.kicad_sym"
        lib.write_text(f'(kicad_symbol_lib\n\t(version {self.sym_lib_version})\n\t(generator "recd_extract")\n\t{block}\n)\n')
        try:
            run(["kicad-cli", "sym", "export", "svg", "--symbol", name, "-o", str(work), str(lib)])
        except subprocess.CalledProcessError:
            return None
        svgs = sorted(work.glob("*_unit1.svg")) or sorted(work.glob("*.svg"))
        if not svgs:
            return None
        self.cache[key] = svgs[0]
        return self._copy(svgs[0], dest)

    def footprint(self, project: Project, fp_id: str, dest_fp: str, dest_thumb: str):
        """Returns (fp path, thumb path, library label, has 3D model)."""
        lib, _, name = fp_id.partition(":")
        key = ("fp", project.id, fp_id)
        if key not in self.cache:
            self.cache[key] = self._export_fp(project, lib, name)
        fp_svg, thumb_svg, label, model = self.cache[key]
        return (self._copy(fp_svg, dest_fp) if fp_svg else None,
                self._copy(thumb_svg, dest_thumb) if thumb_svg else None, label, model)

    def _export_fp(self, project, lib, name):
        pretty = project.fp_libs.get(lib)
        label = None
        if pretty and (pretty / f"{name}.kicad_mod").exists():
            label = library_label(pretty, project)
        elif (KICAD_SHARE / "footprints" / f"{lib}.pretty" / f"{name}.kicad_mod").exists():
            pretty, label = KICAD_SHARE / "footprints" / f"{lib}.pretty", "KiCad stock"
        else:
            return None, None, None, False
        mod = (pretty / f"{name}.kicad_mod").read_text(encoding="utf-8", errors="replace")
        model = footprint_model_exists(mod, project.project_dir)
        work = self.tmp / f"fp-{len(self.cache)}"
        (work / "full").mkdir(parents=True)
        (work / "thumb").mkdir()
        try:
            run(["kicad-cli", "fp", "export", "svg", "--fp", name, "--layers", "F.Cu,F.SilkS,F.Fab,F.CrtYd",
                 "-o", str(work / "full"), str(pretty)])
            run(["kicad-cli", "fp", "export", "svg", "--fp", name, "--layers", "F.Cu,F.CrtYd",
                 "-o", str(work / "thumb"), str(pretty)])
        except subprocess.CalledProcessError:
            return None, None, label, model
        full = next(iter(sorted((work / "full").glob("*.svg"))), None)
        thumb = next(iter(sorted((work / "thumb").glob("*.svg"))), None)
        if thumb:
            crop_svg(thumb)
        return full, thumb, label, model

    def _copy(self, src: Path, dest: str) -> str:
        target = self.out / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        # kicad-cli stamps the export time into the SVG title; without it, re-extracting an unchanged
        # part gives identical files and the import reports it as unchanged
        text = src.read_text(encoding="utf-8")
        target.write_text(re.sub(r" date \d{4}-\d\d-\d\dT[\d:]+ ?", " ", text, count=1), encoding="utf-8")
        return f"previews/{dest}"


def library_label(path: Path, project: Project) -> str:
    try:
        rel = path.resolve().relative_to(project.root.resolve())
    except ValueError:
        return "Project-local"
    return f"Project-local ({rel.parent})"


def crop_svg(path: Path, margin: float = 0.3) -> None:
    """Shrink a footprint SVG's page to its drawing, so a small part fills its thumbnail."""
    text = path.read_text()
    xs, ys = [], []
    for d in re.findall(r'\sd="([^"]*)"', text):
        for x, y in re.findall(r"(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)", d):
            xs.append(float(x))
            ys.append(float(y))
    for cx, cy, r in re.findall(r'<circle cx="(-?[\d.]+)" cy="(-?[\d.]+)" r="([\d.]+)"', text):
        xs += [float(cx) - float(r), float(cx) + float(r)]
        ys += [float(cy) - float(r), float(cy) + float(r)]
    if not xs:
        return
    x0, y0 = min(xs) - margin, min(ys) - margin
    w, h = max(xs) - min(xs) + 2 * margin, max(ys) - min(ys) + 2 * margin
    text = re.sub(r'width="[^"]*mm" height="[^"]*mm" viewBox="[^"]*"',
                  f'width="{w:.4f}mm" height="{h:.4f}mm" viewBox="{x0:.4f} {y0:.4f} {w:.4f} {h:.4f}"', text, count=1)
    path.write_text(text)


def symbol_label(project: Project, lib_id: str) -> str | None:
    lib = lib_id.split(":", 1)[0]
    if lib in project.sym_libs:
        return library_label(project.sym_libs[lib], project)
    if (KICAD_SHARE / "symbols" / f"{lib}.kicad_sym").exists():
        return "KiCad stock"
    if lib_id in project.symbols:
        return "Embedded in schematic only (library missing)"
    return None


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("config", type=Path)
    ap.add_argument("-o", "--out", type=Path, required=True, help="bundle folder to write (replaced if it exists)")
    ap.add_argument("--report", type=Path, help="also write the findings as JSON here")
    ap.add_argument("--no-digikey", action="store_true", help="skip the DigiKey lookup even if [digikey] is configured")
    args = ap.parse_args()

    cfg = tomllib.loads(args.config.read_text())
    repo = Path(cfg["repo"]).expanduser()
    lookup = field_lookup(cfg["fields"])
    projects = {p["id"]: Project(id=p["id"], name=p["name"], ref=p.get("ref"), dir=p["dir"], schematic=p["schematic"])
                for p in cfg["project"] if p.get("enabled", True)}
    overrides = cfg.get("parts", {})
    report = {"skipped": [], "projects": {}}

    out = args.out
    with tempfile.TemporaryDirectory(prefix="recd-extract-") as tmp:
        tmp = Path(tmp)
        all_comps = []
        for p in projects.values():
            checkout(repo, p, tmp / "src")
            sch = p.project_dir / p.schematic
            net = tmp / f"{p.id}.xml"
            run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "-o", str(net), str(sch)])
            p.sym_libs = lib_table(p.project_dir / "sym-lib-table", p.project_dir)
            p.fp_libs = lib_table(p.project_dir / "fp-lib-table", p.project_dir)
            p.symbols = embedded_symbols(sorted(p.project_dir.glob("*.kicad_sch")))
            comps = read_netlist(net, p, lookup)
            kept = []
            for c in comps:
                if c.excluded:
                    report["skipped"].append((c, "excluded from BOM"))
                elif c.dnp:
                    report["skipped"].append((c, "DNP"))
                else:
                    kept.append(c)
            report["projects"][p.id] = {"ref": p.ref or "working tree", "commit": p.commit,
                                        "components": len(comps), "kept": len(kept)}
            all_comps += kept

        report["warnings"] = apply_fixes(all_comps, cfg.get("fix", []))
        built = [build_part(pt, projects) for pt in group_parts(all_comps, report)]
        for p in built:
            apply_overrides(p, overrides.get(p["id"], {}))
        skip_categories = set(cfg.get("filter", {}).get("skip_categories", []))
        report["skip_categories"] = skip_categories
        parts, report["filtered"] = [], []
        for p in built:
            ov = overrides.get(p["id"], {})
            if ov.get("skip") or (p["category"] in skip_categories and not ov.get("keep")):
                report["filtered"].append(p)
            else:
                parts.append(p)
        report["kept_by_hand"] = [p["id"] for p in parts if p["category"] in skip_categories]
        known = {p["id"] for p in built}
        report["warnings"] += [f"[parts.{k}] matches no part id" for k in overrides if k not in known]
        ids = Counter(p["id"] for p in parts)
        for p in parts:   # two families that slug to the same id: keep them apart
            if ids[p["id"]] > 1:
                p["id"] = f"{p['id']}-{slug(p['digikey']['pn']) if p['digikey'] else len(p['usage'])}"

        dk_cfg = cfg.get("digikey")
        sample = False
        if dk_cfg and not args.no_digikey:
            creds = recd_digikey.load_credentials(dk_cfg.get("credentials"))
            if not creds:
                report["warnings"].append("[digikey] is configured but no credentials were found "
                                          "(DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET or the credentials file)")
            else:
                client = recd_digikey.Client(*creds, site=dk_cfg.get("site", "AU"), currency=dk_cfg.get("currency", "AUD"),
                                             host=dk_cfg.get("host", "api.digikey.com"),
                                             cache_hours=dk_cfg.get("cache_hours", 12))
                recd_digikey.enrich(parts, client, report)
                report["digikey"]["calls"] = client.calls
                report["digikey"]["host"] = client.host
                # the sandbox serves made-up stock and prices; flag the bundle so the viewer says so
                sample = client.host != "api.digikey.com" and bool(report["digikey"]["found"])

        if out.exists() and any(out.iterdir()):
            # only ever replace something that is itself a bundle
            if not (out / "recd.json").exists() or any(x.name not in ("recd.json", "previews") for x in out.iterdir()):
                sys.exit(f"{out} isn't empty and doesn't look like a bundle; not replacing it")
            shutil.rmtree(out)
        out.mkdir(parents=True, exist_ok=True)
        prev = Previews(out, tmp)
        for p in parts:
            main = p.pop("_main")
            proj = projects[main.project]
            sym = prev.symbol(proj, main.lib_id, f"{p['id']}-sym.svg")
            fp, thumb, fp_label, model = prev.footprint(proj, main.footprint, f"{p['id']}-fp.svg", f"{p['id']}-thumb.svg") \
                if main.footprint else (None, None, None, False)
            p["previews"] = {k: v for k, v in (("symbol", sym), ("footprint", fp), ("thumb", thumb)) if v}
            p["library"] = {"symbol": symbol_label(proj, main.lib_id), "footprint": fp_label, "model3d": model, "zip": None}

        parts = [finish(p) for p in parts]
        order = list(CLASSES)
        parts.sort(key=lambda p: (order.index(p["class"]), p["category"], p["mpn"].lower()))
        bundle = {
            "version": 1,
            "sample": sample,
            "projects": [{"id": p.id, "name": p.name, "repo": f"{cfg.get('repo_name', repo.name)}@{p.ref or 'working tree'}",
                          "path": p.dir} for p in projects.values()],
            "parts": parts,
        }
        (out / "recd.json").write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n")

    print_report(report, parts, projects)
    if args.report:
        args.report.write_text(json.dumps({
            "projects": report["projects"],
            "skipped": [{"project": c.project, "ref": c.ref, "value": c.value, "lib_id": c.lib_id,
                         "footprint": c.footprint, "reason": why} for c, why in report["skipped"]],
        }, indent=2, ensure_ascii=False))


def print_report(report, parts, projects):
    for w in report.get("warnings", []):
        print(f"warning: {w}", file=sys.stderr)
    print(f"\n{len(parts)} parts from {len(projects)} projects")
    for pid, info in report["projects"].items():
        n = sum(1 for p in parts if any(u["project"] == pid for u in p["usage"]))
        print(f"  {pid:<20} {info['ref']} ({info['commit']}): {info['components']} components, "
              f"{info['kept']} on the BOM, {n} parts")
    by_class = Counter(p["class"] for p in parts)
    print("  by class: " + ", ".join(f"{k} {v}" for k, v in sorted(by_class.items(), key=lambda kv: CLASSES.index(kv[0]))))
    no_mpn = [p for p in parts if "No MPN in the schematic" in p["notes"]]
    no_dk = [p for p in parts if not p["digikey"]]
    print(f"  without an MPN: {len(no_mpn)}   without a DigiKey PN: {len(no_dk)}")
    if report["filtered"]:
        cats = Counter(p["category"] for p in report["filtered"])
        print(f"Skipped parts: {len(report['filtered'])} (" + ", ".join(f"{k} {v}" for k, v in cats.most_common()) + ")"
              + (f"; kept anyway: {', '.join(report['kept_by_hand'])}" if report["kept_by_hand"] else ""))
    dk = report.get("digikey")
    if dk:
        if dk.get("error"):
            print(f"DigiKey lookup stopped after {len(dk['found'])} parts: {dk['error']}")
        else:
            print(f"DigiKey ({dk.get('host')}, {dk.get('calls', 0)} requests, the rest cached): {len(dk['found'])} found"
                  + "".join(f", {len(dk[k])} {label}" for k, label in (("not_found", "not found"), ("ambiguous", "ambiguous"),
                            ("mismatch", "PN/MPN mismatch"), ("status", "not Active")) if dk[k]))
        for k, label in (("not_found", "not found"), ("ambiguous", "ambiguous"), ("mismatch", "mismatch"), ("status", "status")):
            if dk[k]:
                print(f"  {label}: {', '.join(dk[k])}")
    why = Counter(reason for _, reason in report["skipped"])
    print("Skipped components: " + ", ".join(f"{n} {r}" for r, n in why.items()))
    lines = defaultdict(list)
    hidden = 0
    for c, reason in report["skipped"]:
        if reason == "no MPN or DigiKey PN":
            if classify(c)[1] in report.get("skip_categories", ()):
                hidden += 1
                continue
            lines[(c.project, c.value, c.lib_id)].append(c.ref)
    if hidden:
        print(f"  (plus {hidden} resistors/capacitors etc. in skipped categories, not listed)")
    for (project, value, lib_id), refs in sorted(lines.items()):
        print(f"  {project:<20} {compress_refs(refs):<16} {value[:24]:<24} {lib_id}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(f"{' '.join(map(str, e.cmd))} failed:\n{e.stderr}")
