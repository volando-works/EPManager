"""Everyday stock tools: duplicate hints, comments, exact counts, moving several parts."""
import os
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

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


def add(name, category="timer-ics", **data):
    r = c.post("/api/parts", json={"category": category, "name": name, **data})
    assert r.status_code == 201, r.text
    created.append(r.json()["id"])
    return r.json()["id"]


def get(part_id):
    return c.get(f"/api/parts/{part_id}").json()


def hint(name, category="timer-ics", **params):
    return c.get("/p/new/duplicates", params={"name": name, "category": category, **params}).text


def test_duplicates():
    pid = add("XR555", mpn="XR555P", condition="new", quantity=15, attrs={"package": "DIP-8"})
    link = f'data-add-to="/p/{pid}/adjust"'
    same = hint("xr-555", condition="new", attr_package="DIP-8")
    assert link in same and "You already have this" in same and "15 pcs" in same
    assert link in hint("ХR555", condition="new")  # a look-alike Cyrillic letter
    assert link in hint("Timer", mpn="XR555P", condition="new")
    # new and used are different parts; if one is not known, it is only a question
    assert link not in hint("XR555", condition="used")
    assert "check whether it is new or used" in hint("XR555")
    # so are another package and another marking
    assert link not in hint("XR555", condition="new", attr_package="SOIC-8")
    assert link not in hint("XR555", mpn="XR555D", condition="new")
    assert link not in hint("XR556", condition="new") and link not in hint("")


def test_duplicates_compare_values():
    pid = add("Test resistor", "resistors-smd", condition="new", attrs={"resistance": "10k", "package": "0805"})
    link = f"/p/{pid}/adjust"
    assert link in hint("Test resistor", "resistors-smd", condition="new", attr_resistance="10000")
    assert link not in hint("Test resistor", "resistors-smd", condition="new", attr_resistance="22k")
    assert link in hint("Test resistor", "resistors-smd", condition="new", attr_resistance="10kk")  # still being typed


def test_duplicates_are_not_confused():
    for name, other in (("Resistor 22k", "Resistor 2.2k"), ("Module 14", "Module 1/4")):
        link = f"/p/{add(name, 'resistors-tht', condition='new')}/adjust"
        assert link in hint(name, "resistors-tht", condition="new")
        assert link not in hint(other, "resistors-tht", condition="new")
    # the same name, but through-hole and SMD; an IC may be in a neighbouring category
    assert "data-add-to" not in hint("Resistor 22k", "resistors-smd", condition="new")
    link = f"/p/{add('QX777', condition='new')}/adjust"
    assert link in hint("QX777", "ics-other", condition="new")


def test_a_copy_does_not_take_the_kicad_symbol():
    pid = add("QX778", kicad_symbol="Timer:NE555P")
    assert "Timer:NE555P\"" in c.get(f"/p/{pid}/edit").text
    assert 'name="kicad_symbol" value="Timer:NE555P"' not in c.get(f"/p/new?copy={pid}").text  # the field; the list may offer it


def test_add_take_exactly_with_a_comment():
    pid = add("Adjust me", quantity=10)

    def send(**data):
        return c.post(f"/p/{pid}/adjust", data=data).text
    send(delta="5", mode="add", note="bought")
    send(delta="3", mode="take", note=" power supply ")
    assert get(pid)["quantity"] == 12
    assert get(pid)["movements"][0] | {"at": ""} == {"delta": -3, "quantity_after": 12, "note": "power supply", "kind": "", "at": ""}
    send(delta="37", mode="set")
    m = get(pid)["movements"][0]
    assert (m["delta"], m["quantity_after"], m["note"]) == (25, 37, "Recounted")
    assert "The count is right" in send(delta="37", mode="set") and len(get(pid)["movements"]) == 4
    assert "cannot be negative" in send(delta="-1", mode="set")
    assert "only 37 in stock" in send(delta="100", mode="take")
    assert get(pid)["quantity"] == 37
    page = c.get(f"/p/{pid}").text
    assert '<option value="power supply">' in page and '<option value="Recounted">' not in page
    assert "power supply" not in TestClient(app).get(f"/p/{pid}").text.split("timeline")[0]  # no form for visitors


