from library.choices import BookProgressChoice
from library.models import Bookmark, Tag, db


def test_get_metadata_returns_book_fields(client, book):
    r = client.get(f"/book_metadata/{book.filename}")
    assert r.status_code == 200
    payload = r.get_json()
    assert payload["title"] == "Test Book"
    assert payload["author"] == "Test Author"
    assert payload["filename"] == book.filename
    assert payload["cover"].startswith(f"/cover/{book.filename}?v=")


def test_get_metadata_404_for_unknown_book(client):
    r = client.get("/book_metadata/missing.epub")
    assert r.status_code == 404


def test_post_metadata_requires_auth(client, book):
    r = client.post(f"/book_metadata/{book.filename}", json={"title": "x"})
    assert r.status_code == 401


def test_post_metadata_updates_fields(admin_client, book):
    r = admin_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": "Renamed", "author": "Other", "tags": []},
    )
    assert r.status_code == 200
    db.session.refresh(book)
    assert book.title == "Renamed"
    assert book.author == "Other"


def test_post_metadata_creates_user_tags(standard_client, book, standard_user):
    r = standard_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author, "tags": ["scifi", "favorite"]},
    )
    assert r.status_code == 200
    tags = Tag.query.filter_by(user_id=standard_user.id).all()
    assert {t.name for t in tags} == {"scifi", "favorite"}


def test_a_tag_given_twice_is_saved_once(standard_client, book):
    r = standard_client.post(f"/book_metadata/{book.filename}", json={"tags": ["scifi", " scifi ", "favorite"]})
    assert r.status_code == 200
    assert standard_client.get(f"/book_metadata/{book.filename}").get_json()["tags"] == ["scifi", "favorite"]


def test_saving_without_status_leaves_it_alone(standard_client, book, standard_user):
    standard_client.post(f"/book_metadata/{book.filename}", json={"status": "Finished"})
    standard_client.post(f"/book_metadata/{book.filename}", json={"tags": ["x"]})
    bookmark = Bookmark.query.filter_by(user_id=standard_user.id, book_id=book.id).one()
    assert bookmark.status == BookProgressChoice.FINISHED

def test_status_names_in_tags_are_plain_tags(standard_client, book):
    """Status has its own field; a tag that happens to say "Finished" is a tag."""
    standard_client.post(
        f"/book_metadata/{book.filename}", json={"tags": ["Finished", "scifi"]})
    payload = standard_client.get(f"/book_metadata/{book.filename}").get_json()
    assert payload["tags"] == ["Finished", "scifi"]
    assert payload["status"] == "Unread"

def test_status_field_sets_reading_status(standard_client, book):
    r = standard_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author, "tags": ["scifi"], "status": "Finished"},
    )
    assert r.status_code == 200
    payload = standard_client.get(f"/book_metadata/{book.filename}").get_json()
    assert payload["status"] == "Finished"
    assert payload["tags"] == ["scifi"]

    standard_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author, "tags": [], "status": "Unread"},
    )
    assert standard_client.get(f"/book_metadata/{book.filename}").get_json()["status"] == "Unread"


def test_unknown_status_is_rejected(standard_client, book):
    r = standard_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author, "status": "Abandoned"},
    )
    assert r.status_code == 400


def test_anonymous_metadata_omits_tags(client, book):
    r = client.get(f"/book_metadata/{book.filename}")
    assert r.get_json()["tags"] == []


# --- access_level (admin-only books) --------------------------------------------


def test_get_metadata_exposes_access_level(client, book):
    r = client.get(f"/book_metadata/{book.filename}")
    assert r.get_json()["access_level"] == "standard"


def test_admin_can_set_access_level_restricted(admin_client, book):
    r = admin_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author,
              "tags": [], "access_level": "restricted"},
    )
    assert r.status_code == 200
    db.session.refresh(book)
    assert book.access_level == "restricted"


def test_admin_can_clear_access_level_back_to_standard(admin_client, book):
    book.access_level = "restricted"
    db.session.commit()
    r = admin_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author,
              "tags": [], "access_level": "standard"},
    )
    assert r.status_code == 200
    db.session.refresh(book)
    assert book.access_level == "standard"


def test_standard_user_cannot_change_access_level(standard_client, book):
    r = standard_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author,
              "tags": [], "access_level": "restricted"},
    )
    assert r.status_code == 200  # the rest of the save still succeeds
    db.session.refresh(book)
    assert book.access_level == "standard"  # but access_level is untouched


def test_admin_invalid_access_level_is_ignored(admin_client, book):
    r = admin_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author,
              "tags": [], "access_level": "superuser"},
    )
    assert r.status_code == 200
    db.session.refresh(book)
    assert book.access_level == "standard"


# --- /tags (autocomplete suggestions) -------------------------------------------


def test_list_tags_requires_auth(client):
    r = client.get("/tags")
    assert r.status_code == 401


def test_list_tags_excludes_status_values(standard_client):
    """Reading status has its own control, so it isn't suggested as a tag."""
    r = standard_client.get("/tags")
    assert r.status_code == 200
    assert r.get_json() == []


def test_list_tags_returns_user_custom_tags_alphabetised(standard_client, book):
    standard_client.post(
        f"/book_metadata/{book.filename}",
        json={"title": book.title, "author": book.author,
              "tags": ["zeta", "alpha", "mike"]},
    )
    r = standard_client.get("/tags")
    payload = r.get_json()
    custom_only = [t for t in payload if t not in ("Unread", "In Progress", "Finished")]
    assert custom_only == ["alpha", "mike", "zeta"]


