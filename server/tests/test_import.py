import copy
import io
import json
import zipfile

import pytest

from recd import db
from recd.bundle import BundleError, open_bundle
from recd.dump import export_bundle, site_data
from recd.ingest import import_bundle, remove_parts, remove_projects
from recd.model import InvalidImport

from .conftest import SAMPLE


def run_import(conn, source, **kw):
    with open_bundle(str(source)) as b:
        return import_bundle(conn, b, **kw)


def counts(conn):
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("parts", "projects", "part_usage", "digikey", "price_breaks", "files")}


def errors_for(conn, make_bundle, data, files=None):
    with pytest.raises(InvalidImport) as e:
        run_import(conn, make_bundle(data, files))
    return e.value.errors


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, blob in entries.items():
            zf.writestr(name, blob)
    return buf.getvalue()


# ---------- the sample bundle ----------

def test_sample_imports_and_matches_the_prototype_data(conn, sample_json):
    r = run_import(conn, SAMPLE)
    assert len(r.added) == 5 and len(r.projects_added) == 3 and r.files_added == 15
    out = site_data(conn)
    assert out["sample"] is True
    assert [p["id"] for p in out["projects"]] == [p["id"] for p in sample_json["projects"]]
    got = {p["id"]: p for p in out["parts"]}
    for want in sample_json["parts"]:
        have = copy.deepcopy(got[want["id"]])
        for key, url in have["previews"].items():
            assert url.startswith("files/") and url.endswith(".svg")
            have["previews"][key] = want["previews"][key]
        have["digikey"]["fetched_at"] = want["digikey"]["fetched_at"]
        want = {"mozz_choice": False, **want}
        assert have == want


def test_reimport_is_unchanged(conn):
    run_import(conn, SAMPLE)
    before = site_data(conn)
    r = run_import(conn, SAMPLE)
    assert len(r.unchanged) == 5 and not r.added and not r.updated and r.files_added == 0
    after = site_data(conn)
    assert after["parts"] == before["parts"]
    assert after["data_version"] == before["data_version"] + 1


def test_dry_run_writes_nothing(conn):
    r = run_import(conn, SAMPLE, dry_run=True)
    assert len(r.added) == 5
    assert counts(conn) == dict.fromkeys(counts(conn), 0)


def test_update_replaces_the_part_and_keeps_created_at(conn, make_bundle, sample_json):
    run_import(conn, SAMPLE)
    created = conn.execute("SELECT created_at FROM parts WHERE id = 'sp3485cn'").fetchone()[0]
    data = copy.deepcopy(sample_json)
    sp = next(p for p in data["parts"] if p["id"] == "sp3485cn")
    sp["digikey"]["stock"] = 50
    sp["digikey"]["price_breaks"] = [[1, 2.5]]
    sp["usage"] = [{"project": "enc-encoder", "refs": "U4", "qty": 1}]
    del sp["previews"]["thumb"]
    r = run_import(conn, make_bundle(data))
    assert r.updated == ["sp3485cn"] and len(r.unchanged) == 4
    assert r.files_removed == 1   # the thumb no other part uses
    part = next(p for p in site_data(conn)["parts"] if p["id"] == "sp3485cn")
    assert part["digikey"]["stock"] == 50 and part["digikey"]["price_breaks"] == [[1, 2.5]]
    assert [u["project"] for u in part["usage"]] == ["enc-encoder"]
    assert part["previews"]["thumb"] is None
    row = conn.execute("SELECT created_at, updated_at FROM parts WHERE id = 'sp3485cn'").fetchone()
    assert row["created_at"] == created


def test_merge_keeps_parts_that_are_not_in_the_bundle(conn, make_bundle, sample_json):
    run_import(conn, SAMPLE)
    data = {"version": 1, "projects": [], "parts": [sample_json["parts"][0]]}
    r = run_import(conn, make_bundle(data))
    assert r.unchanged == [sample_json["parts"][0]["id"]]
    assert counts(conn)["parts"] == 5 and counts(conn)["projects"] == 3


def test_new_part_can_use_a_project_already_in_the_database(conn, make_bundle):
    run_import(conn, SAMPLE)
    data = {"parts": [{"id": "lm358", "mpn": "LM358", "class": "Active", "category": "Op-amp",
                       "usage": [{"project": "enc-encoder", "refs": "U9", "qty": 1}]}]}
    r = run_import(conn, make_bundle(data))
    assert r.added == ["lm358"]


def test_replace_removes_everything_not_in_the_bundle(conn, make_bundle, sample_json):
    run_import(conn, SAMPLE)
    data = copy.deepcopy(sample_json)
    data["parts"] = [p for p in data["parts"] if p["id"] == "drv8874pwpr"]
    data["projects"] = [p for p in data["projects"] if p["id"] == "dc-motor-driver"]
    r = run_import(conn, make_bundle(data), replace=True)
    assert r.unchanged == ["drv8874pwpr"]
    assert sorted(r.removed) == ["ap63203wu-7", "esp32-s3-wroom-1-n8", "hpc4018nf-4r7m", "sp3485cn"]
    assert sorted(r.projects_removed) == ["enc-encoder", "smol-brain-board"]
    assert r.files_removed == 12
    assert counts(conn) == {"parts": 1, "projects": 1, "part_usage": 1, "digikey": 1, "price_breaks": 4, "files": 3}


