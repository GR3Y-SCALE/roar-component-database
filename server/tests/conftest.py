import json
import shutil
from pathlib import Path

import pytest

from recd import create_app, db

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "samples" / "perseus-v3"


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "recd.sqlite3"
    db.init_db(path)
    return path


@pytest.fixture
def conn(db_path):
    c = db.connect(db_path)
    yield c
    c.close()


@pytest.fixture
def app(db_path):
    return create_app({"RECD_DB": str(db_path), "TESTING": True})


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def sample_json():
    return json.loads((SAMPLE / "recd.json").read_text())


@pytest.fixture
def make_bundle(tmp_path):
    """Write a bundle folder from a recd.json dict, with the sample's preview files copied in."""
    count = 0

    def make(data: dict, files: dict[str, bytes] | None = None) -> Path:
        nonlocal count
        count += 1
        root = tmp_path / f"bundle{count}"
        shutil.copytree(SAMPLE / "previews", root / "previews")
        for rel, blob in (files or {}).items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(blob)
        (root / "recd.json").write_text(json.dumps(data))
        return root

    return make
