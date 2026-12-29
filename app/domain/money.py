"""Prices and currencies: the default currency, exchange rates, very small prices (0.00005 $ for a resistor).

Every part keeps the currency it was bought in. Rates to the dollar (downloaded every day, see rates.py, or typed by hand)
are used only to show a price in the default currency and to add up the total; stored prices never change."""
import json
import math
import re
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..i18n import _, get_lang
from ..models import Part, Setting
from .errors import ValidationError

# the symbol that is stored and shown → other ways to write it
CURRENCIES = {
    "грн": ("uah", "₴", "гривня", "гривні", "гривень"),
    "$": ("usd", "us$", "долар", "долари", "доларів", "dollar", "dollars", "dólar", "dólares", "dolar"),
    "€": ("eur", "євро", "euro", "euros"),
    "£": ("gbp", "фунт", "фунти", "фунтів", "pound", "pounds", "libra", "libras"),
    "zł": ("pln", "zl", "złoty", "złote", "złotych", "злотий", "злоті", "злотих"),
    "CZK": ("kč", "kc", "koruna", "koruny", "korun"),
    "BRL": ("r$", "real", "reais"),
    "TRY": ("₺", "tl", "lira", "türk lirası"),
    "¥": ("cny", "rmb", "юань", "юані", "юанів"),
}
_ALIASES = {alias: symbol for symbol, aliases in CURRENCIES.items() for alias in (*aliases, symbol)}
MAX_PRICE = 10**9  # per piece; a typing mistake beyond that would spoil the total
_USUAL = {"uk": "грн", "es": "€", "de": "€", "fr": "€", "pt": "BRL", "pl": "zł", "cs": "CZK", "tr": "TRY"}  # interface language -> the currency most likely used with it
_DEFAULT, _RATES, _AUTO, _LOCAL = "currency", "currency_rates", "currency_rates_auto", "currency_local"


def canonical_currency(text: str | None) -> str:
    """"USD" → "$", "₴" → the hryvnia's short name, "chf" → "CHF"; an unknown currency stays as typed."""
    text = (text or "").strip()
    known = _ALIASES.get(text.lower().rstrip("."))
    return known or (text.upper() if re.fullmatch(r"[A-Za-z]{3}", text) else text[:8])


def _read(db: Session, key: str) -> str:
    s = db.get(Setting, key)
    return s.value if s else ""


def _write(db: Session, key: str, value: str) -> None:
    db.merge(Setting(key=key, value=value))


# ---------- prices ----------

def parse_price(raw) -> float | None:
    """A price per piece: "0.00005", "0,5", or what a lot cost divided by its pieces: "2.5/1000"."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    text = re.sub(r"\s", "", str(raw)).replace(",", ".")
    lot, slash, pieces = text.partition("/")
    try:
        value, count = float(lot), float(pieces) if slash else 1.0
        if slash:
            value = float(f"{value / count:.6g}")
        if not math.isfinite(count):
            raise ValueError
    except (ValueError, ZeroDivisionError):
        raise ValidationError(_("Price: a number is needed, e.g. 0.00005 or 2.5/1000 (the price of a lot / pieces)"))
    if not math.isfinite(value) or value < 0:
        raise ValidationError(_("The price must be a positive number"))
    if value > MAX_PRICE:
        raise ValidationError(_("{what}: the number is too large", what=_("Price")))
    return value


def price_input(value) -> str:
    """The price for a form or a file: 5e-05 → "0.00005". What was typed with a mistake stays as it is."""
    if value is None or value == "" or isinstance(value, str):
        return value or ""
    text = format(Decimal(repr(float(value))), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def price_text(value, *, exact: bool = True) -> str:
    """A price for people: 0.1 → "0.10", 1234.5 → "1 234.50", 0.00005 → "0.00005".
    exact=False is for calculated amounts: 2 decimals, or 3 significant digits if it is less than 1."""
    if value is None or value == "":
        return ""
    v = float(value)
    if not exact:
        v = round(v, 2) if abs(v) >= 1 else float(f"{v:.3g}")
    whole, _dot, decimals = price_input(v).partition(".")
    if decimals:
        decimals = decimals.ljust(2, "0")
    return f"{int(whole):,}".replace(",", " ") + (f".{decimals}" if decimals else "")


# ---------- currencies ----------

def used_currencies(db: Session) -> list[str]:
    """Currencies of the parts that have a price, the most frequent first."""
    counts: dict[str, int] = {}
    for cur, n in db.execute(select(Part.currency, func.count()).where(Part.price.is_not(None), Part.currency != "")
                             .group_by(Part.currency)):
        cur = canonical_currency(cur)
        counts[cur] = counts.get(cur, 0) + n
    return sorted(counts, key=lambda c: (-counts[c], c))


def default_currency(db: Session) -> str:
    """The one chosen in the settings; until then the most used one, else the usual one for the language."""
    return _read(db, _DEFAULT) or next(iter(used_currencies(db)), "") or _USUAL.get(get_lang(), "$")


def keep_default(db: Session) -> None:
    """Remembers the default currency as soon as there are prices. Otherwise it would change by itself when
    parts in another currency outnumber the rest."""
    if not _read(db, _DEFAULT) and (used := used_currencies(db)):
        _write(db, _DEFAULT, used[0])
        db.commit()


def _stored(db: Session) -> dict:
    """{"base", "rates": {currency: its price in base}, "date", "checked": when they were downloaded}."""
    try:
        data = json.loads(_read(db, _RATES) or "{}")
        return data if isinstance(data, dict) and data.get("base") and isinstance(data.get("rates"), dict) else {}
    except ValueError:
        return {}


def _worth(db: Session) -> dict[str, float]:
    """{currency: its value in some common unit}."""
    data = _stored(db)
    return {data["base"]: 1.0, **data["rates"]} if data else {}


def store_rates(db: Session, base: str, rates: dict[str, float], day: str, checked: str = "") -> None:
    _write(db, _RATES, json.dumps({"base": base, "rates": rates, "date": day, "checked": checked}, ensure_ascii=False))
    db.commit()


def auto_rates(db: Session) -> bool:
    """Are the rates downloaded every day (the default) or typed by hand?"""
    return _read(db, _AUTO) != "0"


def rates_base(db: Session) -> str:
    return _stored(db).get("base", "")


def rates_checked(db: Session) -> str:
    return _stored(db).get("checked", "")


def convert(db: Session, value: float | None, currency: str, to: str) -> float | None:
    """None if there is no rate for one of the currencies."""
    currency, to = canonical_currency(currency), canonical_currency(to)
    if value is None or currency == to:
        return value
    worth = _worth(db)
    return value * worth[currency] / worth[to] if currency in worth and to in worth else None


BASE = "$"  # every rate is shown and typed as "1 $ = so many of the currency"
POPULAR = ("$", "€", "£", "грн", "zł", "¥", "CHF", "JPY", "CAD", "AUD", "CZK", "SEK", "NOK", "DKK", "HUF", "RON", "TRY", "BRL", "INR")


def local_currency(db: Session) -> str:
    """The currency of the country where the site is used (Settings): its rate is shown first. Until it is chosen:
    the default currency, unless that is the dollar; then the usual one for the site's language."""
    default = default_currency(db)
    return (_read(db, _LOCAL) or (default if default != BASE else "")
            or _USUAL.get(get_lang(), "€"))


