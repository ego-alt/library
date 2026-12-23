import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone

from flask import current_app
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator
from werkzeug.security import check_password_hash, generate_password_hash

from .choices import BookProgressChoice, UserRoleChoice


def _utcnow():
    return datetime.now(timezone.utc)


db = SQLAlchemy()


@contextmanager
def commit_or_rollback():
    """Commit on success, roll back and re-raise on failure."""
    try:
        yield
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


class UtcDateTime(TypeDecorator):
    """A moment stored as naive UTC (SQLite keeps no zone) and always read back
    as aware UTC, so code never mixes the two and isoformat() ends in +00:00,
    which browsers read correctly (a time without a zone they read as local).
    Every timestamp column uses it (tests/test_timestamps.py)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("UtcDateTime needs an aware datetime, not a naive one")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

# Junction table for book tags
book_tags = db.Table(
    "book_tags",
    db.Column(
        "book_id",
        db.Integer,
        db.ForeignKey("books.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    db.Column(
        "tag_id",
        db.Integer,
        db.ForeignKey("tags.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    db.Column(
        "user_id",
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(128))
    role = db.Column(
        db.Enum(UserRoleChoice), nullable=False, default=UserRoleChoice.STANDARD
    )
    created_at = db.Column(UtcDateTime, nullable=False, default=_utcnow)

    # Add these methods
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

    # Relationships
    bookmarks = db.relationship(
        "Bookmark", back_populates="user", cascade="all, delete-orphan"
    )
    uploaded_books = db.relationship("Book", back_populates="uploaded_by_user")
    tags = db.relationship("Tag", back_populates="user", cascade="all, delete-orphan")


class Book(db.Model):
    __tablename__ = "books"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    author = db.Column(db.String(200), nullable=False)
    filename = db.Column(db.String(255), unique=True, nullable=False)
    cover_path = db.Column(db.String(255))  # Path to stored cover image
    access_level = db.Column(db.String(20), nullable=False, default="standard")
    created_at = db.Column(UtcDateTime, nullable=False, default=_utcnow)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    # Soft delete: set when a book is deleted, cleared by undo. Rows (and their
    # EPUBs) older than TRASH_RETENTION_DAYS are purged for good.
    deleted_at = db.Column(UtcDateTime, nullable=True, index=True)

    # Relationships
    tags = db.relationship(
        "Tag", secondary=book_tags, backref=db.backref("books", lazy="dynamic")
    )
    bookmarks = db.relationship(
        "Bookmark", back_populates="book", cascade="all, delete-orphan"
    )
    uploaded_by_user = db.relationship("User", back_populates="uploaded_books")

    @classmethod
    def on_shelves(cls):
        """A query for the books that aren't in the trash."""
        return cls.query.filter(cls.deleted_at.is_(None))

    @property
    def path(self) -> str:
        """Where its EPUB is on disk."""
        return os.path.join(current_app.config["BOOK_DIR"], self.filename)

    @property
    def mtime(self) -> int | None:
        """When its EPUB last changed, or None if the file is missing. A new cover
        rewrites the file, so this versions URLs and caches made from it."""
        try:
            return int(os.path.getmtime(self.path))
        except OSError:
            return None


class Tag(db.Model):
    __tablename__ = "tags"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(UtcDateTime, nullable=False, default=_utcnow)

    # Add user relationship
    user = db.relationship("User", back_populates="tags")

    # Make name unique per user
    __table_args__ = (
        db.UniqueConstraint("user_id", "name", name="unique_tag_per_user"),
        db.Index("idx_user_tag", "user_id", "name"),
    )


class Bookmark(db.Model):
    __tablename__ = "bookmarks"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    book_id = db.Column(db.Integer, db.ForeignKey("books.id"), nullable=False)
    chapter_index = db.Column(db.Integer, default=0)
    position = db.Column(db.Float, default=0)  # Percentage through chapter

    last_read = db.Column(UtcDateTime, nullable=False, default=_utcnow)
    status = db.Column(
        db.Enum(BookProgressChoice),
        nullable=False,
        default=BookProgressChoice.UNREAD,
    )

    # Relationships
    user = db.relationship("User", back_populates="bookmarks")
    book = db.relationship("Book", back_populates="bookmarks")

    @classmethod
    def find(cls, book_id: int, user_id: int) -> "Bookmark | None":
        return cls.query.filter_by(book_id=book_id, user_id=user_id).first()

    @classmethod
    def find_or_add(cls, book_id: int, user_id: int) -> "Bookmark":
        bookmark = cls.find(book_id, user_id)
        if bookmark is None:
            bookmark = cls(book_id=book_id, user_id=user_id)
            db.session.add(bookmark)
        return bookmark

    # Ensure each user can only have one bookmark per book
    __table_args__ = (
        db.UniqueConstraint("user_id", "book_id", name="unique_user_book_bookmark"),
        db.Index("idx_user_book", "user_id", "book_id"),
    )


class Setting(db.Model):
    """One JSON value per key; see settings.py for the keys and defaults."""

    __tablename__ = "settings"

    key = db.Column(db.String(50), primary_key=True)
    value = db.Column(db.Text, nullable=False)

    @property
    def data(self):
        return json.loads(self.value)
