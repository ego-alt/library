"""What several routes need: a book's covers, card and cached contents, and tags."""

from collections.abc import Callable
from typing import Any

from flask import current_app, make_response, request, url_for

from ..epub.structure import spine_chapter_sizes
from ..epub.style import book_style_subset
from ..extensions import cache
from ..images import COVER_STYLE
from ..models import Book, Bookmark, BookProgressChoice, Tag, book_tags, db
from ..utils import display_author

# A shelf's tabs, by reading status.
VIEW_ALL = "all"
VIEW_UNREAD = "unread"
VIEW_READING = "reading"
VIEW_FINISHED = "finished"
SHELF_VIEWS = (VIEW_ALL, VIEW_UNREAD, VIEW_READING, VIEW_FINISHED)


def requested_view(shelf: str) -> str | None:
    """?view=, else the tab this shelf was last on (rememberShelfView in ui.js
    keeps it in a cookie), else None."""
    view = request.args.get("view") or request.cookies.get(f"shelf_view_{shelf}")
    return view if view in SHELF_VIEWS else None


def book_status(book_id: int, user_id: int) -> str:
    """A user's reading status for a book: Unread, In Progress or Finished."""
    bookmark = Bookmark.find(book_id, user_id)
    return (bookmark.status if bookmark else BookProgressChoice.UNREAD).value


def cover_url(book: Book, width: int | None = None) -> str:
    """Versioned cover URL, optionally a `width`-px thumbnail. /cover is cached
    for a year, so the ?v= must change when the cover does, or browsers keep
    showing the old one."""
    params = {}
    if (mtime := book.mtime) is not None:
        params["v"] = f"{mtime}.{COVER_STYLE}"   # a new fallback drawing is a new cover too
    if width:
        params["w"] = width
    if not book.cover_path:
        params["drawn"] = 1   # one we draw (images.fallback_cover_svg), which night mode recolours
    return url_for("index_routes.cover", filename=book.filename, **params)


def book_card(book: Book) -> dict:
    """What a book's cover on the shelves needs."""
    return {
        "filename": book.filename,
        "title": book.title,
        "author": display_author(book.author),
        "cover": cover_url(book, width=400),
        "access_level": book.access_level,
    }


SANDBOX = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"


def versioned_response(data: bytes, mimetype: str, etag: str, *, public: bool = False):
    """A file from a book or comic, whose URL or ETag changes when it does, so browsers
    keep it for a year. Opened on its own, it runs in a sandbox, never as the app."""
    response = make_response(data)
    response.headers["Content-Type"] = mimetype
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = SANDBOX
    response.headers["Cache-Control"] = f"{'public' if public else 'private'}, max-age=31536000"
    response.set_etag(etag)
    return response


def _cached_for_version(name: str, book: Book, read: Callable[[str], Any], missing: Any) -> Any:
    """What `read` makes of a book's EPUB, cached until the file changes; `missing`
    without a file."""
    mtime = book.mtime
    if mtime is None:
        return missing
    key = f"{name}:{book.id}:{mtime}"
    value = cache.get(key)
    if value is None:
        value = read(book.path)
        cache.set(key, value, timeout=86400)
    return value


def chapter_sizes(book: Book) -> list[int]:
    """Per-chapter weights for whole-book progress (see utils.book_progress)."""

    def read(path: str) -> list[int]:
        try:
            return spine_chapter_sizes(path)
        except Exception as e:
            current_app.logger.warning(f"Could not read spine of {book.filename}: {e}")
            return []

    return _cached_for_version("chapter_sizes", book, read, missing=[])


def book_css(book: Book) -> str:
    """Structural styling for the reader (see epub.style.book_style_subset)."""
    return _cached_for_version("book_css", book, book_style_subset, missing="")


def clean_tag_names(names) -> list[str]:
    """Trimmed, non-empty tag names, each once whatever its case: a repeat would
    break the (book, tag, user) unique key."""
    cleaned = {}
    for name in names or []:
        if name := name.strip()[:50]:
            cleaned.setdefault(name.lower(), name)
    return list(cleaned.values())


def get_or_create_tag(name: str, user_id: int) -> Tag:
    """The user's tag of this name in any case (the exact one first), else a new one."""
    same = [t for t in Tag.query.filter_by(user_id=user_id).order_by(Tag.id) if t.name.lower() == name.lower()]
    tag = next((t for t in same if t.name == name), same[0] if same else None)
    if tag is None:
        tag = Tag(name=name, user_id=user_id)
        db.session.add(tag)
        db.session.flush()
    return tag


def attach_tag(book_id: int, tag_id: int, user_id: int):
    db.session.execute(
        book_tags.insert().values(book_id=book_id, tag_id=tag_id, user_id=user_id)
    )
