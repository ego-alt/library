"""Tests for Flask CLI commands."""

import sqlite3

import pytest
from click.testing import CliRunner

from library import create_app
from library.choices import UserRoleChoice
from library.commands import backup_db_command, set_role_command
from library.models import Book, User, db


@pytest.fixture
def file_backed_app(tmp_path, monkeypatch):
    """An app with an on-disk SQLite DB so backup-db has something real to copy."""
    monkeypatch.setenv("LLM_API_KEY", "test")
    book_dir = tmp_path / "books"
    book_dir.mkdir()
    db_path = tmp_path / "library.db"
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_path}",
        "BOOK_DIR": str(book_dir),
    })
    with app.app_context():
        db.create_all()
        db.session.add(
            Book(
                title="X",
                author="Y",
                filename="x.epub",
                cover_path="OEBPS/cover.png",
                access_level="standard",
            )
        )
        db.session.commit()
    return app, str(db_path)


def test_backup_db_writes_a_usable_copy(file_backed_app, tmp_path):
    app, _ = file_backed_app
    dest = tmp_path / "backups"
    runner = CliRunner()
    with app.app_context():
        result = runner.invoke(backup_db_command, ["--to", str(dest)])
    assert result.exit_code == 0, result.output

    written = [p for p in dest.iterdir() if p.name.startswith("library-")]
    assert len(written) == 1
    # The backup should be a real SQLite DB carrying the row we inserted.
    with sqlite3.connect(written[0]) as conn:
        rows = conn.execute("SELECT title FROM books").fetchall()
    assert rows == [("X",)]


def test_backup_db_rotates_to_keep(file_backed_app, tmp_path):
    app, _ = file_backed_app
    dest = tmp_path / "backups"
    dest.mkdir()
    # Plant older fake backups so we can verify rotation without time-mocking.
    for ts in ("20240101-000000", "20240102-000000", "20240103-000000"):
        (dest / f"library-{ts}.db").write_bytes(b"fake")

    runner = CliRunner()
    with app.app_context():
        result = runner.invoke(backup_db_command, ["--to", str(dest), "--keep", "2"])
    assert result.exit_code == 0, result.output

    remaining = sorted(p.name for p in dest.iterdir() if p.name.startswith("library-"))
    assert len(remaining) == 2
    # The two newest survive: today's fresh backup plus the latest planted one.
    assert "library-20240103-000000.db" in remaining
    assert "library-20240101-000000.db" not in remaining
    assert "library-20240102-000000.db" not in remaining


def test_backup_db_refuses_in_memory_database(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test")
    book_dir = tmp_path / "books"
    book_dir.mkdir()
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "BOOK_DIR": str(book_dir),
    })
    runner = CliRunner()
    with app.app_context():
        result = runner.invoke(backup_db_command, ["--to", str(tmp_path / "backups")])
    assert result.exit_code != 0
    assert "in-memory" in result.output


def test_backup_db_ignores_unrelated_files_when_rotating(file_backed_app, tmp_path):
    """Files that don't match the library-*.db naming are left alone."""
    app, _ = file_backed_app
    dest = tmp_path / "backups"
    dest.mkdir()
    (dest / "README").write_text("hands off")
    (dest / "library-2024.db").write_bytes(b"non-matching name")

    runner = CliRunner()
    with app.app_context():
        result = runner.invoke(backup_db_command, ["--to", str(dest), "--keep", "1"])
    assert result.exit_code == 0, result.output

    assert (dest / "README").exists()
    assert (dest / "library-2024.db").exists()


def test_purge_trash_command_removes_expired_books(file_backed_app):
    from datetime import datetime, timedelta, timezone

    from library.commands import purge_trash_command

    app, _ = file_backed_app
    with app.app_context():
        book = Book.query.one()
        book.deleted_at = datetime.now(timezone.utc) - timedelta(days=45)
        db.session.commit()
    result = app.test_cli_runner().invoke(purge_trash_command)
    assert "Purged 1 book(s)" in result.output
    with app.app_context():
        assert Book.query.count() == 0


def test_import_books_takes_a_book_without_a_cover(file_backed_app, tmp_path):
    from library.commands import import_books_command
    from tests._epub_builder import build_epub3

    app, _ = file_backed_app
    (tmp_path / "books" / "plain.epub").write_bytes(build_epub3(title="No Cover", include_cover=False))
    app.test_cli_runner().invoke(import_books_command, ["--directory", str(tmp_path / "books")])
    with app.app_context():
        book = Book.query.filter_by(filename="plain.epub").one()
        assert book.title == "No Cover" and book.cover_path is None


def test_set_role_changes_an_existing_user(file_backed_app):
    app, _ = file_backed_app
    with app.app_context():
        user = User(username="reader", role=UserRoleChoice.STANDARD)
        user.set_password("p")
        db.session.add(user)
        db.session.commit()
        result = CliRunner().invoke(set_role_command, ["reader", "ADMIN"])
        assert result.exit_code == 0, result.output
        db.session.expire_all()
        assert User.query.filter_by(username="reader").one().role == UserRoleChoice.ADMIN
        missing = CliRunner().invoke(set_role_command, ["nobody", "admin"])
    assert missing.exit_code == 1 and "No user called nobody." in missing.output
