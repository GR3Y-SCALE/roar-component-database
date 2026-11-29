import io
import json
import re
import zipfile

from recd import db
from recd.bundle import open_bundle
from recd.cli import cli
from recd.ingest import import_bundle

from .conftest import SAMPLE


def load_sample(db_path):
    conn = db.connect(db_path)
    with open_bundle(str(SAMPLE)) as b:
        import_bundle(conn, b)
    conn.close()


def test_index_and_static_files(client):
    r = client.get("/")
    assert r.status_code == 200 and b'<script src="data.js">' in r.data
    assert "script-src" not in r.headers["Content-Security-Policy"]   # default-src 'self' covers scripts
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    for path in ("/app.js", "/query.js", "/style.css"):
        assert client.get(path).status_code == 200


def test_empty_database_serves_empty_data(client):
    r = client.get("/api/data")
    assert r.status_code == 200
    assert r.json["parts"] == [] and r.json["projects"] == [] and r.json["sample"] is False


def test_data_js_sets_window_data(client, db_path):
    load_sample(db_path)
    r = client.get("/data.js")
    assert r.status_code == 200 and r.mimetype == "text/javascript"
    body = r.get_data(as_text=True)
    assert body.startswith("window.RECD_DATA = ") and body.endswith(";\n")
    data = json.loads(body.removeprefix("window.RECD_DATA = ").removesuffix(";\n"))
    assert len(data["parts"]) == 5 and data["sample"] is True
    assert r.headers["Cache-Control"] == "no-cache"


def test_data_etag_changes_after_an_import(client, db_path):
    load_sample(db_path)
    r = client.get("/api/data")
    tag = r.headers["ETag"]
    assert client.get("/api/data", headers={"If-None-Match": tag}).status_code == 304
    assert client.get("/data.js", headers={"If-None-Match": tag}).status_code == 304
    load_sample(db_path)
    assert client.get("/api/data", headers={"If-None-Match": tag}).status_code == 200


def test_preview_files(client, db_path):
    load_sample(db_path)
    url = client.get("/api/data").json["parts"][0]["previews"]["symbol"]
    r = client.get("/" + url)
    assert r.status_code == 200 and r.mimetype == "image/svg+xml" and b"<svg" in r.data
    assert "sandbox" in r.headers["Content-Security-Policy"]
    assert "immutable" in r.headers["Cache-Control"]
    assert "Content-Disposition" not in r.headers
    sha = url.split("/")[1]
    assert client.get("/" + url, headers={"If-None-Match": f'"{sha}"'}).status_code == 304
    assert client.get(f"/files/{'0' * 64}/x.svg").status_code == 404
    assert client.get("/files/not-a-hash/x.svg").status_code == 404


def test_library_zip_downloads_as_attachment(client, db_path, make_bundle):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("X.kicad_sym", "(kicad_symbol_lib)")
    data = {"parts": [{"id": "x", "mpn": "X", "class": "Other", "category": "Misc", "library": {"zip": "lib/x.zip"}}]}
    conn = db.connect(db_path)
    with open_bundle(str(make_bundle(data, {"lib/x.zip": buf.getvalue()}))) as b:
        import_bundle(conn, b)
    conn.close()
    url = client.get("/api/data").json["parts"][0]["library"]["zip"]
    r = client.get("/" + url)
    assert r.mimetype == "application/zip" and r.headers["Content-Disposition"] == "attachment; filename=x.zip"


def test_healthz(client):
    assert client.get("/healthz").json == {"ok": True}


def test_cli_import_info_and_errors(app, db_path, make_bundle):
    runner = app.test_cli_runner()
    r = runner.invoke(cli, ["import", str(SAMPLE), "--dry-run"])
    assert r.exit_code == 0 and "Dry run" in r.output and "added         5" in r.output
    r = runner.invoke(cli, ["import", str(SAMPLE)])
    assert r.exit_code == 0 and "added         5" in r.output
    r = runner.invoke(cli, ["info"])
    assert r.exit_code == 0 and re.search(r"Parts\s+5 \(5 with DigiKey data\)", r.output)

    bad = make_bundle({"parts": [{"id": "x", "mpn": "X", "class": "Nope", "category": "Misc"}]})
    r = runner.invoke(cli, ["import", str(bad)])
    assert r.exit_code == 1
    assert "Nothing imported. 1 problem" in r.output and "parts[0] (x).class" in r.output

    r = runner.invoke(cli, ["remove-part", "sp3485cn", "nope"])
    assert r.exit_code == 1 and "Removed 1 part: sp3485cn" in r.output and "Not found: nope" in r.output


def test_cli_needs_an_initialised_database(tmp_path):
    from recd import create_app
    app = create_app({"RECD_DB": str(tmp_path / "missing.sqlite3")})
    r = app.test_cli_runner().invoke(cli, ["info"])
    assert r.exit_code == 1 and "run `recd init-db`" in r.output
