"""Shared by the HTML pages: templates, notifications, redirects."""
from datetime import date, timedelta

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session, object_session

from .. import i18n, units
from ..auth import is_admin, package_photos_enabled
from ..config import BASE_DIR, MAX_UPLOAD_MB
from ..domain import files, kicad, packages, parts
from ..domain.attributes import display_attr, input_attr, short_attr
from ..domain.categories import MAX_DEPTH
from ..domain.money import price_text
from ..i18n import N_, _
from ..models import ATTR_KINDS, Part

templates = Jinja2Templates(directory=BASE_DIR / "templates")

# themes: key, name, and for the swatch in the theme picker its background, main colour and one more colour that
# tells it apart (Workshop and Gruvbox are both dark with gold; theme colours are in style.css)
THEMES = [
    ("workshop", N_("Workshop"), "#0e1013", "#d4a66e", "#83c6ba"),
    ("light", N_("Light"), "#f4f2ee", "#85532d", "#356b72"),
    ("latte", "Catppuccin Latte", "#eae4dc", "#775382", "#bd784f"),
    ("dawn", "Rosé Pine Dawn", "#f3f1f2", "#a5546c", "#286983"),
    ("everforest", "Everforest Light", "#eff2ee", "#267a59", "#e2762a"),
    ("mocha", "Catppuccin Mocha", "#16141d", "#b99cda", "#e58ea8"),
    ("gruvbox", "Gruvbox", "#1d1a16", "#d69a62", "#e78e7d"),
    ("nord", "Nord", "#212935", "#91bfce", "#b69bc2"),
]


def _when(dt) -> str:
    """20:23 for today, "yesterday", otherwise the date."""
    if dt is None:
        return ""
    d = dt.date()
    if d == date.today():
        return dt.strftime("%H:%M")
    if d == date.today() - timedelta(days=1):
        return _("yesterday")
    return dt.strftime(i18n.date_format())


def _when_full(dt) -> str:
    """Date and time, e.g. for the stock log."""
    return dt.strftime(i18n.date_format() + " %H:%M") if dt else ""


def _summary(part, n: int = 3) -> str:
    """A part in brief: "NPN · 45 V · TO-92"."""
    bits = [short_attr(a, (part.attrs or {}).get(a.key)) for a in part.category.fields if a.in_list]
    return " · ".join([b for b in bits if b][:n])


