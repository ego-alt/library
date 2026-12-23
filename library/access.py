"""Who may do and see what: the checks routes share, and the books they leave."""

from functools import wraps

from flask import abort, jsonify
from flask_login import current_user

from .choices import AccessLevelChoice, UserRoleChoice
from .models import Book


def is_admin() -> bool:
    return current_user.is_authenticated and current_user.role == UserRoleChoice.ADMIN


def json_login_required(view):
    """Like @login_required, but returns 401 JSON instead of redirecting."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return jsonify({"error": "Sign in to do that."}), 401
        return view(*args, **kwargs)

    return wrapper


def json_admin_required(view):
    """Require an authenticated admin; respond with JSON 401/403 otherwise."""

    @json_login_required
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not is_admin():
            return jsonify({"error": "Only an admin can do that."}), 403
        return view(*args, **kwargs)

    return wrapper


def user_can_access_book(book: Book) -> bool:
    """Whether the current user may see, read and download a book. Standard ones
    are open to everyone; anything else is admin-only."""
    return book.access_level == AccessLevelChoice.STANDARD.value or is_admin()


def visible_books():
    """A query for the books on the shelves the current user may see: the same
    rule as user_can_access_book."""
    books = Book.on_shelves()
    return books if is_admin() else books.filter(Book.access_level == AccessLevelChoice.STANDARD.value)


def get_book_or_404(filename: str, include_deleted: bool = False) -> Book:
    """Resolve a book by filename or abort with a JSON 404. Books in the trash
    (soft-deleted) count as missing unless `include_deleted` is set."""
    books = Book.query if include_deleted else Book.on_shelves()
    return books.filter_by(filename=filename).first() or abort(404, description="Book not found")


def get_accessible_book_or_404(filename: str) -> Book:
    """``get_book_or_404`` for the current user: a book they may not access is
    reported as missing, so its existence doesn't leak either."""
    book = get_book_or_404(filename)
    if not user_can_access_book(book):
        abort(404, description="Book not found")
    return book


def get_readable_book(filename: str) -> Book:
    """``get_book_or_404`` for opening a book, which says so (403) when the current
    user may not."""
    book = get_book_or_404(filename)
    if not user_can_access_book(book):
        abort(403, description="Forbidden")
    return book
