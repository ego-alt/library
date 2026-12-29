"""Settings, for admins (the gear on Downloads): where
to search and download (shared by books and comics), and how comics are
looked up and written. This is their JSON API."""

from flask import Blueprint, jsonify, request
from sqlalchemy import func

from .. import settings
from ..access import json_admin_required
from ..comics import providers
from ..comics.models import ComicSeries
from ..downloads import clients, indexers
from ..downloads.models import DL_DONE, Download
from ..models import db

settings_blueprint = Blueprint("settings", __name__)


def _merge_secret(new, old):
    return old if settings.is_masked(new) else new


def _saved_indexer(indexer, saved):
    """The saved indexer this one was, so its key survives a new name or address."""
    for keys in (("name", "url"), ("url",), ("name",)):
        for old in saved:
            if all(old.get(k) == indexer.get(k) for k in keys):
                return old
    return {}


def _tallies() -> dict:
    """What each service has brought: downloads found by each indexer and fetched
    by each client, once they've arrived, and series by provider."""
    def count(column, *where):
        return dict(db.session.query(column, func.count()).filter(column.isnot(None), *where).group_by(column).all())

    arrived = Download.status == DL_DONE
    return {
        "found": count(Download.indexer, arrived),
        "fetched": count(Download.client, arrived),
        "series": count(ComicSeries.provider),
    }


@settings_blueprint.get("/api/settings")
@json_admin_required
def get_settings():
    return jsonify(settings.for_browser() | {"tallies": _tallies()})


@settings_blueprint.put("/api/settings")
@json_admin_required
def put_settings():
    """Save settings. Masked secrets ("••••1234") mean "unchanged"."""
    data = request.get_json(silent=True) or {}
    current = settings.get_all()
    for key in settings.SECRETS:
        if key in data:
            data[key] = _merge_secret(data[key], current[key])
    if "indexers" in data:
        cleaned = []
        for indexer in data["indexers"]:
            if not (indexer.get("url") or "").strip():
                continue
            previous = _saved_indexer(indexer, current["indexers"])
            cleaned.append({
                "name": (indexer.get("name") or "").strip() or indexer["url"],
                "kind": "torznab" if indexer.get("kind") == "torznab" else "newznab",
                "url": indexer["url"].strip(),
                "api_key": _merge_secret(indexer.get("api_key", ""), previous.get("api_key", "")),
                "categories": (indexer.get("categories") or indexers.COMICS_CATEGORY).strip(),
                "book_categories": (indexer.get("book_categories") or indexers.BOOKS_CATEGORY).strip(),
                "enabled": bool(indexer.get("enabled", True)),
            })
        data["indexers"] = cleaned
    if "sabnzbd" in data:
        data["sabnzbd"]["api_key"] = _merge_secret(
            data["sabnzbd"].get("api_key", ""), current["sabnzbd"].get("api_key", "")
        )
    if "qbittorrent" in data:
        data["qbittorrent"]["password"] = _merge_secret(
            data["qbittorrent"].get("password", ""), current["qbittorrent"].get("password", "")
        )
    for key in ("preferred_words", "rejected_words"):
        if isinstance(data.get(key), str):
            data[key] = [w.strip() for w in data[key].split(",") if w.strip()]
    settings.set_many(data)
    return get_settings()


@settings_blueprint.post("/api/settings/test")
@json_admin_required
def test_settings():
    """Try a provider, indexer or client with the values on the form, saved
    or not, and pass on what it says about itself. Masked secrets ("••••1234") stand for the saved ones."""
    data = request.get_json(silent=True) or {}
    what, values = data.get("what"), data.get("values") or {}
    current, about = settings.get_all(), {}
    try:
        if what == "comicvine":
            providers.ComicVine(
                _merge_secret(values.get("comicvine_api_key", ""), current["comicvine_api_key"])
            ).search_series("batman")
        elif what == "metron":
            providers.Metron(
                values.get("metron_username", ""),
                _merge_secret(values.get("metron_password", ""), current["metron_password"]),
            ).search_series("batman")
        elif what == "indexer":
            indexer = dict(values)
            indexer["api_key"] = _merge_secret(
                values.get("api_key", ""), _saved_indexer(values, current["indexers"]).get("api_key", "")
            )
            about = indexers.check(indexer)
        elif what == "sabnzbd":
            about = clients.SABnzbd(
                {**values, "api_key": _merge_secret(values.get("api_key", ""), current["sabnzbd"].get("api_key", ""))}
            ).check()
        elif what == "qbittorrent":
            about = clients.QBittorrent(
                {
                    **values,
                    "password": _merge_secret(values.get("password", ""), current["qbittorrent"].get("password", "")),
                }
            ).check()
        else:
            return jsonify({"error": "Nothing to test here."}), 400
    except (providers.ProviderError, indexers.IndexerError, clients.ClientError) as e:
        return jsonify({"error": str(e).replace(" in Settings.", ".")}), 502   # you're in Settings
    return jsonify(about)
