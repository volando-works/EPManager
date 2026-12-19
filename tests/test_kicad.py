"""KiCad HTTP library: what KiCad receives, and how the symbol and footprint are picked."""
import os
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import set_password  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

PW = "secret123"
V1 = "/api/kicad/en/v1"
created = []


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})  # API changes need a login on the site


def teardown_module():
    """The test files share one database, and the search tests count parts."""
    for part_id in created:
        c.request("DELETE", f"/api/parts/{part_id}")


def add(category, name, attrs=None, **data):
    r = c.post("/api/parts", json={"category": category, "name": name, "attrs": attrs or {}, **data})
    assert r.status_code == 201, r.text
    created.append(r.json()["id"])
    return r.json()


def kicad(category, attrs=None, **data):
    """(symbol, footprint) that KiCad gets for a part."""
    got = add(category, "KiCad test", attrs, **data)["kicad"]
    return got["symbol"], got["footprint"]


def rows(category):
    cat = next(x for x in c.get("/api/categories").json() if x["slug"] == category)
    return c.get(f"{V1}/parts/category/{cat['id']}.json").json()


def strings_only(x):
    if isinstance(x, dict):
        return all(strings_only(v) for v in x.values())
    return all(strings_only(v) for v in x) if isinstance(x, list) else isinstance(x, str)


def test_library_file_points_here():
    r = c.get("/api/kicad/epmanager.kicad_httplib", headers={"Accept-Language": "uk"})
    assert "epmanager.kicad_httplib" in r.headers["content-disposition"]
    src = r.json()["source"]
    assert src["api_version"] == "v1" and src["root_url"] == "http://testserver/api/kicad/uk"
    root = c.get(src["root_url"] + "/v1/")
    assert root.status_code == 200 and {"categories", "parts"} <= set(root.json())


def test_choosing_and_placing_a_part():
    p = add("resistors-smd", "Resistor A", {"resistance": "4k7", "package": "0805", "tolerance": "1"},
            quantity=200, mpn="RC0805-4K7")
    cats = c.get(f"{V1}/categories.json").json()
    assert strings_only(cats) and any(x["name"] == "Resistors / SMD" for x in cats)
    assert not any(x["name"] == "Relays" for x in cats)  # empty categories are not shown

    listed = rows("resistors-smd")
    assert strings_only(listed)
    row = next(x for x in listed if x["id"] == str(p["id"]))
    desc = row["description"]
    # KiCad searches only the name and the description, so all of it must be here
    for text in ("in stock", "4.7 kΩ", "4.7k", "4k7", "0805", "RC0805-4K7"):
        assert text in desc, desc
    assert "200" not in desc  # KiCad 10 keeps the description in the schematic, where a count would grow old
    c.patch(f"/api/parts/{p['id']}", json={"quantity": 0})
    assert "out of stock" in next(x for x in rows("resistors-smd") if x["id"] == str(p["id"]))["description"]
    c.patch(f"/api/parts/{p['id']}", json={"quantity": 200})

    d = c.get(f"{V1}/parts/{p['id']}.json").json()
    assert strings_only(d)
    assert d["symbolIdStr"] == "Device:R"
    assert d["fields"]["value"] == {"value": "4.7k", "visible": "True"}
    assert d["fields"]["footprint"]["value"] == "Resistor_SMD:R_0805_2012Metric"
    assert d["fields"]["EPManager"]["value"].endswith(f"/p/{p['id']}")
    assert "200" not in d["description"]  # the stock would become outdated in the project
    # KiCad 10 takes the whole part from the list and does not ask for the rest
    assert {**row, "description": "", "fields": {**row["fields"], "description": ""}} \
        == {**d, "description": "", "fields": {**d["fields"], "description": ""}}
    assert c.get(f"{V1}/parts/999999.json").status_code == 404


def test_names_are_unique_and_allowed():
    """KiCad finds a part by name: with two equal names it would place the wrong one."""
    a, b = add("timer-ics", "NE555 1/2"), add("rtc", "NE555 1/2")
    na, nb = (c.get(f"{V1}/parts/{x['id']}.json").json()["name"] for x in (a, b))
    assert na == "NE555 1_2" and nb == f"NE555 1_2 #{b['id']}"
    assert next(x for x in rows("rtc") if x["id"] == str(b["id"]))["name"] == nb


