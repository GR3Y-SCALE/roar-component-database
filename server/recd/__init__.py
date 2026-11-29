"""RECD server: serves the viewer and the parts data from SQLite. Data gets in through `recd import`."""

import os
from pathlib import Path

from flask import Flask

# In the source tree the viewer lives in ../../prototype; the Docker image sets RECD_WEB=/app/web.
_SOURCE_WEB = Path(__file__).resolve().parents[2] / "prototype"


def create_app(config: dict | None = None) -> Flask:
    cfg = {
        "RECD_DB": os.environ.get("RECD_DB", "data/recd.sqlite3"),
        "RECD_WEB": os.environ.get("RECD_WEB", str(_SOURCE_WEB)),
    }
    cfg.update(config or {})
    app = Flask(__name__, static_folder=cfg["RECD_WEB"], static_url_path="")
    app.config.update(cfg)
    app.json.sort_keys = False
    app.json.ensure_ascii = False

    from . import web
    web.init_app(app)
    return app