def test_a_visitor_sees_the_quantity_without_the_buttons():
    pid = add("Seen by a visitor", quantity=3)
    page = TestClient(app).get(f"/p/{pid}").text
    assert "info-qty low" in page and "<b>3</b>" in page and "qtybox" not in page
    page = c.get(f"/p/{pid}").text
    assert "qtybox low" in page and "info-qty" not in page


def test_move_several():
    loc = c.post("/api/locations", json={"name": "Box for moving"}).json()["id"]
    a, b, other = add("Mover A"), add("Mover B"), add("Stays")
    r = c.post("/parts/move", data={"ids": [a, b], "location": loc, "next": "/c/timer-ics?sort=qty"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/c/timer-ics?sort=qty"
    assert "2 items moved: Box for moving" in c.get("/c/timer-ics").text
    assert [get(x)["location"] for x in (a, b, other)] == ["Box for moving", "Box for moving", None]
    found = c.get("/api/parts", params={"q": "Box for moving"}).json()["items"]  # the search knows the new place
    assert {x["id"] for x in found} == {a, b}

    c.post("/parts/move", data={"ids": [a, b], "location": "none"})
    assert get(a)["location"] is None
    for bad in ({"ids": [a]}, {"location": loc}, {"ids": [a], "location": "999999"}):
        assert c.post("/parts/move", data=bad).status_code == 200
        assert get(a)["location"] is None
    r = c.post("/parts/move", data={"ids": [a], "location": loc, "next": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    c.post("/parts/move", data={"ids": [a], "location": "none"})

    visitor = TestClient(app)
    assert "data-bulk" not in visitor.get("/c/timer-ics").text
    r = visitor.post("/parts/move", data={"ids": [b], "location": loc}, follow_redirects=False)
    assert r.headers["location"].startswith("/login") and get(b)["location"] is None
    c.post(f"/locations/{loc}/delete")


def test_used_is_visible_in_kicad():
    new, used = add("KC555", condition="new"), add("KC555", condition="used")
    cat = next(x["id"] for x in c.get("/api/categories").json() if x["slug"] == "timer-ics")
    rows = {x["id"]: x["description"] for x in c.get(f"/api/kicad/en/v1/parts/category/{cat}.json").json()}
    assert "used" in rows[str(used)].split(" · ") and "used" not in rows[str(new)]


def test_stock_log_pages():
    from app.domain.parts import page_numbers
    assert page_numbers(1, 1) == [1]
    assert page_numbers(1, 3) == [1, 2, 3]
    assert page_numbers(6, 12) == [1, None, 4, 5, 6, 7, 8, None, 12]
    assert page_numbers(12, 12) == [1, None, 10, 11, 12]
    page = c.get("/movements").text
    assert "records" in page or "record" in page
    assert c.get("/movements", params={"page": "999999"}).status_code == 200  # past the end: the last page


def test_home_shows_only_categories_with_pieces():
    from app.db import SessionLocal
    from app.domain import categories as C
    empty = c.post("/api/parts", json={"category": "relays", "name": "Zero relay", "quantity": 0}).json()
    with SessionLocal() as db:
        stats = C.subtree_stats(db)
        relays = next(x for x in C.root_categories(db) if x.slug == "relays")
        shown = stats.get(relays.id, (0, 0))[1] > 0
    assert ('href="/c/relays"' in c.get("/").text) == shown  # 0 pieces: not on the dashboard
    c.request("DELETE", f"/api/parts/{empty['id']}")


def test_home_shows_the_five_biggest_categories():
    import re
    made = [c.post("/api/parts", json={"category": slug, "name": f"Top5 {slug}", "quantity": q}).json()
            for slug, q in [("relays", 7), ("fuses", 9000), ("sensors", 3), ("displays", 2), ("leds", 1), ("crystals", 5)]]
    try:
        shown = re.findall(r'class="cat-row" href="/c/([^"]+)"', c.get("/").text)
        assert len(shown) <= 5 and shown[0] == "fuses"  # the most pieces first
    finally:
        for p in made:
            c.request("DELETE", f"/api/parts/{p['id']}")
