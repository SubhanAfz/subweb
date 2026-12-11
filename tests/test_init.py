"""Tests for the application factory."""

import gzip
import hashlib

import brotli
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import BadSignature
import pytest

from init import SHA256SessionInterface, create_app, db, _env_flag


def test_create_app_uses_provided_config(test_projects_file, tmp_path):
    """Ensure the factory applies a supplied configuration."""
    custom_db = "sqlite://"
    download_dir = tmp_path / "files"
    download_dir.mkdir()

    app = create_app(
        {
            "SECRET_KEY": "override-key",
            "SQLALCHEMY_DATABASE_URI": custom_db,
            "PROJECTS_JSON_FILE": str(test_projects_file),
            "UPLOAD_FOLDER": str(download_dir),
            "TESTING": True,
        }
    )

    assert app.secret_key == "override-key"
    assert app.config["SQLALCHEMY_DATABASE_URI"] == custom_db
    assert app.config["PROJECTS_JSON_FILE"] == str(test_projects_file)
    assert app.config["UPLOAD_FOLDER"] == str(download_dir)

    with app.app_context():
        db.create_all()
        tables = db.inspect(db.engine).get_table_names()
    assert "user" in tables


def test_create_app_requires_secret_key(monkeypatch):
    """The factory should fail if no secret key is available."""
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        create_app()


def test_create_app_uses_environment(monkeypatch, tmp_path):
    """Environment variables should populate defaults when no config is given."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SECRET_KEY", "env-key")

    app = create_app()

    assert app.secret_key == "env-key"
    assert app.config["SQLALCHEMY_DATABASE_URI"].endswith("users.db")


def test_env_flag_returns_true_for_true_value(monkeypatch):
    """_env_flag should return True when env var is 'true'."""

    monkeypatch.setenv("TEST_FLAG", "true")
    assert _env_flag("TEST_FLAG") is True

    monkeypatch.setenv("TEST_FLAG", "TRUE")
    assert _env_flag("TEST_FLAG") is True


def test_env_flag_returns_false_for_other_values(monkeypatch):
    """_env_flag should return False for non-'true' values."""

    monkeypatch.setenv("TEST_FLAG", "false")
    assert _env_flag("TEST_FLAG") is False

    monkeypatch.setenv("TEST_FLAG", "1")
    assert _env_flag("TEST_FLAG") is False

    monkeypatch.delenv("TEST_FLAG", raising=False)
    assert _env_flag("TEST_FLAG") is False


def test_session_interface_uses_sha256_and_hardened_cookies(monkeypatch, tmp_path):
    """Sessions should be signed with SHA-256 and use hardened cookie flags."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SECRET_KEY", "session-secret")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")

    app = create_app()

    assert isinstance(app.session_interface, SHA256SessionInterface)
    serializer = app.session_interface.get_signing_serializer(app)
    assert serializer.signer_kwargs["digest_method"] is hashlib.sha256
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert app.config["SESSION_COOKIE_SECURE"] is True

    signed = serializer.dumps({"username": "alice"})
    assert serializer.loads(signed) == {"username": "alice"}

    sha1_serializer = SecureCookieSessionInterface().get_signing_serializer(app)
    with pytest.raises(BadSignature):
        sha1_serializer.loads(signed)
    with pytest.raises(BadSignature):
        serializer.loads(sha1_serializer.dumps({"username": "alice"}))


def test_session_cookie_secure_defaults_false(monkeypatch, tmp_path):
    """SESSION_COOKIE_SECURE should default to False when unset."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SECRET_KEY", "session-secret")
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)

    app = create_app()

    assert app.config["SESSION_COOKIE_SECURE"] is False


def test_security_headers_and_gzip_compression(test_app, client):
    """Responses should include hardened security headers and gzip compression."""
    response = client.get("/", headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert response.headers["Content-Encoding"] == "gzip"
    assert "Accept-Encoding" in response.headers["Vary"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response.headers["Cross-Origin-Opener-Policy"] == "same-origin"
    assert "Content-Security-Policy" in response.headers
    assert "Strict-Transport-Security" not in response.headers

    decoded = gzip.decompress(response.data).decode("utf-8")
    assert "<main>" in decoded
    assert '<meta name="description"' in decoded
    assert '<link rel="icon" href="data:,">' in decoded
    assert "favicon.svg" not in decoded
    assert "favicon.ico" not in decoded
    assert '<svg class="image-icon" aria-hidden="true" focusable="false"' in decoded
    assert 'xmlns="http://www.w3.org/2000/svg"' not in decoded
    assert decoded.count("<style ") == 1
    assert ".auth-form" not in decoded
    assert ".admin-table" not in decoded
    assert "'unsafe-inline'" in response.headers["Content-Security-Policy"]

    br_resp = client.get("/", headers={"Accept-Encoding": "gzip, br"})
    assert br_resp.status_code == 200
    assert br_resp.headers["Content-Encoding"] == "br"
    assert "Accept-Encoding" in br_resp.headers["Vary"]
    assert len(br_resp.data) < len(response.data)
    assert "<main>" in brotli.decompress(br_resp.data).decode("utf-8")

    q0_resp = client.get("/", headers={"Accept-Encoding": "br;q=0, gzip"})
    assert q0_resp.headers["Content-Encoding"] == "gzip"

    test_app.config["SESSION_COOKIE_SECURE"] = True
    secure_resp = client.get("/")
    assert (
        secure_resp.headers["Strict-Transport-Security"]
        == "max-age=31536000; includeSubDomains"
    )


def test_static_assets_use_immutable_cache_control(client):
    """Static assets should be served with long-lived immutable caching."""
    response = client.get("/static/images/github.svg")

    assert response.status_code == 200
    assert (
        response.headers["Cache-Control"]
        == "public, max-age=31536000, immutable"
    )
    response.close()
