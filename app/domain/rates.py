"""International exchange rates to the US dollar (ExchangeRate-API, open access: no key, 160+ currencies,
updated once a day): downloaded once a day in the background. Not tied to any one country, so the site works
the same in Ukraine or in Spain. Without the internet the last known rates stay in use, the next try is in an hour."""
import json
import logging
import math
import threading
import urllib.request
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from ..config import RATES_AUTO
from ..db import SessionLocal
from ..i18n import _
from . import money
from .errors import ValidationError

URL = "https://open.er-api.com/v6/latest/USD"
SOURCE = "https://www.exchangerate-api.com"  # its terms ask for a link to it next to the rates
BASE = "$"  # every rate is to the dollar
CHECK_EVERY = 3600

log = logging.getLogger("uvicorn.error")


def fetch() -> tuple[dict[str, float], str]:
    """({currency: dollars for one}, the date of the rates)."""
    req = urllib.request.Request(URL, headers={"User-Agent": "EPManager", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read(1024 * 1024))
    if not isinstance(data, dict) or data.get("result") != "success" or data.get("base_code") != "USD":
        raise ValueError("an unexpected answer")
    rates = {}
    for code, per_dollar in data["rates"].items():
        value = float(per_dollar)
        if code != "USD" and math.isfinite(value) and value > 0:
            rates[money.canonical_currency(code)] = 1 / value
    if "€" not in rates:
        raise ValueError("no euro rate in the answer")
    day = datetime.fromtimestamp(int(data["time_last_update_unix"]), timezone.utc).date()
    return rates, day.isoformat()


def update(db: Session, *, background: bool = False) -> None:
    """Gets today's rates; the old ones stay if it fails."""
    try:
        rates, day = fetch()
    except Exception as e:  # no network, a changed format: whatever it is, the site must go on working
        raise ValidationError(_("Could not get the exchange rates: {error}", error=e))
    db.expire_all()
    if background and not money.auto_rates(db):
        return  # while they were being downloaded, somebody typed their own in the settings
    money.store_rates(db, BASE, rates, day, checked=date.today().isoformat())


def update_if_needed() -> None:
    """Runs every hour but goes online once a day: only if there are no rates checked today yet."""
    with SessionLocal() as db:
        # also right away when the stored rates came from the old source (the National Bank, in hryvnias)
        if money.auto_rates(db) and (money.rates_checked(db) != date.today().isoformat() or money.rates_base(db) != BASE):
            try:
                db.rollback()  # the download may take a while: do not keep the database open
                update(db, background=True)
            except ValidationError as e:
                log.warning("%s", e)


def start() -> threading.Event | None:
    """Starts the background updates; set the returned event to stop them."""
    if not RATES_AUTO:
        return None
    stop = threading.Event()

    def loop():
        while True:
            try:
                update_if_needed()
            except Exception:  # e.g. the database is locked for long: try again in an hour
                log.exception("exchange rates")
            if stop.wait(CHECK_EVERY):
                return
    threading.Thread(target=loop, name="exchange-rates", daemon=True).start()
    return stop
