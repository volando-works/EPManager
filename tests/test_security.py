"""Security: guessing the password, requests from other sites, huge requests, files a browser could run."""
import os
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import security  # noqa: E402
from app.auth import set_password  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

PW = "secret123"


def setup_module():
    global admin, part
    admin = TestClient(app)
    admin.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    admin.post("/login", data={"password": PW})
    part = admin.post("/api/parts", json={"category": "other", "name": "Secure", "quantity": 5}).json()["id"]


def teardown_module():
    admin.request("DELETE", f"/api/parts/{part}")


@pytest.fixture(autouse=True)
def clean():
    security._fails.clear()
    yield
    security._fails.clear()


def quantity():
    return admin.get(f"/api/parts/{part}").json()["quantity"]


def test_nothing_can_be_changed_without_the_password():
    guest = TestClient(app)
    for method, url, body in (
            ("POST", "/api/categories", {"name": "X", "slug": "x-x"}), ("POST", "/api/locations", {"name": "X"}),
            ("POST", "/api/parts", {"category": "other", "name": "X"}), ("PATCH", f"/api/parts/{part}", {"name": "X"}),
            ("POST", f"/api/parts/{part}/adjust", {"delta": 1}), ("DELETE", f"/api/parts/{part}", {})):
        assert guest.request(method, url, json=body).status_code == 401, url
    assert guest.post(f"/api/parts/{part}/photo", files={"file": ("a.jpg", b"x")}).status_code == 401
    for url in (f"/p/{part}/delete", f"/p/{part}/adjust", "/parts/move", "/settings/backup", "/settings/password"):
        r = guest.post(url, data={"delta": "1"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login"), url
    assert quantity() == 5


def test_guessing_the_password(monkeypatch):
    guest, url = TestClient(app), f"/api/parts/{part}/adjust"
    codes = [guest.post("/login", data={"password": f"wrong{i}"}).status_code for i in range(12)]
    assert 429 not in codes[:security.MAX_FAILS] and codes[security.MAX_FAILS:] == [429] * 2
    # even the right password has to wait, otherwise the guessing could go on; whoever is logged in works as usual
    assert guest.post("/login", data={"password": PW}).status_code == 429
    assert guest.post(url, json={"delta": 1, "password": PW}).status_code == 401  # a password in the API is not a login
    assert guest.post("/forgot", data={"code": "x"}).status_code == 429
    assert admin.get("/settings").status_code == 200 and quantity() == 5
    now = security.time.monotonic()
    monkeypatch.setattr(security.time, "monotonic", lambda: now + security.WINDOW + 1)
    assert guest.post("/login", data={"password": PW}).status_code == 200
    assert not security._fails  # a right password clears the count
    assert guest.post(url, json={"delta": 1}).status_code == 200
    admin.post(url, json={"delta": -1})


def test_requests_without_a_password_are_not_counted():
    guest = TestClient(app)
    for _n in range(15):
        assert guest.post(f"/api/parts/{part}/adjust", json={"delta": 1}).status_code == 401


def test_requests_from_other_sites():
    url, data = f"/p/{part}/adjust", {"delta": "0"}
    for origin in ("http://evil.example", "http://testserver:9999", "null"):
        r = admin.post(url, data={"delta": "1"}, headers={"Origin": origin})
        assert r.status_code == 403, origin
    assert quantity() == 5
    assert admin.post(url, data=data, headers={"Origin": "http://testserver"}).status_code == 200
    assert admin.post(url, data=data, headers={"Origin": "https://parts.home", "X-Forwarded-Host": "parts.home"}).status_code == 200


def test_huge_requests():
    guest = TestClient(app)
    assert guest.post("/login", data={"password": "x" * 3 * security.MB}).status_code == 413

    def chunks():  # without Content-Length
        for _n in range(5):
            yield b"x" * security.MB
    assert guest.post("/login", content=chunks(), headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 413
    big = b"0" * (security.MAX_UPLOAD_MB + 2) * security.MB
    assert guest.post(f"/api/parts/{part}/photo", files={"file": ("a.jpg", big)}).status_code == 413


def test_uploaded_files_do_not_run_in_the_browser():
    for name, inline in (("a.xht", False), ("a.mhtml", False), ("a.html", False), ("a.zip", False), ("a.pdf", True), ("a.txt", True)):
        r = admin.post(f"/api/parts/{part}/attachments", files={"file": (name, b"body of " + name.encode())})
        got = admin.get(r.json()["attachments"][-1]["url"])
        assert got.status_code == 200 and got.headers["x-content-type-options"] == "nosniff"
        assert (got.headers.get("content-disposition") is None) == inline, name


def test_headers():
    h = TestClient(app).get("/").headers
    assert h["x-frame-options"] == "SAMEORIGIN" and h["referrer-policy"] == "same-origin"
