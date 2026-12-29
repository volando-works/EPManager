"""Parts: creating, editing, quantity and its history."""
import re

from sqlalchemy import false, func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from ..i18n import N_, _, gettext, lower
from ..models import Category, Location, Manufacturer, Part, StockMovement, now
from .attributes import normalize_attrs
from .categories import convert_value, get_category
from .errors import ValidationError
from .files import cleanup_files
from .locations import resolve_location
from .money import canonical_currency, default_currency, keep_default, parse_price
from .search.document import refresh_search_text


def part_query():
    return select(Part).options(
        selectinload(Part.category).selectinload(Category.attributes),
        selectinload(Part.location).selectinload(Location.parent),
        selectinload(Part.manufacturer),
    )


def get_part(db: Session, part_id: int, *, full: bool = False) -> Part | None:
    stmt = part_query().where(Part.id == part_id)
    if full:
        stmt = stmt.options(selectinload(Part.attachments), selectinload(Part.movements))
    return db.scalar(stmt)


def load_parts(db: Session, ids: list[int]) -> list[Part]:
    """Parts by id, in the same order."""
    if not ids:
        return []
    found = {p.id: p for p in db.scalars(part_query().where(Part.id.in_(ids)))}
    return [found[i] for i in ids if i in found]


def low_stock_limit(db: Session) -> int:
    """How many pieces or fewer count as "running low". Stored in the settings, 5 by default."""
    from .. import models
    from ..models import Setting
    s = db.get(Setting, "low_stock_limit")
    try:
        models.low_stock_limit = max(0, int(s.value)) if s else models.LOW_STOCK_DEFAULT
    except ValueError:
        models.low_stock_limit = models.LOW_STOCK_DEFAULT
    return models.low_stock_limit


def set_low_stock_limit(db: Session, value) -> int:
    from .. import models
    from ..models import Setting
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValidationError(_("A whole number of pieces is needed"))
    if n < 0 or n > 100000:
        raise ValidationError(_("The number must be from 0 to 100000"))
    s = db.get(Setting, "low_stock_limit")
    if s:
        s.value = str(n)
    else:
        db.add(Setting(key="low_stock_limit", value=str(n)))
    db.commit()
    models.low_stock_limit = n
    return n


def low_stock_condition(db: Session):
    return Part.quantity <= low_stock_limit(db)


def low_stock_query(db: Session):
    """What is running low: the scarcest first."""
    return part_query().where(low_stock_condition(db)).order_by(Part.quantity, Part.name)


def low_stock_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Part).where(low_stock_condition(db))) or 0


# the stock log's filter by comment (like an autofilter): what can be chosen
COMMENT_PRODUCTION, COMMENT_NONE, COMMENT_NOTE = "@production", "@none", "n:"


def _comment_condition(tokens: list[str]):
    """Rows whose comment is one of the chosen: "@production" (taken for boards), "@none" (no comment),
    "n:<text>" (that comment)."""
    conds = []
    if COMMENT_PRODUCTION in tokens:
        conds.append(StockMovement.kind == "production")
    if COMMENT_NONE in tokens:
        conds.append((StockMovement.note == "") & (StockMovement.kind == ""))
    notes = [t[len(COMMENT_NOTE):] for t in tokens if t.startswith(COMMENT_NOTE)]
    if notes:
        conds.append(StockMovement.note.in_(notes))
    return or_(*conds) if conds else false()


def recent_movements(db: Session, limit: int = 6, offset: int = 0, comments: list[str] | None = None) -> list[StockMovement]:
    """Stock log: the latest quantity changes together with their parts. comments: only rows with one of these
    (see _comment_condition); None: all of them."""
    stmt = select(StockMovement).options(
        selectinload(StockMovement.part).selectinload(Part.category).selectinload(Category.attributes),
        selectinload(StockMovement.part).selectinload(Part.location).selectinload(Location.parent))
    if comments is not None:
        stmt = stmt.where(_comment_condition(comments))
    return list(db.scalars(stmt.order_by(StockMovement.id.desc()).offset(offset).limit(limit)))


def count_movements(db: Session, comments: list[str] | None = None) -> int:
    """How many rows the stock log has (with the same filter as recent_movements)."""
    stmt = select(func.count()).select_from(StockMovement)
    if comments is not None:
        stmt = stmt.where(_comment_condition(comments))
    return db.scalar(stmt) or 0


