"""Part pages: view, form, quantity, photo, files."""
from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import auto_category_enabled, is_admin, require_admin
from ..db import get_db
from ..domain import ValidationError, files
from ..domain import kicad as kicad_names
from ..domain import parts as P
from ..domain.attributes import input_attr
from ..domain.categories import category_tree, get_category
from ..domain.duplicates import find_duplicates
from ..domain.money import CURRENCIES, canonical_currency, convert, default_currency, price_input
from ..domain.locations import all_locations, resolve_location
from ..i18n import N_, _, gettext, ngettext
from ..models import Manufacturer, Part
from .common import flash, part_or_404, redirect, render, safe_next, templates, wants_json

# suggestions for the "Country of origin" field (plus those already in the database)
COUNTRIES = [N_("China"), N_("Taiwan"), N_("Japan"), N_("South Korea"), N_("USA"), N_("Germany"), N_("Ukraine"),
             N_("Malaysia"), N_("Philippines"), N_("Thailand"), N_("Vietnam"), N_("India"), N_("Mexico"),
             N_("Czechia"), N_("France"), N_("Italy"), N_("USSR")]
FILE_FIELDS = ("photo", "datasheet", "attachment")


router = APIRouter()
admin = [Depends(require_admin)]


def _values_from(p, cat, *, copy: bool = False) -> dict:
    """Form values from an existing part (to edit it or to make a "Copy")."""
    return {"name": p.name, "mpn": p.mpn, "manufacturer": p.manufacturer.name if p.manufacturer else "",
            "condition": p.condition, "country": p.country,
            "description": p.description, "quantity": 0 if copy else p.quantity,
            # no price yet: it will most likely be in the default currency
            "price": price_input(p.price), **({"currency": p.currency} if p.price is not None else {}),
            "supplier_url": p.supplier_url, "location": p.location_id or "", "notes": p.notes,
            # a similar part (another IC) has its own symbol, and a wrong one is easy to miss
            "kicad_symbol": "" if copy else p.kicad_symbol, "kicad_footprint": "" if copy else p.kicad_footprint,
            "attrs": {a.key: input_attr(a, (p.attrs or {}).get(a.key)) for a in cat.fields}}


def _form(request, db, cat, part, values, error=None):
    mans = [m.name for m in db.scalars(select(Manufacturer).order_by(Manufacturer.name))]
    defaults = {"currency": default_currency(db), "quantity": 0, "attrs": {}, "condition": "new" if part is None else ""}
    countries = sorted({c for c in db.scalars(select(Part.country).where(Part.country != "")) if c}
                       | {gettext(c) for c in COUNTRIES})
    # guessing only for a new part whose category is not set yet (?category=, "Copy")
    auto_guess = part is None and cat is None and auto_category_enabled(db)
    return render(request, "part_form.html", cat=cat, part=part, cats=category_tree(db), auto_guess=auto_guess,
                  v={**defaults, **values}, currencies=CURRENCIES, manufacturers=mans, countries=countries,
                  locations=all_locations(db), error=error,
                  kicad_footprints=kicad_names.known_footprints(db), kicad_symbols=kicad_names.known_symbols(db))


def _form_error(form, error: ValidationError) -> str:
    """The form's error text; the browser forgets chosen files after it, so say so."""
    had = any(getattr(f, "filename", "") for k in FILE_FIELDS for f in form.getlist(k))
    return str(error) + (" " + _("Choose the photo and files again.") if had else "")


def _form_data(form) -> dict:
    data = {k: form.get(k, "") for k in P.COMMON_FIELDS if k in form}
    data["manufacturer"] = form.get("manufacturer", "")
    data["location"] = form.get("location", "")
    data["category"] = form.get("category", "")
    data["attrs"] = {k[5:]: v for k, v in form.items() if k.startswith("attr_")}
    for k in ("photo_url", "datasheet_url"):
        data[k] = (form.get(k) or "").strip()  # only so it is not lost on a form error
    return data


