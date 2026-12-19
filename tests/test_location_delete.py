"""Deleting a location that still holds parts: the parts stay, marked "Location deleted"."""
import os
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import set_password  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

PW = "secret123"


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})


def test_deleting_a_location_with_parts_inside():
    cab = c.post("/api/locations", json={"name": "Gone cabinet"}).json()
    drawer = c.post("/api/locations", json={"name": "Gone drawer", "parent": cab["id"]}).json()
    a = c.post("/api/parts", json={"category": "other", "name": "Gone A", "quantity": 3, "location": cab["id"]}).json()
    b = c.post("/api/parts", json={"category": "other", "name": "Gone B", "quantity": 1, "location": drawer["id"]}).json()
    page = c.get(f"/settings/locations/{cab['id']}").text  # deleting is on the manage page
    assert "2 items are stored here" in page and "1 location inside is deleted too" in page

    r = c.post(f"/locations/{cab['id']}/delete", follow_redirects=True)
    assert "2 items are now without a location" in r.text
    assert c.get(f"/locations/{drawer['id']}").status_code == 404  # the one inside went too
    got = c.get(f"/api/parts/{b['id']}").json()
    assert got["location"] is None and got["location_deleted"] == "Gone cabinet / Gone drawer"
    assert c.get(f"/api/parts/{a['id']}").json()["quantity"] == 3  # nothing lost

    page = c.get(f"/p/{b['id']}").text
    assert "Location deleted" in page and "Gone cabinet / Gone drawer" not in page  # the old path only in the API
    assert "Location deleted" in c.get("/locations/none").text
    assert "Gone A" in c.get("/api/parts", params={"q": "Gone"}).text

    # editing other fields keeps the mark; a new place takes it away
    c.patch(f"/api/parts/{a['id']}", json={"notes": "still here"})
    assert c.get(f"/api/parts/{a['id']}").json()["location_deleted"] == "Gone cabinet"
    shelf = c.post("/api/locations", json={"name": "New shelf"}).json()
    assert c.patch(f"/api/parts/{a['id']}", json={"location": shelf["id"]}).json()["location_deleted"] is None
    c.post("/parts/move", data={"ids": str(b["id"]), "location": str(shelf["id"])})
    assert c.get(f"/api/parts/{b['id']}").json()["location_deleted"] is None

    for p in (a, b):
        c.request("DELETE", f"/api/parts/{p['id']}")
    c.post(f"/locations/{shelf['id']}/delete")


def test_deleting_an_empty_location_still_works():
    loc = c.post("/api/locations", json={"name": "Empty one"}).json()
    assert "It is empty" in c.get(f"/settings/locations/{loc['id']}").text
    r = c.post(f"/locations/{loc['id']}/delete", follow_redirects=True)
    assert "Location deleted" in r.text and "without a location" not in r.text
