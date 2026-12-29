"""Reference data: categories, manufacturers, value parsing."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import units
from ..auth import require_api_write
from ..db import get_db
from ..domain import ValidationError
from ..domain import categories as C
from ..i18n import _
from ..models import Category, Manufacturer
from ..web.common import CATEGORY_SYMBOLS, LETTER
from .common import bad
from .schemas import CategoryIn, category_out

router = APIRouter()


@router.get("/categories", summary="The category tree and its fields",
            description="A list in tree order. attributes: all fields of a part in this category "
                        "(including the parents', inherited=true). parts: including subcategories. "
                        "Put a part into the most specific subcategory (one without children). "
                        "Units are international symbols: Ω, F, H, V, A, W, Hz, %, mm.")
def api_categories(db: Session = Depends(get_db)):
    counts = C.subtree_counts(db)
    return [category_out(c, counts.get(c.id, 0)) for c, _ in C.category_tree(db)]


@router.post("/categories", summary="Create a category (the same checks as in the form)")
def api_category_create(body: CategoryIn, request: Request, db: Session = Depends(get_db)):
    require_api_write(request)
    parent = None
    if body.parent not in (None, ""):
        parent = C.get_category(db, body.parent)
        if not parent:
            bad(_("Parent category “{parent}” not found", parent=body.parent))
    # as in the form: only an icon from the picker, and the new category goes last among those on its level
    icon = body.icon if body.icon in CATEGORY_SYMBOLS or body.icon == LETTER else ""
    last = db.scalar(select(func.max(Category.sort)).where(
        Category.parent_id == parent.id if parent else Category.parent_id.is_(None)))
    sort = (last // 10 + 1) * 10 if last is not None else 0
    spec = C.CategorySpec(name=body.name, slug=body.slug.strip(), parent=parent, icon=icon, sort=sort)
    attrs = [C.AttrSpec(key=a.key.strip(), name=a.name, kind=a.kind, unit=a.unit, choices="\n".join(a.choices),
                        in_list=a.in_list, sort=i * 10) for i, a in enumerate(body.attributes)]
    try:
        cat = C.save_category(db, None, spec, attrs)
    except ValidationError as e:
        db.rollback()
        bad(e)
    return category_out(cat, 0)


@router.get("/guess-category", summary="Guess the category from a name or marking",
            description="E.g. ?text=10kom → resistors, ?text=BC547 → bipolar transistors. "
                        "category = null if it cannot be guessed.")
def api_guess_category(text: str = "", db: Session = Depends(get_db)):
    from ..domain.guess import guess_category
    cat = guess_category(db, text)
    return {"category": cat.slug if cat else None, "path": cat.path if cat else None}


@router.get("/manufacturers", summary="Manufacturers")
def api_manufacturers(db: Session = Depends(get_db)):
    return [{"id": m.id, "name": m.name} for m in db.scalars(select(Manufacturer).order_by(Manufacturer.name))]


@router.get("/parse", summary="Check how a value is parsed", description="E.g. ?value=4k7&unit=Ω")
def api_parse(value: str, unit: str = ""):
    try:
        v = units.parse_value(value, units.canonical_unit(unit))
    except ValueError:
        bad(_("Cannot understand the value “{value}”", value=value))
    return {"input": value, "value": v, "display": units.format_value(v, units.canonical_unit(unit))}
