import itertools
import json
import logging
import mimetypes
import os
import zipfile

import llm_caller
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    jsonify,
    make_response,
    render_template,
    request,
    stream_with_context,
    url_for,
)
from flask_login import current_user

from ..models import Bookmark, BookProgressChoice, _utcnow, db
from ..utils import (
    display_author,
    get_epub_structure,
    process_chapter_content,
    rotate_list,
)
from ._helpers import (
    book_css,
    book_mtime,
    book_status,
    commit_or_rollback,
    get_accessible_book_or_404,
    get_book_or_404,
    json_login_required,
    user_can_access_book,
)

read_blueprint = Blueprint("read_routes", __name__)

# Fraction of the opening section you must scroll past for a book to count as
# started.
STARTED_POSITION = 0.02

@read_blueprint.route("/read/<filename>")
def read_book(filename):
    """Render the in-browser epub reader."""
    book = get_book_or_404(filename)
    if not user_can_access_book(book):
        abort(403, description="Forbidden")
    # So the reader doesn't offer to mark a finished book finished again.
    finished = current_user.is_authenticated and book_status(book.id, current_user.id) == BookProgressChoice.FINISHED.value
    # The version keys the browser's offline copy of the book, so it changes
    # whenever the EPUB is rewritten.
    return render_template(
        "reader.html", book=book, book_version=book_mtime(book) or 0, finished=finished,
        ask=llm_caller.enabled(),
    )


@read_blueprint.route("/load_book/<filename>")
def load_book(filename):
    """Load the book and return the book data as a stream."""
    book = get_book_or_404(filename)
    if not user_can_access_book(book):
        abort(403, description="Forbidden")
    bookmark = None

    # Opening a book doesn't mark it as started; reading past the opening
    # does (see bookmark()). Just note when it was last opened.
    if current_user.is_authenticated:
        bookmark = Bookmark.query.filter_by(
            user_id=current_user.id, book_id=book.id
        ).first()
        if bookmark:
            bookmark.last_read = _utcnow()
            db.session.commit()

    asset_url_prefix = url_for(
        "read_routes.book_asset", filename=filename, asset_path=""
    )

    try:
        return Response(
            stream_with_context(
                stream_book_content(
                    epub_dir=current_app.config["BOOK_DIR"],
                    epub_path=filename,
                    book_title=book.title,
                    book_author=display_author(book.author),
                    start_chapter=bookmark.chapter_index if bookmark else 0,
                    chapter_pos=bookmark.position if bookmark else 0,
                    asset_url_prefix=asset_url_prefix,
                    book_css=book_css(book),
                )
            ),
            content_type="application/x-ndjson",
        )
    except Exception as e:
        logging.error(f"Error processing epub: {str(e)}")
        return jsonify({"error": str(e)}), 500


def stream_book_content(
    epub_dir: str,
    epub_path: str,
    book_title: str,
    book_author: str,
    start_chapter: int,
    chapter_pos: float,
    asset_url_prefix: str,
    book_css: str = "",
):
    """Stream book content as newline-delimited JSON."""
    try:
        full_path = os.path.join(epub_dir, epub_path)
        structure = get_epub_structure(full_path)

        yield (
            json.dumps(
                {
                    "type": "metadata",
                    "title": book_title,
                    "author": book_author,
                    "image_count": structure["image_count"],
                    "toc": structure["toc"],
                    "spine_length": structure["spine_length"],
                    "language": structure["language"],
                    # The book asks for vertical text (see get_epub_structure).
                    "vertical": structure["vertical"],
                    "chapter_sizes": structure["chapter_sizes"],
                    "start_chapter": start_chapter,
                    "chapter_pos": chapter_pos,
                    # The book's structural styling (centred titles, italics,
                    # small caps…), already filtered and scoped; see
                    # utils.book_style_subset.
                    "book_css": book_css,
                }
            )
            + "\n"
        )

        # Rotate chapters list based on start_chapter
        chapters = rotate_list(structure["chapters"], n=-start_chapter)

        # Stream each chapter
        for i, chapter in enumerate(chapters):
            index = (i + start_chapter) % len(structure["chapters"])
            chapter_content = process_chapter_content(
                full_path, chapter["path"], structure["images"], asset_url_prefix
            )

            yield (
                json.dumps(
                    {
                        "type": "chapter",
                        "index": index,
                        "href": chapter_content["href"],
                        "title": chapter_content["title"] or f"Chapter {index + 1}",
                        "content": chapter_content["content"],
                        "lang": chapter_content["lang"],
                    }
                )
                + "\n"
            )

            # Clear references to help garbage collection
            chapter_content = None

    except Exception as e:
        yield json.dumps({"type": "error", "message": str(e)}) + "\n"


@read_blueprint.route("/book_asset/<filename>/<path:asset_path>")
def book_asset(filename, asset_path):
    """Serve a file (image, font, etc) from inside an EPUB with long-lived caching."""
    book = get_book_or_404(filename)
    if not user_can_access_book(book):
        abort(403, description="Forbidden")
    epub_path = os.path.join(current_app.config["BOOK_DIR"], book.filename)
    if not os.path.exists(epub_path):
        abort(404, description="Book file not found")

    mtime = int(os.path.getmtime(epub_path))
    etag = f"{book.id}-{mtime}-{asset_path}"
    if request.if_none_match.contains(etag):
        return "", 304

    try:
        with zipfile.ZipFile(epub_path) as z:
            asset_bytes = z.read(asset_path)
    except KeyError:
        abort(404, description="Asset not found")

    response = make_response(asset_bytes)
    mime_type, _ = mimetypes.guess_type(asset_path)
    response.headers["Content-Type"] = mime_type or "application/octet-stream"
    response.headers["Cache-Control"] = "public, max-age=31536000"
    response.set_etag(etag)
    return response


