"""Application factory for the subweb application."""

from functools import lru_cache
import gzip
import hashlib
import os
import re
import secrets

from flask import Flask, g, request, url_for
from flask.sessions import SecureCookieSessionInterface
from flask_sqlalchemy import SQLAlchemy
from jinja2 import select_autoescape
from markupsafe import Markup


db = SQLAlchemy()

_COMPRESSIBLE_MIMETYPES = frozenset(
    {
        "text/html",
        "text/css",
        "text/plain",
        "application/javascript",
        "text/javascript",
        "application/json",
        "image/svg+xml",
    }
)
_MIN_GZIP_BYTES = 256
_STATIC_CACHE_MAX_AGE = 31536000


class SHA256SessionInterface(SecureCookieSessionInterface):
    """Session interface signing cookies with HMAC-SHA256 instead of SHA-1."""

    digest_method = staticmethod(hashlib.sha256)


def _env_flag(name: str, default: str = "false") -> bool:
    """Return a boolean for the given environment variable.

    Accepts only "true" (case insensitive) as True, else it is False
    """

    return os.getenv(name, default).lower() in {"true"}


def _minify_css(css_text: str) -> str:
    """Strip CSS comments and excess whitespace for compact inlining."""
    cleaned = re.sub(r"/\*.*?\*/", "", css_text, flags=re.DOTALL)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*([{}:;,])\s*", r"\1", cleaned)
    cleaned = cleaned.replace(";}", "}")
    return cleaned.strip()


@lru_cache(maxsize=16)
def _load_inline_css(static_folder: str, filename: str) -> Markup:
    """Read and minify a static CSS file for safe inline rendering."""
    css_path = os.path.join(static_folder, filename)
    with open(css_path, "r", encoding="utf-8") as css_file:
        return Markup(_minify_css(css_file.read()))


@lru_cache(maxsize=16)
def _load_inline_svg(static_folder: str, filename: str, css_class: str = "") -> Markup:
    """Read a static SVG asset for compact inline rendering."""
    svg_path = os.path.join(static_folder, filename)
    with open(svg_path, "r", encoding="utf-8") as svg_file:
        svg = svg_file.read().strip()
    class_attr = f'class="{css_class}" ' if css_class else ""
    attrs = f'{class_attr}aria-hidden="true" focusable="false"'
    return Markup(svg.replace("<svg ", f"<svg {attrs} ", 1))


@lru_cache(maxsize=32)
def _static_asset_hash(static_folder: str, filename: str) -> str:
    """Return a short content hash for cache-busting static asset URLs."""
    asset_path = os.path.join(static_folder, filename)
    with open(asset_path, "rb") as asset_file:
        return hashlib.sha256(asset_file.read()).hexdigest()[:8]


def _should_compress(response) -> bool:
    """Return True if the response is eligible for gzip compression."""
    return (
        200 <= response.status_code < 300
        and not response.direct_passthrough
        and "Content-Encoding" not in response.headers
        and response.mimetype in _COMPRESSIBLE_MIMETYPES
        and "gzip" in request.headers.get("Accept-Encoding", "").lower()
    )


def _register_http_hooks(app: Flask) -> None:
    """Register request/response hooks for security headers, caching, and gzip."""

    @app.before_request
    def _set_csp_nonce():
        g.csp_nonce = secrets.token_urlsafe(16)

    @app.context_processor
    def _inject_template_helpers():
        def inline_css(filename: str) -> Markup:
            return _load_inline_css(app.static_folder, filename)

        def inline_svg(filename: str, css_class: str = "") -> Markup:
            return _load_inline_svg(app.static_folder, filename, css_class)

        def static_url(filename: str) -> str:
            version = _static_asset_hash(app.static_folder, filename)
            return url_for("static", filename=filename, v=version)

        return {
            "csp_nonce": getattr(g, "csp_nonce", ""),
            "inline_css": inline_css,
            "inline_svg": inline_svg,
            "static_url": static_url,
        }

    @app.after_request
    def _apply_response_optimizations(response):
        nonce = getattr(g, "csp_nonce", "")
        csp = (
            "default-src 'self'; "
            f"script-src 'nonce-{nonce}' 'strict-dynamic' 'unsafe-inline' https: 'self'; "
            f"style-src 'nonce-{nonce}' 'self'; "
            "img-src 'self' data:; "
            "connect-src 'self' https://analytics.subhan.work; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "frame-ancestors 'none'"
        )
        response.headers.setdefault("Content-Security-Policy", csp)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")

        if app.config.get("SESSION_COOKIE_SECURE") or request.is_secure:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )

        if request.path.startswith("/static/"):
            response.headers["Cache-Control"] = (
                f"public, max-age={_STATIC_CACHE_MAX_AGE}, immutable"
            )

        if _should_compress(response):
            body = response.get_data()
            if len(body) >= _MIN_GZIP_BYTES:
                compressed = gzip.compress(body, compresslevel=6)
                response.set_data(compressed)
                response.headers["Content-Encoding"] = "gzip"
                response.headers["Content-Length"] = str(len(compressed))
                response.vary.add("Accept-Encoding")

        return response


def create_app(test_config=None):
    """Create and configure the Flask application."""
    # pylint: disable=import-outside-toplevel
    from routes import api_bp, main_bp

    app = Flask(__name__)

    secret_key = (test_config or {}).get("SECRET_KEY") or os.environ.get("SECRET_KEY")
    if not secret_key:
        raise RuntimeError("SECRET_KEY must be set before creating the app.")

    default_config = {
        "SQLALCHEMY_DATABASE_URI": "sqlite:///users.db",
        "SQLALCHEMY_TRACK_NOTIFICATIONS": False,
        "UPLOAD_FOLDER": os.path.join(app.root_path, "static", "download_files"),
        "PROJECTS_JSON_FILE": os.path.join(app.root_path, "instance", "projects.json"),
        "SQLALCHEMY_SESSION_OPTIONS": {"expire_on_commit": False},
        "DISABLE_LOG_IN": _env_flag("DISABLE_LOG_IN"),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": _env_flag("SESSION_COOKIE_SECURE"),
        "SEND_FILE_MAX_AGE_DEFAULT": _STATIC_CACHE_MAX_AGE,
    }
    app.config.update(default_config)
    if test_config:
        app.config.update(test_config)
    app.secret_key = secret_key
    app.session_interface = SHA256SessionInterface()

    app.jinja_env.autoescape = select_autoescape(
        enabled_extensions=("html", "htm", "xml", "jinja"), default=True
    )
    app.jinja_env.trim_blocks = True
    app.jinja_env.lstrip_blocks = True

    db.init_app(app)

    app.register_blueprint(api_bp)
    app.register_blueprint(main_bp)
    _register_http_hooks(app)

    with app.app_context():
        db.create_all()

    return app
