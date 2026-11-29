"""The `recd` command. In the container: docker compose exec recd recd <command>."""

import sys
from pathlib import Path

import click
from flask import current_app
from flask.cli import FlaskGroup

from . import create_app, db
from .bundle import BundleError, open_bundle
from .dump import export_bundle
from .ingest import import_bundle, remove_parts, remove_projects
from .model import InvalidImport


def _db_path() -> str:
    return current_app.config["RECD_DB"]


def _open() -> "db.sqlite3.Connection":
    path = _db_path()
    try:
        db.check_db(path)
    except db.SchemaError as e:
        raise click.ClickException(str(e)) from None
    return db.connect(path)


def _ids(label: str, ids: list[str], limit: int = 12) -> str:
    shown = ", ".join(ids[:limit]) + (f", +{len(ids) - limit} more" if len(ids) > limit else "")
    return f"  {label:<10} {len(ids):>4}  {shown}".rstrip()


@click.group(cls=FlaskGroup, create_app=create_app, add_default_commands=True,
             help="RECD: ROAR Electrical Components Database server and data tools.")
def cli():
    pass


@cli.command("init-db")
def init_db_cmd():
    """Create the database if it doesn't exist yet."""
    created = db.init_db(_db_path())
    click.echo(f"{'Created' if created else 'Already set up:'} {_db_path()}")


@cli.command("import")
@click.argument("source")
@click.option("--replace", is_flag=True,
              help="Make the database match the bundle exactly: parts and projects not in it are removed.")
@click.option("--dry-run", is_flag=True, help="Validate and show what would change, without writing anything.")
def import_cmd(source, replace, dry_run):
    """Import a bundle: a folder or .zip holding recd.json, a recd.json file, or - for stdin.

    A part in the bundle replaces that part in the database. Everything else is left alone unless --replace.
    """
    conn = _open()
    try:
        with open_bundle(source) as bundle:
            report = import_bundle(conn, bundle, replace=replace, dry_run=dry_run)
    except BundleError as e:
        raise click.ClickException(str(e)) from None
    except InvalidImport as e:
        click.secho(f"Nothing imported. {len(e.errors)} problem{'s' if len(e.errors) != 1 else ''} in {source}:",
                    fg="red", err=True)
        for line in e.errors:
            click.echo(f"  {line}", err=True)
        sys.exit(1)
    finally:
        conn.close()

    head = "Dry run, nothing written. Would change:" if dry_run else f"Imported {report.source}:"
    click.echo(head)
    click.echo("Parts")
    for label, ids in (("added", report.added), ("updated", report.updated),
                       ("unchanged", report.unchanged), ("removed", report.removed)):
        if ids:
            click.echo(_ids(label, ids))
    if report.projects_added or report.projects_updated or report.projects_removed:
        click.echo("Projects")
        for label, ids in (("added", report.projects_added), ("updated", report.projects_updated),
                           ("removed", report.projects_removed)):
            if ids:
                click.echo(_ids(label, ids))
    if report.files_added or report.files_removed:
        click.echo(f"Files: {report.files_added} added, {report.files_removed} no longer used and dropped")


@cli.command("export")
@click.argument("out_dir", type=click.Path(file_okay=False, path_type=Path))
def export_cmd(out_dir):
    """Write everything as an import bundle (recd.json + files) in OUT_DIR, which must be empty or new."""
    conn = _open()
    try:
        counts = export_bundle(conn, out_dir)
    except FileExistsError as e:
        raise click.ClickException(str(e)) from None
    finally:
        conn.close()
    click.echo(f"Exported {counts['parts']} parts, {counts['projects']} projects and {counts['files']} files to {out_dir}")


@cli.command("remove-part")
@click.argument("ids", nargs=-1, required=True)
def remove_part_cmd(ids):
    """Delete parts by id."""
    conn = _open()
    try:
        removed, missing = remove_parts(conn, list(ids))
    finally:
        conn.close()
    _report_removed("part", removed, missing)


@cli.command("remove-project")
@click.argument("ids", nargs=-1, required=True)
def remove_project_cmd(ids):
    """Delete projects by id. Parts used in them stay, minus that usage."""
    conn = _open()
    try:
        removed, missing = remove_projects(conn, list(ids))
    finally:
        conn.close()
    _report_removed("project", removed, missing)


def _report_removed(what, removed, missing):
    if removed:
        click.echo(f"Removed {len(removed)} {what}{'s' if len(removed) != 1 else ''}: {', '.join(removed)}")
    if missing:
        click.secho(f"Not found: {', '.join(missing)}", fg="yellow", err=True)
        sys.exit(1)


@cli.command("info")
def info_cmd():
    """Show what's in the database."""
    conn = _open()
    try:
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
        n = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
             for t in ("parts", "projects", "part_usage", "digikey", "files")}
        size = conn.execute("SELECT coalesce(sum(size), 0) FROM files").fetchone()[0]
        projects = conn.execute("""SELECT p.id, p.name, count(u.part_id) AS n FROM projects p
                                   LEFT JOIN part_usage u ON u.project_id = p.id
                                   GROUP BY p.id ORDER BY p.position""").fetchall()
    finally:
        conn.close()
    click.echo(f"Database      {_db_path()}")
    click.echo(f"Parts         {n['parts']} ({n['digikey']} with DigiKey data)")
    click.echo(f"Projects      {n['projects']}")
    for p in projects:
        click.echo(f"  {p['id']:<28} {p['n']:>4} parts  {p['name']}")
    click.echo(f"Files         {n['files']} ({size / 1024:.0f} KB)")
    click.echo(f"Sample data   {'yes' if meta.get('sample') == '1' else 'no'}")
    click.echo(f"Last import   {meta.get('last_import_at', 'never')}  {meta.get('last_import_source', '')}".rstrip())
    click.echo(f"Data version  {meta.get('data_version')}")


def main():
    cli()
