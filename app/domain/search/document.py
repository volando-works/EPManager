"""The text a part is found by: name, marking, category, location, manufacturer
and every way of writing its values (4k7, 4.7k, 4700, 472…)."""
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ... import units
from ...i18n import LANGUAGES, gettext, lower
from ...models import CONDITIONS, Category, Location, Part


def build_search_text(part: Part) -> str:
    bits = [part.name, part.mpn, part.description, part.notes]
    if part.category:
        bits.append(part.category.path)
        for adef in part.category.fields:
            v = (part.attrs or {}).get(adef.key)
            if v is None or v == "":
                continue
            if adef.kind == "number":
                try:
                    bits.extend(units.search_variants(float(v), adef.unit))
                except (TypeError, ValueError):
                    bits.append(str(v))
            elif adef.kind == "bool":
                if v:
                    bits.append(adef.name)
            else:
                bits.append(str(v))
    if part.manufacturer:
        bits.append(part.manufacturer.name)
    bits.append(part.country)
    if part.condition in CONDITIONS:  # findable as "used" and by its Ukrainian word, whatever the interface language
        bits += [gettext(CONDITIONS[part.condition], lang) for lang in LANGUAGES]
    if part.location:
        bits.append(part.location.path)
    text = " ".join(b for b in bits if b)
    return " " + " ".join(lower(text).split()) + " "


def refresh_search_text(db: Session, part: Part) -> None:
    db.flush()
    db.refresh(part)
    part.search_text = build_search_text(part)


def reindex_parts(db: Session, *conditions) -> int:
    """Rebuilds the search text of parts (all, or matching a condition), e.g. after a location was renamed."""
    stmt = select(Part).options(selectinload(Part.category).selectinload(Category.attributes),
                                selectinload(Part.location).selectinload(Location.parent),
                                selectinload(Part.manufacturer))
    if conditions:
        stmt = stmt.where(*conditions)
    parts = db.scalars(stmt).all()
    for p in parts:
        p.search_text = build_search_text(p)
    db.commit()
    return len(parts)
