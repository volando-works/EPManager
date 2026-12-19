import os
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import set_password  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.domain.search.normalize import edit_distance, layout_variants, norm  # noqa: E402

PW = "secret123"


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})  # API changes need a login on the site
    parts = [
        ("bjt", "BC547B", {"polarity": "NPN", "package": "TO-92"}),
        ("timer-ics", "NE555", {"package": "DIP-8"}),
        ("opamps", "LM358N", {"package": "DIP-8"}),
        ("mosfet", "IRLZ44N", {"channel": "N", "package": "TO-220"}),
    ]
    for cat, name, attrs in parts:
        r = c.post("/api/parts", json={"category": cat, "name": name, "mpn": name,
                                       "quantity": 5, "location": "Storage", "attrs": attrs})
        assert r.status_code == 201, r.text
    for v in ("4k7", "5k1", "10k"):
        c.post("/api/parts", json={"category": "resistors-tht", "name": f"Resistor {v}",
                                   "quantity": 10, "attrs": {"resistance": v}})
    c.post("/api/parts", json={"category": "resistors-smd", "name": "Resistor 4k7 0805",
                               "quantity": 50, "attrs": {"resistance": "4k7", "package": "0805"}})


def names(r):
    return [p["name"] for p in r["items"]]


def q(text, **kw):
    return c.get("/api/parts", params={"q": text, **kw}).json()


def test_helpers():
    assert norm("ВС547") == norm("BC547")
    assert "bc547" in layout_variants("ис547")
    assert edit_distance("bc574", "bc547", 1) == 1
    assert edit_distance("ne5555", "ne555", 1) == 1


def test_cyrillic_lookalikes():
    assert names(q("ВС547")) == ["BC547B"]


def test_wrong_layout():
    assert names(q("ис547")) == ["BC547B"]
    assert len(q("ncvf,jxrf")["items"]) >= 0  # does not crash


def test_separators():
    assert names(q("LM-358")) == ["LM358N"]
    assert names(q("lm 358")) == ["LM358N"]


def test_typos():
    r = q("BC574")
    assert r["items"] == [] and [p["name"] for p in r["similar"]] == ["BC547B"]
    assert [p["name"] for p in q("NE5555")["similar"]] == ["NE555"]
    assert "IRLZ44N" in names(q("IRLZ44"))


def test_partial_words():
    r = q("NE555 storagge")  # a typo in the second word
    assert "NE555" in [p["name"] for p in r["items"] + r["similar"]]


def test_nearest_values():
    r = q("4.8k")
    assert r["items"] == []
    assert r["missing_value"] == "4.8 kΩ"
    near = [p["nearest_display"] for p in r["nearest"]]
    assert "4.7 kΩ" in near and "5.1 kΩ" in near
    r = q("4.8k 0805")  # with other words: only the parts that match them
    assert [p["name"] for p in r["nearest"]] == ["Resistor 4k7 0805"]


def test_exact_value_still_exact():
    assert sorted(names(q("4k7"))) == ["Resistor 4k7", "Resistor 4k7 0805"]
    assert "nearest" not in q("4k7") or q("4k7")["nearest"] == []


def test_suggest():
    items = c.get("/api/suggest", params={"q": "bc5"}).json()["items"]
    assert items and items[0]["name"] == "BC547B"
    items = c.get("/api/suggest", params={"q": "BC574"}).json()["items"]
    assert items and items[0]["kind"] == "similar"


def test_pages():
    assert c.get("/search", params={"q": "4.8k"}).status_code == 200
    assert "The nearest" in c.get("/search", params={"q": "4.8k"}).text
    assert "Did you mean" in c.get("/search", params={"q": "BC574"}).text
    uk = {"Cookie": "ecm_lang=uk"}
    assert "Найближчі" in c.get("/search", params={"q": "4.8k"}, headers=uk).text
    assert "Можливо, ви мали на увазі" in c.get("/search", params={"q": "BC574"}, headers=uk).text


def test_values_in_cyrillic_find_the_same_parts():
    for text in ("4,7к", "4.7 кОм", "4к7", "4.7kОм"):
        assert sorted(names(q(text))) == ["Resistor 4k7", "Resistor 4k7 0805"], text
    assert c.get("/c/ics", params={"q": "NE5555"}).status_code == 200


def test_value_and_unit_apart():
    """"4.7 kΩ" with a space is one value, not "4.7" and "kΩ": it must not find 47k, nor "10 kΩ" find 100k."""
    for v in ("47k", "100k"):
        c.post("/api/parts", json={"category": "resistors-tht", "name": f"Resistor {v}",
                                   "quantity": 10, "attrs": {"resistance": v}})
    for text in ("4.7 kΩ", "4.7 кОм", "4,7 kOhm"):
        assert sorted(names(q(text))) == ["Resistor 4k7", "Resistor 4k7 0805"], text
    for text in ("10 kΩ", "10 кОм", "10kΩ"):
        assert names(q(text)) == ["Resistor 10k"], text
    from app.domain.search.query import parse_query
    assert [w.raw for w in parse_query("10 в шухляді")] == ["10", "в", "шухляді"]  # "в" (in) is a word, not volts
    assert [w.raw for w in parse_query("100 nF 50 V")] == ["100nF", "50", "V"]