def test_projects_keep_their_order_and_new_ones_go_last(conn, make_bundle, sample_json):
    run_import(conn, SAMPLE)
    data = {"projects": [{"id": "zz-new", "name": "New board"}, sample_json["projects"][2]], "parts": []}
    r = run_import(conn, make_bundle(data))
    assert r.projects_added == ["zz-new"] and r.projects_updated == []
    assert [p["id"] for p in site_data(conn)["projects"]] == [
        "smol-brain-board", "enc-encoder", "dc-motor-driver", "zz-new"]


def test_library_zip_is_stored(conn, make_bundle):
    lib = zip_bytes({"DRV.kicad_sym": b"(kicad_symbol_lib)"})
    data = {"parts": [{"id": "drv", "mpn": "DRV", "class": "Active", "category": "Motor driver",
                       "library": {"symbol": "Project-local", "model3d": True, "zip": "libraries/drv.zip"}}]}
    run_import(conn, make_bundle(data, {"libraries/drv.zip": lib}))
    part = site_data(conn)["parts"][0]
    assert part["library"]["zip"].startswith("files/") and part["library"]["zip"].endswith("/drv.zip")


# ---------- bundle shapes ----------

def test_zip_bundle_with_a_top_level_folder(conn, tmp_path):
    entries = {f"perseus-v3/previews/{f.name}": f.read_bytes() for f in (SAMPLE / "previews").iterdir()}
    entries["perseus-v3/recd.json"] = (SAMPLE / "recd.json").read_bytes()
    path = tmp_path / "bundle.zip"
    path.write_bytes(zip_bytes(entries))
    assert len(run_import(conn, path).added) == 5


def test_zip_on_stdin(conn):
    entries = {f"previews/{f.name}": f.read_bytes() for f in (SAMPLE / "previews").iterdir()}
    entries["recd.json"] = (SAMPLE / "recd.json").read_bytes()
    with open_bundle("-", stdin=io.BytesIO(zip_bytes(entries))) as b:
        assert len(import_bundle(conn, b).added) == 5


def test_json_on_stdin_cannot_carry_files(conn, sample_json):
    with open_bundle("-", stdin=io.BytesIO(json.dumps(sample_json).encode())) as b:
        with pytest.raises(InvalidImport) as e:
            import_bundle(conn, b)
    assert all("can't carry files" in line for line in e.value.errors)
    data = {"parts": [{"id": "x", "mpn": "X", "class": "Other", "category": "Misc"}]}
    with open_bundle("-", stdin=io.BytesIO(json.dumps(data).encode())) as b:
        assert import_bundle(conn, b).added == ["x"]


def test_folder_without_recd_json(tmp_path):
    with pytest.raises(BundleError, match="no recd.json"):
        open_bundle(str(tmp_path))


# ---------- validation: bad data is refused and nothing is written ----------

def part(**kw):
    return {"id": "u1", "mpn": "U1", "class": "Active", "category": "Thing", **kw}


@pytest.mark.parametrize("bad, expect", [
    (part(manufactuer="TI"), "parts[0] (u1).manufactuer: Extra inputs are not permitted"),
    (part(**{"class": "Activ"}), "parts[0] (u1).class: Input should be 'Active', 'Discrete'"),
    (part(id="Has Spaces"), "parts[0] (Has Spaces).id: String should match pattern"),
    (part(mpn="  "), "parts[0] (u1).mpn: String should have at least 1 character"),
    (part(usage=[{"project": "p", "refs": "U1", "qty": "2"}]), "parts[0] (u1).usage[0].qty: Input should be a valid integer"),
    (part(usage=[{"project": "p", "qty": 0}]), "parts[0] (u1).usage[0].qty: Input should be greater than 0"),
    (part(usage=[{"project": "p", "qty": 1}, {"project": "p", "qty": 2}]), "usage lists project 'p' twice"),
    (part(digikey={"pn": "X-ND", "price_breaks": [[10, 1.0], [1, 2.0]]}), "price_breaks quantities must go up"),
    (part(digikey={"pn": "X-ND", "stock": -1}), "parts[0] (u1).digikey.stock: Input should be greater than or equal to 0"),
    (part(digikey={"pn": "X-ND", "fetched_at": "2026-11-28T03:00:00"}), "digikey.fetched_at: Input should have timezone info"),
    (part(datasheet="javascript:alert(1)"), "parts[0] (u1).datasheet: must be an http:// or https:// link"),
    (part(previews={"symbol": "../etc/passwd"}), "previews.symbol: must be a relative path inside the bundle"),
    (part(previews={"symbol": "/etc/passwd"}), "previews.symbol: must be a relative path inside the bundle"),
    (part(mozz_choice="yes"), "parts[0] (u1).mozz_choice: Input should be a valid boolean"),
])
def test_bad_part_is_refused(conn, make_bundle, bad, expect):
    data = {"projects": [{"id": "p", "name": "P"}], "parts": [bad]}
    errors = errors_for(conn, make_bundle, data)
    assert any(expect in line for line in errors), errors
    assert counts(conn)["parts"] == 0