def page_numbers(page: int, pages: int, around: int = 2) -> list[int | None]:
    """The page links to show: the first, the last and a few around the current one; None is a gap ("…")."""
    keep = {1, pages, *range(page - around, page + around + 1)}
    out: list[int | None] = []
    for n in range(1, pages + 1):
        if n in keep:
            out.append(n)
        elif out and out[-1] is not None:
            out.append(None)
    return out


def comment_options(db: Session) -> list[tuple[str, str, int]]:
    """What the filter offers: [(token, label, rows)]: production, no comment, then every comment, the most
    used first (system comments in the visitor's language)."""
    out = []
    n = db.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.kind == "production")) or 0
    if n:
        out.append((COMMENT_PRODUCTION, gettext("Production"), n))
    n = db.scalar(select(func.count()).select_from(StockMovement)
                  .where(StockMovement.note == "", StockMovement.kind == "")) or 0
    if n:
        out.append((COMMENT_NONE, gettext("(no comment)"), n))
    rows = db.execute(select(StockMovement.note, func.count()).where(StockMovement.note != "")
                      .group_by(StockMovement.note).order_by(func.count().desc(), StockMovement.note)).all()
    out += [(COMMENT_NOTE + note, note_label(note), count) for note, count in rows]
    return out


def get_or_create_manufacturer(db: Session, name: str | None) -> Manufacturer | None:
    name = (name or "").strip()
    if not name:
        return None
    # SQLite's lower() does not know Cyrillic, so compare in Python
    m = next((x for x in db.scalars(select(Manufacturer)) if x.name.lower() == name.lower()), None)
    if not m:
        m = Manufacturer(name=name)
        db.add(m)
        db.flush()
    return m


COMMON_FIELDS = ("name", "mpn", "description", "quantity", "price", "currency",
                 "supplier_url", "notes", "condition", "country", "kicad_symbol", "kicad_footprint")
# the condition can be given as a code or a word: "used", "second-hand", or the Spanish, German, French, Portuguese, Polish, Czech, Turkish, Ukrainian and Russian words → used
_CONDITION_WORDS = {"new": "new", "nuevo": "new", "nueva": "new", "usado": "used", "usada": "used",
                    "de segunda mano": "used", "segunda mano": "used",
                    "neu": "new", "gebraucht": "used", "nowy": "new", "nowa": "new", "nowe": "new",
                    "używany": "used", "używana": "used", "używane": "used", "uzywany": "used", "uzywana": "used", "yeni": "new", "kullanılmış": "used", "ikinci el": "used",
                    "neuf": "new", "neuve": "new", "occasion": "used", "d'occasion": "used", "d’occasion": "used", "usagé": "used",
                    "novo": "new", "nova": "new", "nový": "new", "nová": "new", "nové": "new", "novy": "new",
                    "použitý": "used", "použitá": "used", "použité": "used", "pouzity": "used", "pouzita": "used", "pouzite": "used",
                    "новий": "new", "нова": "new", "нове": "new", "новый": "new",
                    "used": "used", "second-hand": "used", "б/у": "used", "бу": "used", "б\\у": "used", "вживаний": "used", "вживана": "used",
                    "вживане": "used", "уживаний": "used", "секонд": "used"}


def _condition(v: str) -> str:
    v = lower((v or "").strip())
    if not v:
        return ""
    if v not in _CONDITION_WORDS:
        raise ValidationError(_("Condition: “new” or “used”"))
    return _CONDITION_WORDS[v]


MAX_QUANTITY = 10**12  # a safe margin below SQLite's limit; no real stock is that big
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)


def _supplier_url(v: str) -> str:
    """Only http(s): a "javascript:…" link would run on the site. "mouser.com/…" → https://mouser.com/…"""
    v = v.strip()
    if not v or re.match(r"^https?://", v, re.I):
        return v
    if _SCHEME_RE.match(v) and not re.match(r"^[^:/]+:\d", v):  # a scheme, but not "host:8080/…"
        raise ValidationError(_("The “Where to buy” link must start with http:// or https://"))
    return "https://" + v


def _kicad_name(v: str) -> str:
    """A name in the KiCad libraries: "Library:Name"."""
    if v and not re.fullmatch(r"[^\s:][^:]*:[^:]*[^\s:]", v):
        raise ValidationError(_("KiCad: “{value}” must look like “Library:Name”, e.g. Device:R", value=v))
    if len(v) > 200:
        raise ValidationError(_("KiCad: the name is too long"))
    return v


