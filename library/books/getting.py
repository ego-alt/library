"""Books in the shared download pipeline (downloads/pipeline.py): which
requests are wanted, what to search for, how a release is judged, and how a
finished download's EPUB joins the library."""

import os
import re

from flask import url_for

from ..downloads import pipeline
from ..downloads.models import (
    DOWNLOADED,
    KIND_BOOK,
    WANTED,
    Download,
    downloaded,
    file_removed,
    set_wanted,
)
from ..models import Book, db
from . import openlibrary
from .files import NotABookError, add_epub
from .models import BookRequest
from .titles import (
    STOPWORDS,
    author_surname,
    closest,
    main_title,
    mentions,
    mentions_title,
    same_author,
    same_title,
    words,
)

_AUDIO = re.compile(r"\b(audiobook|audio ?book|mp3|m4b|aac|flac|unabridged|narrated)\b|有[聲声][書书]")
_OTHER_FORMATS = re.compile(r"\b(pdf|mobi|azw3?|kfx|djvu|cbz|cbr)\b")
_COLLECTION = re.compile(r"\b(collection|omnibus|box ?set|boxed set|complete works|\d+ books)\b")


def score_release(release, request: BookRequest, opts: dict, blocked: set[str]) -> float | None:
    """How good a release is for a book, or None when it isn't that book (or
    isn't an EPUB). Sets release.note to why, for the manual search list."""
    if release.title in blocked:
        release.note = "Failed before"
        return None
    found = set(words(release.title))
    text = " ".join(words(release.title))
    if not mentions_title(release.title, request.title):
        release.note = "Another title"
        return None
    surname = author_surname(request.author)
    if surname and not mentions(release.title, surname):
        release.note = "No author name"
        return None
    if _AUDIO.search(text):
        release.note = "An audiobook"
        return None
    if _COLLECTION.search(text) and not _COLLECTION.search(" ".join(words(request.title))):
        release.note = "A collection"
        return None
    if "epub" not in found and _OTHER_FORMATS.search(text):
        release.note = "Not an EPUB"
        return None
    title = release.title.lower()
    rejected = next((w for w in opts["rejected_words"] if w and w.lower() in title), None)
    if rejected:
        release.note = f"Has “{rejected}”"
        return None
    max_size = int(opts.get("book_max_size_mb") or 0) * 1024 * 1024
    if max_size and release.size and release.size > max_size:
        release.note = "Too big"
        return None
    if release.protocol == "torrent" and release.seeders == 0:
        release.note = "No seeders"
        return None
    # Fewer extra words means a closer match ("Dune" over "Dune Messiah").
    extra = len(found - set(words(request.title)) - {surname} - STOPWORDS)
    score = 1.0 - min(extra, 20) / 100
    score += 0.2 if "epub" in found else 0
    score += 0.1 if "retail" in found else 0
    score += sum(0.1 for w in opts["preferred_words"] if w and w.lower() in title)
    if release.seeders:
        score += min(release.seeders, 50) / 1000
    release.note = ""
    return score


def _best_epub(paths: list[str], request: BookRequest | None) -> str | None:
    epubs = [p for p in paths if p.lower().endswith(".epub")]
    if not epubs:
        return None
    if request is not None:
        named = [p for p in epubs if mentions_title(os.path.basename(p), request.title)]
        if named:
            epubs = named
    return max(epubs, key=os.path.getsize)


def import_epub(path: str, request: BookRequest | None, keep: bool = False):
    """Add an EPUB to the library, as the requested book when there is one."""
    if request is None:
        return add_epub(path, keep_source=keep)
    book = add_epub(path, title=request.title, author=request.author, uploaded_by=request.requested_by, keep_source=keep)
    downloaded(request)
    request.book_id = book.id
    db.session.commit()
    return book


class BookKind:
    name = KIND_BOOK
    fk = "book_request_id"

    def wanted(self) -> list[BookRequest]:
        return BookRequest.query.filter_by(status=WANTED).order_by(BookRequest.created_at.desc()).all()

    def queries(self, request: BookRequest) -> list[str]:
        """Title and author, then the title alone."""
        title = main_title(request.title)
        surname = author_surname(request.author)
        return [f"{title} {surname}", title] if surname else [title]

    def score(self, release, request, opts, blocked):
        return score_release(release, request, opts, blocked)

    def import_files(self, download: Download, paths: list[str], keep: bool) -> None:
        path = _best_epub(paths, download.book_request)
        if path is None:
            other = next((os.path.splitext(p)[1] for p in paths if _OTHER_FORMATS.search(p.lower())), None)
            raise pipeline.ImportFilesError(f"The download has no EPUB in it{f' (only {other})' if other else ''}.")
        try:
            import_epub(path, download.book_request, keep)
        except NotABookError as e:
            raise pipeline.ImportFilesError(str(e)) from e

    def label(self, request: BookRequest) -> str:
        return request.label

    def link(self, request: BookRequest) -> str:
        if request.book is not None:
            return url_for("read_routes.read_book", filename=request.book.filename)
        return url_for("downloads.downloads_page") + "#wanted"


kind = BookKind()


def look_up(title: str, author: str) -> tuple[dict | None, list[dict]]:
    """A book on Open Library by its title and author: the one that's clearly it, or
    None, and everything found."""
    found = openlibrary.search(openlibrary.by_title(main_title(title)))
    pick = closest(found, title, author)
    if pick is None:
        try:
            more = openlibrary.search(f"{title} {author}".strip())
        except openlibrary.OpenLibraryError:
            more = []
        found = list({b["ol_key"]: b for b in found + more}.values())
        pick = closest(found, title, author)
    return pick, found


def on_shelf(request: BookRequest) -> Book | None:
    """The book a request became, unless it has been deleted since."""
    return request.book if request.book is not None and request.book.deleted_at is None else None


def mark_known(found: list[dict]) -> list[dict]:
    """Adds to each book found on Open Library its status (have, one of a request's,
    or None), request_id, and the library's own copy as `book`."""
    requests = {r.ol_key: r for r in BookRequest.query.filter(BookRequest.ol_key.in_([row["ol_key"] for row in found]))}
    shelf = Book.query.filter(Book.deleted_at.is_(None)).order_by(Book.id).all()
    for row in found:
        request = requests.get(row["ol_key"])
        same = [b for b in shelf if same_title(b.title, row["title"]) and same_author(b.author, row.get("author"))]
        book = (on_shelf(request) if request else None) or (same[0] if same else None)
        status = request.status if request and request.status != DOWNLOADED else None
        row.update(status="have" if book else status, request_id=request.id if request else None, book=book)
    return found


def request_book(found: dict, user_id: int | None, *, another: bool = False) -> tuple[BookRequest, bool]:
    """Ask for a book found on Open Library. Returns (request, new). One that already
    came is only asked for again if it has been deleted, or for `another` copy."""
    existing = BookRequest.query.filter_by(ol_key=found.get("ol_key")).first() if found.get("ol_key") else None
    if existing is not None:
        if existing.status == DOWNLOADED and (another or on_shelf(existing) is None):
            file_removed(existing)
        if set_wanted(existing, WANTED):
            db.session.commit()
        return existing, False
    request = BookRequest(ol_key=found.get("ol_key"), title=(found.get("title") or "").strip()[:300], author=(found.get("author") or "").strip()[:200] or None, year=found.get("year"), cover_url=found.get("cover_url"), requested_by=user_id)
    db.session.add(request)
    db.session.commit()
    return request, True