def settings_view(db: Session) -> dict:
    """For the settings page: the default and the local currency, what to choose from, and the rates to the dollar
    of the currencies that matter here: the local one first, then those the parts have."""
    default, local, used, worth = default_currency(db), local_currency(db), used_currencies(db), _worth(db)
    shown = [c for c in dict.fromkeys([local, default, *used]) if c != BASE]
    rates = [(c, price_input(float(f"{worth[BASE] / worth[c]:.6g}")) if c in worth and BASE in worth else "")
             for c in shown]
    day = _stored(db).get("date", "")
    every = sorted(c for c in worth if c not in POPULAR)
    return {"default": default, "local": local, "base": BASE,
            "choices": list(dict.fromkeys([default, *POPULAR, *used, *every])),
            "rates": rates, "date": date.fromisoformat(day) if day and any(r for _c, r in rates) else None,
            "auto": auto_rates(db)}


def save_settings(db: Session, default: str, *, auto: bool, rates: dict[str, str], local: str | None = None) -> str:
    """rates (if not auto): {currency: how many of it one dollar buys}."""
    default, base = canonical_currency(default), BASE
    if not default or (local is not None and not canonical_currency(local)):
        raise ValidationError(_("Choose a currency"))
    if local is not None:
        _write(db, _LOCAL, canonical_currency(local))
    if not auto:
        clean = {}
        for cur, raw in rates.items():
            cur, raw = canonical_currency(cur), str(raw or "").strip()
            if not raw or not cur or cur == base:
                continue
            try:
                value = float(raw.replace(",", ".").replace(" ", ""))
            except ValueError:
                value = 0
            if not math.isfinite(value) or value <= 0:
                raise ValidationError(_("The rate of {currency} must be a positive number", currency=cur))
            clean[cur] = value
        worth = _worth(db)
        before = {c: worth[base] / worth[canonical_currency(c)] for c in rates
                  if canonical_currency(c) in worth and canonical_currency(c) != base} if base in worth else {}
        # the date says how old the rates are, so it changes only together with them
        if before.keys() != clean.keys() or any(not math.isclose(before[c], clean[c], rel_tol=1e-5) for c in clean):
            store_rates(db, base, {c: 1 / v for c, v in clean.items()}, date.today().isoformat())
    _write(db, _DEFAULT, default)
    _write(db, _AUTO, "1" if auto else "0")
    db.commit()
    return default


def totals(db: Session) -> list[tuple[str, float, bool]]:
    """What the stock is worth: [(currency, amount, converted?)]. All that can be converted is in the default
    currency; a currency without a rate stays separate."""
    default, out = default_currency(db), {}
    for cur, amount in db.execute(select(Part.currency, func.sum(Part.quantity * Part.price))
                                  .where(Part.price.is_not(None)).group_by(Part.currency)):
        if not amount:
            continue
        cur = canonical_currency(cur) or default
        in_default = convert(db, amount, cur, default)
        key, amount, converted = (cur, amount, False) if in_default is None else (default, in_default, cur != default)
        total, was = out.get(key, (0, False))
        out[key] = (total + amount, was or converted)
    return [(cur, *out[cur]) for cur in sorted(out, key=lambda c: (c != default, c))]