def test_automatic_symbols_and_footprints():
    assert kicad("resistors-tht", {"power": "1/4"}) == ("Device:R", "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal")
    assert kicad("resistors-tht") == ("Device:R", None)
    assert kicad("caps-ceramic", {"package": "0603"}) == ("Device:C", "Capacitor_SMD:C_0603_1608Metric")
    assert kicad("caps-electrolytic", {"size": "6.3x11"}) == ("Device:C_Polarized", "Capacitor_THT:CP_Radial_D6.3mm_P2.50mm")
    assert kicad("caps-electrolytic", {"size": "6.3x5", "mount": "SMD"}) == ("Device:C_Polarized", None)
    assert kicad("caps-tantalum", {"package": "A (3216)"}) == ("Device:C_Polarized", "Capacitor_Tantalum_SMD:CP_EIA-3216-18_Kemet-A")
    assert kicad("diodes-schottky", {"package": "SMA"}) == ("Device:D_Schottky", "Diode_SMD:D_SMA")
    assert kicad("tvs", {"bidirectional": True, "package": "SMB"}) == ("Device:D_TVS", "Diode_SMD:D_SMB")
    assert kicad("diodes-rectifier", {"package": "TO-220"})[1] == "Package_TO_SOT_THT:TO-220-2_Vertical"
    assert kicad("leds-tht", {"size": "5 mm", "color": "Red"}) == ("Device:LED", "LED_THT:LED_D5.0mm")
    assert kicad("crystals", {"package": "3225"}) == ("Device:Crystal_GND24", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm")
    # ICs and transistors: the footprint follows from the package, the symbol does not
    assert kicad("mosfet", {"package": "DPAK (TO-252)"}) == (None, "Package_TO_SOT_SMD:TO-252-2")
    assert kicad("opamps", {"package": "SOIC-8"}) == (None, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")


def test_no_guess_where_it_could_be_wrong():
    assert kicad("leds-smd", {"color": "RGB", "package": "0805"}) == (None, None)
    assert kicad("leds-tht", {"color": "Двоколірний", "size": "5 мм"}) == (None, None)
    assert kicad("diodes-signal", {"package": "SOT-23"})[0] is None
    assert kicad("crystals", {"type": "Oscillator", "package": "3225"}) == (None, None)
    assert kicad("opamps", {"package": "QFN-16"}) == (None, None)
    assert kicad("resistor-arrays", {"package": "0805"}) == (None, None)
    assert "no KiCad symbol set" in next(x for x in rows("mosfet"))["description"]


def test_sizes_that_mean_different_things():
    """The same size in another category, or a package that is made in several widths."""
    assert kicad("inductors-smd", {"package": "2520"}) == ("Device:L", None)  # not the crystal 2520
    assert kicad("leds-smd", {"package": "3225"}) == ("Device:LED", None)
    assert kicad("diodes-schottky", {"package": "DPAK (TO-252)"}) == ("Device:D_Schottky", None)
    assert kicad("avr", {"package": "DIP-28"})[1] == "Package_DIP:DIP-28_W7.62mm"
    assert kicad("memory", {"package": "DIP-28"}) == (None, None)
    assert kicad("memory", {"package": "SOIC-8"}) == (None, None)


def test_own_category_with_other_field_kinds():
    """Text instead of a number must not break the library (one bad part would hide all the others)."""
    r = c.post("/api/categories", json={"name": "My", "slug": "kicad-my", "parent": "resistors", "attributes": [
        {"key": "resistance", "name": "R", "kind": "text"}, {"key": "package", "name": "P", "kind": "number"}]})
    assert r.status_code == 200
    for value, shown in (("4k7", "4.7k"), ("various", "Own")):
        p = add("kicad-my", "Own", {"resistance": value, "package": "805"})
        assert c.get(f"{V1}/parts/{p['id']}.json").json()["fields"]["value"]["value"] == shown
    assert len(rows("kicad-my")) == 2


def test_schematic_values():
    def value(category, attrs, **data):
        p = add(category, "Value test", attrs, **data)
        return c.get(f"{V1}/parts/{p['id']}.json").json()["fields"]["value"]["value"]
    assert value("resistors-smd", {"resistance": "0.1"}) == "0.1"
    assert value("resistors-smd", {"resistance": "0"}) == "0"
    assert any("0 Ω" in x["description"] for x in rows("resistors-smd"))
    assert value("caps-ceramic", {"capacitance": "100n"}) == "100n"
    assert value("caps-electrolytic", {"capacitance": "4700u"}) == "4700u"
    assert value("supercaps", {"capacitance": "0.47"}) == "0.47F"
    assert value("crystals", {"frequency": "32768"}) == "32.768kHz"
    assert value("crystals", {"frequency": "11.0592M"}) == "11.0592MHz"
    assert value("bjt", {}, mpn="BC547B") == "BC547B"


def test_set_by_hand():
    p = add("timer-ics", "NE555P", {"package": "DIP-8"}, kicad_symbol=" Timer:NE555P ")
    assert p["kicad"] == {"symbol": "Timer:NE555P", "footprint": "Package_DIP:DIP-8_W7.62mm"}
    url = f"/api/parts/{p['id']}"
    p = c.patch(url, json={"kicad_footprint": "My:Socket"}).json()
    assert p["kicad"] == {"symbol": "Timer:NE555P", "footprint": "My:Socket"}
    for bad in ("NE555P", "Timer:", ":NE555P", "a:b:c"):
        r = c.patch(url, json={"kicad_symbol": bad})
        assert r.status_code == 400 and "Library:Name" in r.text

    c.post("/login", data={"password": PW})
    page = c.get(f"/p/{p['id']}/edit").text
    assert 'name="kicad_symbol" value="Timer:NE555P"' in page
    c.post(f"/p/{p['id']}/edit", data={"name": "NE555P", "category": "timer-ics", "attr_package": "DIP-8",
                                       "kicad_symbol": "Timer:NE555D", "kicad_footprint": ""})
    assert c.get(url).json()["kicad"] == {"symbol": "Timer:NE555D", "footprint": "Package_DIP:DIP-8_W7.62mm"}
    assert "Timer:<wbr>NE555D" in c.get(f"/p/{p['id']}").text
    assert "epmanager.kicad_httplib" in c.get("/settings").text


def test_footprints_and_symbols_to_choose_from_in_the_form():
    from app.db import SessionLocal
    from app.domain.kicad import known_footprints, known_symbols
    with SessionLocal() as db:
        fps, syms = dict(known_footprints(db)), dict(known_symbols(db))
    assert "Package_TO_SOT_THT:TO-92_Inline" in fps and "Resistor_SMD:R_0805_2012Metric" in fps
    assert "Capacitor_SMD:C_2512_6332Metric" not in fps  # KiCad has no such capacitor
    assert "Device:R" in syms and "" not in syms
