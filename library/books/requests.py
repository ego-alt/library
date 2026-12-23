"""Asking for books: finding one on Open Library, telling whether it's here or
asked for already, and putting it on the wanted list."""

from contextlib import suppress
from dataclasses import dataclass

from ..downloads.models import DOWNLOADED, WANTED, file_removed, set_wanted
from ..models import Book, db
from . import openlibrary
from .models import BookRequest
from .titles import closest, main_title, same_author, same_title

HAVE = "have"


@dataclass(frozen=True)
class Standing:
    """What a book is to the library: your copy of it, your request for it, or neither."""

    copy: Book | None
    request: BookRequest | None

    @property
    def status(self) -> str | None:
        """HAVE, or what its request is up to."""
        if self.copy:
            return HAVE
        if self.request and self.request.status != DOWNLOADED:
            return self.request.status
        return None


def look_up(title: str, author: str) -> tuple[dict | None, list[dict]]:
    """A book on Open Library by its title and author: the one that's clearly it, or
    None, and everything found. Looks among titles first, then more widely."""
    found = openlibrary.search(openlibrary.by_title(main_title(title)))
    if pick := closest(found, title, author):
        return pick, found
    with suppress(openlibrary.OpenLibraryError):
        found = found + openlibrary.search(f"{title} {author}".strip())
    found = list({book["ol_key"]: book for book in found}.values())
    return closest(found, title, author), found


def standings(found: list[dict]) -> list[Standing]:
    """What each book found on Open Library is to the library, in the same order."""
    keys = [book["ol_key"] for book in found]
    requests = {r.ol_key: r for r in BookRequest.query.filter(BookRequest.ol_key.in_(keys))}
    shelf = Book.query.filter(Book.deleted_at.is_(None)).order_by(Book.id).all()

    def standing(book: dict) -> Standing:
        request = requests.get(book["ol_key"])
        copies = (b for b in shelf if same_title(b.title, book["title"]) and same_author(b.author, book.get("author")))
        return Standing(copy=(request and request.shelved_book) or next(copies, None), request=request)

    return [standing(book) for book in found]


def request_book(found: dict, user_id: int | None, *, another: bool = False) -> tuple[BookRequest, bool]:
    """Ask for a book found on Open Library. Returns (request, new). One that already
    came is only asked for again if it has been deleted, or for `another` copy."""
    ol_key = found.get("ol_key")
    existing = BookRequest.query.filter_by(ol_key=ol_key).first() if ol_key else None
    if existing:
        if existing.status == DOWNLOADED and (another or not existing.shelved_book):
            file_removed(existing)
        if set_wanted(existing, WANTED):
            db.session.commit()
        return existing, False
    request = BookRequest(
        ol_key=ol_key,
        title=(found.get("title") or "").strip()[:300],
        author=(found.get("author") or "").strip()[:200] or None,
        year=found.get("year"),
        cover_url=found.get("cover_url"),
        requested_by=user_id,
    )
    db.session.add(request)
    db.session.commit()
    return request, True
