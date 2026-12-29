"""Books you're reading: the library opens on them, and their covers show how
far in you are."""

from datetime import datetime, timedelta, timezone

from library.choices import BookProgressChoice
from library.models import Book, Bookmark, db
from tests._epub_builder import build_epub3


def _add_book(book_dir, filename, title, access_level="standard"):
    (book_dir / filename).write_bytes(build_epub3(title=title))
    book = Book(title=title, author="A. Author", filename=filename,
                access_level=access_level)
    db.session.add(book)
    db.session.commit()
    return book


def _bookmark(user, book, status, minutes_ago=0, chapter=0, position=0.0):
    db.session.add(Bookmark(
        user_id=user.id, book_id=book.id, status=status,
        chapter_index=chapter, position=position,
        last_read=datetime.now(timezone.utc) - timedelta(minutes=minutes_ago),
    ))
    db.session.commit()


def _view(html):
    return html.split('window.initialView = "')[1].split('"')[0]


def test_opens_on_reading_when_something_is_in_progress(
    standard_client, standard_user, book_dir
):
    older = _add_book(book_dir, "older.epub", "Older Book")
    newer = _add_book(book_dir, "newer.epub", "Newer Book")
    _add_book(book_dir, "unread.epub", "Unread Book")
    _bookmark(standard_user, older, BookProgressChoice.IN_PROGRESS, minutes_ago=60)
    _bookmark(standard_user, newer, BookProgressChoice.IN_PROGRESS, minutes_ago=1)

    html = standard_client.get("/").data.decode()
    assert _view(html) == "reading"
    assert html.index("Newer Book") < html.index("Older Book")
    assert "Unread Book" not in html


def test_opens_on_everything_otherwise(standard_client, standard_user, book_dir):
    done = _add_book(book_dir, "done.epub", "Finished Book")
    _bookmark(standard_user, done, BookProgressChoice.FINISHED)
    assert _view(standard_client.get("/").data.decode()) == "all"


def test_view_param_still_wins(standard_client, standard_user, book_dir):
    b = _add_book(book_dir, "b.epub", "Some Book")
    _bookmark(standard_user, b, BookProgressChoice.IN_PROGRESS)
    assert _view(standard_client.get("/?view=all").data.decode()) == "all"


def test_anonymous_opens_on_everything(client, book):
    assert _view(client.get("/").data.decode()) == "all"


def test_covers_carry_whole_book_progress_only_while_reading(
    standard_client, standard_user, book_dir
):
    reading = _add_book(book_dir, "p.epub", "Progress Book")
    done = _add_book(book_dir, "d.epub", "Done Book")
    # Halfway through the last of two equal-ish chapters → past halfway.
    _bookmark(
        standard_user, reading, BookProgressChoice.IN_PROGRESS, chapter=1, position=0.5
    )
    _bookmark(standard_user, done, BookProgressChoice.FINISHED, chapter=1, position=1.0)

    books = standard_client.get("/load_more/0?view=all").get_json()
    rows = {b["title"]: b for b in books}
    assert 0.5 < rows["Progress Book"]["progress"] < 1.0
    assert rows["Done Book"]["progress"] is None

    html = standard_client.get("/?view=all").data.decode()
    pct = int(rows["Progress Book"]["progress"] * 100)
    assert f"A. Author · {pct}%" in html


def test_reading_hides_trashed_and_restricted_books(
    standard_client, standard_user, book_dir
):
    trashed = _add_book(book_dir, "t.epub", "Trashed Book")
    trashed.deleted_at = datetime.now(timezone.utc)
    secret = _add_book(book_dir, "s.epub", "Secret Book", access_level="restricted")
    db.session.commit()
    _bookmark(standard_user, trashed, BookProgressChoice.IN_PROGRESS)
    _bookmark(standard_user, secret, BookProgressChoice.IN_PROGRESS)

    html = standard_client.get("/").data.decode()
    assert _view(html) == "all"   # nothing visible is in progress
    assert "Trashed Book" not in html
    assert "Secret Book" not in html


def test_the_shelf_opens_on_the_tab_you_were_last_on(standard_client, standard_user, book_dir):
    book = _add_book(book_dir, "r.epub", "Reading Book")
    _bookmark(standard_user, book, BookProgressChoice.IN_PROGRESS)
    assert _view(standard_client.get("/").data.decode()) == "reading"
    standard_client.set_cookie("shelf_view_books", "finished")
    assert _view(standard_client.get("/").data.decode()) == "finished"
    standard_client.set_cookie("shelf_view_books", "nonsense")
    assert _view(standard_client.get("/").data.decode()) == "reading"


