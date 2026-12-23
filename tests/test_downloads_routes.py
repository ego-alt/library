"""/api/get/search/books: Open Library results marked with what the library
already has, and asking for a book by its title."""

import pytest

from library.books import openlibrary
from library.books.models import BookRequest
from library.downloads.models import DOWNLOADED, WANTED, downloaded
from library.models import Book, _utcnow, db


@pytest.fixture
def ol(monkeypatch):
    """Open Library answers with whatever rows the test put on .results."""

    def search(query):
        return search.rows

    search.rows = []
    monkeypatch.setattr(openlibrary, "search", search)
    return search


def _row(title, author="Frank Herbert", key="/works/OL1W"):
    return {"ol_key": key, "title": title, "author": author, "year": None, "cover_url": None}


def _shelf(title, author="Frank Herbert", filename="dune.epub"):
    book = Book(title=title, author=author, filename=filename)
    db.session.add(book)
    db.session.commit()


def _search(admin_client, ol, rows):
    ol.rows = rows
    data = admin_client.get("/api/get/search/books", query_string={"q": rows[0]["title"]}).get_json()
    assert data["error"] is None
    return data["results"]


def test_an_edition_of_the_book_counts_as_having_it(admin_client, ol):
    _shelf("Pride and Prejudice (Penguin Classics)", "Jane Austen", "pride.epub")
    row = _search(admin_client, ol, [_row("Pride and Prejudice", "Jane Austen", "/works/OL8W")])[0]
    assert row["status"] == "have"
    assert row["href"] and "pride.epub" in row["href"]


def test_the_same_title_still_counts(admin_client, ol):
    _shelf("Dune")
    row = _search(admin_client, ol, [_row("Dune")])[0]
    assert row["status"] == "have"
    assert row["href"] and "dune.epub" in row["href"]


def test_a_chinese_book_counts(admin_client, ol):
    _shelf("三體", "劉慈欣", "santi.epub")
    assert _search(admin_client, ol, [_row("三體", "劉慈欣")])[0]["status"] == "have"


def test_a_sequel_on_the_shelf_is_not_the_book_asked_for(admin_client, ol):
    _shelf("Dune Messiah")
    row = _search(admin_client, ol, [_row("Dune")])[0]
    assert row["status"] is None
    assert row["href"] is None


def test_a_different_author_is_not_the_book(admin_client, ol):
    _shelf("Pride and Prejudice", "Jane Addams", "pride.epub")
    row = _search(admin_client, ol, [_row("Pride and Prejudice", "Jane Austen", "/works/OL8W")])[0]
    assert row["status"] is None
    assert row["href"] is None


def test_a_deleted_book_can_be_asked_for_again(admin_client, ol, comic_dir):
    asked = admin_client.post("/api/get/books", json=_row("Dune")).get_json()
    _shelf("Dune")
    request = db.session.get(BookRequest, asked["id"])
    downloaded(request)
    request.book = Book.query.one()
    db.session.commit()
    assert _search(admin_client, ol, [_row("Dune")])[0]["status"] == "have"
    assert admin_client.post("/api/get/books", json=_row("Dune")).get_json()["status"] == DOWNLOADED
    request.book.deleted_at = _utcnow()
    db.session.commit()
    assert _search(admin_client, ol, [_row("Dune")])[0]["status"] is None
    assert admin_client.post("/api/get/books", json=_row("Dune")).get_json()["status"] == WANTED
