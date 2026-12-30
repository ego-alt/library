"""EPUBs on their way into the library and out of it: a unique file name in
BOOK_DIR, a Book row, the cover found inside the file, and the trash."""

import os
import re
import shutil
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

from ebooklib import epub
from flask import current_app

from ..choices import AccessLevelChoice
from ..epub.cover import get_epub_cover_path
from ..epub.package import extract_metadata
from ..epub.structure import get_epub_structure
from ..models import Book, _utcnow, book_tags, commit_or_rollback, db
from ..utils import unpacks_too_big


class NotABookError(Exception):
    """The reader couldn't open it; says why."""


class NoContentsError(NotABookError):
    """An EPUB without a table of contents."""


def _slugify(value: str) -> str:
    value = re.sub(r"[.,'\"]", "", value)
    value = re.sub(r"\s+", "_", value)
    # Strip anything that's not a safe filename char.
    value = re.sub(r"[^A-Za-z0-9_\-]", "", value)
    return value or "untitled"


def generate_filename(title: str, author: str, book_dir: str) -> str:
    """Build a unique <title>__<author>.epub filename, avoiding collisions on disk."""
    base = f"{_slugify(title)}__{_slugify(author)}"
    candidate = f"{base}.epub"
    i = 2
    while os.path.exists(os.path.join(book_dir, candidate)):
        candidate = f"{base}_{i}.epub"
        i += 1
    return candidate


def has_toc(path: str, epub_book=None) -> bool:
    """EPUB 3 books carry a nav document, EPUB 2 an NCX; the reader needs one."""
    if epub_book is not None and epub_book.get_items_of_type(epub.EpubNav):
        return True
    try:
        return bool(get_epub_structure(path)["toc"])
    except Exception:
        return False


def read_epub(path: str, *, needs_toc: bool = True) -> dict:
    """Title, author and cover path from an EPUB, None where it has none;
    NotABookError if the reader can't open it."""
    try:
        with zipfile.ZipFile(path) as z:
            too_big = unpacks_too_big(z)
    except (zipfile.BadZipFile, OSError) as e:
        raise NotABookError("It isn't a readable EPUB.") from e
    if too_big:
        raise NotABookError("It unpacks to more than 2 GB.")
    try:
        epub_book = epub.read_epub(path, options={"ignore_ncx": True})
    except Exception as e:
        raise NotABookError("It isn't a readable EPUB.") from e
    if needs_toc and not has_toc(path, epub_book):
        raise NoContentsError("It has no table of contents, so the reader can't open it.")
    metadata = extract_metadata(epub_book) or {}
    try:
        cover_path = get_epub_cover_path(path)
    except Exception:
        cover_path = None
    return {"title": metadata.get("title"), "author": metadata.get("author"), "cover_path": cover_path}


@contextmanager
def shelving(
    src: str,
    *,
    title: str | None,
    author: str | None,
    cover_path: str | None,
    uploaded_by: int | None,
    keep_source: bool = False,
) -> Iterator[Book]:
    """Copy (keep_source) or move an EPUB into the library and yield its new row, for
    anything to be saved along with it. If that fails, the file goes back."""
    title = (title or "").strip()[:200] or "Untitled"
    author = (author or "").strip()[:200] or "Unknown author"
    book_dir = current_app.config["BOOK_DIR"]
    os.makedirs(book_dir, exist_ok=True)
    filename = generate_filename(title, author, book_dir)
    dest = os.path.join(book_dir, filename)
    if keep_source:
        shutil.copy2(src, dest)
    else:
        shutil.move(src, dest)
    try:
        with commit_or_rollback():
            book = Book(
                title=title,
                author=author,
                filename=filename,
                cover_path=cover_path,
                access_level=AccessLevelChoice.STANDARD.value,
                uploaded_by=uploaded_by,
            )
            db.session.add(book)
            db.session.flush()
            yield book
    except Exception:
        if keep_source:
            os.remove(dest)
        else:
            shutil.move(dest, src)
        raise


def add_epub(
    src: str,
    *,
    title: str | None = None,
    author: str | None = None,
    uploaded_by: int | None = None,
    keep_source: bool = False,
) -> Book:
    """Put an EPUB in the library. The title and author default to the file's own."""
    found = read_epub(src)
    with shelving(
        src,
        title=title or found["title"],
        author=author or found["author"],
        cover_path=found["cover_path"],
        uploaded_by=uploaded_by,
        keep_source=keep_source,
    ) as book:
        return book


def purge_trash(retention_days: int | None = None) -> int:
    """Remove for good the books that have been in the trash longer than the
    retention window: row, tags and EPUB. Returns how many."""
    if retention_days is None:
        retention_days = current_app.config.get("TRASH_RETENTION_DAYS", 30)
    cutoff = _utcnow() - timedelta(days=retention_days)
    expired = Book.query.filter(Book.deleted_at.isnot(None), Book.deleted_at < cutoff).all()
    for book in expired:
        path = book.path
        with commit_or_rollback():
            # Older databases have no ON DELETE CASCADE on book_tags.
            db.session.execute(book_tags.delete().where(book_tags.c.book_id == book.id))
            db.session.delete(book)
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as e:
            current_app.logger.warning(f"Purged DB row but failed to unlink {path}: {e}")
    return len(expired)
