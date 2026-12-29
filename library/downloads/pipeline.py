"""Finding wanted things on the indexers, grabbing the best release, and
following the download until its file is in the library: the same for books
and comics.

What differs by kind lives in a handler (comics/downloads.py, books/getting.py)
registered here, which says:
  wanted()                 what's wanted and out, newest first
  queries(item)            what to ask the indexers for
  score(release, item, opts, blocked)
                           how well a release fits (None when it doesn't,
                           with release.note saying why)
  import_files(download, paths, keep)
                           put a finished download's files in the library,
                           raising ImportFilesError when it can't
  label(item), link(item)  for the Downloads page
and `fk`, the Download column that points at its items.
"""

import logging
import os
import shutil
from dataclasses import dataclass

from .. import settings
from ..models import _utcnow, db
from . import clients, indexers
from .models import (
    DL_ACTIVE,
    DL_BLOCKED,
    DL_CANCELLED,
    DL_DONE,
    DL_DOWNLOADING,
    DL_FAILED,
    DL_IMPORTING,
    DOWNLOADED,
    WANTED,
    Download,
    set_wanted,
    snatched,
    unsnatched,
)

logger = logging.getLogger(__name__)

_handlers: dict = {}


class ImportFilesError(Exception):
    pass


def register(handler) -> None:
    _handlers[handler.name] = handler


def handler(kind: str):
    return _handlers[kind]


def handlers() -> list:
    return list(_handlers.values())


def find_releases(kind: str, item, cache: dict | None = None) -> tuple[list[indexers.Release], list[str]]:
    """Every release the indexers have for an item, best first, with the ones
    that don't fit at the end. Also returns indexer errors.

    Each indexer is asked the kind's queries in turn (the broadest first, so
    one search covers many comic issues; `cache` shares it across a run),
    stopping at the first that finds something that fits."""
    kind_handler = handler(kind)
    opts = settings.get_all()
    cache = cache if cache is not None else {}
    blocked = {
        d.title for d in Download.query.filter(Download.status.in_(DL_BLOCKED)).filter_by(**{kind_handler.fk: item.id})
    }
    found, errors = [], []
    for indexer in opts["indexers"]:
        if not indexer.get("enabled", True) or not indexer.get("url"):
            continue
        if not clients.can_download("torrent" if indexer.get("kind") == "torznab" else "usenet"):
            continue
        for query in kind_handler.queries(item):
            key = (indexer.get("name"), indexer.get("url"), kind, query)
            if key not in cache:
                try:
                    cache[key] = indexers.search(indexer, query, kind)
                except indexers.IndexerError as e:
                    cache[key] = []
                    errors.append(str(e))
            results = [indexers.Release(**vars(r)) for r in cache[key]]
            for release in results:
                score = kind_handler.score(release, item, opts, blocked)
                release.score = score if score is not None else -1
            found.extend(results)
            if any(r.score >= 0 for r in results):
                break
    unique = {}
    for release in found:
        if release.title not in unique or release.score > unique[release.title].score:
            unique[release.title] = release
    return sorted(unique.values(), key=lambda r: r.score, reverse=True), errors


def grab(kind: str, item, release: indexers.Release) -> Download:
    """Send a release to its download client."""
    download = Download(
        kind=kind,
        title=release.title,
        indexer=release.indexer,
        protocol=release.protocol,
        url=release.url,
        size=release.size,
        **{handler(kind).fk: item.id},
    )
    db.session.add(download)
    db.session.flush()
    try:
        client = clients.client_for(release.protocol)
        download.client = client.name
        download.client_ref = client.add(release.url, release.title, download.id, release.protocol, kind)
    except clients.ClientError as e:
        download.status = DL_FAILED
        download.error = str(e)
        db.session.commit()
        raise
    download.status = DL_DOWNLOADING
    snatched(item)
    db.session.commit()
    return download


@dataclass(frozen=True)
class SearchResult:
    """What looking for an item came to: a download, started by this search or
    meanwhile by another, or none of the releases found."""

    releases: int
    errors: list[str]
    download: Download | None = None
    ours: bool = False


def _grabbed_meanwhile(item, status: str) -> Download | None:
    """The download another search started for the item while this one was
    asking the indexers. `status` is the item's from before."""
    db.session.refresh(item)
    if item.status == status:
        return None
    return next((d for d in sorted(item.downloads, key=lambda d: d.id, reverse=True) if d.status in DL_ACTIVE), None)


def search_and_grab(kind: str, item, cache: dict | None = None) -> SearchResult:
    """Look for an item and grab the best release that fits. ClientError when the
    download client won't take it (the failed grab stays in the history)."""
    status = item.status
    releases, errors = find_releases(kind, item, cache)
    item.searched_at = _utcnow()
    db.session.commit()
    if download := _grabbed_meanwhile(item, status):
        return SearchResult(len(releases), errors, download)
    best = next((r for r in releases if r.score >= 0), None)
    if best is None:
        return SearchResult(len(releases), errors)
    return SearchResult(len(releases), errors, grab(kind, item, best), ours=True)


