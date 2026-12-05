import os

# Project root, one level above the library package.
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
DATA_DIR = os.path.join(BASE_DIR, "instance")

# Sent to ComicVine, Metron, Open Library, indexers and download clients.
USER_AGENT = "Shelves/1.0 (home stack library)"


class Config:
    # Loaded from the environment; create_app() raises if missing in non-test
    # contexts so we never silently fall back to a known-public key.
    SECRET_KEY = os.environ.get("SECRET_KEY")

    # Database configuration
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(DATA_DIR, "library.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # The comics worker writes alongside requests; wait for a lock rather
    # than failing with "database is locked".
    SQLALCHEMY_ENGINE_OPTIONS = {"connect_args": {"timeout": 30}}

    # Compression configuration
    COMPRESS_ALGORITHM = "gzip"  # or 'br' for Brotli
    COMPRESS_MIMETYPES = [
        "text/html",
        "text/css",
        "application/javascript",
        "application/json",
        "application/x-ndjson",
        "image/svg+xml",
    ]

    # Book directory
    BOOK_DIR = os.getenv("BOOK_DIR", os.path.join(BASE_DIR, "books"))

    # Comics: the library's CBZs. The default sits in instance/, which
    # survives redeploys; on the Pi COMIC_DIR points at the big disk.
    COMIC_DIR = os.getenv("COMIC_DIR", os.path.join(DATA_DIR, "comics"))
    # Run the download jobs (search, downloads, refreshing series)
    # in this process.
    DOWNLOADS_WORKER = os.getenv("DOWNLOADS_WORKER", "1") == "1"

    # Generated cover thumbnails (safe to delete; rebuilt on demand)
    THUMB_DIR = os.path.join(DATA_DIR, "thumbs")

    # Fuzzy match cutoff (0–1) for the /books title+author lookup the book-scanner
    # app uses to ask "do I already own this?". Lower = more lenient. Tunable per
    # deployment without a code change.
    LIBRARY_MATCH_THRESHOLD = float(os.getenv("LIBRARY_MATCH_THRESHOLD", "0.6"))

    # Deleted books sit in the trash (undoable) for this many days before the
    # row and EPUB are removed for good.
    TRASH_RETENTION_DAYS = int(os.getenv("TRASH_RETENTION_DAYS", "30"))

    # When set (e.g. "X-Forwarded-User"), trust the dashboard nginx header instead of
    # Flask-Login sessions. Unset for standalone dev / step-4 routing tests.
    AUTH_PROXY_HEADER = os.environ.get("AUTH_PROXY_HEADER") or None
    # When set, the header is believed only with this as X-Internal-Auth, which nginx and the
    # MCP server send: another container on the network can't then call the app as you.
    INTERNAL_AUTH_SECRET = os.environ.get("INTERNAL_AUTH_SECRET") or None

    # Subpath mount behind nginx (e.g. "/library"). Empty/unset = served at "/".
    _app_root = os.environ.get("APPLICATION_ROOT", "").strip()
    APPLICATION_ROOT = _app_root if _app_root else "/"