def whole_number(v) -> int:
    """5, "5" and 5.0 → 5. ValueError for 2.7: it must not become 2 pieces silently."""
    if isinstance(v, bool) or isinstance(v, float) and not v.is_integer():
        raise ValueError(f"a whole number is needed, not {v!r}")
    return int(v)


def check_quantity(n: int, what: str | None = None) -> int:
    if abs(n) > MAX_QUANTITY:
        raise ValidationError(_("{what}: the number is too large", what=what or _("Quantity")))
    return n


# notes the application writes itself; stored in English and translated on display
NOTE_CREATED, NOTE_CREATED_API, NOTE_EDITED = N_("Created"), N_("Created via API"), N_("Edited")
NOTE_COUNTED = N_("Recounted")
SYSTEM_NOTES = {NOTE_CREATED, NOTE_CREATED_API, NOTE_EDITED, NOTE_COUNTED}


def note_label(note: str) -> str:
    return gettext(note) if note in SYSTEM_NOTES else note


def apply_part_data(db: Session, part: Part, data: dict, *, partial: bool = False) -> Part:
    """data: part fields + category, manufacturer (name), location (id or path), attrs {key: '4k7'}."""
    with db.no_autoflush:
        return _apply_part_data(db, part, data, partial=partial)


def _apply_part_data(db: Session, part: Part, data: dict, *, partial: bool = False) -> Part:
    fields_before = {a.key: a for a in part.category.fields} if part.category else {}
    if "category" in data or not partial:
        if data.get("category") in (None, ""):
            raise ValidationError(_("Choose a category"))
        cat = get_category(db, data.get("category"))
        if not cat:
            raise ValidationError(_("Category “{category}” not found", category=data.get("category")))
        part.category = cat
    cat = part.category
    had_price = part.price is not None
    for f in COMMON_FIELDS:
        if f in data:
            v = data[f]
            if f == "quantity":
                if v is None and partial:
                    continue  # "quantity: null" in a PATCH means "leave it", not "set the stock to zero"
                try:
                    v = whole_number(v or 0)
                except (TypeError, ValueError):
                    raise ValidationError(_("Quantity: a whole number is needed"))
                if v < 0:
                    raise ValidationError(_("Quantity cannot be negative"))
                check_quantity(v)
            elif f == "price":
                v = parse_price(v)
            else:
                v = (v or "").strip() if isinstance(v, str) or v is None else str(v)
                if f == "supplier_url":
                    v = _supplier_url(v)
                elif f == "currency":
                    v = canonical_currency(v)
                elif f == "condition":
                    v = _condition(v)
                elif f == "country":
                    v = v[:64]
                elif f in ("kicad_symbol", "kicad_footprint"):
                    v = _kicad_name(v)
            setattr(part, f, v)
    # a name is always required: when creating, and when a PATCH sends "name": null or ""
    if (not partial or "name" in data) and not (part.name or "").strip():
        raise ValidationError(_("A name is required"))
    if len(part.name or "") > 200:
        raise ValidationError(_("The name is too long: {n} characters at most", n=200))
    # the first price without a currency: the default one, not what was left from an older price
    if part.price is not None and (not part.currency or not had_price and not data.get("currency")):
        part.currency = default_currency(db)
    if "manufacturer" in data:
        part.manufacturer = get_or_create_manufacturer(db, data.get("manufacturer"))
    if "location" in data:
        part.location = resolve_location(db, data.get("location"))
        if part.location is not None:
            part.former_location = ""  # a new place: the old one is history
    known = {a.key: a for a in cat.fields}
    if "attrs" in data:
        new = normalize_attrs(cat, data["attrs"] or {})
        if partial:
            merged = dict(part.attrs or {})
            for k, v in (data["attrs"] or {}).items():
                if k in new:
                    merged[k] = new[k]
                else:
                    merged.pop(k, None)  # an empty value means "remove"
            new = merged
        part.attrs = new
        kept = set(new) - set(data["attrs"] or {}) if partial else set()
    else:
        kept = set(part.attrs or {})
    if kept and part.attrs:
        # moved to another category: a field with the same key may be of another kind there ("4k7" ↔ 4700)
        part.attrs = {k: convert_value(v, a, fields_before[k].unit)
                      if k in kept and k in fields_before and (a := known.get(k)) is not None
                      and a.kind != fields_before[k].kind and "number" in (a.kind, fields_before[k].kind) else v
                      for k, v in part.attrs.items()}
    # drop fields the category no longer has
    part.attrs = {k: v for k, v in (part.attrs or {}).items() if k in known}
    return part


