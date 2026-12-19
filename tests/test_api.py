import os
import tempfile

os.environ["ECM_DATA_DIR"] = tempfile.mkdtemp()

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.auth import set_password  # noqa: E402

PW = "secret123"


def client():
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    return c


def test_flow():
    c = client()
    cats = c.get("/api/categories").json()
    assert any(x["slug"] == "resistors" for x in cats)

    r = c.post("/api/parts", json={"category": "resistors", "name": "R", "quantity": 1})
    assert r.status_code == 401  # changes only for the admin logged in on the site
    r = c.post("/api/parts", json={"category": "resistors", "name": "R", "quantity": 1}, headers={"X-Password": PW})
    assert r.status_code == 401  # the password in a request does not count any more: programs use /mcp
    c.post("/login", data={"password": PW})

    # a Cyrillic location name: matched without case, although SQLite's lower() does not know Cyrillic
    loc = c.post("/api/locations", json={"name": "Тумбочка", "parent": "Storage"}).json()
    assert loc["path"] == "Storage / Тумбочка"

    r = c.post("/api/parts", json={
        "category": "resistors-tht", "name": "Resistor 4.7 kΩ", "manufacturer": "TZT",
        "quantity": 400, "location": "storage / тумбочка",
        "attrs": {"resistance": "4k7", "power": "1/4", "tolerance": "1"}})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["attrs"]["resistance"]["display"] == "4.7 kΩ"
    assert p["location"] == "Storage / Тумбочка"
    uk = c.get(f"/api/parts/{p['id']}", headers={"Accept-Language": "uk-UA,uk;q=0.9"}).json()
    assert uk["attrs"]["resistance"]["display"] == "4.7 кОм"  # the API speaks the client's language

    for q in ("4k7", "4.7k", "4,7к", "4700", "472", "tzt", "тумбочка 4k7"):
        assert c.get("/api/parts", params={"q": q}).json()["count"] == 1, q
    assert c.get("/api/parts", params={"q": "10k"}).json()["count"] == 0

    r = c.get("/api/parts", params={"category": "resistors", "f_resistance_min": "1k", "f_resistance_max": "10k"})
    assert r.json()["count"] == 1
    r = c.get("/api/parts", params={"category": "resistors", "f_resistance_min": "5k"})
    assert r.json()["count"] == 0

    r = c.post(f"/api/parts/{p['id']}/adjust", json={"delta": -10, "note": "test"})
    assert r.json()["quantity"] == 390
    r = c.post(f"/api/parts/{p['id']}/adjust", json={"delta": -1000})
    assert r.status_code == 400

    r = c.patch(f"/api/parts/{p['id']}", json={"attrs": {"type": "Metal film"}})
    assert r.json()["attrs"]["resistance"]["value"] == 4700
    assert r.json()["attrs"]["type"]["value"] == "Metal film"

    r = c.post("/api/parts", json={"category": "resistors-tht", "name": "X", "attrs": {"bogus": 1}})
    assert r.status_code == 400

    r = c.post(f"/api/parts/{p['id']}/attachments",
               files={"file": ("ds.pdf", b"%PDF-1.4 test", "application/pdf")})
    assert len(r.json()["attachments"]) == 1

    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (50, 50), "red").save(buf, "PNG")
    r = c.post(f"/api/parts/{p['id']}/photo", files={"file": ("a.png", buf.getvalue())})
    assert r.json()["photo_url"]

    # the category tree: a parent category sees its subcategories' parts
    assert c.get("/api/parts", params={"category": "resistors"}).json()["count"] == 1
    assert c.get("/api/parts", params={"category": "resistors-smd"}).json()["count"] == 0
    cats = {x["slug"]: x for x in c.get("/api/categories").json()}
    assert cats["resistors"]["parts"] == 1 and cats["resistors-tht"]["parent"] == "resistors"
    assert cats["ics"]["attributes"] == [] and "opamps" in cats["ics"]["children"]

    # a subcategory inherits its parent's fields
    r = c.post("/api/categories", json={"name": "Test", "slug": "test-root",
                                        "attributes": [{"key": "package", "name": "Package"}]})
    assert r.status_code == 200, r.text
    # the unit given in Ukrainian (volts) is stored as the symbol "V"
    r = c.post("/api/categories", json={"name": "Test sub", "slug": "test-sub", "parent": "test-root",
                                        "attributes": [{"key": "voltage", "name": "Voltage", "kind": "number", "unit": "В"}]})
    assert [a["key"] for a in r.json()["attributes"]] == ["package", "voltage"]
    assert r.json()["attributes"][1]["unit"] == "V"
    r = c.post("/api/categories", json={"name": "Conflict", "slug": "test-bad", "parent": "test-sub",
                                        "attributes": [{"key": "package", "name": "Package again"}]})
    assert r.status_code == 400
    r = c.post("/api/parts", json={"category": "test-sub", "name": "Y", "quantity": 1,
                                   "attrs": {"package": "DIP-8", "voltage": "5V"}})
    assert r.status_code == 201 and r.json()["attrs"]["voltage"]["display"] == "5 V"

    # web pages open
    for url in ("/", "/c/resistors", "/c/resistors-tht", "/c/ics", f"/p/{p['id']}", "/locations", "/search?q=4k7", "/export/parts.csv"):
        assert c.get(url, follow_redirects=False).status_code in (200, 303), url
    assert TestClient(app).get("/p/new", follow_redirects=False).status_code == 303  # not logged in: to the login page

    r = c.request("DELETE", f"/api/parts/{p['id']}")
    assert r.status_code == 200