async def _save_photo_from_form(request, db, part, form, failed):
    """A chosen file, or else a link."""
    photo, url = form.get("photo"), (form.get("photo_url") or "").strip()
    try:
        # image processing and network run in a worker thread, so the server does not freeze for others
        if photo is not None and getattr(photo, "filename", ""):
            await run_in_threadpool(files.save_photo, db, part, await photo.read())
        elif url:
            await run_in_threadpool(files.save_photo, db, part, await run_in_threadpool(files.download_photo, url))
    except ValidationError as e:
        flash(request, failed(_("the photo"), e), "err")


def _remove_files_from_form(db, part, form) -> None:
    """What was ticked in the edit form: "remove" photo, "delete" next to a file (only this part's files)."""
    if form.get("remove_photo"):
        files.remove_photo(db, part)
    ids = {int(x) for x in form.getlist("delete_file") if str(x).isdecimal()}
    for att in [a for a in part.attachments if a.id in ids]:
        files.delete_attachment(db, att)


async def _save_files_from_form(request, db, part, form, failed):
    """Photo, datasheet (a file or a link) and other files from the part form, after the part is saved.
    failed(what, error) makes the message for a file that could not be saved."""
    await _save_photo_from_form(request, db, part, form, failed)
    f, url = form.get("datasheet"), (form.get("datasheet_url") or "").strip()
    try:
        if f is not None and getattr(f, "filename", ""):
            await run_in_threadpool(files.save_attachment, db, part, await f.read(), f.filename)
        elif url:
            data, name = await run_in_threadpool(files.download_url, url)
            await run_in_threadpool(files.save_attachment, db, part, data, name, source_url=url)
    except ValidationError as e:
        flash(request, failed(_("the datasheet"), e), "err")
    for f in form.getlist("attachment"):  # any files: archives, schematics, firmware
        if getattr(f, "filename", ""):
            try:
                await run_in_threadpool(files.save_attachment, db, part, await f.read(), f.filename, kind="file")
            except ValidationError as e:
                flash(request, failed(_("the file “{name}”", name=f.filename), e), "err")


@router.get("/p/new", response_class=HTMLResponse, dependencies=admin)
def part_new(request: Request, category: str = "", copy: int | None = None, db: Session = Depends(get_db)):
    """The form right away; the category is chosen in it (or is already set: ?category=, ?copy=)."""
    src = part_or_404(db, copy) if copy else None
    cat = get_category(db, category) if category else (src.category if src else None)
    return _form(request, db, cat, None, _values_from(src, cat, copy=True) if src else {})


@router.get("/p/new/fields", response_class=HTMLResponse, dependencies=admin)
def part_form_fields(request: Request, category: str = "", db: Session = Depends(get_db)):
    """The "Specifications" block for the chosen category; the form swaps it in without reloading."""
    # not via render(): it would take notifications meant for the next page out of the session
    html = templates.get_template("_attr_fields.html").render(cat=get_category(db, category) if category else None, v={})
    return HTMLResponse(html)