@read_blueprint.route("/bookmark/<filename>", methods=["GET", "POST"])
def bookmark(filename):
    """Get or update the user's bookmark for the book."""
    if not current_user.is_authenticated:
        return jsonify({"error": "Sign in to save your place across devices."}), 401

    book = get_accessible_book_or_404(filename)

    if request.method == "POST":
        data = request.get_json()
        with commit_or_rollback():
            bookmark = Bookmark.query.filter_by(
                user_id=current_user.id, book_id=book.id
            ).first()
            if not bookmark:
                bookmark = Bookmark(user_id=current_user.id, book_id=book.id)
                db.session.add(bookmark)
            bookmark.chapter_index = data.get("chapter_index", 0)
            bookmark.position = data.get("position", 0)
            # A book counts as started once you've read past where it opens,
            # so peeking at a book doesn't put it in "Reading".
            if bookmark.status in (None, BookProgressChoice.UNREAD) and (
                bookmark.chapter_index > 0 or bookmark.position > STARTED_POSITION
            ):
                bookmark.status = BookProgressChoice.IN_PROGRESS
            bookmark.last_read = _utcnow()
        return jsonify({"message": "Bookmark updated successfully"})

    # GET request - retrieve bookmark
    bookmark = Bookmark.query.filter_by(
        user_id=current_user.id, book_id=book.id
    ).first()

    if not bookmark:
        return jsonify({"chapter_index": 0, "position": 0})

    return jsonify(
        {"chapter_index": bookmark.chapter_index, "position": bookmark.position}
    )


@read_blueprint.route("/tag_finished/<filename>", methods=["POST"])
@json_login_required
def tag_finished(filename):
    """Tag the book as finished."""
    book = get_accessible_book_or_404(filename)

    bookmark = Bookmark.query.filter_by(
        user_id=current_user.id, book_id=book.id
    ).first()
    if not bookmark:
        bookmark = Bookmark(user_id=current_user.id, book_id=book.id)
        db.session.add(bookmark)
    bookmark.status = BookProgressChoice.FINISHED
    logging.info(
        f"Setting status to FINISHED for book {book.id} and user {current_user.id}"
    )
    db.session.commit()
    return jsonify({"message": "Marked as finished"})


# Ask: what the selection means, or the reader's questions about it, answered
# by the stack's model (llm-caller: LLM_API_KEY, LLM_MODEL, LLM_BASE_URL).
ASK_SYSTEM = (
    "You help someone reading a book understand a selection. You get the "
    "selected text and the paragraph it's in; they may then ask about it.\n"
    "Answer their questions about the selection clearly and as concisely as "
    "you can. Before they ask anything, do exactly one of:\n"
    "- If it is not in English: give the English translation, then a "
    "short note on anything a translation loses.\n"
    "- If it is a single word or short phrase in English: define it as it "
    "is used here, in one or two sentences.\n"
    "- If it is a longer English passage: explain what it means and any "
    "reference or allusion a reader might miss, in at most three sentences.\n"
    "No preamble, no restating the selection."
)
ASK_HISTORY = 8  # earlier exchanges sent with a question
ASK_TIMEOUT = 30  # seconds without new words before giving up: someone is waiting, mid-page


def ask_messages(text: str, context: str, history: list, question: str) -> list[dict]:
    """The conversation so far as the model's messages: the selection and its
    paragraph first, then each question and its answer, then this question.
    Malformed or empty exchanges from the page are left out."""
    turns = [(str(t.get("question") or "").strip(), str(t.get("answer") or "").strip())
             for t in history if isinstance(t, dict)]
    turns = [(q, a) for i, (q, a) in enumerate(turns) if a and (q or i == 0)][-ASK_HISTORY:]
    messages = []
    for q, a in turns + [(question, None)]:
        opening = "" if messages else f"Selection: {text}\nParagraph: {context}"
        messages.append({"role": "user", "content": "\n\n".join(part for part in (opening, q and f"Question: {q}") if part)})
        if a is not None:
            messages.append({"role": "assistant", "content": a})
    return messages


@read_blueprint.route("/ask", methods=["POST"])
@json_login_required
def ask():
    """What the selected text means, or the answer to a question about it,
    streamed as the model writes it: server-sent events of {"text"} pieces, then
    {"done": true}, or {"error"} if it stops part way. A model that fails before
    its first words is a plain 502."""
    data = request.get_json() or {}
    text = (data.get("text") or "").strip()
    question = (data.get("question") or "").strip()
    if not text:
        return jsonify({"error": "Select some text to ask about."}), 400
    if not llm_caller.enabled():
        return jsonify({"error": "AI help isn't set up on this library."}), 503
    history = data.get("history") if isinstance(data.get("history"), list) else []
    pieces = llm_caller.stream(system=ASK_SYSTEM, messages=ask_messages(text, data.get("context", ""), history, question),
                               timeout=ASK_TIMEOUT)
    try:
        first = next(pieces, "")
    except llm_caller.LLMError as e:
        current_app.logger.error(f"Ask failed: {e}")
        return jsonify({"error": "Couldn't get an answer just now."}), 502

    def events():
        try:
            for piece in itertools.chain([first], pieces):
                if piece:
                    yield f"data: {json.dumps({'text': piece})}\n\n"
            yield 'data: {"done": true}\n\n'
        except llm_caller.LLMError as e:
            current_app.logger.error(f"Ask stopped part way: {e}")
            yield f"data: {json.dumps({'error': 'The answer stopped part way.'})}\n\n"
        finally:
            pieces.close()   # the reader closed the box: the model stops writing

    return Response(stream_with_context(events()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
