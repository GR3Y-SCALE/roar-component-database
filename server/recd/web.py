"""HTTP routes. The site is read-only: nothing here writes to the database."""

import json
import re

from flask import Blueprint, Response, abort, current_app, g, request, send_from_directory

from . import db
from .dump import etag, site_data

bp = Blueprint("recd", __name__)

PAGE_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Files come from import bundles. If one is opened directly, keep any script in it from running.
FILE_CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def get_db():
    if "db" not in g:
        g.db = db.connect(current_app.config["RECD_DB"], readonly=True)
    return g.db


@bp.teardown_app_request
def _close_db(exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


@bp.after_app_request
def _headers(resp: Response):
    resp.headers.setdefault("Content-Security-Policy", PAGE_CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


@bp.get("/")
def index():
    resp = send_from_directory(current_app.static_folder, "index.html")
    resp.cache_control.no_cache = True
    return resp


def _data_response(render) -> Response:
    conn = get_db()
    tag = etag(conn)
    if request.if_none_match.contains(tag):
        resp = Response(status=304)
    else:
        resp = render(site_data(conn))
    resp.set_etag(tag)
    resp.cache_control.no_cache = True   # always revalidate; unchanged data comes back as a 304
    return resp


@bp.get("/data.js")
def data_js():
    """The viewer loads its data as a script setting window.RECD_DATA, same as prototype/data.js."""
    return _data_response(lambda d: Response(
        "window.RECD_DATA = " + json.dumps(d, ensure_ascii=False, separators=(",", ":")) + ";\n",
        mimetype="text/javascript"))


@bp.get("/api/data")
def api_data():
    return _data_response(lambda d: current_app.json.response(d))


@bp.get("/files/<sha>/<name>")
def file(sha, name):
    if not SHA256.match(sha):
        abort(404)
    if request.if_none_match.contains(sha):
        resp = Response(status=304)
    else:
        row = get_db().execute("SELECT mime, data FROM files WHERE sha256 = ?", (sha,)).fetchone()
        if row is None:
            abort(404)
        resp = Response(row["data"], mimetype=row["mime"])
        if row["mime"] == "application/zip":
            resp.headers.set("Content-Disposition", "attachment", filename=name)
    resp.set_etag(sha)
    resp.cache_control.public = True
    resp.cache_control.max_age = 31536000   # the URL holds the content hash, so it never changes
    resp.cache_control.immutable = True
    resp.headers["Content-Security-Policy"] = FILE_CSP
    return resp


@bp.get("/healthz")
def healthz():
    get_db().execute("SELECT 1 FROM meta LIMIT 1").fetchone()
    return {"ok": True}


def init_app(app):
    app.register_blueprint(bp)
