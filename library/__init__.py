import logging
import os

from flask import Flask, jsonify, render_template, request, url_for
from flask_compress import Compress
from flask_login import LoginManager
from flask_migrate import Migrate
from markupsafe import Markup, escape
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .assets import static_version
from .comics import init_comics
from .commands import init_commands
from .config import DATA_DIR, Config
from .downloads import init_downloads
from .extensions import cache
from .models import db
from .proxy_auth import load_user_from_proxy_header
from .routes import (
    auth_blueprint,
    index_blueprint,
    metadata_blueprint,
    pwa_blueprint,
    read_blueprint,
    settings_blueprint,
    upload_blueprint,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def create_app(config_overrides: dict | None = None):
    app = Flask(__name__)
    Compress(app)
    app.config.from_object(Config)
    if config_overrides:
        app.config.update(config_overrides)

    # Prefer a SECRET_KEY from the environment. If one isn't set, fall back to
    # a random per-process key so the app still boots — but warn loudly because
    # sessions won't survive a restart in that mode.
    if not app.config.get("SECRET_KEY"):
        if app.config.get("TESTING"):
            app.config["SECRET_KEY"] = "test-only-secret-key"
        else:
            import secrets
            app.config["SECRET_KEY"] = secrets.token_hex(32)
            logger.warning(
                "SECRET_KEY env var is not set; generated a random key for "
                "this process. Sessions will be invalidated on every restart. "
                "Set SECRET_KEY in your environment to persist sessions."
            )

    os.makedirs(DATA_DIR, exist_ok=True)
    if not app.config.get("TESTING"):
        book_dir = app.config["BOOK_DIR"]
        if not os.path.isdir(book_dir):
            raise RuntimeError(
                f"BOOK_DIR does not exist or is not a directory: {book_dir}"
            )
    # Cover bytes and per-book sizes are cached on disk so a restart or
    # deploy doesn't mean re-reading every EPUB. Tests get a throwaway
    # in-memory cache.
    if app.config.get("TESTING"):
        cache.init_app(app, config={"CACHE_TYPE": "SimpleCache"})
    else:
        cache.init_app(app, config={
            "CACHE_TYPE": "FileSystemCache",
            "CACHE_DIR": os.path.join(DATA_DIR, "cache"),
            "CACHE_THRESHOLD": 5000,
        })

    # Honor X-Forwarded-* from nginx when TLS terminates upstream. x_prefix
    # picks up X-Forwarded-Prefix so url_for() emits the /library mount path.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1, x_prefix=1)

    @app.get("/healthz")
    def healthz():
        # Books and comics live on a USB disk. If it drops off, the mounts show the
        # empty folders underneath and Shelves would quietly look empty: say unhealthy
        # instead, so Monitor shows it. MEDIA_MARKER names a file kept on the disk;
        # unset (as in development) nothing is checked.
        marker = os.environ.get("MEDIA_MARKER")
        if marker:
            for key in ("BOOK_DIR", "COMIC_DIR"):
                if not os.path.isfile(os.path.join(app.config[key], marker)):
                    return f"the disk with {key.split('_')[0].lower()}s isn't there", 503
        return "", 200

    @app.after_request
    def add_cache_headers(response):
        if request.endpoint == "static":
            if "v" in request.args or request.path.endswith(".woff2"):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.cache_control.max_age = 60
        return response

    @app.url_defaults
    def version_static(endpoint, values):
        """Puts the version in a static file's address, so browsers keep it until
        it changes. Fonts never do, and the stylesheets name them without one."""
        if endpoint == "static" and not values.get("filename", "").endswith(".woff2"):
            values["v"] = static_version(app.static_folder)

    @app.errorhandler(HTTPException)
    def handle_http_exception(e):
        # Pages opened in the browser get a readable page; API calls (fetch
        # sends */*) keep getting JSON. best_match, not best: Chrome lists
        # several types at full weight and the last of them wins `best`.
        if request.accept_mimetypes.best_match(["application/json", "text/html"]) == "text/html":
            return render_template("error.html", code=e.code), e.code
        return jsonify({"error": e.description}), e.code

    login_manager = LoginManager()
    login_manager.init_app(app)
    # Signing in is a dialog on the library page (auth.login only takes the
    # form's POST); it comes back to `next` afterwards.
    login_manager.login_view = "index_routes.index"

    @login_manager.user_loader
    def load_user(user_id):
        from .models import User

        return db.session.get(User, int(user_id))

    @login_manager.request_loader
    def load_user_from_request(_request):
        return load_user_from_proxy_header()

    @app.template_global()
    def icon(name: str) -> Markup:
        """An icon from the app's one set (static/icons.svg, Lucide)."""
        href = url_for("static", filename="icons.svg")
        return Markup(f'<svg class="icon" aria-hidden="true"><use href="{href}#{escape(name)}"></use></svg>')

    @app.context_processor
    def inject_page_state():
        # Behind the dashboard proxy, signing in is the dashboard's job (SSO),
        # so the template hides its local Sign in button in proxy mode.
        from .access import is_admin
        from .proxy_auth import is_proxy_mode

        return {"proxy_mode": is_proxy_mode(), "is_admin": is_admin()}

    app.register_blueprint(auth_blueprint)
    app.register_blueprint(index_blueprint)
    app.register_blueprint(metadata_blueprint)
    app.register_blueprint(pwa_blueprint)
    app.register_blueprint(read_blueprint)
    app.register_blueprint(settings_blueprint)
    app.register_blueprint(upload_blueprint)

    init_comics(app)
    init_downloads(app)

    db.init_app(app)
    Migrate(app, db, render_as_batch=True)
    init_commands(app)

    return app
