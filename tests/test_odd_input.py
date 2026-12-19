"""Odd input: it must give a clear answer, not a server error, and must not spoil the data."""
import os
import re
import tempfile
import time

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import units  # noqa: E402
from app.auth import set_password  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

PW = "secret123"
created = []


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})


def teardown_module():
    for part_id in created:
        c.request("DELETE", f"/api/parts/{part_id}")
    for cat in c.get("/api/categories").json():
        if cat["slug"] in ("74", "odd-swap", "odd-kind"):
            c.post(f"/settings/categories/{cat['id']}/delete")


def api(method, url, **data):
    return c.request(method, url, json={**data})


def add(**data):
    r = api("POST", "/api/parts", **{"category": "other", "name": "Odd", **data})
    assert r.status_code == 201, r.text
    created.append(r.json()["id"])
    return r.json()


def get(part):
    return c.get(f"/api/parts/{part['id']}").json()


def test_values_that_are_not_numbers():
    for bad in ("1/0", "1e999", "1e99999999999", "9" * 400):
        start = time.time()
        with pytest.raises(ValueError):
            units.parse_value(bad)
        assert time.time() - start < 1
        assert c.get("/search", params={"q": bad}).status_code == 200
        assert c.get("/api/suggest", params={"q": bad}).status_code == 200
        assert c.get("/c/resistors-smd", params={"f_resistance_min": bad}).status_code == 200
    r = c.post("/p/new", data={"name": "Kept", "category": "resistors-smd", "attr_resistance": "1/0"})
    assert r.status_code == 200 and 'value="Kept"' in r.text and "form-error" in r.text
    assert units.parse_value("1e-6") == 1e-6 and units.parse_value("1/4") == 0.25


def test_ids_that_do_not_fit():
    huge = "9" * 30
    for url in (f"/p/{huge}", f"/locations/{huge}", f"/api/parts/{huge}", f"/p/new?copy={huge}"):
        assert c.get(url).status_code == 404, url
    assert c.get("/c/resistors-smd", params={"loc": "²"}).status_code == 200


def test_an_emptied_quantity_is_not_zero():
    p = add(quantity=10)
    form = {"name": "Odd", "category": "other", "quantity_orig": "10"}
    c.post(f"/p/{p['id']}/edit", data={**form, "quantity": ""})
    assert get(p)["quantity"] == 10
    c.post(f"/p/{p['id']}/edit", data={**form, "quantity": "0"})
    assert get(p)["quantity"] == 0


def test_replace_a_file_with_the_same_one():
    p, pdf = add(), b"%PDF-1.4 the same"
    c.post(f"/api/parts/{p['id']}/attachments", files={"file": ("a.pdf", pdf)})
    old = get(p)["attachments"][0]["id"]
    c.post(f"/p/{p['id']}/edit", data={"name": "Odd", "category": "other", "delete_file": str(old)},
           files={"datasheet": ("b.pdf", pdf)})
    files = get(p)["attachments"]
    assert len(files) == 1 and c.get(files[0]["url"]).content == pdf


def test_names_that_look_like_something_else():
    loc = api("POST", "/api/locations", name="Odd box 1/2").json()["id"]
    assert add(location="odd box 1/2")["location"] == "Odd box 1/2"
    assert add(location="Odd box 1 / 2")["location"] == "Odd box 1/2"
    api("POST", "/api/categories", name="74 series", slug="74", parent="ics")
    assert add(category="74")["category"] == "74"
    while created:
        c.request("DELETE", f"/api/parts/{created.pop()}")
    c.post(f"/locations/{loc}/delete")


def save_fields(cat, *fields):
    ids = re.findall(r'name="a_\d+_id" value="(\d+)"', c.get(f"/settings/categories/{cat['id']}").text)
    data = {"name": cat["name"], "slug": cat["slug"]}
    for i, field in enumerate(fields):
        data.update({f"a_{i}_{k}": v for k, v in {"id": ids[i], "name": "F", **field}.items()})
    assert c.post(f"/settings/categories/{cat['id']}", data=data).status_code == 200


def values(part):
    return {k: v["value"] for k, v in get(part)["attrs"].items()}


def test_changing_fields_keeps_the_values():
    cat = api("POST", "/api/categories", name="Odd swap", slug="odd-swap",
              attributes=[{"key": "aa", "name": "A"}, {"key": "bb", "name": "B"}]).json()
    p = add(category="odd-swap", attrs={"aa": "1", "bb": "2"})
    save_fields(cat, {"key": "bb"}, {"key": "aa"})
    assert values(p) == {"bb": "1", "aa": "2"}

    cat = api("POST", "/api/categories", name="Odd kind", slug="odd-kind", attributes=[{"key": "r", "name": "R"}]).json()
    p, words = add(category="odd-kind", attrs={"r": "4k7"}), add(category="odd-kind", attrs={"r": "various"})
    save_fields(cat, {"key": "r", "kind": "number", "unit": "Ω"})
    assert values(p) == {"r": 4700} and values(words) == {"r": "various"}
    found = c.get("/api/parts?category=odd-kind&f_r_min=1k").json()["items"]
    assert [x["id"] for x in found] == [p["id"]]
    save_fields(cat, {"key": "r", "kind": "text"})
    assert values(p) == {"r": "4.7k"}


def test_a_package_alone_does_not_make_a_resistor():
    def guess(text):
        return c.get("/api/guess-category", params={"text": text}).json()["category"]
    assert guess("100n 0603") == "caps-ceramic"
    assert guess("10k 0805") == "resistors-smd"
    assert guess("TO-220") is None


def test_a_long_message_fits_into_the_cookie():
    p = add(name="N" * 200)  # the longest name there can be
    r = c.post(f"/p/{p['id']}/delete", follow_redirects=False)
    created.remove(p["id"])
    assert len(r.headers["set-cookie"]) < 4096


def test_names_have_a_length_limit():
    r = c.post("/api/parts", json={"category": "other", "name": "N" * 201})
    assert r.status_code == 400 and "too long" in r.text
    r = c.post("/api/locations", json={"name": "L" * 101})
    assert r.status_code in (400, 422) and "too long" in r.text
