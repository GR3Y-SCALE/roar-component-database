"""Reading the database back out: the JSON the viewer loads, and export bundles."""

import json
import mimetypes
import sqlite3
from collections import defaultdict
from pathlib import Path

from .bundle import MANIFEST
from .db import snapshot
from .model import FORMAT_VERSION

EXT = {"image/svg+xml": ".svg", "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
       "application/zip": ".zip"}
# file name suffix for each kind of file, used for URLs and export paths
SUFFIX = {"preview_symbol": "-sym", "preview_footprint": "-fp", "preview_thumb": "-thumb", "lib_zip": ""}


def file_name(part_id: str, column: str, mime: str) -> str:
    return f"{part_id}{SUFFIX[column]}{EXT.get(mime) or mimetypes.guess_extension(mime) or ''}"


def load(conn: sqlite3.Connection, file_ref) -> dict:
    """Everything in the database in import-format shape. file_ref(part_id, column, sha256, mime) -> str
    decides what the previews and library.zip fields hold (a URL for the viewer, a path for an export)."""
    with snapshot(conn):
        return _load(conn, file_ref)


def _load(conn, file_ref) -> dict:
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
    mimes = {r["sha256"]: r["mime"] for r in conn.execute("SELECT sha256, mime FROM files")}

    usage = defaultdict(list)
    for r in conn.execute("SELECT * FROM part_usage ORDER BY part_id, position"):
        usage[r["part_id"]].append({"project": r["project_id"], "refs": r["refs"], "qty": r["qty"]})
    breaks = defaultdict(list)
    for r in conn.execute("SELECT * FROM price_breaks ORDER BY part_id, qty"):
        breaks[r["part_id"]].append([r["qty"], r["unit_price"]])
    digikey = {}
    for r in conn.execute("SELECT * FROM digikey"):
        digikey[r["part_id"]] = {"pn": r["pn"], "packaging": r["packaging"], "stock": r["stock"],
                                 "price_breaks": breaks[r["part_id"]], "fetched_at": r["fetched_at"]}

    def ref(r, column):
        sha = r[column]
        return None if sha is None else file_ref(r["id"], column, sha, mimes[sha])

    parts = []
    for r in conn.execute("SELECT * FROM parts ORDER BY class, category, mpn"):
        parts.append({
            "id": r["id"],
            "mozz_choice": bool(r["mozz_choice"]),
            "mpn": r["mpn"],
            "manufacturer": r["manufacturer"],
            "class": r["class"],
            "category": r["category"],
            "description": r["description"],
            "symbol": r["symbol"],
            "footprint": r["footprint"],
            "datasheet": r["datasheet"],
            "library": {"symbol": r["lib_symbol"], "footprint": r["lib_footprint"],
                        "model3d": bool(r["lib_model3d"]), "zip": ref(r, "lib_zip")},
            "previews": {"symbol": ref(r, "preview_symbol"), "footprint": ref(r, "preview_footprint"),
                         "thumb": ref(r, "preview_thumb")},
            "usage": usage[r["id"]],
            "digikey": digikey.get(r["id"]),
            "notes": r["notes"],
        })
    projects = [{"id": r["id"], "name": r["name"], "repo": r["repo"], "path": r["path"]}
                for r in conn.execute("SELECT * FROM projects ORDER BY position, id")]
    return {"version": FORMAT_VERSION, "sample": meta.get("sample") == "1", "projects": projects,
            "parts": parts, "_meta": meta}


def site_data(conn: sqlite3.Connection) -> dict:
    """What the viewer gets as window.RECD_DATA. File links are relative, so the site can sit under a sub-path."""
    data = load(conn, lambda pid, col, sha, mime: f"files/{sha}/{file_name(pid, col, mime)}")
    meta = data.pop("_meta")
    data["data_version"] = int(meta.get("data_version", 0))
    data["last_import_at"] = meta.get("last_import_at")
    return data


def etag(conn: sqlite3.Connection) -> str:
    meta = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('db_id', 'data_version')").fetchall())
    return f"{meta.get('db_id', '')}-{meta.get('data_version', 0)}"


def export_bundle(conn: sqlite3.Connection, out_dir: Path) -> dict:
    """Write the whole database as an import bundle (recd.json + files) that `recd import` reads back."""
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"{out_dir} isn't empty")
    written: dict[str, str] = {}   # sha256 -> path already written

    def write(pid, column, sha, mime):
        if sha in written:
            return written[sha]
        folder = "libraries" if column == "lib_zip" else "previews"
        rel = f"{folder}/{file_name(pid, column, mime)}"
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(conn.execute("SELECT data FROM files WHERE sha256 = ?", (sha,)).fetchone()[0])
        written[sha] = rel
        return rel

    data = load(conn, write)
    data.pop("_meta")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / MANIFEST).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return {"parts": len(data["parts"]), "projects": len(data["projects"]), "files": len(written)}

