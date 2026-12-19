"""Prices and currencies: tiny prices, lots, the default currency, exchange rates."""
import io
import json
import os
import re
import tempfile
from datetime import date

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import set_password  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.domain import money, rates  # noqa: E402
from app.i18n import date_format  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Setting  # noqa: E402

PW = "secret123"
# what open.er-api.com answers: how much of each currency one dollar buys
DAY = 1797379500  # 16 Dec 2026, 00:05 UTC


def answer(**rates):
    return {"result": "success", "base_code": "USD", "time_last_update_unix": DAY, "rates": {"USD": 1, **rates}}


NBU = answer(UAH=40.0, EUR=0.8, CHF=40 / 45)
created = []


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bank(monkeypatch, NBU)
    yield
    while created:
        c.request("DELETE", f"/api/parts/{created.pop()}")
    with SessionLocal() as db:
        for key in ("currency", "currency_rates", "currency_rates_auto", "currency_local"):
            s = db.get(Setting, key)
            if s:
                db.delete(s)
        db.commit()


def bank(monkeypatch, answer):
    def urlopen(req, timeout):
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())
    monkeypatch.setattr(rates.urllib.request, "urlopen", urlopen)


def add(price=None, **data):
    r = c.post("/api/parts", json={"category": "other", "name": "Money", "price": price, **data})
    assert r.status_code == 201, r.text
    created.append(r.json()["id"])
    return r.json()


def page(part):
    text = re.sub(r"<[^>]+>", " ", c.get(f"/p/{part['id']}").text).replace(" ", " ")
    return " ".join(text.split())


def settings(**data):
    return c.post("/settings/currency", data={"currency": "грн", **data}).text


def test_tiny_prices_are_kept_and_shown():
    p = add(0.00005, currency="USD", quantity=100)
    assert p["price"] == 0.00005 and p["currency"] == "$"
    assert "0.00005 $ / pc" in page(p) and "total 0.005 $" in page(p)
    form = c.get(f"/p/{p['id']}/edit").text
    assert 'name="price" value="0.00005"' in form  # not "5e-05"
    assert ";0.00005;$;" in c.get("/export/parts.csv").text


def test_price_of_a_lot_and_bad_prices():
    assert add("2.5/1000")["price"] == 0.0025
    assert add("0,5")["price"] == 0.5
    assert add("1/3")["price"] == 0.333333
    assert add(0)["price"] == 0
    for bad in ("abc", "1/0", "1/2/3", "/5", "-1", "nan", "1/inf", "1e300"):
        r = c.post("/api/parts", json={"category": "other", "name": "Bad", "price": bad})
        assert r.status_code == 400, bad


def test_price_formats():
    assert [money.price_text(x) for x in (0.1, 1234.5, 3, 0, 0.00005, 1e-9, 12.345)] \
        == ["0.10", "1 234.50", "3", "0", "0.00005", "0.000000001", "12.345"]
    assert money.price_text(0.0012345, exact=False) == "0.00123" and money.price_text(47.126, exact=False) == "47.13"
    assert [money.canonical_currency(x) for x in ("uah", "₴", "EUR", "chf", "Тугрик", None)] == ["грн", "грн", "€", "CHF", "Тугрик", ""]


def test_rates_from_the_bank():
    uah, usd = add(10, currency="грн", quantity=2), add(1, currency="$", quantity=3)
    with SessionLocal() as db:
        before = money.totals(db)
    settings(currency="грн", auto="1")
    assert "The exchange rates are updated" in c.post("/settings/rates").text
    with SessionLocal() as db:
        assert dict((cur, v) for cur, v, _ in before) == {"грн": 20, "$": 3}  # without rates: separately
        assert money.totals(db) == [("грн", 140, True)]
        assert money.convert(db, 2, "EUR", "USD") == 2.5
        assert money.convert(db, 2, "Тугрик", "$") is None
    assert "1 $ / pc ≈ 40 грн / pc total 3 $ ≈ 120 грн" in page(usd)
    assert "≈" not in page(uah)
    shown = c.get("/settings").text
    assert 'value="40"' in shown and f"The rates are for {date(2026, 12, 16).strftime(date_format('en'))}" in shown

    # the default currency changes: everything is counted in it, the stored prices stay
    settings(currency="$", auto="1")
    with SessionLocal() as db:
        assert money.totals(db) == [("$", 3.5, True)]
    assert "10 грн / pc ≈ 0.25 $ / pc" in page(uah)
    assert c.get(f"/api/parts/{uah['id']}").json()["price"] == 10
    assert add(5)["currency"] == "$"