@router.post("/p/new", dependencies=admin)
async def part_create(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    data = _form_data(form)
    try:
        part = P.create_part(db, data)
    except ValidationError as e:
        db.rollback()
        return _form(request, db, get_category(db, data["category"]), None, data, error=_form_error(form, e))
    await _save_files_from_form(request, db, part, form,
                                lambda what, e: _("The part was saved, but {what} was not: {error}", what=what, error=e))
    flash(request, _("Part added"))
    if form.get("then") == "copy":
        return redirect(f"/p/new?copy={part.id}")
    return redirect(f"/p/{part.id}")


@router.get("/p/new/duplicates", response_class=HTMLResponse, dependencies=admin)
def part_duplicates(request: Request, name: str = "", mpn: str = "", condition: str = "", category: str = "",
                    db: Session = Depends(get_db)):
    """"You already have this": the form of a new part asks while it is being filled in."""
    attrs = {k[5:]: v for k, v in request.query_params.items() if k.startswith("attr_")}
    matches = find_duplicates(db, name=name, mpn=mpn, condition=condition, category=get_category(db, category), attrs=attrs)
    return HTMLResponse(templates.get_template("_duplicates.html").render(matches=matches))


@router.post("/parts/move", dependencies=admin)
async def parts_move(request: Request, db: Session = Depends(get_db)):
    """Several parts chosen in a table go to one location ("none": take the location away)."""
    form = await request.form()
    back = str(form.get("next") or "/")
    back = back if safe_next(back) else "/"
    ids = [int(x) for x in form.getlist("ids") if str(x).isdecimal()]
    target = str(form.get("location") or "")
    if not ids or not target:
        flash(request, _("Choose the parts and the location"), "err")
        return redirect(back)
    try:
        loc = None if target == "none" else resolve_location(db, target)
    except ValidationError as e:
        flash(request, str(e), "err")
        return redirect(back)
    n = P.move_parts(db, ids, loc)
    flash(request, ngettext("{n} item moved: {place}", "{n} items moved: {place}", n,
                            place=loc.path if loc else _("no location")))
    return redirect(back)


@router.get("/p/{part_id}", response_class=HTMLResponse)
def part_view(part_id: int, request: Request, db: Session = Depends(get_db)):
    p, currency = part_or_404(db, part_id), default_currency(db)
    return render(request, "part.html", p=p, default_currency=currency,
                  # the price in the default currency, if it is in another one and there is a rate
                  price_here=convert(db, p.price, p.currency, currency) if canonical_currency(p.currency) != currency else None,
                  notes=P.recent_notes(db) if is_admin(request) else [])


@router.get("/p/{part_id}/edit", response_class=HTMLResponse, dependencies=admin)
def part_edit(part_id: int, request: Request, category: str = "", db: Session = Depends(get_db)):
    p = part_or_404(db, part_id)
    cat = get_category(db, category) or p.category
    return _form(request, db, cat, p, _values_from(p, cat))


@router.post("/p/{part_id}/edit", dependencies=admin)
async def part_update(part_id: int, request: Request, db: Session = Depends(get_db)):
    p = part_or_404(db, part_id)
    form = await request.form()
    data = _form_data(form)
    # the quantity was not touched in the form, so do not overwrite it: it may have changed by the ± buttons
    # or the API while the form was open (otherwise 10 → took 1 → "Save" would bring back 10)
    typed = str(form.get("quantity", "")).strip()
    unchanged = typed in ("", str(form.get("quantity_orig", "")).strip())  # an emptied field is not "0 pieces"
    try:
        P.update_part(db, p, {k: v for k, v in data.items() if not (k == "quantity" and unchanged)})
    except ValidationError as e:
        db.rollback()
        return _form(request, db, get_category(db, data["category"]) or p.category, p, data, error=_form_error(form, e))
    _remove_files_from_form(db, p, form)
    await _save_files_from_form(request, db, p, form,
                                lambda what, e: _("The changes were saved, but {what} was not: {error}", what=what, error=e))
    flash(request, _("Saved"))
    return redirect(f"/p/{p.id}")


@router.post("/p/{part_id}/delete", dependencies=admin)
def part_delete(part_id: int, request: Request, db: Session = Depends(get_db)):
    p = part_or_404(db, part_id)
    slug, name = p.category.slug, p.name
    P.delete_part(db, p)
    flash(request, _("Part “{name}” deleted", name=name))
    return redirect(f"/c/{slug}")


@router.post("/p/{part_id}/adjust", dependencies=admin)
async def part_adjust(part_id: int, request: Request, db: Session = Depends(get_db)):
    """mode: add (the default; delta may be negative), take, or set (delta is the exact quantity)."""
    p = part_or_404(db, part_id)
    form = await request.form()
    try:
        try:
            delta = int(str(form.get("delta", "0")).strip())
        except ValueError:
            raise ValidationError(_("Enter a whole number of pieces, e.g. 5 or -3"))
        mode, note = form.get("mode", "add"), str(form.get("note") or "")
        if mode == "set":
            changed = P.set_quantity(db, p, delta, note)
        else:
            changed = -abs(delta) if mode == "take" else delta
            P.adjust_quantity(db, p, changed, note)
    except ValidationError as e:
        if wants_json(request):
            return JSONResponse({"error": str(e)}, status_code=400)
        flash(request, str(e), "err")
        return redirect(f"/p/{p.id}")
    if wants_json(request):
        return {"quantity": p.quantity, "low_stock": p.low_stock}
    flash(request, _("Now in stock: {n} pcs", n=p.quantity) if changed else _("The count is right: {n} pcs", n=p.quantity))
    return redirect(f"/p/{p.id}")