def search_item(kind: str, item, cache: dict | None = None, *, raise_client_errors: bool = False) -> Download | None:
    """The download this search started, if any. A download client that can't take
    it is logged, or raised with raise_client_errors."""
    try:
        result = search_and_grab(kind, item, cache)
    except clients.ClientError as e:
        if raise_client_errors:
            raise
        logger.warning("Couldn't grab %s: %s", handler(kind).label(item), e)
        return None
    return result.download if result.ours else None


def search_wanted(limit: int = 50) -> int:
    """Search for everything wanted, the longest-waiting first (`limit` of
    each kind per run, so a long list is worked through over several runs).
    Returns how many were grabbed."""
    if not settings.get("indexers"):
        return 0
    grabbed = 0
    for kind_handler in handlers():
        cache = {}
        waiting = sorted(kind_handler.wanted(), key=lambda i: (i.searched_at is not None, i.searched_at or 0))
        for item in waiting[:limit]:
            if search_item(kind_handler.name, item, cache):
                grabbed += 1
    return grabbed


def _finished(download: Download) -> None:
    download.status = DL_DONE
    download.progress = 1.0


def fail(download: Download, error: str, status: str = DL_FAILED) -> None:
    download.status = status
    download.error = error
    if download.item is not None:
        unsnatched(download.item)
    db.session.commit()


def _files_in(path: str) -> list[str]:
    if os.path.isfile(path):
        return [path]
    found = []
    for root, _dirs, names in os.walk(path):
        found.extend(os.path.join(root, name) for name in names if not name.startswith("."))
    return sorted(found)


def finish(download: Download, path: str | None) -> None:
    """Import a finished download's files into the library."""
    download.status = DL_IMPORTING
    download.path = path
    db.session.commit()
    if not path or not os.path.exists(path):
        fail(
            download,
            f"The client says it's done, but {path or 'its folder'} isn't visible here. "
            "Check where finished downloads are, in Settings.",
        )
        return
    # A torrent keeps seeding from its files, so they're copied, not moved.
    keep = download.protocol == "torrent"
    try:
        handler(download.kind).import_files(download, _files_in(path), keep)
    except ImportFilesError as e:
        fail(download, str(e))
        return
    except Exception as e:
        logger.exception("Importing %s failed", path)
        db.session.rollback()
        fail(download, f"Couldn't import it: {e}")
        return
    if not keep and os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    _finished(download)
    db.session.commit()


# Download clients that didn't answer at the last check: {name: message}.
# The Downloads page says so once, rather than under every download.
client_problems: dict[str, str] = {}

def check_downloads() -> int:
    """Ask the clients about active downloads; import finished ones. Returns
    how many are still active."""
    client_problems.clear()
    for download in Download.query.filter(Download.status.in_(DL_ACTIVE)).all():
        # Only this worker imports, one download at a time, so one still
        # importing was cut off by a restart. If its file made it in, it's
        # done; otherwise it's imported again (which replaces what's there).
        if download.status == DL_IMPORTING and download.item is not None and download.item.status == DOWNLOADED:
            _finished(download)
            db.session.commit()
            continue
        try:
            state = clients.client_for(download.protocol, download.client).state(download.client_ref)
        except clients.ClientError as e:
            client_problems[download.client or download.protocol or "client"] = str(e)
            continue
        if state.state == "downloading":
            download.progress = state.progress
            download.error = None
            db.session.commit()
        elif state.state == "done":
            finish(download, state.path)
        else:
            fail(download, state.error or "The download failed.")
    return active_count()


def active_count() -> int:
    return Download.query.filter(Download.status.in_(DL_ACTIVE)).count()


def mark_imported(kind: str, item_ids: list[int]) -> None:
    """Downloads whose item arrived another way (added by hand) are done."""
    if not item_ids:
        return
    column = getattr(Download, handler(kind).fk)
    for download in Download.query.filter(column.in_(item_ids), Download.status.in_(DL_ACTIVE)):
        _finished(download)
    db.session.commit()


TOO_LATE = "It's being added to the library. Too late to cancel."


class ImportingError(Exception):
    """A download can't be cancelled: it's already being imported."""


def cancel(download: Download) -> None:
    if download.status == DL_IMPORTING:
        raise ImportingError(TOO_LATE)
    try:
        clients.client_for(download.protocol, download.client).remove(download.client_ref)
    except clients.ClientError:
        pass
    fail(download, "Cancelled.", DL_CANCELLED)


def drop(item) -> None:
    """Stop looking for an item, cancelling what's downloading for it. Its tries are
    forgotten, so asking for it again starts afresh."""
    if any(d.status == DL_IMPORTING for d in item.downloads):
        raise ImportingError(TOO_LATE)
    for download in list(item.downloads):
        if download.status in DL_ACTIVE:
            cancel(download)
        db.session.delete(download)


def retry(download: Download) -> Download | None:
    """Block this release and grab the next best, if any."""
    if download.status in DL_ACTIVE:
        cancel(download)
    item = download.item
    if item is None:
        return None
    set_wanted(item, WANTED)
    db.session.commit()
    return search_item(download.kind, item)
