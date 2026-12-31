"""Tests for bugs found while reviewing the code."""
import io
import os
import re
import tempfile
import threading

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

import pytest  # noqa: E402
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
    c.post("/login", data={"password": PW})  # API changes need a login on the site


@pytest.fixture(autouse=True)
def logged_in():
    """Some tests change the password, and that ends every login: c logs in again for each test."""
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})


def mk(cat, name, attrs=None, **kw):
    r = c.post("/api/parts", json={"category": cat, "name": name, "attrs": attrs or {}, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def q(text):
    return c.get("/api/parts", params={"q": text}).json()


def test_value_search_is_precise():
    for v in ("1k", "11k", "51k", "1k5"):
        mk("resistors-tht", f"Fix R {v}", {"resistance": v})
    names = [p["name"] for p in q("1k")["items"]]
    assert names == ["Fix R 1k"], names
    r = q("2k")
    assert r["items"] == [] and r["nearest"], "there is no 2k, so the nearest ones must be shown"


def test_codes_that_look_like_values():
    mk("diodes-signal", "1N4148", mpn="1N4148")
    r = q("1n4184")  # swapped digits, lower case
    assert [p["name"] for p in r["similar"]] == ["1N4148"]
    assert not r.get("nearest")


def test_wrong_layout_is_not_too_loose():
    c.post("/api/locations", json={"name": "Тумбочка-фікс"})
    mk("bjt", "Fix KT315", location="Тумбочка-фікс")
    mk("timer-ics", "Fix ZNE1")
    names = [p["name"] for p in q("ne")["items"]]
    # "ne" has real matches, so the same keys in the Ukrainian layout must not pull in the location named with them
    assert "Fix ZNE1" in names and "Fix KT315" not in names


def test_concurrent_adjust_is_atomic():
    p = mk("caps-ceramic", "Fix C", {"capacitance": "100n"}, quantity=0)
    def plus():
        for _ in range(10):
            assert c.post(f"/api/parts/{p['id']}/adjust", json={"delta": 1}).status_code == 200
    ts = [threading.Thread(target=plus) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert c.get(f"/api/parts/{p['id']}").json()["quantity"] == 50


def test_index_sees_quick_renames():
    p = mk("bjt", "QQZ111")
    assert q("QQZ111")["items"]
    c.patch(f"/api/parts/{p['id']}", json={"name": "QQZ222"})  # same length, same second
    assert [x["name"] for x in q("QQZ222")["items"]] == ["QQZ222"]


def test_html_upload_is_not_served_as_page():
    p = mk("bjt", "Fix upload")
    r = c.post(f"/api/parts/{p['id']}/attachments",
               files={"file": ("x.html", b"<script>alert(1)</script>", "text/html")})
    url = r.json()["attachments"][0]["url"]
    assert url.endswith(".bin")


def test_broken_photo_is_rejected():
    p = mk("bjt", "Fix photo")
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), "red").save(buf, "PNG")
    r = c.post(f"/api/parts/{p['id']}/photo", files={"file": ("a.png", buf.getvalue()[:300])})
    assert r.status_code == 400


def test_duplicate_location_rejected():
    # Cyrillic on purpose: SQLite's lower() does not know it, the check must still be case-insensitive
    c.post("/api/locations", json={"name": "Дубль"})
    r = c.post("/api/locations", json={"name": "дубль"})
    assert r.status_code == 400


def test_open_redirect_blocked():
    r = c.post("/login", data={"password": PW, "next": "/\\evil.com"}, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_moving_category_checks_subcategory_keys():
    from app.domain.categories import field_key_conflicts
    from app.models import Category
    from sqlalchemy import select
    with SessionLocal() as db:
        resistors = db.scalar(select(Category).where(Category.slug == "resistors"))
        caps = db.scalar(select(Category).where(Category.slug == "capacitors"))
        # sibling subcategories with the same keys are fine
        assert field_key_conflicts(None, resistors, []) == []
        # but a parent getting a field that a subcategory has is a conflict
        assert field_key_conflicts(None, resistors, ["resistance"])
        assert field_key_conflicts(None, caps, ["voltage"])


def test_api_category_has_same_checks_as_form():
    bad = [
        {"name": "X", "slug": "Bad Slug"},
        {"name": "X", "slug": "x-1", "attributes": [{"key": "Voltage V", "name": "Voltage"}]},
        {"name": "X", "slug": "x-2", "attributes": [{"key": "v", "name": "A"}, {"key": "v", "name": "B"}]},
        {"name": "X", "slug": "x-3", "attributes": [{"key": "v", "name": "A", "kind": "float"}]},
        {"name": "", "slug": "x-4"},
        {"name": "X", "slug": "resistors"},
    ]
    for body in bad:
        r = c.post("/api/categories", json=body)
        assert r.status_code == 400, body
    r = c.post("/api/categories", json={"name": "Ok", "slug": "ok-cat",
                                        "attributes": [{"key": "v", "name": "Voltage", "kind": "number", "unit": "V"}]})
    assert r.status_code == 200, r.text


def test_web_forms_for_categories_and_locations():
    web = TestClient(app)
    assert web.post("/login", data={"password": PW}, follow_redirects=False).status_code == 303
    # a new subcategory with a field; the unit typed in Ukrainian is stored as a symbol
    from app.models import Category
    from sqlalchemy import select
    with SessionLocal() as db:
        ics = db.scalar(select(Category).where(Category.slug == "ics")).id
    r = web.post("/settings/categories/0", data={
        "name": "Web test", "slug": "web-test", "parent_id": str(ics), "sort": "10",
        "a_1000_key": "freq", "a_1000_name": "Frequency", "a_1000_kind": "number", "a_1000_unit": "Гц",
        "a_1000_in_list": "1", "a_1000_sort": "0"}, follow_redirects=False)
    # a new one: back to the list, where it is highlighted
    assert r.status_code == 303 and re.fullmatch(r"/settings/categories\?new=(\d+)#cat-\1", r.headers["location"])
    new_id = re.search(r"new=(\d+)", r.headers["location"])[1]
    assert 'class="hue-' in web.get(f"/settings/categories?new={new_id}").text and " saved\" id=\"cat-" + new_id in \
        web.get(f"/settings/categories?new={new_id}").text
    # "Save and add another": a fresh form under the same parent
    r = web.post("/settings/categories/0", data={"name": "Web test 2", "slug": "web-test-2", "parent_id": str(ics),
                                                 "then": "another"}, follow_redirects=False)
    assert r.headers["location"] == f"/settings/categories/0?parent={ics}"
    cats = {x["slug"]: x for x in c.get("/api/categories").json()}
    assert cats["web-test"]["parent"] == "ics" and cats["web-test"]["attributes"][0]["key"] == "freq"
    assert cats["web-test"]["attributes"][0]["unit"] == "Hz"
    # an error in the form: back to the form with a message, the category is not created
    r = web.post("/settings/categories/0", data={"name": "Bad", "slug": "bad slug"}, follow_redirects=True)
    assert "slug" in r.text and "bad slug" not in [x["slug"] for x in c.get("/api/categories").json()]
    # a location: creating it, and no duplicates
    assert web.post("/locations/save", data={"name": "Web drawer"}, follow_redirects=False).status_code == 303
    r = web.post("/locations/save", data={"name": "web DRAWER"}, follow_redirects=True)
    assert "already exists here" in r.text


def test_dashboard_and_side_menu():
    guest = TestClient(app)
    home = guest.get("/").text
    assert 'class="side"' in home and "Workshop overview" in home
    assert 'class="nav-item on" href="/"' in home  # the active menu item is "Home"
    assert "Add component" not in home and "/login?next=/" in home and ">Log in<" in home
    assert 'href="/settings"' not in home  # a guest does not see the settings
    assert "Running low" in home and "/restock" in home  # the tile leads to the restock page
    for url in ("/catalog", "/restock", "/movements", "/movements?page=2"):
        assert guest.get(url).status_code == 200, url
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    page = adm.get("/").text
    assert "Add component" in page and 'href="/settings"' in page and "Log out" in page
    assert 'class="nav-item on" href="/settings"' in adm.get("/settings").text


def test_low_stock_is_one_global_limit():
    a = mk("caps-ceramic", "Low A", {"capacitance": "1n"}, quantity=2)
    mk("caps-ceramic", "Low B", {"capacitance": "2n"}, quantity=50)
    low = {p["name"] for p in c.get("/api/parts", params={"low_stock": "true", "q": "Low"}).json()["items"]}
    assert "Low A" in low and "Low B" not in low  # by default: 5 pcs or fewer
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    assert adm.post("/settings/low-stock", data={"limit": "100"}, follow_redirects=False).status_code == 303
    low = {p["name"] for p in c.get("/api/parts", params={"low_stock": "true", "q": "Low"}).json()["items"]}
    assert {"Low A", "Low B"} <= low
    assert "100 pcs or fewer" in adm.get("/restock").text
    adm.post("/settings/low-stock", data={"limit": "5"})
    assert "min_quantity" not in c.get(f"/api/parts/{a['id']}").json()  # the per-part threshold is gone from the API
    assert "min_quantity" not in adm.get(f"/p/{a['id']}/edit").text


def test_number_format_and_confirm_markup():
    from app.domain.money import price_text as _money
    from app.web.common import _num
    assert _num(1200) == "1 200" and _num(0.25) == "0.25" and _num(-3, sign=True) == "−3" and _num(5, sign=True) == "+5"
    assert _money(0.1) == "0.10" and _money(1234.5) == "1 234.50"
    p = mk("caps-ceramic", "Fmt C", {"capacitance": "10n"}, quantity=1200)
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    page = adm.get(f"/p/{p['id']}").text
    assert "1 200" in page                       # thousands with a no-break space
    assert 'data-confirm-detail="The part, its photo' in page  # our own confirmation dialog with an explanation
    assert 'data-busy="Saving…"' in adm.get(f"/p/{p['id']}/edit").text  # the form's busy state


def test_parent_category_shows_active_filter_chip():
    page = c.get("/c/resistors", params={"f_resistance_min": "1k"}).text
    assert "Resistance: 1k – …" in page


def _shown_code(html):
    import re
    m = re.search(r"data-code>([A-Z0-9-]+)<", html)
    return m.group(1) if m else None


def test_login_error_is_shown_in_form():
    r = TestClient(app).post("/login", data={"password": "wrong-one", "next": "/catalog"})
    assert r.status_code == 200 and "Wrong password" in r.text
    assert 'value="/catalog"' in r.text and 'href="/forgot"' in r.text  # next is kept, "Forgot password?" is there


def test_recovery_code_resets_password():
    from app.auth import set_password as setpw
    try:
        adm = TestClient(app)
        adm.post("/login", data={"password": PW})
        code = _shown_code(adm.post("/settings/recovery-code").text)
        assert code and len(code) == 19
        assert _shown_code(adm.get("/recovery-code?next=/settings").text) is None  # shown only once
        assert "Created. It helps" in adm.get("/settings").text

        guest = TestClient(app)
        r = guest.post("/forgot", data={"code": "AAAA-BBBB-CCCC-DDDD", "new": "newpass1", "new2": "newpass1"})
        assert "does not match" in r.text and "Log out" not in r.text
        r = guest.post("/forgot", data={"code": code, "new": "newpass1", "new2": "other"})
        assert "do not match" in r.text
        # case and spaces instead of hyphens do not matter
        r = guest.post("/forgot", data={"code": code.lower().replace("-", " "), "new": "newpass1", "new2": "newpass1"})
        new_code = _shown_code(r.text)
        assert new_code and new_code != code and "Log out" in r.text  # logged in right away, with a new code
        r = TestClient(app).post("/forgot", data={"code": code, "new": "newpass2", "new2": "newpass2"})
        assert "does not match" in r.text  # a used code no longer works
        assert TestClient(app).post("/login", data={"password": "newpass1"}, follow_redirects=False).status_code == 303
    finally:
        with SessionLocal() as db:
            setpw(db, PW)


def test_reset_password_command(monkeypatch, capsys):
    from app import reset_password
    from app.auth import check_password, check_recovery_code
    from app.auth import set_password as setpw
    answers = iter(["short", "short"])
    monkeypatch.setattr(reset_password.getpass, "getpass", lambda prompt="": next(answers))
    try:
        assert reset_password.main() == 1  # too short: nothing changed
        with SessionLocal() as db:
            assert check_password(db, PW)
        answers = iter(["cli-pass1", "cli-pass1"])
        assert reset_password.main() == 0
        out = capsys.readouterr().out
        code = out.split("New recovery code: ")[1].split()[0]
        with SessionLocal() as db:
            assert check_password(db, "cli-pass1") and check_recovery_code(db, code)
    finally:
        with SessionLocal() as db:
            setpw(db, PW)


# ---------- bugs from the full code review ----------

def test_patch_with_null_does_not_wipe_quantity_or_name():
    p = mk("resistors-tht", "Null R", {"resistance": "330"}, quantity=50, price=0.5)
    r = c.patch(f"/api/parts/{p['id']}", json={"quantity": None})
    assert r.status_code == 200 and r.json()["quantity"] == 50  # null means "leave it", not 0
    for bad_name in (None, "", "   "):
        r = c.patch(f"/api/parts/{p['id']}", json={"name": bad_name})
        assert r.status_code == 400 and "name is required" in r.text, bad_name
    r = c.patch(f"/api/parts/{p['id']}", json={"price": None})
    assert r.json()["price"] is None  # null clears the price, as before
    after = c.get(f"/api/parts/{p['id']}").json()
    assert after["name"] == "Null R" and after["quantity"] == 50


def test_low_stock_limit_is_loaded_on_startup():
    from app import models
    from app.domain.parts import set_low_stock_limit
    with SessionLocal() as db:
        set_low_stock_limit(db, 40)
    p = mk("resistors-tht", "Startup R", {"resistance": "470"}, quantity=30)
    try:
        models.low_stock_limit = models.LOW_STOCK_DEFAULT  # as in a freshly started process
        with TestClient(app) as fresh:  # application start (lifespan)
            assert fresh.get(f"/api/parts/{p['id']}").json()["low_stock"] is True  # 30 ≤ 40, not "> 5"
    finally:
        with SessionLocal() as db:
            set_low_stock_limit(db, 5)


def _order(html, names):
    return sorted(names, key=html.index)


def test_location_page_groups_parts_by_category():
    loc = c.post("/api/locations", json={"name": "Sort drawer"}).json()
    where = {"location": loc["id"]}
    # "Through-hole" and "Ceramic" have the same order number (0); parts used to get mixed by value
    mk("caps-ceramic", "SG cap 1u", {"capacitance": "1u"}, **where)
    mk("resistors-tht", "SG R 10", {"resistance": "10"}, **where)
    mk("resistors-tht", "SG R 1k", {"resistance": "1k"}, **where)
    mk("caps-ceramic", "SG cap none", {}, **where)
    html = c.get(f"/locations/{loc['id']}").text
    order = _order(html, ["SG cap 1u", "SG R 10", "SG R 1k", "SG cap none"])
    assert order == ["SG R 10", "SG R 1k", "SG cap 1u", "SG cap none"], order  # Resistors, then Capacitors


def test_parent_category_groups_subcategories_with_equal_sort():
    num = [{"key": "val", "name": "Value", "kind": "number", "unit": "V"}]
    assert c.post("/api/categories", json={"name": "Sort root", "slug": "sort-root"}).status_code == 200
    for slug, name in (("sort-a", "Sort A"), ("sort-b", "Sort B")):  # both get sort=500
        r = c.post("/api/categories", json={"name": name, "slug": slug, "parent": "sort-root",
                                            "attributes": num})
        assert r.status_code == 200, r.text
    mk("sort-a", "SP A1", {"val": "1"})
    mk("sort-b", "SP B2", {"val": "2"})
    mk("sort-a", "SP A3", {"val": "3"})
    order = _order(c.get("/c/sort-root").text, ["SP A1", "SP B2", "SP A3"])
    assert order == ["SP A1", "SP A3", "SP B2"], order


def test_min_filter_keeps_zero_values():
    mk("resistors-tht", "Jumper 0R", {"resistance": "0"})
    names = {p["name"] for p in c.get("/api/parts", params={"category": "resistors-tht", "q": "Jumper",
                                                            "f_resistance_min": "0"}).json()["items"]}
    assert "Jumper 0R" in names
    names = {p["name"] for p in c.get("/api/parts", params={"category": "resistors-tht", "q": "Jumper",
                                                            "f_resistance_min": "1"}).json()["items"]}
    assert "Jumper 0R" not in names


def test_supplier_url_only_http():
    r = c.post("/api/parts", json={"category": "resistors-tht", "name": "Bad URL",
                                   "supplier_url": "javascript:alert(1)"})
    assert r.status_code == 400 and "http" in r.text
    p = mk("resistors-tht", "Bare URL", supplier_url="www.mouser.com/x")
    assert c.get(f"/api/parts/{p['id']}").json()["supplier_url"] == "https://www.mouser.com/x"
    p = mk("resistors-tht", "Port URL", supplier_url="shop.local:8080/x")  # a host with a port is not a "scheme"
    assert c.get(f"/api/parts/{p['id']}").json()["supplier_url"] == "https://shop.local:8080/x"
    # an old unsafe value in the database does not become a link on the page
    from app.models import Part
    with SessionLocal() as db:
        db.get(Part, p["id"]).supplier_url = "javascript:alert(1)"
        db.commit()
    assert 'href="javascript:' not in c.get(f"/p/{p['id']}").text


def test_price_and_quantity_limits():
    base = {"category": "resistors-tht", "name": "Limits"}
    for extra in ({"price": -1}, {"price": "inf"}, {"quantity": 10**20}):
        r = c.post("/api/parts", json={**base, **extra})
        assert r.status_code == 400, (extra, r.text)
    p = mk("resistors-tht", "Limits ok", quantity=1)
    r = c.post(f"/api/parts/{p['id']}/adjust", json={"delta": 10**20})
    assert r.status_code == 400 and "too large" in r.text


def test_login_returns_to_the_right_page():
    p = mk("resistors-tht", "Login back", quantity=1)
    guest = TestClient(app)
    # an action (POST) without login → after login back to the page it was clicked on, not to a 405
    r = guest.post(f"/p/{p['id']}/delete", headers={"referer": "http://testserver/c/resistors?stock=1"},
                   follow_redirects=False)
    assert r.headers["location"] == "/login?next=%2Fc%2Fresistors%3Fstock%3D1"
    r = guest.post(f"/p/{p['id']}/delete", headers={"referer": "http://evil.example/x"}, follow_redirects=False)
    assert r.headers["location"] == "/login?next=%2F"
    r = guest.post(f"/p/{p['id']}/delete", follow_redirects=False)
    assert r.headers["location"] == "/login?next=%2F"
    assert guest.get("/settings?x=1", follow_redirects=False).headers["location"] == "/login?next=%2Fsettings%3Fx%3D1"
    assert c.get(f"/api/parts/{p['id']}").status_code == 200  # nothing was deleted
    # "Log in" in the header: from the login page to home, from a category back with its filters
    assert 'href="/login?next=/"' in guest.get("/login").text
    assert 'href="/login?next=/c/resistors%3Fstock%3D1"' in guest.get("/c/resistors?stock=1").text


def test_new_part_form_opens_without_category():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    page = adm.get("/p/new").text
    assert "— choose a category —" in page and 'id="attr-fields"' in page and "Choose a category above" in page
    page = adm.get("/p/new?category=resistors-tht").text  # "Add part" from a category: already chosen
    assert 'value="resistors-tht" selected' in page and 'name="attr_resistance"' in page
    # the fields block for the chosen category
    frag = adm.get("/p/new/fields", params={"category": "resistors-tht"}).text
    assert frag.lstrip().startswith("<section") and 'name="attr_resistance"' in frag and "<html" not in frag
    assert "Choose a category above" in adm.get("/p/new/fields").text
    assert TestClient(app).get("/p/new/fields", follow_redirects=False).status_code == 303  # admin only
    # saving without a category: an error in the form, what was typed stays
    r = adm.post("/p/new", data={"name": "No category", "quantity": "3"})
    assert r.status_code == 200 and "Choose a category" in r.text and 'value="No category"' in r.text
    r = adm.post("/p/new", data={"category": "resistors-tht", "name": "Form R", "attr_resistance": "2k2"},
                 follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/p/")


def test_fields_fragment_keeps_pending_flash():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    adm.post("/settings/low-stock", data={"limit": "5"}, follow_redirects=False)  # a notification waits in the session
    adm.get("/p/new/fields", params={"category": "resistors-tht"})
    assert "“Running low” now means 5 pcs or fewer" in adm.get("/settings").text  # the fields request did not eat it


def test_guess_category_for_all_kinds_of_parts():
    from app.domain.guess import guess_category
    # Ukrainian words on purpose: the guessing dictionary knows Ukrainian, Russian and English
    cases = {
        "10kom": "resistors-tht", "resistor 4k7": "resistors-tht", "ceramic capacitor 100n": "caps-ceramic", "Резистор 4k7": "resistors-tht", "резистор 0805 10k": "resistors-smd",
        "100n": "caps-ceramic", "кондер 1000uF 25V електроліт": "caps-electrolytic",
        "1N4148": "diodes-signal", "1N4007": "diodes-rectifier", "SS34": "diodes-schottky",
        "IRF540N": "mosfet", "S8050": "bjt", "NE555": "timer-ics", "74HC595": "logic", "PC817": "optocouplers",
        "ATmega328P": "avr", "STM32F103C8T6": "stm32", "AMS1117-3.3": "ldo", "LM2596": "dc-dc", "TP4056": "chargers",
        "WS2812B": "leds-addressable", "світлодіод 0805": "leds-smd", "DS18B20": "sensors", "16MHz кварц": "crystals",
        "реле 5V": "relays", "потенціометр 10k": "pots",
    }
    with SessionLocal() as db:
        got = {t: (guess_category(db, t).slug if guess_category(db, t) else None) for t in cases}
        assert got == cases
        assert guess_category(db, "щось незрозуміле") is None and guess_category(db, "") is None


def test_guess_prefers_your_own_classification():
    from app.domain.guess import guess_category
    mk("ics-other", "XYZ9000 my chip")  # a marking that is not in the dictionary
    with SessionLocal() as db:
        assert guess_category(db, "XYZ9000").slug == "ics-other"


def test_auto_category_setting_and_form():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    assert adm.get("/api/guess-category", params={"text": "BC547"}).json()["category"] == "bjt"
    assert adm.get("/api/guess-category", params={"text": "щось"}).json() == {"category": None, "path": None}
    assert 'data-auto-guess="/api/guess-category"' in adm.get("/p/new").text  # on by default
    assert "data-auto-guess" not in adm.get("/p/new?category=bjt").text   # the category is already set
    try:
        adm.post("/settings/auto-category", data={})  # unticked
        assert "data-auto-guess" not in adm.get("/p/new").text
        assert 'name="on" value="1" checked' not in adm.get("/settings").text
    finally:
        adm.post("/settings/auto-category", data={"on": "1"})
    assert 'name="on" value="1" checked' in adm.get("/settings").text


def test_home_summary_setting():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    assert 'class="kpis"' in adm.get("/").text  # on by default
    assert 'name="show" value="1" checked' in adm.get("/settings").text
    try:
        adm.post("/settings/home-summary", data={})  # unticked
        assert 'class="kpis"' not in adm.get("/").text
        assert 'class="kpis"' not in c.get("/").text  # for visitors too
        assert 'name="show" value="1" checked' not in adm.get("/settings").text
    finally:
        adm.post("/settings/home-summary", data={"show": "1"})
    assert 'class="kpis"' in c.get("/").text
    assert TestClient(app).post("/settings/home-summary", data={}, follow_redirects=False).status_code != 200 \
        and 'class="kpis"' in c.get("/").text  # not without logging in


def test_package_picture_instead_of_a_photo():
    import io
    from PIL import Image
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    p = mk("bjt", "Pkgphoto T", attrs={"package": "TO-92S"})
    none = mk("bjt", "Pkgphoto bare")
    pic = "/static/packages/transistors/to-92s.png"

    def shown() -> tuple:
        page, row = c.get(f"/p/{p['id']}").text, c.get("/search", params={"q": "Pkgphoto T"}).text
        item = next(i for i in c.get("/api/suggest", params={"q": "Pkgphoto T"}).json()["items"] if i["id"] == p["id"])
        return 'class="photo-pkg"' in page, f'class="av pkg "><img src="{pic}"' in row, item["package_photo"] == pic
    assert shown() == (False, False, False)  # off by default
    assert TestClient(app).post("/settings/package-photos", data={"on": "1"}, follow_redirects=False).status_code != 200
    assert shown() == (False, False, False)  # not without logging in
    try:
        adm.post("/settings/package-photos", data={"on": "1"})
        assert "No photo: show the package" in adm.get("/settings").text
        assert shown() == (True, True, True)
        assert "photo-empty" in c.get(f"/p/{none['id']}").text  # no package: the badge, as before
        assert c.get(f"/api/parts/{p['id']}").json()["photo_url"] is None  # it is not the part's photo
        buf = io.BytesIO()
        Image.new("RGB", (20, 20), "red").save(buf, "PNG")
        assert adm.post(f"/api/parts/{p['id']}/photo", files={"file": ("a.png", buf.getvalue(), "image/png")}).status_code == 200
        assert shown() == (False, False, False)  # its own photo wins
        assert "photo-view" in c.get(f"/p/{p['id']}").text
    finally:
        adm.post("/settings/package-photos", data={})


def test_condition_and_country():
    p = mk("bjt", "Cond T", condition="б/у", country="Японія")
    got = c.get(f"/api/parts/{p['id']}").json()
    assert got["condition"] == "used" and got["country"] == "Японія"
    r = c.post("/api/parts", json={"category": "bjt", "name": "Bad cond", "condition": "напівживий"})
    assert r.status_code == 400 and "Condition" in r.text
    assert c.patch(f"/api/parts/{p['id']}", json={"condition": "new"}).json()["condition"] == "new"
    assert c.patch(f"/api/parts/{p['id']}", json={"condition": None}).json()["condition"] is None
    # search finds by country and condition, in both languages
    c.patch(f"/api/parts/{p['id']}", json={"condition": "used"})
    names = {x["name"] for x in c.get("/api/parts", params={"q": "Японія Cond"}).json()["items"]}
    assert "Cond T" in names
    for word in ("used", "б/у"):
        assert "Cond T" in {x["name"] for x in c.get("/api/parts", params={"q": f"{word} Cond"}).json()["items"]}, word
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    form = adm.get("/p/new").text
    assert 'name="condition" value="new" checked' in form and 'name="country"' in form and "Японія" in form
    r = adm.post("/p/new", data={"category": "bjt", "name": "Form used", "condition": "used", "country": "China"},
                 follow_redirects=False)
    page = adm.get(r.headers["location"]).text
    assert "Used" in page and "China" in page and "used-badge" in page
    r = adm.get("/export/parts.csv")
    assert "Condition" in r.text.splitlines()[0]
    assert re.fullmatch(r"attachment; filename=epmanager-parts-\d{4}-\d\d-\d\d_\d\d-\d\d\.csv",
                        r.headers["content-disposition"])


def test_theme_picker():
    page = TestClient(app).get("/").text
    for key in ("workshop", "light", "latte", "mocha", "gruvbox", "nord"):
        assert f'data-theme-set="{key}"' in page and f'"{key}"' in page.split("</script>")[0]  # the swatch and the check before the first paint
    assert 'data-theme="workshop"' in page and "data-theme-toggle" not in page
    css = TestClient(app).get("/static/style.css").text
    for key in ("light", "latte", "mocha", "gruvbox", "nord"):
        assert f'html[data-theme="{key}"] {{' in css
    assert 'data-theme="dark"' not in css and "--orange" not in css  # no old names left


def test_datasheet_from_part_form():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    form = adm.get("/p/new?category=bjt").text
    assert 'name="datasheet"' in form and 'name="datasheet_url"' in form and "Photo and files" in form and 'name="attachment"' in form
    pdf = b"%PDF-1.4 test datasheet"
    r = adm.post("/p/new", data={"category": "bjt", "name": "DS form T"},
                 files={"datasheet": ("bc547.pdf", pdf, "application/pdf")}, follow_redirects=False)
    pid = int(r.headers["location"].rsplit("/", 1)[1])
    atts = c.get(f"/api/parts/{pid}").json()["attachments"]
    assert len(atts) == 1 and atts[0]["url"].endswith(".pdf")
    # editing: a new file is added to the existing ones; a bad link gives a message, the changes are saved
    adm.post(f"/p/{pid}/edit", data={"category": "bjt", "name": "DS form T2"},
             files={"datasheet": ("other.pdf", b"%PDF-1.4 other", "application/pdf")})
    assert len(c.get(f"/api/parts/{pid}").json()["attachments"]) == 2
    r = adm.post(f"/p/{pid}/edit", data={"category": "bjt", "name": "DS form T3", "datasheet_url": "ftp://x/y.pdf"})
    assert "the datasheet was not" in r.text and c.get(f"/api/parts/{pid}").json()["name"] == "DS form T3"


def test_part_page_is_read_only_and_files_are_managed_in_edit():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    r = adm.post("/p/new", data={"category": "bjt", "name": "RO T"},
                 files={"datasheet": ("a.pdf", b"%PDF-1.4 a", "application/pdf")}, follow_redirects=False)
    pid = int(r.headers["location"].rsplit("/", 1)[1])
    view = adm.get(f"/p/{pid}").text
    # the view page has no file or photo forms, only a link to editing
    assert 'type="file"' not in view and "/attachments/" not in view and f'action="/p/{pid}/photo"' not in view
    assert adm.post(f"/p/{pid}/attachments").status_code in (404, 405)
    edit = adm.get(f"/p/{pid}/edit").text
    att_id = c.get(f"/api/parts/{pid}").json()["attachments"][0]["id"]
    assert f'name="delete_file" value="{att_id}"' in edit
    # ticked "delete": the file is gone, the other changes are saved
    adm.post(f"/p/{pid}/edit", data={"category": "bjt", "name": "RO T2", "delete_file": str(att_id)})
    got = c.get(f"/api/parts/{pid}").json()
    assert got["attachments"] == [] and got["name"] == "RO T2"
    # another part's file cannot be deleted via this part's form
    other = mk("bjt", "RO other")
    c.post(f"/api/parts/{other['id']}/attachments", files={"file": ("b.pdf", b"%PDF-1.4 b")})
    other_att = c.get(f"/api/parts/{other['id']}").json()["attachments"][0]["id"]
    adm.post(f"/p/{pid}/edit", data={"category": "bjt", "name": "RO T2", "delete_file": str(other_att)})
    assert len(c.get(f"/api/parts/{other['id']}").json()["attachments"]) == 1


def test_package_images():
    from app.domain import packages as P
    from app.domain.categories import get_category
    with SessionLocal() as db:
        res, caps, xtal = (get_category(db, s) for s in ("resistors-smd", "caps-ceramic", "crystals"))
        assert P.image_url("0805", res).endswith("/r-0805.png") and P.image_url("0805", caps).endswith("/c-0805.png")
        assert P.image_url("D2PAK (TO-263)").endswith("/d2pak.png") and P.image_url("sot23").endswith("/sot-23.png")
        for v in ("3215", "3225", "5032", "7050"):  # crystals have a picture both in the catalog and in the crystals category
            assert P.image_url(v, None).endswith(f"/xtal-{v}.png") and P.image_url(v, xtal), v
        assert P.image_url("Module") == "" and P.image_url("Модуль") == "" and P.image_url("") == ""


def test_transistor_packages_upgrade_and_images():
    from app.domain import packages as P
    from app.models import AttributeDef
    from app.seed import TR_PKG, choice_upgrades, seed
    olds = [k for k, v in choice_upgrades().items() if v == TR_PKG]
    assert olds[-1].startswith("TO-92\nTO-18\n") and olds[-1].count("\n") == 24  # the list of the previous version
    assert set(olds[-1].split("\n")) < set(TR_PKG.split("\n"))
    old = olds[0]
    with SessionLocal() as db:
        from sqlalchemy import select
        bjt_pkg = next(a for a in db.scalars(select(AttributeDef).where(AttributeDef.key == "package"))
                       if a.category.slug == "bjt")
        bjt_pkg.choices = old  # as in a database made before the update
        db.commit()
        seed(db)
        db.refresh(bjt_pkg)
        assert bjt_pkg.choices == TR_PKG and "SOT-323 (SC-70)" in bjt_pkg.choice_list
        bjt_pkg.choices = olds[-1].replace("\n", "\r\n")  # the category was once saved in the form
        db.commit()
        seed(db)
        db.refresh(bjt_pkg)
        assert bjt_pkg.choices == TR_PKG
        bjt_pkg.choices = "TO-92\nMy package"  # changed by hand: left alone
        db.commit()
        seed(db)
        db.refresh(bjt_pkg)
        assert bjt_pkg.choices == "TO-92\nMy package"
        bjt_pkg.choices = TR_PKG
        db.commit()
    for v in TR_PKG.split("\n"):
        assert P.image_url(v), v


def test_to92s_is_not_to92():
    from app.domain import kicad, pick
    from app.domain import packages as P
    for typed in ("TO-92S", "to92s", "TO 92 S"):
        assert P.image_url(typed).endswith("/to-92s.png"), typed
    assert P.image_url("TO-92").endswith("/to-92.png") and P.note("TO-92S")
    assert kicad.FOOTPRINTS["to-92s"] == "Package_TO_SOT_THT:TO-92S"
    assert pick.body("Package_TO_SOT_THT:TO-92S") == pick.body("TO-92S") != pick.body("Package_TO_SOT_THT:TO-92_Inline")


def test_old_and_rare_transistor_packages():
    from app.domain import kicad, pick
    from app.domain import packages as P
    from app.seed import TR_PKG
    rare = next(values for title, values in P.CATALOG if title == "Transistors: old and rare packages")
    assert len(rare) == 21 and set(rare) <= set(TR_PKG.split("\n"))
    for v in rare:
        assert P.image_url(v).endswith(f"/{v.lower()}.png") and P.note(v), v
    groups = P.picker(None, TR_PKG.split("\n"))
    assert groups[0][1][:3] == ["TO-92", "TO-92S", "TO-18"] and groups[1][1] == rare  # the usual ones come first
    assert P.image_url("КТ-13").endswith("/kt-13.png") and P.image_url("ТО-92").endswith("/to-92.png")  # Cyrillic letters
    assert P.image_url("Циліндр 2×6").endswith("/xtal-2x6.png")
    assert P.image_url("TO-226AA").endswith("/to-92.png") and P.image_url("TO-92L").endswith("/to-226.png")
    for v in ("TO-5", "TO-8", "TO-46", "TO-52", "TO-72", "TO-218", "TO-226"):  # a BOM line from KiCad fits the part
        assert pick.body(kicad.FOOTPRINTS[v.lower()]) == pick.body(v), v
    for v in ("SOT-416", "SOT-723", "SOT-553", "SOT-563", "SOT-346", "SOT-457"):
        assert P.image_url(v).endswith(f"/{v.lower()}.png") and P.note(v), v
        assert pick.body(kicad.FOOTPRINTS[v.lower()])[0] == pick.body(v)[0], v
    for rohm, usual in {"UMT3": "SOT-323", "umt6": "SOT-363", "SST3": "SOT-23", "MPT3": "SOT-89", "CPT3": "DPAK", "LPTS": "D2PAK",
                        "SOP8": "SO-8", "TO-220FN": "TO-220F", "SPT": "TO-92S", "VMT3": "SOT-723", "EMT6": "SOT-563",
                        "SMT3": "SC-59", "SC-74": "SOT-457", "SC-75A": "SOT-416"}.items():
        assert P.image_url(rohm) == P.image_url(usual) != "", rohm
        if rohm != "SOP8":  # there are wide SOP-8 too
            assert pick._same_body(pick.body(rohm), pick.body(kicad.FOOTPRINTS[P.image_name(usual)])), rohm
    assert pick.body("SC-74A-5_1.55x2.9mm_P0.95mm") == pick.body("SMT5") == pick.body("SOT-23-5")
    from types import SimpleNamespace as NS
    from app.models import Category
    for slug, pads in (("transistors", "Package_TO_SOT_THT:TO-5-3"), ("opamps", "")):  # an op amp in TO-5 has 8 leads
        cat = Category(name=slug, slug=slug)
        assert kicad.auto_footprint(NS(attrs={"package": "TO-5"}, category=cat)) == pads
    assert "umt3" in P.other_names("SOT-323 (SC-70)").split() and P.other_names("My package") == ""
    assert pick.body("SC-74A")[0] != pick.body("SC-74")[0] and pick.body("SOT-523") != pick.body("SOT-416")
    assert pick.body("TO-52") != pick.body("TO-5") and pick.body("TO-226") != pick.body("TO-92")


def test_ic_packages():
    from app.domain import packages as P
    from app.seed import IC_PKG, REG_PKG
    no_model = {"Module"}  # not a package; PLCC are our own models (tools/package_custom.py), KiCad has none
    for v in IC_PKG.split("\n") + REG_PKG.split("\n"):
        assert bool(P.image_url(v)) == (v not in no_model), v
    assert P.image_url("tssop16").endswith("/tssop-16.png") and P.image_url("TSSOP").endswith("/tssop.png")  # old values too
    assert P.note("LQFP-144") == "144 pins · SMD" and P.note("DIP-24W") == "24 pins · through-hole"
    assert P.image_url("PLCC-44").endswith("/plcc-44.png") and P.note("PLCC-44") == "44 pins · J-leads"
    groups = P.picker(None, IC_PKG.split("\n"))
    titles = [t for t, _ in groups]
    assert titles[0] == "ICs: through-hole" and "More: Diodes" in titles  # a long list is split into groups
    own = [v for t, vs in groups if not t.startswith("More:") for v in vs]
    assert sorted(own) == sorted(IC_PKG.split("\n"))  # every option of the category exactly once


def test_opto_inductor_crystal_packages():
    from sqlalchemy import select
    from app.domain import packages as P
    from app.domain.categories import get_category
    from app.models import AttributeDef
    from app.seed import IC_PKG, L_PKG, OPTO_PKG, XTAL_PKG, choice_upgrades, seed, tr_choices
    # older versions were Ukrainian-only: their lists upgrade to the current Ukrainian ones
    ic_uk, xtal_uk = tr_choices(IC_PKG, "uk"), tr_choices(XTAL_PKG, "uk")
    assert "Модуль" in ic_uk and "Циліндр 2×6" in xtal_uk
    old_ic = next(k for k, v in choice_upgrades().items() if v == ic_uk)
    old_xtal = next(k for k, v in choice_upgrades().items() if v == xtal_uk)
    with SessionLocal() as db:
        pk = {a.category.slug: a for a in db.scalars(select(AttributeDef).where(AttributeDef.key == "package"))}
        opto, ind, xtal, timers = pk["optocouplers"], pk["inductors-smd"], pk["crystals"], pk["timer-ics"]
        # as in a database made before the update: optocouplers have the generic IC list, inductors none
        opto.choices, ind.kind, ind.choices, xtal.choices, timers.choices = old_ic, "text", "", old_xtal, old_ic
        db.commit()
        seed(db)
        for a in (opto, ind, xtal, timers):
            db.refresh(a)
        assert opto.choices == OPTO_PKG and timers.choices == ic_uk and xtal.choices == xtal_uk
        assert ind.kind == "choice" and ind.choices == L_PKG
        ind.choices = "My list"  # changed by hand: left alone
        db.commit()
        seed(db)
        db.refresh(ind)
        assert ind.choices == "My list"
        ind.choices, timers.choices, xtal.choices = L_PKG, IC_PKG, XTAL_PKG
        db.commit()
        fam = {s: P.family(get_category(db, s)) for s in ("optocouplers", "inductors-smd", "crystals")}
        assert P.note("6045", get_category(db, "inductors-smd")) == "6×6 mm · shielded"
    for slug, lst in (("optocouplers", OPTO_PKG), ("inductors-smd", L_PKG), ("crystals", XTAL_PKG), ("crystals", xtal_uk)):
        for v in lst.split("\n"):
            assert P.image_name(v, fam[slug]), v
    assert P.image_url("DB (DIP-4)").endswith("/bridge-dip4.png") and P.image_url("DIP-4").endswith("/dip-4.png")
    assert P.image_url("CD54").endswith("/l-cd.png")
    for g, items in P.CATALOG:  # every catalog option has a picture
        for v in items:
            assert P.image_url(v), (g, v)


def test_package_images_in_folders():
    import sys
    from pathlib import Path
    from app.domain import packages as P
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    from package_models import folder
    files = list(P.IMG_DIR.rglob("*.png"))
    assert not list(P.IMG_DIR.glob("*.png"))  # nothing in the root, only folders
    assert len(files) == len(P.AVAILABLE)  # picture names do not repeat across folders
    for f in files:
        assert f.parent.name == folder(f.stem), f
    assert P.image_url("DIP-8") == "/static/packages/ics/dip-8.png"
    assert P.image_url("0805", None) == "/static/packages/resistors/r-0805.png"


def test_any_files_from_part_form():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    r = adm.post("/p/new", data={"category": "bjt", "name": "Files T"}, follow_redirects=False,
                 files=[("attachment", ("firmware.zip", b"PK\x03\x04 zip", "application/zip")),
                        ("attachment", ("schematic.kicad_sch", b"(kicad_sch)", "application/octet-stream")),
                        ("attachment", ("evil.html", b"<script>alert(1)</script>", "text/html")),
                        ("attachment", ("", b"", "application/octet-stream"))])  # an empty field is skipped
    pid = int(r.headers["location"].rsplit("/", 1)[1])
    atts = c.get(f"/api/parts/{pid}").json()["attachments"]
    urls = sorted(a["url"].rsplit(".", 1)[1] for a in atts)
    assert urls == ["bin", "kicad_sch", "zip"]  # .html is not served as a page, only as a download
    assert adm.get(f"/p/{pid}").text.count('class="file-open"') == 3


def test_guess_category_weak_spots():
    from app.domain.guess import guess_category
    from app.domain.search.normalize import unit_hint
    # ordinary Ukrainian words that end like a unit are not values ("button" is not kiloamps); "uH" and "Ω" are units
    assert unit_hint("кнопка") is None and unit_hint("гребінка") is None
    assert unit_hint("10uH") == "H" and unit_hint("4.7Ω") == "Ω" and unit_hint("R47") == "Ω" and unit_hint("10кОм") == "Ω"
    cases = {
        "мікрокнопка": "switches", "гребінка PLS-40": "connectors", "міст 2А": "bridges", "зенер 12V": "zeners",
        "1000uF 16V": "caps-electrolytic", "Конденсатор 100 мкФ 25В": "caps-electrolytic", "10uF 0805": "caps-ceramic",
        "22pF": "caps-ceramic", "supercapacitor 2.7V 10F": "supercaps", "X2 0.1uF 275VAC": "caps-film",
        "резистор 5 Вт 10 Ом": "resistors-power", "шунт 0.1 Ом": "resistors-power", "С2-23 10 кОм": "resistors-tht",
        "10uH": ("inductors-tht", "inductors-smd"), "CD54 22uH": "inductors-smd", "SK6812": "leds-addressable",
        "SS34": "diodes-schottky", "3296W 103": "trimmers", "B10K": "pots", "EC11": "encoders",
        "step-down": "dc-dc", "SRD-05VDC-SL-C": "relays", "DC jack 5.5x2.1": "connectors",
    }
    with SessionLocal() as db:
        for text, want in cases.items():
            got = guess_category(db, text)
            assert got and got.slug in (want if isinstance(want, tuple) else (want,)), (text, got and got.slug)


def test_review_fixes_redirect_quantity_and_forms():
    from app.web.account import safe_next
    # browsers drop tabs/newlines from addresses: "/\t/evil.com" would become "//evil.com"
    for bad_url in ("/\t/evil.com", "/\r/evil.com", "/\\evil.com", "//evil.com", "http://evil.com", "/a\x00"):
        assert not safe_next(bad_url), repr(bad_url)
    assert safe_next("/c/resistors?sort=qty")
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    r = adm.post("/login", data={"password": PW, "next": "/\t/evil.com"}, follow_redirects=False)
    assert r.headers["location"] == "/"

    p = mk("bjt", "Review Q", {}, quantity=10)
    edit = adm.get(f"/p/{p['id']}/edit").text
    assert 'name="quantity_orig" value="10"' in edit
    adm.post(f"/p/{p['id']}/adjust", data={"delta": "-1"})  # taken in another tab while the form was open
    adm.post(f"/p/{p['id']}/edit", data={"category": "bjt", "name": "Review Q2", "quantity": "10", "quantity_orig": "10"})
    got = c.get(f"/api/parts/{p['id']}").json()
    assert got["name"] == "Review Q2" and got["quantity"] == 9  # the quantity did not go back to 10
    adm.post(f"/p/{p['id']}/edit", data={"category": "bjt", "name": "Review Q2", "quantity": "15", "quantity_orig": "10"})
    assert c.get(f"/api/parts/{p['id']}").json()["quantity"] == 15  # changed in the form itself: saved

    r = adm.post(f"/p/{p['id']}/adjust", data={"delta": "abc"}, headers={"Accept": "application/json"})
    assert r.status_code == 400 and "whole number" in r.json()["error"]
    r = adm.post(f"/p/{p['id']}/adjust", data={"delta": str(10**12)}, headers={"Accept": "application/json"})
    assert r.status_code == 400 and "too large" in r.json()["error"]

    # a form error with a chosen file: say that files must be chosen again
    r = adm.post("/p/new", data={"category": "bjt", "name": ""},
                 files={"datasheet": ("a.pdf", b"%PDF-1.4 a", "application/pdf")})
    assert "Choose the photo and files again" in r.text

    # broken location and category numbers are not a 500
    assert adm.post("/locations/save", data={"name": "X", "parent_id": "abc"}).status_code == 400
    r = adm.post("/locations/save", data={"name": "Review loc", "parent_id": "999999"}, follow_redirects=False)
    assert r.status_code == 303
    assert all(loc["name"] != "Review loc" for loc in c.get("/api/locations").json())
    r = adm.post("/settings/categories/0", data={"name": "Rv", "slug": "rv-cat", "parent_id": "abc"}, follow_redirects=False)
    assert r.status_code == 303 and c.get("/api/categories").json() and not any(
        x["slug"] == "rv-cat" for x in c.get("/api/categories").json())


def test_password_change_logs_out_other_sessions():
    from app.auth import new_recovery_code, set_password
    from app.db import SessionLocal as S
    a, b = TestClient(app), TestClient(app)
    for cl in (a, b):
        cl.post("/login", data={"password": PW})
        assert cl.get("/settings", follow_redirects=False).status_code == 200
    # a changes the password: a stays admin, b does not
    r = a.post("/settings/password", data={"old": PW, "new": "other-pass", "new2": "other-pass"})
    assert "Other logins were reset" in r.text
    assert a.get("/settings", follow_redirects=False).status_code == 200
    assert b.get("/settings", follow_redirects=False).status_code == 303
    assert b.post("/api/parts", json={"category": "bjt", "name": "X"}).status_code == 401  # in the API too
    # the password was reset by the command on the server: a is logged out too
    with S() as db:
        set_password(db, PW)
    assert a.get("/settings", follow_redirects=False).status_code == 303
    # via the recovery code: the new login works, the old one does not
    for cl in (a, b):
        cl.post("/login", data={"password": PW})
    with S() as db:
        code = new_recovery_code(db)
    a.post("/forgot", data={"code": code, "new": "third-pass", "new2": "third-pass"})
    assert a.get("/settings", follow_redirects=False).status_code == 200
    assert b.get("/settings", follow_redirects=False).status_code == 303
    with S() as db:
        set_password(db, PW)  # restore the password for the other tests


def test_old_style_session_is_not_admin():
    from app.auth import is_admin
    from types import SimpleNamespace
    req = SimpleNamespace(session={"is_admin": True}, state=SimpleNamespace())
    assert is_admin(req) is False and "is_admin" not in req.session  # sessions from before the update must log in again


def test_catalog_views_are_remembered():
    v = TestClient(app)  # a visitor, not logged in
    assert 'class="cat-grid"' in v.get("/catalog").text  # large cards by default
    r = v.get("/catalog", params={"view": "list"})
    assert 'class="cat-list"' in r.text and r.cookies.get("ecm_catview") == "list"
    assert 'class="cat-list"' in v.get("/catalog").text  # remembered by the browser
    compact = v.get("/catalog", params={"view": "compact"}).text  # only the sections, without subcategories
    assert 'class="cat-list sections-only"' in compact and "/c/resistors\"" in compact and "/c/resistors-tht\"" not in compact
    assert "/c/resistors-tht\"" in v.get("/catalog", params={"view": "list"}).text
    assert 'class="cat-grid small"' in v.get("/catalog", params={"view": "small"}).text
    r = v.get("/catalog", params={"view": "nonsense"})  # an unknown view changes nothing
    assert 'class="cat-grid small"' in r.text and "ecm_catview" not in r.cookies
    # the default for those who have not chosen: Settings, admin only
    assert TestClient(app).post("/settings/catalog-view", data={"view": "list"},
                                follow_redirects=False).status_code == 303
    assert 'class="cat-grid"' in TestClient(app).get("/catalog").text
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    try:
        adm.post("/settings/catalog-view", data={"view": "list"})
        assert 'class="cat-list"' in TestClient(app).get("/catalog").text
        assert 'class="cat-grid small"' in v.get("/catalog").text  # a visitor's own choice wins
        assert "Choose a view" in adm.post("/settings/catalog-view", data={"view": "huge"}).text
    finally:
        adm.post("/settings/catalog-view", data={"view": "large"})


def test_new_category_order_follows_its_siblings():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    from sqlalchemy import select
    from app.models import Category
    with SessionLocal() as db:
        parent = db.scalar(select(Category).where(Category.slug == "resistors"))
        last = max(c.sort for c in parent.children)
        top = max(c.sort for c in db.scalars(select(Category).where(Category.parent_id.is_(None))))
    page = adm.get(f"/settings/categories/0?parent={parent.id}").text
    assert f'name="sort" type="number" value="{(last // 10 + 1) * 10}"' in page and 'data-slug-from="name"' in page
    assert f'name="sort" type="number" value="{(top // 10 + 1) * 10}"' in adm.get("/settings/categories/0").text
    assert 'data-slug-from' not in adm.get(f"/settings/categories/{parent.id}").text  # an existing code stays put


def test_categories_reorder_by_drag():
    from sqlalchemy import select
    from app.models import Category
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    with SessionLocal() as db:
        parent = db.scalar(select(Category).where(Category.slug == "resistors"))
        before = [c.id for c in sorted(parent.children, key=lambda c: (c.sort, c.name.lower()))]
        other = db.scalar(select(Category).where(Category.slug == "bjt")).id
    new = list(reversed(before))
    r = adm.post("/settings/categories/reorder", data={"parent": str(parent.id), "ids": [str(i) for i in new]})
    assert r.status_code == 200 and r.json() == {"ok": True}
    with SessionLocal() as db:
        kids = db.get(Category, parent.id).children
        assert [c.id for c in sorted(kids, key=lambda c: c.sort)] == new and sorted(c.sort for c in kids) == [
            i * 10 for i in range(len(new))]
    # a stale page (a missing sibling, a foreign category) changes nothing
    assert adm.post("/settings/categories/reorder", data={"parent": str(parent.id), "ids": [str(i) for i in new[:-1]]}
                    ).status_code == 409
    assert adm.post("/settings/categories/reorder", data={"parent": str(parent.id),
                                                          "ids": [str(i) for i in new[:-1]] + [str(other)]}).status_code == 409
    assert adm.post("/settings/categories/reorder", data={"parent": "x", "ids": ["1"]}).status_code == 400
    assert TestClient(app).post("/settings/categories/reorder", data={"parent": str(parent.id), "ids": [str(i) for i in before]},
                                follow_redirects=False).status_code == 303  # admin only
    adm.post("/settings/categories/reorder", data={"parent": str(parent.id), "ids": [str(i) for i in before]})
    # the top level too
    with SessionLocal() as db:
        tops = [c.id for c in sorted(db.scalars(select(Category).where(Category.parent_id.is_(None))),
                                     key=lambda c: (c.sort, c.name.lower()))]
    assert adm.post("/settings/categories/reorder", data={"parent": "", "ids": [str(i) for i in tops]}).status_code == 200
    assert 'data-reorder="/settings/categories/reorder"' in adm.get("/settings/categories").text


def test_at_most_ten_levels_of_subcategories():
    from app.domain.categories import MAX_DEPTH
    assert MAX_DEPTH == 10
    cats = lambda: {x["slug"]: x for x in c.get("/api/categories").json()}  # noqa: E731
    parent = c.post("/api/categories", json={"name": "Depth 0", "slug": "depth-0"}).json()
    chain = [parent]
    for n in range(1, MAX_DEPTH + 1):  # levels 1…10 are fine
        r = c.post("/api/categories", json={"name": f"Depth {n}", "slug": f"depth-{n}", "parent": chain[-1]["slug"]})
        assert r.status_code == 200, (n, r.text)
        chain.append(r.json())
    r = c.post("/api/categories", json={"name": "Depth 11", "slug": "depth-11", "parent": chain[-1]["slug"]})
    assert r.status_code in (400, 422) and "At most 10 levels" in r.text and "depth-11" not in cats()
    # moving a category under the last level is refused too, and it stays where it was
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    other = c.post("/api/categories", json={"name": "Side", "slug": "depth-side", "parent": "depth-2"}).json()
    page = adm.post(f"/settings/categories/{other['id']}", data={"name": "Side", "slug": "depth-side",
                                                                 "parent_id": str(chain[MAX_DEPTH]["id"])},
                    follow_redirects=True).text
    assert "At most 10 levels" in page and cats()["depth-side"]["parent"] == "depth-2"
    # the last level gets no "+ subcategory"
    page = adm.get("/settings/categories").text
    assert f'href="/settings/categories/0?parent={chain[MAX_DEPTH]["id"]}"' not in page
    assert f'href="/settings/categories/0?parent={chain[MAX_DEPTH - 1]["id"]}"' in page
    # categories named by numbers ("Depth 0") do not catch words that merely start with that number ("0603")
    assert c.get("/api/guess-category", params={"text": "100n 0603"}).json()["category"] == "caps-ceramic"
    for x in [other, *reversed(chain)]:  # leave the tree as it was for the other tests
        adm.post(f"/settings/categories/{x['id']}/delete")
    assert not [s for s in cats() if s.startswith("depth-")]


def test_categories_sort_by_name_on_every_level():
    from sqlalchemy import select
    from app.models import Category
    from app.domain.categories import name_order
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    with SessionLocal() as db:
        before = {c.id: c.parent_id for c in db.scalars(select(Category))}
    assert adm.post("/settings/categories/sort-by-name", follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        cats = list(db.scalars(select(Category)))
        assert {c.id: c.parent_id for c in cats} == before  # nothing moved to another parent
        by_parent = {}
        for x in cats:
            by_parent.setdefault(x.parent_id, []).append(x)
        for kids in by_parent.values():
            ordered = sorted(kids, key=lambda x: x.sort)
            assert [x.name for x in ordered] == sorted([x.name for x in kids], key=name_order)
            assert [x.sort for x in ordered] == [i * 10 for i in range(len(kids))]
    assert TestClient(app).post("/settings/categories/sort-by-name", follow_redirects=False).status_code == 303


def test_settings_show_this_browsers_view():
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    adm.get("/catalog", params={"view": "list"})  # chosen on the page
    page = adm.get("/settings").text
    assert "In this browser now: List" in page  # the default stays large cards, the note says what is shown here
    r = adm.post("/settings/catalog-view", data={"view": "small"}, follow_redirects=False)
    assert r.cookies.get("ecm_catview") == "small"  # saving the default sets it in this browser too
    assert "In this browser now" not in adm.get("/settings").text.split("View of the storage locations")[0]
    adm.post("/settings/catalog-view", data={"view": "large"})


def test_datasheet_links_to_the_home_network_are_refused():
    import pytest
    from app.domain import files
    from app.domain.errors import ValidationError
    for url in ("http://127.0.0.1:8000/settings", "http://localhost/x.pdf", "http://192.168.1.1/", "http://[::1]/a.pdf",
                "http://169.254.169.254/latest"):
        with pytest.raises(ValidationError, match="local network"):
            files.download_url(url)
    assert files._public_host("https://8.8.8.8/x.pdf")


def test_a_part_without_a_photo_shows_its_category_badge():
    sub, top = mk("mosfet", "Badge MOSFET", quantity=1), mk("resistors", "Badge resistor", quantity=1)
    try:
        page = c.get(f"/p/{sub['id']}")
        assert page.status_code == 200 and 'class="drop-letter" aria-hidden="true">M<' in page.text
        assert "drop-letter sym" in c.get(f"/p/{top['id']}").text  # a section: its schematic symbol
    finally:
        for p in (sub, top):
            c.request("DELETE", f"/api/parts/{p['id']}")


def test_a_moved_location_goes_last_among_its_new_neighbours():
    from app.domain import locations as L
    from app.models import Location
    with SessionLocal() as db:
        a = L.save_location(db, None, "Move test A", None)
        b = L.save_location(db, None, "Move test B", None)
        a1 = L.save_location(db, None, "A1", a)
        a2 = L.save_location(db, None, "A2", a)
        b1 = L.save_location(db, None, "B1", b)
        L.save_location(db, b1, "B1", a)  # moved into A
        kids = sorted(db.get(Location, a.id).children, key=lambda x: x.sort)
        assert [k.name for k in kids] == ["A1", "A2", "B1"] and len({k.sort for k in kids}) == 3
        for loc in (a, b):
            L.delete_location(db, db.get(Location, loc.id))


def test_locations_have_a_collapsed_list():
    from app.domain import locations as L
    from app.models import Location
    with SessionLocal() as db:
        top = L.save_location(db, None, "Compact top", None)
        L.save_location(db, None, "Compact inner", top)
        tid = top.id
    page = c.get("/locations", params={"view": "compact"}).text
    assert "sections-only" in page and "Compact top" in page and "Compact inner" not in page
    assert "Compact inner" in c.get("/locations", params={"view": "list"}).text
    with SessionLocal() as db:
        L.delete_location(db, db.get(Location, tid))


def test_suggestions_show_the_category_badge():
    p = mk("resistors-smd", "Suggest badge 4k7", {"resistance": "4k7"}, quantity=1)
    try:
        items = c.get("/api/suggest", params={"q": "Suggest badge"}).json()["items"]
        it = next(i for i in items if i["id"] == p["id"])
        assert it["symbol"] == "" and it["letter"] == "S"  # a subcategory: its own letter (SMD)
        assert "icon" not in it
        cat = c.get("/api/categories").json()
        flat = cat if isinstance(cat, list) else cat.get("items", cat.get("categories", []))
        assert next(x for x in flat if x["slug"] == "resistors")["icon"] == "resistors"
    finally:
        c.request("DELETE", f"/api/parts/{p['id']}")


def test_categories_made_through_the_api_follow_the_form_rules():
    r = c.post("/api/categories", json={"name": "API icon", "slug": "api-icon", "icon": "<b>x</b>"})
    assert r.status_code in (200, 201) and r.json()["icon"] == ""  # not a symbol: automatic (the first letter)
    r2 = c.post("/api/categories", json={"name": "API icon 2", "slug": "api-icon-2", "icon": "relays"})
    assert r2.json()["icon"] == "relays"
    with SessionLocal() as db:
        from app.models import Category
        a, b = db.query(Category).filter_by(slug="api-icon").one(), db.query(Category).filter_by(slug="api-icon-2").one()
        assert b.sort == a.sort + 10  # the newer one goes after the older one, not at a fixed 500
        db.delete(a); db.delete(b); db.commit()


def test_a_link_with_a_broken_port_is_refused_cleanly():
    import pytest
    from app.domain import files
    from app.domain.errors import ValidationError
    with pytest.raises(ValidationError):
        files.download_url("http://example.com:99999/x.pdf")


def test_security_gaps(monkeypatch):
    """Found by attacking a copy of the site: DNS that changes its mind, a picture bomb, a formula in the CSV,
    a huge registration of an MCP app."""
    import socket
    from PIL import Image
    from app.domain import ValidationError, files
    from app.web.pages import _csv_text
    srv = socket.create_server(("127.0.0.1", 0))
    port, asked, real = srv.getsockname()[1], [], socket.getaddrinfo

    def answer():
        k, _addr = srv.accept()
        k.settimeout(5)
        asked.append(k.recv(100))  # b"": the connection was closed before anything was asked
        k.close()
    th = threading.Thread(target=answer, daemon=True)
    th.start()
    names = iter(["93.184.216.34"])
    monkeypatch.setattr(files.urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, *a, **k: real(
        next(names, "127.0.0.1") if h == "rebind.example" else h, *a, **k))
    with pytest.raises(ValidationError, match="local network"):
        files.download_url(f"http://rebind.example:{port}/a.pdf")
    th.join(5)
    srv.close()
    assert asked == [b""]
    assert not files._public_host("http://[64:ff9b::c0a8:101]/") and not files._public_host("http://[::ffff:192.168.1.1]/")
    assert files._public_host("http://[2606:4700:4700::1111]/")

    bomb = io.BytesIO()
    Image.new("1", (9000, 9000)).save(bomb, "PNG")
    with pytest.raises(ValidationError, match="megapixels"):
        files._store_photo(bomb.getvalue(), "bomb")
    big = io.BytesIO()
    Image.new("RGB", (9000, 7000), "red").save(big, "JPEG")  # 63 megapixels from a phone are fine
    files._store_photo(big.getvalue(), "bigjpeg")
    with Image.open(files.MEDIA_DIR / "photos" / "bigjpeg.jpg") as im:
        assert im.size == (1600, 1244)

    assert _csv_text("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _csv_text("+1|cmd!A0").startswith("'")
    assert _csv_text("-12V") == "-12V" and _csv_text(None) == ""
    for uris in (["http://localhost:1/" + "a" * 600], ["http://localhost:1/cb"] * 11):
        assert TestClient(app).post("/oauth/register", json={"redirect_uris": uris}).status_code == 400
