"""A one-time link from MCP to add the user's own photo: one part or location, one photo, 15 minutes, nothing else."""
import io
import json
import logging
import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.auth import set_password  # noqa: E402
from app.config import DB_PATH, MAX_UPLOAD_MB, MEDIA_DIR  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.domain import files  # noqa: E402
from app.domain import parts as P  # noqa: E402
from app.main import app  # noqa: E402
from app.mcp import oauth  # noqa: E402
from app.mcp.public import app as public_app  # noqa: E402
from app.mcp.tools import call  # noqa: E402
from app.models import Location, Part, UploadLink, now  # noqa: E402

PW = "secret123"
HTML = {"accept": "text/html"}


def setup_module():
    global c, site
    site = TestClient(app)
    site.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c = TestClient(public_app)  # as from the internet, not signed in
    c.__enter__()


def png(color="red", size=(40, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return {"photo": ("a.png", buf.getvalue(), "image/png")}


def part(name="Photo part") -> int:
    with SessionLocal() as db:
        return P.create_part(db, {"category": "crystals", "name": name}).id


def photo(pid, model=Part) -> str | None:
    with SessionLocal() as db:
        return db.get(model, pid).photo


def ask(**args):
    out = call("photo_upload_link", args, "http://home", "http://testserver")
    text = out["content"][0]["text"]
    return text if out["isError"] else json.loads(text)


def path(**args) -> str:
    url = ask(**args)["url"]
    assert url.startswith("http://testserver/upload/")
    return url.removeprefix("http://testserver")


def test_the_link_adds_one_photo_and_ends():
    pid = part()
    url = path(id=pid)
    for _ in range(2):  # a messenger looks at the link first: that does not use it up
        page = c.get(url, headers=HTML)
        assert page.status_code == 200 and "Photo part" in page.text and page.headers["cache-control"] == "no-store"
    done = c.post(url, files=png(), headers=HTML)
    assert done.status_code == 200 and "The photo is saved" in done.text
    first = photo(pid)
    assert first
    assert c.post(url, files=png("blue")).status_code == 404 and photo(pid) == first
    assert c.get(url, headers=HTML).status_code == 404


def test_a_program_gets_json():
    pid = part()
    url = path(id=pid)
    assert c.post(url, files=png()).json() == {"saved": True, "name": "Photo part"}
    assert "error" in c.post(url, files=png()).json()


def test_a_wrong_file_does_not_use_the_link_up():
    pid = part()
    url = path(id=pid)
    assert c.post(url, files={"photo": ("a.png", b"not a photo", "image/png")}).status_code == 400
    assert c.post(url, data={"x": "1"}).status_code == 400
    assert c.post(url, files={"photo": ("a.png", b"0" * ((MAX_UPLOAD_MB + 2) << 20), "image/png")}).status_code == 413
    assert photo(pid) in (None, "")
    assert c.post(url, files=png()).status_code == 200 and photo(pid)


def test_a_photo_is_replaced_only_when_asked():
    pid = part()
    early = path(id=pid)
    assert c.post(path(id=pid), files=png()).status_code == 200
    first = photo(pid)
    assert "replace=true" in ask(id=pid)
    assert "replace=true" in ask(id=pid, replace="false")
    assert c.post(early, files=png("blue")).status_code == 400 and photo(pid) == first  # made before there was a photo
    page = c.get(early, headers=HTML).text  # says so at once, instead of a form that cannot be saved
    assert "not for replacing" in page and "will replace" not in page and "<form" not in page
    url = path(id=pid, replace=True)
    assert "will replace" in c.get(url, headers=HTML).text
    assert c.post(url, files=png("blue")).status_code == 200 and photo(pid) != first


def test_a_location_by_path_or_id():
    with SessionLocal() as db:
        db.add(Location(name="Upload shelf"))
        db.commit()
        loc = db.scalar(select(Location.id).where(Location.name == "Upload shelf"))
    assert c.post(path(location="Upload shelf"), files=png()).status_code == 200
    assert photo(loc, Location)
    assert c.post(path(location=loc, replace=True), files=png()).status_code == 200


def test_wrong_arguments():
    for args in ({}, {"id": part(), "location": "Upload shelf"}, {"id": 999999}, {"location": "No such place"}, {"id": 1.5}):
        assert isinstance(ask(**args), str) and "Internal" not in ask(**args), args


def test_the_link_ends_by_time_password_and_revoking():
    pid = part()
    url = path(id=pid)
    with SessionLocal() as db:
        row = db.scalars(select(UploadLink).order_by(UploadLink.id.desc())).first()
        assert url.rsplit("/", 1)[1] not in (row.token_hash, str(row.id))  # only a hash is stored
        row.expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert c.post(url, files=png()).status_code == 404
    url = path(id=pid)
    with SessionLocal() as db:
        set_password(db, "another-one1")
    assert c.post(url, files=png()).status_code == 404
    with SessionLocal() as db:
        set_password(db, PW)
    url = path(id=pid)
    with SessionLocal() as db:
        oauth.disconnect_all(db)
    assert c.post(url, files=png()).status_code == 404
    url = path(id=pid)
    with SessionLocal() as db:
        P.delete_part(db, P.get_part(db, pid))
    assert c.post(url, files=png()).status_code == 404
    assert c.post("/upload/guess", files=png()).status_code == 404


def test_the_link_does_not_go_over_to_a_new_part_with_the_same_id():
    pid = part("Deleted")
    url = path(id=pid)
    with SessionLocal() as db:
        P.delete_part(db, P.get_part(db, pid))
    assert part("Another") == pid  # SQLite gives the last id again
    assert c.post(url, files=png()).status_code == 404 and not photo(pid)


def test_the_database_is_not_locked_while_a_photo_is_processed(monkeypatch):
    pid = part()
    url = path(id=pid)
    real = files._store_photo

    def store(*args):
        # another write at that moment; on a connection of its own, not one that goes back to the pool without a timeout
        with closing(sqlite3.connect(DB_PATH, timeout=0)) as other, other:
            other.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('while_processing', '1')")
        return real(*args)
    monkeypatch.setattr(files, "_store_photo", store)
    assert c.post(url, files=png()).status_code == 200


def test_photos_sent_at_once_leave_one_and_no_files():
    pid = part()
    url = path(id=pid)
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(lambda _: c.post(url, files=png(size=(1500, 1000))).status_code, range(4)))
    assert codes == [200, 404, 404, 404]
    assert len(list((MEDIA_DIR / "photos").glob(f"{pid}-*"))) == 2  # the photo and its thumbnail


def test_the_link_gives_nothing_else():
    url = path(id=part())
    c.get(url, headers=HTML)
    assert c.get("/catalog").status_code == 404 and c.get(url + "/x").status_code == 404
    assert c.post(url, files=png(), headers={"origin": "https://evil.example"}).status_code == 403


def test_the_access_log_hides_the_link():
    rec = logging.LogRecord("uvicorn.access", 20, "", 0, "%s %s", ("GET", "/upload/abcDEF?x=1"), None)
    for f in logging.getLogger("uvicorn.access").filters:
        f.filter(rec)
    assert rec.args == ("GET", "/upload/***?x=1")
