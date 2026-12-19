"""Settings of categories and their fields."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import require_admin
from ..db import get_db
from ..domain import ValidationError
from ..domain import categories as C
from ..i18n import _
from ..models import Category, Part
from .common import CATEGORY_SYMBOLS, LETTER, flash, flash_errors, redirect, render

router = APIRouter(dependencies=[Depends(require_admin)])


@router.get("/settings/categories", response_class=HTMLResponse)
def categories_admin(request: Request, new: int | None = None, db: Session = Depends(get_db)):
    return render(request, "categories.html", tree=C.category_tree(db), own=C.own_counts(db), new_id=new,
                  counts=C.subtree_counts(db))


@router.get("/settings/categories/{cat_id}", response_class=HTMLResponse)
def category_edit(cat_id: int, request: Request, parent: int | None = None, db: Session = Depends(get_db)):
    if cat_id == 0:
        par = db.get(Category, parent) if parent else None
        # a temporary object just for the form; it never gets into the database session
        # the order: right after the last category on the same level (they go 0, 10, 20…)
        last = db.scalar(select(func.max(Category.sort)).where(
            Category.parent_id == par.id if par else Category.parent_id.is_(None)))
        cat = Category(name="", slug="", icon="", sort=(last // 10 + 1) * 10 if last is not None else 0,
                       parent_id=par.id if par else None)
        inherited, excluded = (par.fields if par else []), set()
    else:
        cat = db.get(Category, cat_id)
        if cat is None:
            raise HTTPException(404)
        inherited = [a for c in cat.ancestors for a in c.attributes]
        excluded = set(C.category_descendant_ids(cat))
    count = 0 if cat_id == 0 else db.scalar(select(func.count()).select_from(Part).where(Part.category_id == cat.id))
    parents = [(c, d) for c, d in C.category_tree(db) if c.id not in excluded]
    return render(request, "category_edit.html", cat=cat, count=count, is_new=cat_id == 0,
                  inherited=inherited, parents=parents)


def _attr_specs(form) -> list[C.AttrSpec]:
    """Field rows from the form: a_<n>_key, a_<n>_name, ..."""
    specs = []
    idxs = {k.split("_", 2)[1] for k in form if k.startswith("a_") and k.count("_") >= 2}
    for idx in sorted(idxs, key=lambda x: int(x) if x.isdecimal() else 0):
        g = lambda f: (form.get(f"a_{idx}_{f}") or "").strip()  # noqa: E731
        if not g("key") and not g("name"):
            continue
        try:
            sort = int(g("sort") or 0)
        except ValueError:
            sort = 0
        specs.append(C.AttrSpec(
            id=int(g("id")) if g("id").isdecimal() else None, key=g("key"), name=g("name"),
            kind=g("kind") or "text", unit=g("unit"), choices=form.get(f"a_{idx}_choices") or "",
            in_list=bool(g("in_list")), sort=sort, delete=bool(g("delete"))))
    return specs


@router.post("/settings/categories/sort-by-name")
def categories_sort_by_name(request: Request, db: Session = Depends(get_db)):
    C.sort_categories_by_name(db)
    flash(request, _("Categories are in alphabetical order on every level"))
    return redirect("/settings/categories")


@router.post("/settings/categories/reorder")
async def categories_reorder(request: Request, db: Session = Depends(get_db)):
    """The order after a drag on the page: parent ("" for the top level) and the ids of its children in order."""
    form = await request.form()
    parent, ids = str(form.get("parent") or ""), [str(x) for x in form.getlist("ids")]
    if (parent and not parent.isdecimal()) or not ids or not all(x.isdecimal() for x in ids):
        return JSONResponse({"error": _("Invalid request")}, status_code=400)
    try:
        C.reorder_categories(db, int(parent) if parent else None, [int(x) for x in ids])
    except ValidationError as e:
        db.rollback()
        return JSONResponse({"error": str(e)}, status_code=409)
    return JSONResponse({"ok": True})


def _icon(raw) -> str:
    """Only a symbol from the picker, the letter, or "" (automatic)."""
    raw = str(raw or "")
    return raw if raw in CATEGORY_SYMBOLS or raw == LETTER else ""


@router.post("/settings/categories/{cat_id}")
async def category_save(cat_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    cat = None if cat_id == 0 else db.get(Category, cat_id)
    if cat_id and cat is None:
        raise HTTPException(404)
    parent_id = str(form.get("parent_id") or "").strip()
    try:
        sort = int(form.get("sort") or 100)
    except ValueError:
        sort = 100
    parent = db.get(Category, int(parent_id)) if parent_id.isdecimal() else None
    if parent_id and parent is None:  # a broken number, or the parent category was already deleted
        flash(request, _("The parent category was not found"), "err")
        return redirect(f"/settings/categories/{cat_id}")
    spec = C.CategorySpec(
        name=form.get("name") or "", slug=(form.get("slug") or "").strip().lower(),
        parent=parent,
        icon=_icon(form.get("icon")), sort=sort, description=form.get("description") or "")
    try:
        cat = C.save_category(db, cat, spec, _attr_specs(form))
    except ValidationError as e:
        db.rollback()
        flash_errors(request, e)
        back = f"/settings/categories/{cat_id}"
        return redirect(back + (f"?parent={parent_id}" if cat_id == 0 and parent_id else ""))
    if cat_id == 0:  # a new one: back to the list (it is highlighted there), or a fresh form for the next one
        flash(request, _("Category “{name}” added", name=cat.name))
        if form.get("then") == "another":
            return redirect("/settings/categories/0" + (f"?parent={cat.parent_id}" if cat.parent_id else ""))
        return redirect(f"/settings/categories?new={cat.id}#cat-{cat.id}")
    flash(request, _("Category saved"))
    return redirect(f"/settings/categories/{cat.id}")


@router.post("/settings/categories/{cat_id}/delete")
def category_delete(cat_id: int, request: Request, db: Session = Depends(get_db)):
    cat = db.get(Category, cat_id)
    if not cat:
        raise HTTPException(404)
    try:
        C.delete_category(db, cat)
    except ValidationError as e:
        flash_errors(request, e)
        return redirect(f"/settings/categories/{cat.id}")
    flash(request, _("Category deleted"))
    return redirect("/settings/categories")
