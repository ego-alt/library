import base64
import os
import re
import time
import uuid

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user

from ..access import json_login_required, visible_books
from ..books.files import NoContentsError, NotABookError, read_epub, shelving
from ..books.titles import same_author, same_title
from ..epub.cover import read_epub_cover
from ..images import fallback_cover_svg, image_mimetype
from ._helpers import attach_tag, book_card, clean_tag_names, get_or_create_tag

upload_blueprint = Blueprint("upload_routes", __name__)


# Uploads wait in BOOK_DIR/.incoming/<id>.epub until the uploader confirms
# them, so an abandoned upload never shows up as a stray EPUB in the library
# (and the client never names files on disk).
INCOMING_DIRNAME = ".incoming"
INCOMING_MAX_AGE = 24 * 60 * 60  # seconds; older unconfirmed uploads are swept
_UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def _incoming_dir() -> str:
    path = os.path.join(current_app.config["BOOK_DIR"], INCOMING_DIRNAME)
    os.makedirs(path, exist_ok=True)
    return path


def _incoming_path(upload_id: str) -> str | None:
    if not isinstance(upload_id, str) or not _UPLOAD_ID_RE.match(upload_id):
        return None
    return os.path.join(_incoming_dir(), f"{upload_id}.epub")


def _sweep_incoming():
    """Remove unconfirmed uploads older than INCOMING_MAX_AGE."""
    now = time.time()
    folder = _incoming_dir()
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) > INCOMING_MAX_AGE:
                os.remove(path)
        except OSError:
            pass


def _already_have(title: str, author: str) -> bool:
    """Whether the library already has this book, so the review panel can say
    so before a second copy goes in."""
    return any(
        same_title(book.title, title) and same_author(book.author, author)
        for book in visible_books()
    )


@upload_blueprint.route("/upload_book", methods=["POST"])
@json_login_required
def upload_book():
    """Stage an uploaded EPUB and return its metadata for the uploader to
    review. Nothing is added to the library until /upload_book_metadata."""
    if "file" not in request.files or request.files["file"].filename == "":
        return jsonify({"error": "Choose an EPUB file to add."}), 400
    file = request.files["file"]
    if not file.filename.lower().endswith(".epub"):
        return jsonify({"error": "Only .epub files can be added."}), 400

    _sweep_incoming()
    upload_id = uuid.uuid4().hex
    path = _incoming_path(upload_id)
    file.save(path)

    try:
        found = read_epub(path)
    except NotABookError as e:
        os.remove(path)
        if isinstance(e, NoContentsError):
            message = (
                "This book has no table of contents, so it can't be added. "
                "Re-exporting it from Calibre usually fixes this."
            )
        else:
            current_app.logger.error(f"Failed to process EPUB file: {e}")
            message = "Couldn't read this file. It may be damaged or not a real EPUB."
        return jsonify({"error": message}), 400

    title, author, cover_path = found["title"] or "", found["author"] or "", found["cover_path"]
    try:
        cover = read_epub_cover(path, cover_path)
    except Exception:
        cover, cover_path = fallback_cover_svg(title, author), None
    # Cover comes back as an inline data URL because no Book row exists yet
    # to serve via the cached /cover route.
    return jsonify({
        "upload_id": upload_id,
        "title": title,
        "author": author,
        "cover": f"data:{image_mimetype(cover, cover_path)};base64,{base64.b64encode(cover).decode('ascii')}",
        "cover_path": cover_path,
        "already_have": _already_have(title, author),
    })


@upload_blueprint.route("/upload_book/<upload_id>", methods=["DELETE"])
@json_login_required
def cancel_upload(upload_id):
    """The uploader closed the review panel: discard the staged file."""
    path = _incoming_path(upload_id)
    if path and os.path.exists(path):
        os.remove(path)
    return jsonify({"message": "Discarded"})


@upload_blueprint.route("/upload_book_metadata", methods=["POST"])
@json_login_required
def upload_book_metadata():
    """Confirm a staged upload: move it into the library under a filename
    generated from the (possibly edited) title and author, and create its row.
    Returns the new book in the same shape as /load_more items."""
    data = request.get_json() or {}
    path = _incoming_path(data.get("upload_id"))
    if not path or not os.path.exists(path):
        return jsonify(
            {"error": "This upload has expired. Choose the file again."}
        ), 400

    try:
        with shelving(
            path, title=data.get("title"), author=data.get("author"),
            cover_path=data.get("cover_path"), uploaded_by=current_user.id,
        ) as book:
            for name in clean_tag_names(data.get("tags")):
                tag = get_or_create_tag(name, current_user.id)
                attach_tag(book.id, tag.id, current_user.id)
    except Exception as e:
        current_app.logger.error(f"Failed to add book: {e}")
        return jsonify({"error": "Couldn't add the book to the library. Try again."}), 500

    return jsonify({"message": "Book added", "book": book_card(book)})