def test_the_bank_does_not_answer(monkeypatch):
    settings(auto="1")
    c.post("/settings/rates")
    for broken in (OSError("no network"), [], answer(UAH=41.0), {"result": "error"}, {**answer(EUR=0.9), "base_code": "EUR"}):
        bank(monkeypatch, broken)
        assert "Could not get the exchange rates" in c.post("/settings/rates").text
        with SessionLocal() as db:
            assert money.convert(db, 1, "$", "грн") == pytest.approx(40)  # yesterday's rates are better than none


def test_once_a_day_and_only_if_wanted(monkeypatch):
    calls = []
    monkeypatch.setattr(rates, "fetch", lambda: calls.append(1) or ({"грн": 1 / 40}, "2026-12-16"))
    rates.update_if_needed()
    rates.update_if_needed()
    assert len(calls) == 1
    settings(rate_currency="грн", rate="41")  # by hand: 1 $ = 41 грн
    rates.update_if_needed()
    assert len(calls) == 1
    with SessionLocal() as db:
        assert money.convert(db, 1, "$", "грн") == pytest.approx(41)


def test_rates_typed_during_the_download_stay(monkeypatch):
    def slow():
        settings(rate_currency="грн", rate="50")
        return {"грн": 1 / 45}, "2026-12-16"
    monkeypatch.setattr(rates, "fetch", slow)
    rates.update_if_needed()
    with SessionLocal() as db:
        assert money.convert(db, 1, "$", "грн") == pytest.approx(50)


def test_the_default_currency_does_not_change_by_itself():
    def default():
        with SessionLocal() as db:
            return money.default_currency(db)
    add(1, currency="€")
    first = default()
    for _n in range(40):
        add(1, currency="£" if first != "£" else "€")
    assert default() == first


def test_the_first_price_is_in_the_default_currency():
    settings(currency="€", auto="1")
    p = add(None, currency="$")
    r = c.patch(f"/api/parts/{p['id']}", json={"price": 0.5}).json()
    assert (r["price"], r["currency"]) == (0.5, "€")
    r = c.patch(f"/api/parts/{p['id']}", json={"price": 0.6, "currency": "usd"}).json()
    assert (r["price"], r["currency"]) == (0.6, "$")
    r = c.patch(f"/api/parts/{p['id']}", json={"price": 0.7}).json()
    assert r["currency"] == "$"  # a new price of the same part: in the same currency


def test_switching_to_manual_shows_only_the_useful_currencies():
    with SessionLocal() as db:
        money.store_rates(db, "грн", {"$": 40.0, "€": 50.0, "AUD": 29.0, "BDT": 0.3}, "2026-12-16", "2026-12-15")
    page = settings(rate_currency=["грн", "€"], rate=["40", "0.8"])
    assert 'name="rate_currency" value="AUD"' not in page and 'value="40"' in page


def test_rates_by_hand():
    settings(rate_currency=["грн", "€"], rate=["41,5", ""])  # how much one dollar buys
    with SessionLocal() as db:
        assert money.convert(db, 2, "$", "грн") == pytest.approx(83) and money.convert(db, 1, "€", "грн") is None
    for bad in ("0", "-3", "abc"):
        assert "must be a positive number" in settings(rate_currency="грн", rate=bad)
    # the rates are always to the dollar, whatever the default currency
    settings(currency="€", rate_currency=["грн", "€"], rate=["40", "0.8"])
    with SessionLocal() as db:
        assert money.default_currency(db) == "€" and money.convert(db, 1, "€", "$") == pytest.approx(1.25)
    assert 'value="0.8"' in c.get("/settings").text


def test_any_currency_of_the_world_can_be_the_default():
    c.post("/settings/rates")
    page = c.get("/settings").text
    assert '<option value="CHF"' in page and "Exchange Rate API" in page
    settings(currency="CHF", auto="1")
    with SessionLocal() as db:
        assert money.default_currency(db) == "CHF" and money.convert(db, 2, "CHF", "грн") == pytest.approx(90)  # 1 CHF = 45 грн


def test_the_local_currency_is_chosen_from_a_list():
    c.post("/settings/rates")
    settings(currency="$", local="CHF", auto="1")
    page = c.get("/settings").text
    assert re.search(r'<select name="local">.*?<option value="CHF" selected>', page, re.S)
    rates = re.findall(r'name="rate_currency" value="([^"]+)"', page)
    assert rates[0] == "CHF" and "€" not in rates  # the euro is no longer always there
    with SessionLocal() as db:
        assert money.local_currency(db) == "CHF"
