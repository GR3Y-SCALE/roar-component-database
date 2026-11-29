# RECD: ROAR Electrical Components Database

A reference database of the electrical parts used across the ROAR KiCad projects: what each part is,
which boards use it, where to buy it, and its libraries. The viewer is read-only. Data gets in only
through `recd import`, which validates a bundle written by the extractor.

```
prototype/        the viewer (plain HTML/CSS/JS). Opened as a file it runs on its sample data.js.
server/           Flask app + `recd` CLI, SQLite store (server/recd/schema.sql)
extractor/        KiCad projects in git -> import bundle (recd_extract.py + one .toml per repo)
samples/          an example import bundle (the prototype's five parts)
docs/             import-format.md: what the extractor has to write
Dockerfile, compose.yaml
```

## Run it

```sh
docker compose up -d --build          # http://127.0.0.1:8080
```

The database lives in the `recd-data` volume, at `/data/recd.sqlite3` inside the container. It's
created on first start. On the NAS, put `RECD_BIND=<tailscale IP>` in a `.env` file next to
`compose.yaml` so the site only listens on the tailnet.

## Add data

Extract a bundle from the KiCad projects (needs `kicad-cli` and git; reads git refs, never your
working tree), then import it:

```sh
python3 extractor/recd_extract.py extractor/perseus-v3.toml -o import/perseus-v3
docker compose exec recd recd import /import/perseus-v3 --replace
```

Which boards and branches it reads, the schematic field names it understands, hand fixes for bad
schematic data, and per-part settings (`mozz_choice`, class, notes...) are all in `extractor/perseus-v3.toml`.

With DigiKey API credentials in `~/.config/recd/digikey.env` (`DIGIKEY_CLIENT_ID=...` and
`DIGIKEY_CLIENT_SECRET=...`, from a Production App subscribed to Product Information V4), the extractor
also fills in stock, price breaks (AUD from the AU site, set in `[digikey]`), cut-tape DigiKey PNs,
and MPNs and manufacturers the schematics lack. Responses are cached for 12 hours. `--no-digikey`
skips the lookup.

More generally, put a bundle in `./import/` (mounted read-only at `/import`), then:

```sh
docker compose exec recd recd import /import/perseus-v3 --dry-run   # check it first
docker compose exec recd recd import /import/perseus-v3
```

To try it with the sample, run `cp -r samples/perseus-v3 import/` first.

A zip can also come in on stdin, with no mount needed:

```sh
docker compose exec -T recd recd import - < bundle.zip
```

Other commands, each run as `docker compose exec recd recd <command>`:

| command | |
|---|---|
| `info` | counts, projects, last import |
| `import SRC [--replace] [--dry-run]` | `--replace` deletes whatever isn't in the bundle |
| `export /data/export-dir` | the whole database as a bundle, which `import` reads back |
| `remove-part ID...` | |
| `remove-project ID...` | the parts stay, minus that usage |

For raw SQL: `docker compose exec recd python -m sqlite3 /data/recd.sqlite3`.

## Develop

```sh
cd server
uv sync
uv run pytest                      # server tests
uv run pytest ../extractor         # extractor tests
RECD_DB=data/recd.sqlite3 uv run recd init-db
RECD_DB=data/recd.sqlite3 uv run recd import ../samples/perseus-v3
RECD_DB=data/recd.sqlite3 uv run recd run --debug    # http://127.0.0.1:5000, serves ../prototype
```

The server serves the files in `prototype/`, except `data.js`, which it builds from the database
(`/data.js`, and the same JSON at `/api/data`). Preview images and library zips are served from
`/files/<sha256>/<name>`.
