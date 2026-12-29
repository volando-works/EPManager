"""Mistakes found in a review of the whole site: a value that changed by itself in the edit form, "5 mm" that was not
understood, half pieces, a parts list with "10.0" pieces, a black photo, an error page in JSON."""
import io
import json
import os
import re
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import models, seed, units  # noqa: E402
from app.auth import set_password, set_setting  # noqa: E402
from app.config import MEDIA_DIR  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.domain import bom, files  # noqa: E402
from app.domain import categories as C  # noqa: E402
from app.domain import parts as P  # noqa: E402
from app.main import app  # noqa: E402
from app.mcp.tools import call  # noqa: E402

PW = "secret123"


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})


def make(**data) -> int:
    with SessionLocal() as db:
        return P.create_part(db, data).id


def part(pid):
    with SessionLocal() as db:
        return P.get_part(db, pid)


def mcp(tool, /, **args):
    out = call(tool, args, "http://site")
    text = out["content"][0]["text"]
    return (out["isError"], text if out["isError"] else json.loads(text))


@pytest.mark.parametrize("typed, value, shown", [("32.768k", 32768, "32.768 kHz"), ("11.0592M", 11059200, "11.0592 MHz"),
                                                 ("14.31818M", 14318180, "14.3182 MHz")])
def test_saving_the_form_unchanged_keeps_the_value(typed, value, shown):
    pid = make(category="crystals", name="Quartz", attrs={"frequency": typed})
    page = c.get(f"/p/{pid}/edit").text
    field = re.search(r'name="attr_frequency" value="([^"]*)"', page)[1]
    assert field == typed
    c.post(f"/p/{pid}/edit", data={"category": "crystals", "name": "Quartz", "attr_frequency": field})
    assert part(pid).attrs["frequency"] == pytest.approx(value, rel=1e-12)
    assert units.format_value(value, "Hz") == shown


def test_form_values_have_no_float_noise():
    for text in ("4.7k", "100n", "2.2u", "470", "1M", "22p", "0.25", "0"):
        assert units.input_value(units.parse_value(text), "Ω") == ("250m" if text == "0.25" else text)
    assert units.format_value(1 / 3, "W") == "0.3333 W"


def test_a_value_may_be_typed_with_the_unit_of_its_field():
    assert units.parse_value("5 mm", "mm") == 5 and units.parse_value("5 мм", "mm") == 5
    assert units.parse_value("2 pcs", "pcs") == 2  # it was two picofarads
    assert units.parse_value("2000 mAh", "mAh") == 2000
    assert units.parse_value("4,7 kOhm", "Ω") == 4700 and units.parse_value("100 mA", "A") == pytest.approx(0.1)
    assert c.get("/api/parse", params={"value": "5 mm", "unit": "mm"}).json()["value"] == 5
    with pytest.raises(ValueError):
        units.parse_value("mm", "mm")


def test_half_a_piece_is_a_mistake():
    pid = make(category="crystals", name="Half", quantity=5)
    for name, args in (("adjust_stock", {"id": pid, "delta": 2.7}), ("set_stock", {"id": pid, "quantity": 3.9}),
                       ("update_part", {"id": pid, "quantity": 1.5}), ("get_part", {"id": pid + 0.5}),
                       ("take_parts", {"items": [{"id": pid, "quantity": 1.9}], "note": ""}),
                       ("take_parts", {"items": [{"id": pid, "quantity": -1}], "note": "x"})):
        assert mcp(name, **args)[0], name
    assert part(pid).quantity == 5
    assert mcp("adjust_stock", id=pid, delta=2.0)[1]["quantity"] == 7


def test_a_wrong_mcp_list_says_what_is_missing():
    pid = make(category="crystals", name="Listed", quantity=5)
    assert mcp("take_parts", items=[{"id": pid}], note="n") == (True, "Missing: quantity")
    assert mcp("check_parts_list", lines=[{"value": "10k"}]) == (True, "Missing: qty")
    for bad in (["10k"], [{"id": pid, "qty": -3}], [{"id": 999999, "qty": 1}]):
        failed, text = mcp("check_parts_list", lines=bad)
        assert failed and "Internal" not in text
    assert mcp("create_part", category="crystals", name="Z", attrs="x")[0]


def test_the_mcp_service_sees_a_changed_low_stock_limit(monkeypatch):
    pid = make(category="crystals", name="Few", quantity=8)
    with SessionLocal() as db:
        set_setting(db, "low_stock_limit", "10")
    monkeypatch.setattr(models, "low_stock_limit", 5)  # as in the MCP service, which is another process
    try:
        assert mcp("get_part", id=pid)[1]["low_stock"] is True
    finally:
        with SessionLocal() as db:
            P.set_low_stock_limit(db, 5)


@pytest.mark.parametrize("text, qty", [("Qty,Value\n10.0,10k\n", 10), ('Qty,Value\n"1,000",10k\n', 1000),
                                       ("Qty;Value\n1 000;10k\n", 1000), ("Qty,Value\n10 pcs,10k\n", 10),
                                       ("Ref,Value\nR1..R3,10k\n", 3), ("Ref,Value\nR1–R3,10k\n", 3),
                                       ("Ref,Qty,Value\nR1,x,10k\n", 1), ("Ref,Value,DNP\nR1,10k,-\nR2,10k,DNP\n", 1)])
def test_quantities_of_a_bom(text, qty):
    assert [line.qty for line in bom.lines_from_csv(text)] == [qty]


def test_a_transparent_photo_gets_a_white_background():
    pid = make(category="crystals", name="Photo")
    buf = io.BytesIO()
    Image.new("RGBA", (40, 40), (0, 0, 0, 0)).save(buf, "PNG")
    with SessionLocal() as db:
        photo = files.save_photo(db, P.get_part(db, pid), buf.getvalue()).photo
    assert Image.open(MEDIA_DIR / photo).getpixel((5, 5)) == (255, 255, 255)
    assert Image.open(MEDIA_DIR / files.thumb(photo)).getpixel((5, 5)) == (255, 255, 255)


def test_a_broken_address_opens_a_page_for_people():
    for url in ("/p/abc", "/movements?page=x", "/locations/x"):
        r = c.get(url)
        assert r.status_code == 404 and "text/html" in r.headers["content-type"], url
    assert c.get("/api/parts/abc").status_code == 422


def test_a_value_is_converted_when_the_category_changes():
    with SessionLocal() as db:
        for slug, kind in (("rev-num", "number"), ("rev-text", "text")):
            C.save_category(db, None, C.CategorySpec(name=slug, slug=slug), [C.AttrSpec(key="r", name="R", kind=kind, unit="Ω")])
    pid = make(category="rev-num", name="Moved", attrs={"r": "4k7"})
    with SessionLocal() as db:
        P.update_part(db, P.get_part(db, pid), {"category": "rev-text"}, partial=True)
    assert part(pid).attrs == {"r": "4.7k"}
    with SessionLocal() as db:
        P.update_part(db, P.get_part(db, pid), {"category": "rev-num"}, partial=True)
    assert part(pid).attrs == {"r": 4700}


def test_the_search_text_is_rebuilt_once_after_the_update():
    pid = make(category="crystals", name="Old", attrs={"frequency": "11.0592M"})
    with SessionLocal() as db:
        P.get_part(db, pid).search_text = " 11.06 mhz "
        db.commit()
        set_setting(db, "search_format", "1")
        seed.seed(db)
    assert "11.0592 mhz" in part(pid).search_text
