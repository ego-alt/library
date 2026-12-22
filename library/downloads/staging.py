"""Adding one comic with a shelf's +, for admins: the file waits in _staged,
unfiled, while you check what it matched (or choose its series), as a book waits
in its review panel. The API is /api/import/stage."""

import difflib
import io
import os
import secrets
import shutil

from flask import Blueprint, abort, jsonify, request, send_file

from ..comics import archive, names
from ..comics import downloads as comic_downloads
from ..comics import files as comic_files
from ..comics.models import ComicIssue, ComicSeries
from ..comics.series import local_series
from ..images import make_thumbnail
from ..models import db
from ..routes._helpers import json_admin_required
from .models import SKIPPED

staging_blueprint = Blueprint("staging", __name__)


def _series_names() -> dict:
    return {s.id: s.display_name for s in ComicSeries.query}


def _file_row(path: str, folder: str, series_names: dict) -> dict:
    """What a comic file looks like it is: its match (if any), the closest
    followed series to start the picker on, and why it didn't match."""
    match = comic_files.match_file(path)
    guess = match.series.id if match.series else None
    if guess is None and match.parsed.series:
        close = difflib.get_close_matches(match.parsed.series.lower(), {n.lower(): i for i, n in series_names.items()}, n=1, cutoff=0.6)
        guess = next((i for i, n in series_names.items() if close and n.lower() == close[0]), None)
    return {
        "guess": guess,
        "path": os.path.relpath(path, folder),
        "size": os.path.getsize(path),
        "parsed": {"series": match.parsed.series, "number": match.parsed.number, "year": match.parsed.year},
        "issue": {"id": match.issue.id, "label": f"{match.series.display_name} #{match.issue.number}", "number": match.issue.number} if match.issue else None,
        "series": {"id": match.series.id, "name": match.series.display_name} if match.series else None,
        "reason": match.reason,
    }


def _series_options(series_names: dict) -> list:
    return [[i, n] for i, n in sorted(series_names.items(), key=lambda x: x[1].lower())]


def _issue_for(data: dict, path: str):
    """The issue a file is being filed as: one picked, or by number in a
    series picked (or a new local one named for it). Returns (issue, error)."""
    if data.get("issue_id"):
        return db.session.get(ComicIssue, int(data["issue_id"])) or abort(404, description="Not found"), None
    if not (data.get("series_id") or data.get("new_series")):
        return None, "Choose a series."
    number = names.normalize_number(str(data.get("number") or "")) or names.parse(os.path.basename(path)).number
    if not number:
        return None, "Which issue number is it?"
    if data.get("series_id"):
        series = db.session.get(ComicSeries, int(data["series_id"])) or abort(404)
    else:
        parsed = names.parse(os.path.basename(path))
        series = local_series((data.get("new_series") or "").strip() or parsed.series or "Unknown", parsed.year)
    issue = next((i for i in series.issues if names.normalize_number(i.number) == number), None)
    if issue is None:
        issue = ComicIssue(series=series, number=number, sort_number=names.sort_number(number), status=SKIPPED)
        db.session.add(issue)
        db.session.flush()
    return issue, None


def _file_issue(path: str, issue):
    from ..comics.routes import issue_json

    try:
        comic_files.import_file(path, issue)
    except archive.ArchiveError as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    comic_downloads.mark_imported([issue.id])
    return jsonify(issue_json(issue))


def _staged_dir() -> str:
    return os.path.join(comic_files.comic_dir(), "_staged")


def _staged_path(name: str) -> str:
    """A staged file by its "<token>/<name>"; refuses anything else."""
    folder = os.path.realpath(_staged_dir())
    path = os.path.realpath(os.path.join(folder, name or ""))
    if not path.startswith(folder + os.sep) or os.path.dirname(path) == folder or not os.path.isfile(path):
        abort(404, description="That file has gone; choose it again.")
    return path


def _unstage(path: str) -> None:
    shutil.rmtree(os.path.dirname(path), ignore_errors=True)


@staging_blueprint.post("/api/import/stage")
@json_admin_required
def import_stage():
    upload = request.files.get("file")
    if upload is None or not names.is_comic_file(upload.filename or ""):
        return jsonify({"error": "Choose a CBZ, CBR or CB7 file."}), 400
    # Its own folder, so the file keeps the name matching reads.
    folder = _staged_dir()
    token_dir = os.path.join(folder, secrets.token_hex(6))
    os.makedirs(token_dir, exist_ok=True)
    path = os.path.join(token_dir, names.safe_filename(os.path.basename(upload.filename)))
    upload.save(path)
    series_names = _series_names()
    row = _file_row(path, folder, series_names)
    row["name"] = os.path.basename(upload.filename)
    return jsonify({"file": row, "series": _series_options(series_names)})


@staging_blueprint.get("/api/import/stage/<path:name>/cover")
@json_admin_required
def import_staged_cover(name):
    """Its first page, small, for the check."""
    try:
        data = make_thumbnail(archive.first_page(_staged_path(name)), 300)
    except Exception:
        abort(404)
    return send_file(io.BytesIO(data), mimetype="image/webp")


@staging_blueprint.post("/api/import/stage/<path:name>")
@json_admin_required
def import_staged(name):
    path = _staged_path(name)
    issue, error = _issue_for(request.get_json(silent=True) or {}, path)
    if error:
        return jsonify({"error": error}), 400
    response = _file_issue(path, issue)
    _unstage(path)
    return response


@staging_blueprint.delete("/api/import/stage/<path:name>")
@json_admin_required
def import_unstage(name):
    try:
        _unstage(_staged_path(name))
    except Exception:
        pass
    return jsonify({"ok": True})