def test_every_problem_is_reported_at_once(conn, make_bundle):
    data = {"parts": [part(id="a", **{"class": "Nope"}), part(id="b", mpn=""), part(id="a")]}
    errors = errors_for(conn, make_bundle, data)
    assert len(errors) == 2   # the duplicate id check runs once the parts themselves are valid
    assert errors[0].startswith("parts[0] (a).class") and errors[1].startswith("parts[1] (b).mpn")


def test_duplicate_ids_are_refused(conn, make_bundle):
    errors = errors_for(conn, make_bundle, {"parts": [part(), part()]})
    assert errors == ["recd.json: part id 'u1' appears twice"]


def test_unknown_project_is_refused(conn, make_bundle):
    errors = errors_for(conn, make_bundle, {"parts": [part(usage=[{"project": "nowhere", "qty": 1}])]})
    assert errors == ["parts[0] (u1).usage[0].project: 'nowhere' isn't a project in this bundle or the database"]


def test_missing_and_wrong_files_are_refused(conn, make_bundle):
    data = {"parts": [part(previews={"symbol": "previews/missing.svg", "thumb": "notes.txt"},
                           library={"zip": "previews/sp3485cn-sym.svg"})]}
    errors = errors_for(conn, make_bundle, data, {"notes.txt": b"hello"})
    assert errors == [
        "parts[0] (u1).previews.symbol: previews/missing.svg isn't in the bundle",
        "parts[0] (u1).previews.thumb: notes.txt: previews must be .svg, .png, .jpg, .jpeg, .webp",
        "parts[0] (u1).library.zip: previews/sp3485cn-sym.svg isn't a zip file",
    ]


def test_fake_svg_is_refused(conn, make_bundle):
    errors = errors_for(conn, make_bundle, {"parts": [part(previews={"thumb": "x.svg"})]}, {"x.svg": b"not an image"})
    assert errors == ["parts[0] (u1).previews.thumb: x.svg doesn't look like an SVG"]


def test_bad_json(conn, tmp_path):
    (tmp_path / "recd.json").write_text("{nope")
    with pytest.raises(InvalidImport, match="isn't valid JSON"):
        run_import(conn, tmp_path)


def test_failed_import_leaves_existing_data_alone(conn, make_bundle, sample_json):
    run_import(conn, SAMPLE)
    before = counts(conn), site_data(conn)
    data = copy.deepcopy(sample_json)
    data["parts"][0]["digikey"]["stock"] = 1
    data["parts"].append(part(usage=[{"project": "nowhere", "qty": 1}]))
    with pytest.raises(InvalidImport):
        run_import(conn, make_bundle(data), replace=True)
    assert (counts(conn), site_data(conn)) == before


def test_empty_strings_and_nulls(conn, make_bundle):
    data = {"parts": [part(manufacturer=None, datasheet="", notes=None, digikey={"pn": "X-ND", "packaging": ""})]}
    run_import(conn, make_bundle(data))
    p = site_data(conn)["parts"][0]
    assert p["manufacturer"] == "" and p["datasheet"] is None and p["notes"] == ""
    assert p["digikey"] == {"pn": "X-ND", "packaging": None, "stock": None, "price_breaks": [], "fetched_at": None}


# ---------- export, removal ----------

def test_export_round_trips(conn, tmp_path):
    run_import(conn, SAMPLE)
    out = tmp_path / "export"
    assert export_bundle(conn, out) == {"parts": 5, "projects": 3, "files": 15}
    # back into the same database: nothing changes
    r = run_import(conn, out)
    assert len(r.unchanged) == 5
    # into a fresh one: the same data comes out
    fresh = tmp_path / "fresh.sqlite3"
    db.init_db(fresh)
    c2 = db.connect(fresh)
    run_import(c2, out)
    a, b = site_data(conn), site_data(c2)
    assert a["parts"] == b["parts"] and a["projects"] == b["projects"]
    c2.close()


def test_export_refuses_a_folder_with_files_in_it(conn, tmp_path):
    (tmp_path / "x").write_text("")
    with pytest.raises(FileExistsError):
        export_bundle(conn, tmp_path)


def test_remove_part_and_project(conn):
    run_import(conn, SAMPLE)
    assert remove_parts(conn, ["sp3485cn", "nope"]) == (["sp3485cn"], ["nope"])
    assert counts(conn)["files"] == 12
    assert remove_projects(conn, ["enc-encoder"]) == (["enc-encoder"], [])
    parts = {p["id"]: p for p in site_data(conn)["parts"]}
    assert [u["project"] for u in parts["ap63203wu-7"]["usage"]] == ["smol-brain-board"]
    assert counts(conn)["parts"] == 4