def _hue(cat) -> int:
    """Category colour (0–7), shared by the whole branch so that all "Resistors" have one colour."""
    if cat is None:
        return 0
    root = cat.ancestors[0] if cat.ancestors else cat
    return (root.sort // 10) % 8


# the schematic symbols a category can have (Category.icon); the labels are for the picker in the category form
CATEGORY_SYMBOLS = {
    "resistors": N_("Resistor"), "potentiometers": N_("Potentiometer"), "capacitors": N_("Capacitor"),
    "inductors": N_("Inductor"), "diodes": N_("Diode"), "leds": N_("LED"), "transistors": N_("Transistor"),
    "ics": N_("Integrated circuit"), "mcu": N_("Microcontroller"), "power": N_("Battery, power"),
    "crystals": N_("Crystal"), "connectors": N_("Connector"), "switches": N_("Switch"), "relays": N_("Relay"),
    "fuses": N_("Fuse"), "sensors": N_("Sensor, gauge"), "modules": N_("Module, board"), "displays": N_("Display"),
}
LETTER = "letter"  # Category.icon: the first letter of the name instead of a symbol


def _cat_symbol(cat) -> str:
    """The symbol of a category: its own choice; with none (old emoji or "": automatic) a section takes the one that
    goes with its slug (a resistor for "resistors") and a subcategory shows the first letter of its own name
    ("M" for MOSFET). "" means the letter."""
    if cat is None:
        return ""
    if cat.icon in CATEGORY_SYMBOLS:
        return f"cat-{cat.icon}"
    if cat.icon == LETTER or cat.parent_id:
        return ""
    return f"cat-{cat.slug}" if cat.slug in CATEGORY_SYMBOLS else ""


def _initials(name: str) -> str:
    """The letter of a category badge; the badge colour tells apart categories with the same letter."""
    return (name or "?").strip()[:1].upper() or "?"


def _package_photo(part: Part) -> str:
    """The picture of the package for a part without a photo of its own, if that is on in the settings; otherwise ""."""
    db = object_session(part)
    if part.photo or db is None or not package_photos_enabled(db):
        return ""
    if not any(a.key == "package" for a in part.category.fields):  # a value left from another category
        return ""
    return packages.image_url(str((part.attrs or {}).get("package") or ""), part.category)


NBSP = " "


def _num(value, sign: bool = False, digits: int | None = None) -> str:
    """One number format everywhere: 1 200 (a no-break space between thousands), a dot in fractions: 0.25."""
    if value is None or value == "":
        return ""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if digits is not None:
        text = f"{abs(v):,.{digits}f}"
    elif v == int(v):
        text = f"{abs(v):,.0f}"
    else:
        text = f"{abs(v):,.2f}".rstrip("0").rstrip(".")
    prefix = "−" if v < 0 else ("+" if sign and v > 0 else "")
    return prefix + text.replace(",", NBSP)


templates.env.filters["when"] = _when
templates.env.filters["day"] = lambda d: d.strftime(i18n.date_format()) if d else ""
templates.env.filters["when_full"] = _when_full
templates.env.filters["num"] = _num
templates.env.filters["lower"] = lambda s: i18n.lower(str(s))  # knows the Turkish "İ"
# a name in the middle of a line: in lower case, except in German, where nouns keep their capital
templates.env.filters["midline"] = lambda s: str(s) if i18n.get_lang() == "de" else i18n.lower(str(s))
templates.env.filters["money"] = price_text
templates.env.globals["hue"] = _hue
templates.env.globals["initials"] = _initials
templates.env.globals["cat_symbol"] = _cat_symbol
templates.env.globals["category_symbols"] = CATEGORY_SYMBOLS
templates.env.globals["summary"] = _summary
templates.env.globals.update(
    display_attr=display_attr, short_attr=short_attr, input_attr=input_attr, thumb=files.thumb,
    display_value=lambda pair: units.format_value(*pair) if pair else "",
    unit_label=units.unit_label, common_units=units.COMMON_UNITS,
    note_label=parts.note_label,
    ATTR_KINDS=ATTR_KINDS,
    package_photo=_package_photo, pkg_img=packages.image_url, pkg_note=packages.note, pkg_names=packages.other_names, pkg_groups=packages.picker,
    kicad_symbol=kicad.symbol_of, kicad_footprint=kicad.footprint_of,
    kicad_auto_symbol=kicad.auto_symbol, kicad_auto_footprint=kicad.auto_footprint,
    THEMES=THEMES, max_upload_mb=MAX_UPLOAD_MB, max_depth=MAX_DEPTH,
    # translation: {{ _("Saved") }}, {{ ngettext("{n} item", "{n} items", count) }}
    _=i18n.gettext, gettext=i18n.gettext, ngettext=i18n.ngettext, lang=i18n.get_lang,
    LANGUAGES=i18n.LANGUAGES, js_catalog=i18n.js_catalog,
)


def render(request: Request, name: str, **ctx):
    ctx.setdefault("q", "")
    flashes = request.session.pop("flash", [])
    return templates.TemplateResponse(request, name, {"admin": is_admin(request), "flashes": flashes, **ctx})


def flash(request: Request, msg: str, kind: str = "ok"):
    # reassign: the Starlette session does not notice changes inside a list (append),
    # and a second message could get lost
    # the session is a cookie of 4 KB at most: a longer one the browser would drop
    msg = msg if len(msg) <= 400 else msg[:400] + "…"
    request.session["flash"] = [*request.session.get("flash", [])[-2:], [kind, msg]]


def flash_errors(request: Request, error) -> None:
    for m in getattr(error, "messages", None) or [str(error)]:
        flash(request, m, "err")


def redirect(url: str):
    return RedirectResponse(url, status_code=303)


def safe_next(url: str) -> bool:
    """Only a path on this site: "/c/x" yes; "//evil", "/\\evil", "http://…" no.
    No control characters either: browsers drop tabs and newlines from addresses, so "/<tab>/evil" would become "//evil"."""
    return (url.startswith("/") and not url.startswith("//") and "\\" not in url
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in url))


def wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


def part_or_404(db: Session, part_id: int) -> Part:
    p = parts.get_part(db, part_id, full=True)
    if not p:
        raise HTTPException(404, _("Part not found"))
    return p
