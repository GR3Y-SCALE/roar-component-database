"""Writing to the database: import a bundle, remove parts or projects.

An import is one transaction. A part in the bundle replaces that part in the database outright
(fields, usage, DigiKey data, files). Parts and projects not in the bundle are left alone, unless
`replace` is set, in which case the database ends up holding exactly what the bundle holds.
"""

import hashlib
import io
import json
import sqlite3
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime

from .bundle import Bundle, BundleError
from .db import transaction
from .model import InvalidImport, Part, parse_import

PREVIEW_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".webp": "image/webp"}
ZIP_TYPE = "application/zip"

# parts table column for each kind of file reference
FILE_COLUMNS = {"previews.symbol": "preview_symbol", "previews.footprint": "preview_footprint",
                "previews.thumb": "preview_thumb", "library.zip": "lib_zip"}


@dataclass
class Report:
    source: str
    dry_run: bool = False
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    projects_added: list[str] = field(default_factory=list)
    projects_updated: list[str] = field(default_factory=list)
    projects_removed: list[str] = field(default_factory=list)
    files_added: int = 0
    files_removed: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.removed or self.projects_added
                    or self.projects_updated or self.projects_removed)


@dataclass(frozen=True)
class Blob:
    sha256: str
    mime: str
    data: bytes


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _utc(dt: datetime | None) -> str | None:
    return None if dt is None else dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _part_label(i: int, part: Part) -> str:
    return f"parts[{i}] ({part.id})"


def _check_file(kind: str, path: str, data: bytes) -> str:
    """The file's MIME type, if it's the right sort of file for `kind`."""
    name = path.rsplit("/", 1)[-1]
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if kind == "library.zip":
        if ext != ".zip" or not zipfile.is_zipfile(io.BytesIO(data)):
            raise BundleError(f"{path} isn't a zip file")
        return ZIP_TYPE
    mime = PREVIEW_TYPES.get(ext)
    if mime is None:
        raise BundleError(f"{path}: previews must be {', '.join(PREVIEW_TYPES)}")
    if mime == "image/svg+xml" and b"<svg" not in data[:4096]:
        raise BundleError(f"{path} doesn't look like an SVG")
    return mime


def fingerprint(part: Part, hashes: dict[str, str]) -> str:
    """Hash of everything imported for a part, with file paths swapped for content hashes."""
    d = part.model_dump(mode="json", by_alias=True)
    for kind, path in part.file_refs():
        group, key = kind.split(".")
        d[group][key] = hashes[path]
    return hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def import_bundle(conn: sqlite3.Connection, bundle: Bundle, *, replace: bool = False,
                  dry_run: bool = False) -> Report:
    data = parse_import(bundle.manifest())
    report = Report(source=bundle.name, dry_run=dry_run)
    errors: list[str] = []

    blobs: dict[str, Blob] = {}   # bundle path -> file
    for i, part in enumerate(data.parts):
        for kind, path in part.file_refs():
            try:
                raw = blobs[path].data if path in blobs else bundle.read(path)
                blobs[path] = Blob(hashlib.sha256(raw).hexdigest(), _check_file(kind, path, raw), raw)
            except BundleError as e:
                errors.append(f"{_part_label(i, part)}.{kind}: {e}")
            except OSError as e:
                errors.append(f"{_part_label(i, part)}.{kind}: can't read {path}: {e.strerror or e}")
    hashes = {path: b.sha256 for path, b in blobs.items()}

    with transaction(conn, commit=not dry_run):
        existing_projects = {r["id"]: r for r in conn.execute("SELECT * FROM projects")}
        bundle_projects = {p.id for p in data.projects}
        known = bundle_projects if replace else bundle_projects | existing_projects.keys()
        for i, part in enumerate(data.parts):
            for j, u in enumerate(part.usage):
                if u.project not in known:
                    where = "this bundle" if replace else "this bundle or the database"
                    errors.append(f"{_part_label(i, part)}.usage[{j}].project: {u.project!r} isn't a project in {where}")
        if errors:
            raise InvalidImport(errors)

        stamp = now_utc()
        bundle_parts = {p.id for p in data.parts}
        if replace:
            for (pid,) in conn.execute("SELECT id FROM parts ORDER BY id").fetchall():
                if pid not in bundle_parts:
                    conn.execute("DELETE FROM parts WHERE id = ?", (pid,))
                    report.removed.append(pid)
            for pid in sorted(existing_projects.keys() - bundle_projects):
                conn.execute("DELETE FROM projects WHERE id = ?", (pid,))
                report.projects_removed.append(pid)

        _upsert_projects(conn, data.projects, existing_projects, replace, report)

        for part in data.parts:
            fp = fingerprint(part, hashes)
            row = conn.execute("SELECT fingerprint, created_at FROM parts WHERE id = ?", (part.id,)).fetchone()
            if row and row["fingerprint"] == fp:
                report.unchanged.append(part.id)
                continue
            for _, path in part.file_refs():
                b = blobs[path]
                cur = conn.execute("INSERT OR IGNORE INTO files (sha256, mime, size, data) VALUES (?, ?, ?, ?)",
                                   (b.sha256, b.mime, len(b.data), b.data))
                report.files_added += cur.rowcount
            if row:
                conn.execute("DELETE FROM parts WHERE id = ?", (part.id,))
                report.updated.append(part.id)
            else:
                report.added.append(part.id)
            _insert_part(conn, part, hashes, fp, created_at=row["created_at"] if row else stamp, updated_at=stamp)

        report.files_removed = _drop_unused_files(conn)
        _set_meta(conn, {"sample": "1" if data.sample else "0", "last_import_at": stamp,
                         "last_import_source": bundle.name})
        _bump_version(conn)
    return report


