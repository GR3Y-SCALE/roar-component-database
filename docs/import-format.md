# RECD import format, version 1

The extractor writes a **bundle**, and `recd import` reads it. A bundle is a folder (or a `.zip` of
one) holding `recd.json` plus whatever preview images and library zips that file points at:

```
perseus-v3/
  recd.json
  previews/drv8874pwpr-sym.svg
  previews/drv8874pwpr-fp.svg
  previews/drv8874pwpr-thumb.svg
  libraries/drv8874pwpr.zip
```

`samples/perseus-v3/` is a working example. The authoritative definition is `server/recd/model.py`.

## How an import behaves

- **All or nothing.** Every problem is listed and nothing is written if there is even one.
- **A part in the bundle replaces that part in the database**: its fields, usage, DigiKey data and
  files. Re-importing an unchanged part is reported as `unchanged` and doesn't touch it.
- **Parts and projects missing from the bundle are left alone**, so the extractor can send a subset.
  `--replace` makes the database match the bundle exactly, deleting anything that's not in it.
- `--dry-run` validates and reports what would change without writing anything.
- Validation is strict. Unknown keys are errors (so a typo like `manufactuer` gets caught), and so are
  wrong types (`"qty": "2"`) and classes not on the list.

## recd.json

```json
{
  "version": 1,
  "sample": false,
  "projects": [ ... ],
  "parts": [ ... ]
}
```

| key | | |
|---|---|---|
| `version` | optional | always `1` for now |
| `sample` | optional, default `false` | `true` while stock and prices are placeholders. The viewer shows a "Sample data" pill. Each import sets it. |
| `projects` | optional | projects that parts' `usage` refers to. Projects already in the database don't need repeating. |
| `parts` | optional | |

### Project

```json
{ "id": "dc-motor-driver", "name": "dc-motor-driver", "repo": "perseus-v3", "path": "hardware/dc-motor-driver" }
```

| key | | |
|---|---|---|
| `id` | required | lowercase letters, digits and `. _ -`. This is what `usage` refers to. |
| `name` | required | shown in the viewer |
| `repo`, `path` | optional | shown under the project name |

New projects go after existing ones in the viewer. With `--replace` the order follows the bundle.

### Part

| key | | |
|---|---|---|
| `id` | required | lowercase letters, digits and `. _ -`, unique. Usually the MPN, lowercased. |
| `mpn` | required | |
| `manufacturer` | optional | |
| `class` | required | one of `Active`, `Discrete`, `Passive`, `Connector`, `Electromechanical`, `Other` |
| `category` | required | free text, e.g. `Motor driver` |
| `description` | optional | |
| `symbol`, `footprint` | optional | KiCad lib IDs, e.g. `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `datasheet` | optional | must be an `http(s)://` link |
| `mozz_choice` | optional, default `false` | yellow highlight in the viewer |
| `notes` | optional | |
| `library` | optional | see below |
| `previews` | optional | see below |
| `usage` | optional | list. A part used nowhere only shows in "All parts". |
| `digikey` | optional | `null` or left out when there's no DigiKey PN |

`library`:

```json
{ "symbol": "KiCad stock", "footprint": "Project-local (hardware/libraries)", "model3d": true, "zip": "libraries/drv8874pwpr.zip" }
```

`symbol` and `footprint` say where each one comes from, as free text. `zip` is a path inside the
bundle to a `.zip` holding the part's symbol, footprint and 3D model.

`previews`: paths inside the bundle to `.svg`, `.png`, `.jpg` or `.webp` files. Each one is optional.

```json
{ "symbol": "previews/drv8874pwpr-sym.svg", "footprint": "previews/drv8874pwpr-fp.svg", "thumb": "previews/drv8874pwpr-thumb.svg" }
```

`usage`, one entry per project:

```json
[ { "project": "dc-motor-driver", "refs": "U1–U6", "qty": 6 } ]
```

`qty` is per board and must be at least 1. Each project may appear only once per part.

`digikey`:

```json
{
  "pn": "296-DRV8874PWPRCT-ND",
  "packaging": "Cut tape",
  "stock": 8904,
  "price_breaks": [[1, 3.03], [10, 2.20], [100, 1.62], [250, 1.45]],
  "fetched_at": "2026-11-28T03:00:00Z"
}
```

Only `pn` is required. `price_breaks` are `[quantity, unit price]` pairs, with quantities going up.
`fetched_at` needs a timezone (`Z` or `+10:00`).

## Paths

Paths in `recd.json` are relative to the bundle, use `/`, and can't contain `..` or start with `/`.
A zip bundle may have `recd.json` at its top level or inside a single top-level folder, so zipping
the folder itself works too. Files are stored in the database by content hash, so a preview that
several parts share is only stored once.
