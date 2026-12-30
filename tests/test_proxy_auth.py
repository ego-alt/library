def test_proxy_header_auto_provisions_user(app, client):
    app.config["AUTH_PROXY_HEADER"] = "X-Forwarded-User"
    app.config["INTERNAL_AUTH_SECRET"] = "s3cret"
    from library.models import User

    r = client.get("/", headers={"X-Forwarded-User": "ellery", "X-Internal-Auth": "s3cret"})
    assert r.status_code == 200
    user = User.query.filter_by(username="ellery").one()
    assert user.password_hash is None


def test_proxy_login_redirects_to_dashboard(app, client):
    app.config["AUTH_PROXY_HEADER"] = "X-Forwarded-User"
    r = client.post("/auth/login", data={"username": "x", "password": "y"})
    assert r.status_code == 302
    assert r.headers["Location"].endswith("/")


def test_proxy_logout_redirects_to_dashboard_logout(app, client):
    app.config["AUTH_PROXY_HEADER"] = "X-Forwarded-User"
    r = client.get("/auth/logout")
    assert r.status_code == 302
    assert r.headers["Location"].endswith("/logout")


def test_healthz_is_unauthenticated(app, client):
    r = client.get("/healthz")
    assert r.status_code == 200


def test_the_user_header_needs_the_proxy_secret(app, client):
    """Another container on the network can't call the app as you: without nginx's secret
    the header is ignored, and with it the user is signed in."""
    app.config["AUTH_PROXY_HEADER"] = "X-Forwarded-User"
    app.config["INTERNAL_AUTH_SECRET"] = "s3cret"
    from flask import g

    from library.models import User

    def get(**headers):
        g.pop("_login_user", None)      # the tests' one app context would keep the last request's user
        return client.get("/tags", headers=headers).status_code

    for sent in ({}, {"X-Internal-Auth": "wrong"}, {"X-Internal-Auth": "s3cret-and-more"}, {"X-Internal-Auth": "ś"}):
        assert get(**{"X-Forwarded-User": "mallory", **sent}) == 401
    assert User.query.filter_by(username="mallory").count() == 0
    assert get(**{"X-Forwarded-User": "ellery", "X-Internal-Auth": "s3cret"}) == 200
    assert get(**{"X-Forwarded-User": "ellery"}) == 401
    app.config["INTERNAL_AUTH_SECRET"] = None
    assert get(**{"X-Forwarded-User": "ellery", "X-Internal-Auth": ""}) == 401


def test_healthz_fails_when_the_media_disk_is_missing(app, client, monkeypatch, tmp_path):
    """Books and comics on a disk that dropped off: unhealthy, not quietly empty."""
    import os
    monkeypatch.setenv("MEDIA_MARKER", ".home-stack-media")
    assert client.get("/healthz").status_code == 503
    for key in ("BOOK_DIR", "COMIC_DIR"):
        os.makedirs(app.config[key], exist_ok=True)
        open(os.path.join(app.config[key], ".home-stack-media"), "w").close()
    assert client.get("/healthz").status_code == 200