def test_books_carry_when_you_last_read_them_and_filter_by_it(standard_client, standard_user, book_dir):
    """"What did I read in 2026": the finished view, a year's range, and its count."""
    this_year = _add_book(book_dir, "a.epub", "This Year")
    last_year = _add_book(book_dir, "b.epub", "Last Year")
    _add_book(book_dir, "c.epub", "Never Opened")
    for book, when in (
        (this_year, datetime(2026, 3, 1, 12, tzinfo=timezone.utc)),
        (last_year, datetime(2025, 12, 31, 23, tzinfo=timezone.utc)),
    ):
        db.session.add(
            Bookmark(user_id=standard_user.id, book_id=book.id, status=BookProgressChoice.FINISHED, last_read=when)
        )
    db.session.commit()
    r = standard_client.get("/load_more/0?view=finished&read_from=2026-01-01&read_to=2026-12-31")
    assert [(b["title"], b["last_read"]) for b in r.get_json()] == [("This Year", "2026-03-01T12:00:00+00:00")]
    assert r.headers["X-Total-Count"] == "1"
    every = {b["title"]: b["last_read"] for b in standard_client.get("/load_more/0?view=all").get_json()}
    assert every["Never Opened"] is None and every["Last Year"].startswith("2025-12-31")
    assert standard_client.get("/load_more/0?read_from=last year").status_code == 400


def test_books_filter_by_one_exact_tag_and_read_dates_in_a_time_zone(standard_client, standard_user, book_dir):
    noir = _add_book(book_dir, "n.epub", "The Big Sleep")
    titled = _add_book(book_dir, "t.epub", "Noir Tales")
    standard_client.post(f"/book_metadata/{noir.filename}", json={"tags": ["Noir"]})
    standard_client.post(f"/book_metadata/{titled.filename}", json={"tags": ["Noirish"]})
    assert [b["title"] for b in standard_client.get("/load_more/0?tag=noir").get_json()] == ["The Big Sleep"]
    assert len(standard_client.get("/load_more/0?q=noir").get_json()) == 2, "the search box still matches words"
    # 23:30 UTC on 31 Dec is already 1 Jan in Hong Kong.
    db.session.add(Bookmark(user_id=standard_user.id, book_id=noir.id, status=BookProgressChoice.FINISHED,
                            last_read=datetime(2025, 12, 31, 23, 30, tzinfo=timezone.utc)))
    db.session.commit()
    in_2026 = "/load_more/0?view=finished&read_from=2026-01-01&read_to=2026-12-31"
    assert standard_client.get(in_2026).get_json() == []
    assert [b["title"] for b in standard_client.get(in_2026 + "&tz=Asia/Hong_Kong").get_json()] == ["The Big Sleep"]
    assert standard_client.get(in_2026 + "&tz=Mars/Base").status_code == 400


def test_books_carry_when_they_were_added_and_filter_by_it(client, standard_client, book_dir):
    for name, when in (("Old", datetime(2026, 12, 15, 12, tzinfo=timezone.utc)),
                       ("Late", datetime(2026, 12, 15, 23, 30, tzinfo=timezone.utc)),
                       ("New", datetime(2026, 12, 22, 9, tzinfo=timezone.utc))):
        _add_book(book_dir, f"{name}.epub", name).created_at = when
    db.session.commit()
    r = standard_client.get("/load_more/0?added_from=2026-12-16")
    assert [(b["title"], b["added"]) for b in r.get_json()] == [("New", "2026-12-22T09:00:00+00:00")]
    assert r.headers["X-Total-Count"] == "1"
    titles = lambda q: [b["title"] for b in client.get(f"/load_more/0?{q}").get_json()]  # noqa: E731
    assert titles("added_from=2026-12-16&tz=Asia/Hong_Kong") == ["New", "Late"]
    assert titles("added_to=2026-12-15") == ["Late", "Old"]
    assert client.get("/load_more/0?added_from=last week").status_code == 400


def test_dates_at_the_edge_of_the_calendar_bound_nothing(standard_client, standard_user, book_dir):
    book = _add_book(book_dir, "a.epub", "Read")
    db.session.add(Bookmark(user_id=standard_user.id, book_id=book.id, status=BookProgressChoice.FINISHED,
                            last_read=datetime(2026, 3, 1, tzinfo=timezone.utc)))
    db.session.commit()
    for tz in ("UTC", "Asia/Hong_Kong", "America/New_York"):
        for last in ("9999-12-30", "9999-12-31"):
            r = standard_client.get(f"/load_more/0?view=finished&read_from=0001-01-01&read_to={last}&tz={tz}")
            assert [b["title"] for b in r.get_json()] == ["Read"]