def test_list_tags_does_not_leak_other_users_tags(standard_client):
    from library.choices import UserRoleChoice
    from library.models import Tag, User

    # Seed another user's private tag directly. (Avoids juggling a second test
    # client, which trips Flask-Login's per-app-context caching of current_user
    # under the conftest's shared app context.)
    other = User(username="other", role=UserRoleChoice.STANDARD)
    other.set_password("pw")
    db.session.add(other)
    db.session.commit()
    db.session.add(Tag(name="other-private", user_id=other.id))
    db.session.commit()

    r = standard_client.get("/tags")
    assert "other-private" not in r.get_json()


def test_standard_user_cannot_rename_shared_fields(standard_client, book):
    """Title and author are shared; only admins change them. Tags and
    status still save for everyone."""
    r = standard_client.post(f"/book_metadata/{book.filename}", json={
        "title": "Hacked", "author": "Nobody", "tags": ["mine"],
        "status": "Finished",
    })
    assert r.status_code == 200
    payload = standard_client.get(f"/book_metadata/{book.filename}").get_json()
    assert payload["title"] == "Test Book"
    assert payload["author"] == "Test Author"
    assert payload["tags"] == ["mine"]
    assert payload["status"] == "Finished"


def test_admin_can_rename(admin_client, book):
    admin_client.post(f"/book_metadata/{book.filename}", json={
        "title": "  New Title ", "author": "New Author"})
    payload = admin_client.get(f"/book_metadata/{book.filename}").get_json()
    assert payload["title"] == "New Title"
    assert "genre" not in payload


def _second_book(book_dir, sample_epub_bytes, name="second.epub", access="standard"):
    from library.models import Book
    (book_dir / name).write_bytes(sample_epub_bytes)
    other = Book(title="Second", author="Someone", filename=name, cover_path="OEBPS/cover.png", access_level=access)
    db.session.add(other)
    db.session.commit()
    return other


def _tags(client, filename):
    return client.get(f"/book_metadata/{filename}").get_json()["tags"]


def test_bulk_adds_and_removes_tags_on_many_books(standard_client, book, book_dir, sample_epub_bytes):
    other = _second_book(book_dir, sample_epub_bytes)
    standard_client.post(f"/book_metadata/{book.filename}", json={"tags": ["Old", "Keep"]})
    r = standard_client.post("/api/books/bulk", json={
        "filenames": [book.filename, other.filename, "missing.epub"], "add_tags": ["Noir", "Keep"], "remove_tags": ["old"],
    })
    assert r.status_code == 200
    assert r.get_json() == {"updated": [book.filename, other.filename], "not_found": ["missing.epub"]}
    assert sorted(_tags(standard_client, book.filename)) == ["Keep", "Noir"], "added once, others kept, old gone"
    assert sorted(_tags(standard_client, other.filename)) == ["Keep", "Noir"]


def test_bulk_adds_a_tag_once_whatever_its_case(standard_client, book):
    standard_client.post("/api/books/bulk", json={"filenames": [book.filename], "add_tags": ["Noir", "noir"]})
    assert _tags(standard_client, book.filename) == ["Noir"]


def test_bulk_makes_no_tag_when_no_book_gets_it(standard_client, book):
    standard_client.post("/api/books/bulk", json={"filenames": ["missing.epub"], "add_tags": ["Ghost"]})
    standard_client.post("/api/books/bulk", json={"filenames": [book.filename], "add_tags": ["Ghost"], "remove_tags": ["ghost"]})
    assert standard_client.get("/tags").get_json() == []


def test_a_tag_you_have_is_reused_whatever_its_case(standard_client, book, book_dir, sample_epub_bytes):
    other = _second_book(book_dir, sample_epub_bytes)
    standard_client.post(f"/book_metadata/{book.filename}", json={"tags": ["Noir", "noir"]})
    standard_client.post("/api/books/bulk", json={"filenames": [other.filename], "add_tags": ["NOIR"]})
    assert _tags(standard_client, book.filename) == _tags(standard_client, other.filename) == ["Noir"]
    assert standard_client.get("/tags").get_json() == ["Noir"]


def test_bulk_sets_the_reading_status(standard_client, book, book_dir, sample_epub_bytes):
    other = _second_book(book_dir, sample_epub_bytes)
    r = standard_client.post("/api/books/bulk", json={"filenames": [book.filename, other.filename], "status": BookProgressChoice.FINISHED.value})
    assert r.status_code == 200
    assert {standard_client.get(f"/book_metadata/{f}").get_json()["status"] for f in (book.filename, other.filename)} == {BookProgressChoice.FINISHED.value}


def test_bulk_skips_books_you_cant_see_and_needs_something_to_do(standard_client, book, book_dir, sample_epub_bytes):
    hidden = _second_book(book_dir, sample_epub_bytes, "hidden.epub", access="restricted")
    r = standard_client.post("/api/books/bulk", json={"filenames": [hidden.filename], "add_tags": ["x"]})
    assert r.get_json() == {"updated": [], "not_found": ["hidden.epub"]}
    assert standard_client.post("/api/books/bulk", json={"filenames": [book.filename]}).status_code == 400
    assert standard_client.post("/api/books/bulk", json={"filenames": [book.filename], "status": "Nope"}).status_code == 400