def create_part(db: Session, data: dict, note: str = NOTE_CREATED) -> Part:
    part = Part(attrs={})
    db.add(part)
    apply_part_data(db, part, data)
    refresh_search_text(db, part)
    if part.quantity:
        db.add(StockMovement(part=part, delta=part.quantity, quantity_after=part.quantity, note=note))
    db.commit()
    keep_default(db)
    return part


def update_part(db: Session, part: Part, data: dict, *, partial: bool = False) -> Part:
    old_qty = part.quantity
    apply_part_data(db, part, data, partial=partial)
    refresh_search_text(db, part)
    if part.quantity != old_qty:
        db.add(StockMovement(part=part, delta=part.quantity - old_qty, quantity_after=part.quantity,
                             note=NOTE_EDITED))
    db.commit()
    keep_default(db)
    return part


def adjust_quantity(db: Session, part: Part, delta: int, note: str = "") -> Part:
    """An atomic quantity change: two simultaneous "+1" give +2, not +1."""
    delta = check_quantity(int(delta), _("Quantity change"))
    if delta == 0:
        raise ValidationError(_("The quantity did not change (0)"))
    res = db.execute(update(Part).where(Part.id == part.id, Part.quantity + delta >= 0,
                                        Part.quantity + delta <= MAX_QUANTITY)
                     .values(quantity=Part.quantity + delta, updated_at=now())
                     .returning(Part.quantity))
    row = res.first()
    if row is None:
        db.rollback()
        db.refresh(part)
        if delta > 0:
            raise ValidationError(_("{what}: the number is too large", what=_("Quantity")))
        raise ValidationError(_("Cannot take {n} pcs: only {left} in stock", n=-delta, left=part.quantity))
    db.add(StockMovement(part_id=part.id, delta=delta, quantity_after=row[0], note=(note or "").strip()[:300]))
    db.commit()
    db.refresh(part)
    return part


def set_quantity(db: Session, part: Part, quantity: int, note: str = "") -> int:
    """The result of a recount: exactly this many. Returns the difference (0: the count was right)."""
    if quantity < 0:
        raise ValidationError(_("Quantity cannot be negative"))
    check_quantity(quantity)
    while True:
        old = part.quantity
        if old == quantity:
            return 0
        # only if nobody changed it meanwhile, otherwise the log would have a wrong difference
        res = db.execute(update(Part).where(Part.id == part.id, Part.quantity == old)
                         .values(quantity=quantity, updated_at=now()))
        if res.rowcount:
            break
        db.rollback()
        db.refresh(part)
    db.add(StockMovement(part_id=part.id, delta=quantity - old, quantity_after=quantity,
                         note=(note or "").strip()[:300] or NOTE_COUNTED))
    db.commit()
    db.refresh(part)
    return quantity - old


def recent_notes(db: Session, limit: int = 12) -> list[str]:
    """The comments typed lately, to choose from ("power supply")."""
    stmt = (select(StockMovement.note).where(StockMovement.note != "", StockMovement.note.not_in(SYSTEM_NOTES))
            .group_by(StockMovement.note).order_by(func.max(StockMovement.id).desc()).limit(limit))
    return list(db.scalars(stmt))


def move_parts(db: Session, ids: list[int], location: Location | None) -> int:
    """Moves several parts to one location (None: no location). Returns how many there were."""
    from .search.document import reindex_parts
    parts = db.scalars(select(Part).where(Part.id.in_(ids))).all()
    for p in parts:
        p.location = location
        if location is not None:
            p.former_location = ""
    db.commit()
    if parts:
        reindex_parts(db, Part.id.in_([p.id for p in parts]))  # parts are found by their location too
    return len(parts)


def delete_part(db: Session, part: Part) -> None:
    paths = [a.path for a in part.attachments]
    photo = part.photo
    db.delete(part)
    db.commit()
    cleanup_files(db, paths, photo)
