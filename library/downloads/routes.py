"""Downloads, for admins: following everything on its way into the library,
and the APIs behind asking for books and series from the shelves' search.

  /downloads           in progress (failures that need you first) and wanted
  /settings            the tab beside it: indexers, clients, comics
  /api/get/...         searching Open Library and ComicVine/Metron
  /api/downloads/...   the queue; /api/wanted/<kind>/<id>/... searches and
                       grabs for a comic issue or a book request alike
"""

import secrets

from flask import (
    Blueprint,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from .. import settings
from ..access import is_admin, json_admin_required
from ..books import getting as book_downloads
from ..books import openlibrary
from ..books import requests as book_requests
from ..books.models import BookRequest
from ..comics import downloads as comic_downloads
from ..comics import files as comic_files
from ..comics import providers
from ..comics.models import ComicIssue, ComicSeries
from ..comics.serialize import issue_json
from ..extensions import cache
from ..models import db
from . import clients, indexers, pipeline, schedule
from .models import (
    DL_ACTIVE,
    DL_FAILED,
    DOWNLOADED,
    KIND_BOOK,
    KINDS,
    SKIPPED,
    WANTED,
    Download,
    set_wanted,
)

downloads_blueprint = Blueprint("downloads", __name__)

NEAR_MISSES_NAMED = 8


def waiting_count() -> int:
    """Downloads in progress (the number on the Downloads link)."""
    return pipeline.active_count()


def _iso(when) -> str | None:
    return when.isoformat(timespec="seconds") if when else None


def wanted_book_json(r: BookRequest) -> dict:
    return {
        "id": r.id,
        "title": r.title,
        "author": r.author,
        "searched_at": _iso(r.searched_at),
    }


def wanted_comic_json(series: ComicSeries, issues: list[ComicIssue]) -> dict:
    in_order = sorted(issues, key=lambda issue: issue.sort_number)
    return {
        "series_id": series.id,
        "series": series.display_name,
        "numbers": [issue.number for issue in in_order],
        "searched_at": _iso(max((i.searched_at for i in issues if i.searched_at), default=None)),
    }


def download_json(d: Download) -> dict:
    item = d.item
    kind = pipeline.handler(d.kind)
    return {
        "id": d.id,
        "kind": d.kind,
        "title": d.title,
        "indexer": d.indexer,
        "protocol": d.protocol,
        "client": d.client,
        "size": d.size,
        "status": d.status,
        "progress": d.progress,
        "error": clients.plain_error(d.error),
        "created_at": d.created_at.isoformat(timespec="seconds"),
        "updated_at": _iso(d.updated_at),
        "item": {"id": item.id, "label": kind.label(item), "url": kind.link(item)} if item is not None else None,
    }


def _wanted_item(kind: str, item_id: int):
    model = BookRequest if kind == KIND_BOOK else ComicIssue
    if kind not in KINDS:
        abort(404)
    item = db.session.get(model, item_id)
    if item is None:
        abort(404, description="Not found")
    return item


# Pages


@downloads_blueprint.get("/settings")
@login_required
def settings_page():
    """Settings, the tab beside Downloads."""
    if not is_admin():
        return redirect(url_for("index_routes.index"))
    return render_template("settings.html", comic_dir=comic_files.comic_dir())


@downloads_blueprint.get("/downloads")
@login_required
def downloads_page():
    if not is_admin():
        return redirect(url_for("index_routes.index"))
    try:
        every = int(float(settings.get("search_interval_hours") or 6))
    except (TypeError, ValueError):
        every = 6
    return render_template(
        "downloads.html",
        wanted_books=book_downloads.kind.wanted(),
        wanted_comics=[
            {"series": series, "issues": [issue_json(issue) for issue in issues]}
            for series, issues in comic_downloads.wanted_by_series()
        ],
        can_search=bool(settings.get("indexers")),
        search_every=every,
    )


# API: Get


@downloads_blueprint.get("/api/get/search/books")
@json_admin_required
def get_search_books():
    """Books from Open Library, each marked with whether it's in the library
    (by title and author, opening it) or asked for already."""
    query = (request.args.get("q") or "").strip()
    if not query:
        return jsonify({"results": [], "error": None})
    try:
        found = openlibrary.search(query)
    except openlibrary.OpenLibraryError as e:
        return jsonify({"results": [], "error": str(e)})
    results = [
        {
            **book,
            "status": standing.status,
            "request_id": standing.request.id if standing.request else None,
            "href": url_for("read_routes.read_book", filename=standing.copy.filename) if standing.copy else None,
        }
        for book, standing in zip(found, book_requests.standings(found), strict=True)
    ]
    return jsonify({"results": results, "error": None})


@downloads_blueprint.get("/api/get/search/comics")
@json_admin_required
def get_search_comics():
    """Comic series from ComicVine or Metron, each marked with whether you
    follow it already."""
    query = (request.args.get("q") or "").strip()
    if not query:
        return jsonify({"results": [], "error": None})
    if not providers.available():
        return jsonify({"results": [], "error": "Add a ComicVine key or Metron account in Settings to find comics."})
    try:
        provider = providers.get_provider()
        found = provider.search_series(query)
    except providers.ProviderError as e:
        return jsonify({"results": [], "error": str(e)})
    followed = {(s.provider, s.provider_id): s.id for s in ComicSeries.query.filter_by(provider=provider.name)}
    for row in found:
        row["followed_id"] = followed.get((row["provider"], row["provider_id"]))
    return jsonify({"results": found, "error": None})


@downloads_blueprint.post("/api/get/books")
@json_admin_required
def get_book():
    """Ask for a book found on Open Library; it's searched for straight away."""
    data = request.get_json(silent=True) or {}
    if not (data.get("title") or "").strip():
        return jsonify({"error": "Which book?"}), 400
    book_request, created = book_requests.request_book(data, current_user.id)
    if book_request.status == WANTED:
        # A few seconds' grace, so Undo on the toast really undoes.
        schedule.request_run("search", delay=10)
    return jsonify({"id": book_request.id, "status": book_request.status, "created": created}), 201 if created else 200


def _no_clear_match(found: list[dict]) -> str:
    """Says nothing was asked for, naming the nearest books to choose from."""
    if not found:
        return "Open Library has nothing by that name, so nothing was asked for."
    near = "; ".join(f"{b['title']} by {b['author'] or 'someone unnamed'}" for b in found[:NEAR_MISSES_NAMED])
    return f"No clear match, so nothing was asked for. Open Library has: {near}. Try again with one of these."


@downloads_blueprint.post("/api/get/books/by-title")
@json_admin_required
def get_book_by_title():
    """Ask for a book by {title, author}, for the MCP server: found on Open Library,
    then left to the worker to search for. Asks for nothing when no book there is
    clearly the one, or when it's in the library already (unless even_if_owned)."""
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    author = (data.get("author") or "").strip()
    even_if_owned = bool(data.get("even_if_owned"))
    if not title:
        return jsonify({"error": "Which book?"}), 400
    try:
        pick, found = book_requests.look_up(title, author)
    except openlibrary.OpenLibraryError as e:
        return jsonify({"error": str(e)}), 502
    if pick is None:
        return jsonify({"error": _no_clear_match(found)}), 404

    answer = {"title": pick["title"], "author": pick["author"]}
    [standing] = book_requests.standings([pick])
    if standing.copy and not even_if_owned:
        owned = {"title": standing.copy.title, "author": standing.copy.author, "filename": standing.copy.filename}
        return jsonify({**answer, "status": standing.status, "owned": owned})

    book_request, _ = book_requests.request_book(pick, current_user.id, another=even_if_owned)
    if book_request.status == WANTED:
        schedule.request_run("search")
    return jsonify({**answer, "status": book_request.status, "can_search": bool(settings.get("indexers"))})


@downloads_blueprint.delete("/api/wanted/<kind>/<int:item_id>")
@json_admin_required
def drop_wanted(kind, item_id):
    """Stop looking for a book or an issue, cancelling its download if there is one."""
    item = _wanted_item(kind, item_id)
    if kind != KIND_BOOK and item.status == DOWNLOADED:
        return jsonify({"error": "It's in the library already."}), 409
    try:
        pipeline.drop(item)
    except pipeline.ImportingError as e:
        return jsonify({"error": str(e)}), 409
    if kind == KIND_BOOK:
        db.session.delete(item)
    else:
        set_wanted(item, SKIPPED)
    db.session.commit()
    return jsonify({"ok": True})


# API: searching and grabbing for anything wanted


@downloads_blueprint.post("/api/wanted/<kind>/<int:item_id>/search")
@json_admin_required
def search_wanted_item(kind, item_id):
    """Grab the best release now."""
    item = _wanted_item(kind, item_id)
    if not settings.get("indexers"):
        return jsonify({"error": "Add an indexer in Settings first."}), 400
    try:
        result = pipeline.search_and_grab(kind, item)
    except clients.ClientError as e:
        return jsonify({"error": str(e)}), 502
    if result.download:
        return jsonify({"download": download_json(result.download), "status": item.status})
    if result.errors:
        return jsonify({"error": " ".join(result.errors)}), 502
    return jsonify({"found": False, "message": "Nothing yet. It'll be looked for again.", "releases": result.releases})


@downloads_blueprint.get("/api/wanted/<kind>/<int:item_id>/releases")
@json_admin_required
def wanted_releases(kind, item_id):
    """Every release for an item, to pick one by hand. The links stay on the
    server (they can carry indexer keys); grabbing names one by its token."""
    item = _wanted_item(kind, item_id)
    if not settings.get("indexers"):
        return jsonify({"error": "Add an indexer in Settings first."}), 400
    releases, errors = pipeline.find_releases(kind, item)
    token = secrets.token_urlsafe(12)
    cache.set(f"releases:{token}", {"kind": kind, "item_id": item.id, "releases": [vars(r) for r in releases]}, timeout=1800)
    return jsonify({"token": token, "releases": [r.public() for r in releases], "errors": errors})


@downloads_blueprint.post("/api/wanted/<kind>/<int:item_id>/grab")
@json_admin_required
def grab_wanted(kind, item_id):
    item = _wanted_item(kind, item_id)
    data = request.get_json(silent=True) or {}
    saved = cache.get(f"releases:{data.get('token')}")
    if not saved or saved["kind"] != kind or saved["item_id"] != item.id:
        return jsonify({"error": "These results have expired. Search again."}), 410
    try:
        release = indexers.Release(**saved["releases"][int(data.get("index", -1))])
    except (IndexError, ValueError, TypeError):
        return jsonify({"error": "No such release."}), 400
    try:
        download = pipeline.grab(kind, item, release)
    except clients.ClientError as e:
        return jsonify({"error": str(e)}), 502
    return jsonify({"download": download_json(download), "status": item.status})


# API: the queue and the worker


@downloads_blueprint.get("/api/downloads")
@json_admin_required
def activity():
    active = Download.query.filter(Download.status.in_(DL_ACTIVE)).order_by(Download.created_at.desc()).all()
    finished = Download.query.filter(~Download.status.in_(DL_ACTIVE)).order_by(Download.updated_at.desc()).limit(100).all()
    # Failures that still need you: the last try for something still wanted.
    latest = {}
    for d in Download.query.order_by(Download.created_at.desc()):
        latest.setdefault((d.kind, d.issue_id or d.book_request_id), d.id)
    attention = [d for d in finished if d.status == DL_FAILED and d.item is not None and d.item.status == WANTED and latest.get((d.kind, d.issue_id or d.book_request_id)) == d.id]
    worker = schedule.status()
    failed_jobs = [job for job in schedule.JOBS if worker.get(job) and not worker[job].get("ok", True)]
    wanted = BookRequest.query.filter_by(status=WANTED).order_by(BookRequest.created_at.desc()).limit(50).all()
    return jsonify({
        "active": [download_json(d) for d in active],
        "attention": [download_json(d) for d in attention],
        "wanted": [wanted_book_json(r) for r in wanted],
        "wanted_comics": [wanted_comic_json(*group) for group in comic_downloads.wanted_by_series()],
        "clients": list((worker.get("clients") or {}).values()),
        "paused": not worker.get("alive") or bool(failed_jobs),
    })


@downloads_blueprint.post("/api/jobs/<job>")
@json_admin_required
def run_job(job):
    if job not in schedule.JOBS:
        abort(404)
    schedule.request_run(job)
    return jsonify({"ok": True})


@downloads_blueprint.post("/api/downloads/<int:download_id>/cancel")
@json_admin_required
def cancel_download(download_id):
    download = db.session.get(Download, download_id) or abort(404)
    try:
        pipeline.cancel(download)
    except pipeline.ImportingError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify(download_json(download))


@downloads_blueprint.post("/api/downloads/<int:download_id>/retry")
@json_admin_required
def retry_download(download_id):
    """Block this release and look for another."""
    download = db.session.get(Download, download_id) or abort(404)
    if download.item is None:
        return jsonify({"error": "That isn't wanted any more."}), 404
    try:
        grabbed = pipeline.retry(download)
    except pipeline.ImportingError as e:
        return jsonify({"error": str(e)}), 409
    if grabbed is None:
        return jsonify({"found": False, "message": "Nothing else yet. It'll be looked for again."})
    return jsonify(download_json(grabbed))


@downloads_blueprint.delete("/api/downloads/<int:download_id>")
@json_admin_required
def forget_download(download_id):
    """Dismiss a finished or failed download (a failed release can then be
    downloaded again)."""
    download = db.session.get(Download, download_id) or abort(404)
    if download.status in DL_ACTIVE:
        return jsonify({"error": "Cancel it first."}), 409
    db.session.delete(download)
    db.session.commit()
    return jsonify({"ok": True})
