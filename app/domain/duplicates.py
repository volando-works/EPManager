""""You already have this": parts that look like the one being added."""
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Category, Part
from .attributes import normalize_attr
from .errors import ValidationError
from .packages import family
from .parts import load_parts
from .search.normalize import compact, norm


@dataclass
class Match:
    part: Part
    sure: bool  # False: the condition (new / used) of one of them is not set


def _key(text: str | None) -> str:
    """"LM-358" = "lm 358" = "LM358" typed with a Cyrillic "M", but "2.2k" is not "22k" and "1/4" is not "14"."""
    text = re.sub(r"(?<=\d)[.,](?=\d)", "·", norm(text))
    return compact(re.sub(r"(?<=\d)/(?=\d)", "÷", text))


def _differ(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) > max(abs(a), abs(b)) * 1e-6
    return norm(str(a)) != norm(str(b))


def _clean(category: Category | None, raw: dict) -> dict:
    """Typed field values as they would be stored; what cannot be understood yet is skipped."""
    out = {}
    for adef in category.fields if category else []:
        try:
            v = normalize_attr(adef, raw.get(adef.key))
        except ValidationError:
            continue
        if v is not None and v != "":
            out[adef.key] = v
    return out


def find_duplicates(db: Session, *, name: str, mpn: str = "", condition: str = "",
                    category: Category | None = None, attrs: dict | None = None, limit: int = 3) -> list[Match]:
    """The same name or marking, and nothing that tells the parts apart: a new one and a used one, different
    markings (NE555P / NE555D) or different values of a field (package, resistance) are different parts.
    So are a through-hole and an SMD resistor "10k", which differ only by category."""
    mark, wanted = _key(mpn), {k for k in (_key(name), _key(mpn)) if len(k) >= 2}
    if not wanted:
        return []
    attrs = _clean(category, attrs or {})
    # resistors, capacitors, inductors, LEDs, crystals; for the rest (an IC) the category may just be chosen differently
    simple = {c.id for c in db.scalars(select(Category)) if family(c)} if category else set()
    found = []
    for pid, cat_id, p_name, p_mpn, p_cond, p_attrs in db.execute(
            select(Part.id, Part.category_id, Part.name, Part.mpn, Part.condition, Part.attrs).order_by(Part.id)):
        p_mark = _key(p_mpn)
        if not wanted & {_key(p_name), p_mark}:
            continue
        if mark and p_mark and not (mark.startswith(p_mark) or p_mark.startswith(mark)):
            continue
        if category and cat_id != category.id and simple & {cat_id, category.id}:
            continue
        if condition and p_cond and condition != p_cond:
            continue
        p_attrs = p_attrs or {}
        if any(p_attrs.get(k) not in (None, "") and _differ(v, p_attrs[k]) for k, v in attrs.items()):
            continue
        found.append((pid, condition == p_cond))
    found.sort(key=lambda x: not x[1])  # the sure ones first
    sure = dict(found[:limit])
    return [Match(p, sure[p.id]) for p in load_parts(db, list(sure))]