def _upsert_projects(conn, projects, existing, replace, report):
    next_pos = 1 + max((r["position"] for r in existing.values()), default=-1)
    for i, p in enumerate(projects):
        row = existing.get(p.id)
        if row is None:
            pos = i if replace else next_pos
            next_pos = max(next_pos, pos) + 1
            conn.execute("INSERT INTO projects (id, name, repo, path, position) VALUES (?, ?, ?, ?, ?)",
                         (p.id, p.name, p.repo, p.path, pos))
            report.projects_added.append(p.id)
            continue
        # a merge import keeps the existing order; a replace import takes the bundle's order
        pos = i if replace else row["position"]
        if (row["name"], row["repo"], row["path"], row["position"]) != (p.name, p.repo, p.path, pos):
            conn.execute("UPDATE projects SET name = ?, repo = ?, path = ?, position = ? WHERE id = ?",
                         (p.name, p.repo, p.path, pos, p.id))
            report.projects_updated.append(p.id)


def _insert_part(conn, part: Part, hashes, fp, *, created_at, updated_at):
    ref = {FILE_COLUMNS[kind]: hashes[path] for kind, path in part.file_refs()}
    conn.execute(
        """INSERT INTO parts (id, mpn, manufacturer, class, category, description, symbol, footprint, datasheet,
             mozz_choice, notes, lib_symbol, lib_footprint, lib_model3d, lib_zip,
             preview_symbol, preview_footprint, preview_thumb, fingerprint, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (part.id, part.mpn, part.manufacturer, part.class_, part.category, part.description, part.symbol,
         part.footprint, part.datasheet, int(part.mozz_choice), part.notes,
         part.library.symbol, part.library.footprint, int(part.library.model3d), ref.get("lib_zip"),
         ref.get("preview_symbol"), ref.get("preview_footprint"), ref.get("preview_thumb"),
         fp, created_at, updated_at))
    conn.executemany("INSERT INTO part_usage (part_id, project_id, refs, qty, position) VALUES (?, ?, ?, ?, ?)",
                     [(part.id, u.project, u.refs, u.qty, i) for i, u in enumerate(part.usage)])
    dk = part.digikey
    if dk:
        conn.execute("INSERT INTO digikey (part_id, pn, packaging, stock, fetched_at) VALUES (?, ?, ?, ?, ?)",
                     (part.id, dk.pn, dk.packaging, dk.stock, _utc(dk.fetched_at)))
        conn.executemany("INSERT INTO price_breaks (part_id, qty, unit_price) VALUES (?, ?, ?)",
                         [(part.id, q, p) for q, p in dk.price_breaks])


def _drop_unused_files(conn) -> int:
    used = " UNION ".join(f"SELECT {c} FROM parts WHERE {c} IS NOT NULL" for c in FILE_COLUMNS.values())
    return conn.execute(f"DELETE FROM files WHERE sha256 NOT IN ({used})").rowcount


def _bump_version(conn):
    conn.execute("UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'data_version'")


def _set_meta(conn, values: dict[str, str]):
    conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                     values.items())


def remove_parts(conn, ids: list[str]) -> tuple[list[str], list[str]]:
    """Delete parts by id. Returns (removed, not found)."""
    removed, missing = [], []
    with transaction(conn):
        for pid in ids:
            n = conn.execute("DELETE FROM parts WHERE id = ?", (pid,)).rowcount
            (removed if n else missing).append(pid)
        if removed:
            _drop_unused_files(conn)
            _bump_version(conn)
    return removed, missing


def remove_projects(conn, ids: list[str]) -> tuple[list[str], list[str]]:
    """Delete projects by id, and their usage rows. The parts themselves stay."""
    removed, missing = [], []
    with transaction(conn):
        for pid in ids:
            n = conn.execute("DELETE FROM projects WHERE id = ?", (pid,)).rowcount
            (removed if n else missing).append(pid)
        if removed:
            _bump_version(conn)
    return removed, missing
