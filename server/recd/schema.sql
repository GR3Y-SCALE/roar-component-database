-- RECD database schema, version 1 (stored in PRAGMA user_version).
-- Applied by `recd init-db`. Data only gets in through `recd import`, which validates it first.

CREATE TABLE meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE projects (
  id       TEXT PRIMARY KEY,
  name     TEXT NOT NULL,
  repo     TEXT,
  path     TEXT,
  position INTEGER NOT NULL            -- display order in the viewer
);

-- Files that came in with an import bundle (preview images, library zips), keyed by content hash.
-- Kept in the database so an import is one transaction and a backup is one file.
CREATE TABLE files (
  sha256 TEXT PRIMARY KEY,
  mime   TEXT NOT NULL,
  size   INTEGER NOT NULL,
  data   BLOB NOT NULL
);

CREATE TABLE parts (
  id                TEXT PRIMARY KEY,
  mpn               TEXT NOT NULL,
  manufacturer      TEXT NOT NULL DEFAULT '',
  class             TEXT NOT NULL,
  category          TEXT NOT NULL,
  description       TEXT NOT NULL DEFAULT '',
  symbol            TEXT NOT NULL DEFAULT '',     -- lib_id, e.g. Interface_UART:SP3485CN
  footprint         TEXT NOT NULL DEFAULT '',
  datasheet         TEXT,
  mozz_choice       INTEGER NOT NULL DEFAULT 0 CHECK (mozz_choice IN (0, 1)),
  notes             TEXT NOT NULL DEFAULT '',
  lib_symbol        TEXT,                         -- where the symbol comes from, e.g. "KiCad stock"
  lib_footprint     TEXT,
  lib_model3d       INTEGER NOT NULL DEFAULT 0 CHECK (lib_model3d IN (0, 1)),
  lib_zip           TEXT REFERENCES files(sha256),
  preview_symbol    TEXT REFERENCES files(sha256),
  preview_footprint TEXT REFERENCES files(sha256),
  preview_thumb     TEXT REFERENCES files(sha256),
  fingerprint       TEXT NOT NULL,                -- hash of the imported record, to spot unchanged re-imports
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL
);

CREATE TABLE part_usage (
  part_id    TEXT NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  refs       TEXT NOT NULL DEFAULT '',            -- e.g. "U1–U6"
  qty        INTEGER NOT NULL CHECK (qty >= 1),   -- per board
  position   INTEGER NOT NULL,
  PRIMARY KEY (part_id, project_id)
);
CREATE INDEX part_usage_project ON part_usage(project_id);

CREATE TABLE digikey (
  part_id    TEXT PRIMARY KEY REFERENCES parts(id) ON DELETE CASCADE,
  pn         TEXT NOT NULL,
  packaging  TEXT,
  stock      INTEGER CHECK (stock >= 0),
  fetched_at TEXT                                 -- ISO 8601, UTC
);

CREATE TABLE price_breaks (
  part_id    TEXT NOT NULL REFERENCES digikey(part_id) ON DELETE CASCADE,
  qty        INTEGER NOT NULL CHECK (qty >= 1),
  unit_price REAL NOT NULL CHECK (unit_price >= 0),
  PRIMARY KEY (part_id, qty)
);
