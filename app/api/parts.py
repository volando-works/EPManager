"""Parts: search, suggestions, create, update, quantity, photo, files."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from .. import units
from ..auth import require_api_write
from ..db import get_db
from ..domain import ValidationError, files
from ..domain import categories as C
from ..domain import listing
from ..domain import locations as L
from ..domain import parts as P
from ..domain.attributes import short_attr
from ..domain.search.query import search_parts
from ..i18n import _
from ..models import Attachment, Location, Part
from ..web.common import _cat_symbol, _hue, _initials, _package_photo
from .common import bad, part_or_404
from .schemas import AdjustIn, PartIn, part_out

router = APIRouter()


@router.get("/parts", summary="Search parts",
            description="q: search everything (values are understood: 4k7 = 4.7k = 4700); "
                        "category: a slug (including subcategories); typos are forgiven: similar parts in similar, "
                        "the nearest values in nearest; location_id: including the locations inside; "
                        "f_<key>, f_<key>_min, f_<key>_max: field filters")
def api_parts(request: Request, q: str = "", category: str = "", location_id: int | None = None,
              low_stock: bool = Query(False, description="only those running low (≤ the limit from the settings, 5 pcs by default)"),
              limit: int = 200, db: Session = Depends(get_db)):
    stmt = P.part_query()
    cat = None
    if category:
        cat = C.get_category(db, category)
        if not cat:
            raise HTTPException(404, _("Category not found"))
        stmt = stmt.where(Part.category_id.in_(C.category_descendant_ids(cat)))
    found = None
    if q.strip():
        found = search_parts(db, q, cat)
        stmt = stmt.where(Part.id.in_([p.id for p in found["exact"]]))
    if location_id:
        loc = db.get(Location, location_id)
        if not loc:
            raise HTTPException(404, _("Location not found"))
        stmt = stmt.where(Part.location_id.in_(L.location_descendant_ids(loc)))
    if low_stock:
        stmt = stmt.where(P.low_stock_condition(db))
    parts = list(db.scalars(stmt.order_by(Part.name)).all())
    if found:
        order = {p.id: i for i, p in enumerate(found["exact"])}
        parts.sort(key=lambda p: order.get(p.id, 0))
    if cat:
        parts = listing.filter_by_attrs(parts, cat, dict(request.query_params))
    out = {"count": len(parts), "items": [part_out(p, request) for p in parts[:max(1, min(limit, 2000))]]}
    if found:
        out["similar"] = [part_out(p, request) for p in found["similar"][:20]]
        out["nearest"] = [{**part_out(p, request), "nearest_value": v, "nearest_display": units.format_value(v, u)}
                          for p, v, u in found["nearest"]]
        if found["missing"]:
            out["missing_value"] = units.format_value(*found["missing"])
    return out


@router.get("/suggest", summary="Suggestions while typing (up to 8 parts)")
def api_suggest(q: str = "", db: Session = Depends(get_db)):
    if len(q.strip()) < 2:
        return {"items": []}
    found = search_parts(db, q)
    items, seen = [], set()
    candidates = ([("exact", p) for p in found["exact"]] + [("similar", p) for p in found["similar"]]
                  + [("nearest", p) for p, _, _ in found["nearest"]])
    for kind, p in candidates:
        if p.id in seen:
            continue
        seen.add(p.id)
        summary = " · ".join(x for x in (short_attr(a, (p.attrs or {}).get(a.key))
                                         for a in p.category.fields if a.in_list) if x)
        # the badge of the part's category, as in the lists: its schematic symbol, or else its first letter
        items.append({"id": p.id, "url": f"/p/{p.id}", "name": p.name, "kind": kind,
                      "symbol": _cat_symbol(p.category), "letter": _initials(p.category.name), "hue": _hue(p.category),
                      "category": p.category.name, "summary": summary, "quantity": p.quantity,
                      "location": p.location.path if p.location else "",
                      "thumb": f"/media/{files.thumb(p.photo)}" if p.photo else "",
                      "package_photo": _package_photo(p)})
        if len(items) >= 8:
            break
    return {"items": items, "more": len(found["exact"]) > 8}


@router.get("/parts/{part_id}", summary="A part in full")
def api_part(part_id: int, request: Request, db: Session = Depends(get_db)):
    return part_out(part_or_404(db, part_id), request, full=True)


@router.post("/parts", summary="Create a part", status_code=201)
def api_part_create(body: PartIn, request: Request, db: Session = Depends(get_db)):
    require_api_write(request)
    try:
        p = P.create_part(db, body.model_dump(exclude_unset=True), note=P.NOTE_CREATED_API)
    except ValidationError as e:
        db.rollback()
        bad(e)
    return part_out(part_or_404(db, p.id), request, full=True)


@router.patch("/parts/{part_id}", summary="Update a part (only the fields sent)")
def api_part_update(part_id: int, body: PartIn, request: Request, db: Session = Depends(get_db)):
    require_api_write(request)
    p = part_or_404(db, part_id)
    try:
        P.update_part(db, p, body.model_dump(exclude_unset=True), partial=True)
    except ValidationError as e:
        db.rollback()
        bad(e)
    return part_out(part_or_404(db, part_id), request, full=True)


@router.post("/parts/{part_id}/adjust", summary="Add or take quantity")
def api_part_adjust(part_id: int, body: AdjustIn, request: Request, db: Session = Depends(get_db)):
    require_api_write(request)
    p = part_or_404(db, part_id)
    try:
        P.adjust_quantity(db, p, body.delta, body.note)
    except ValidationError as e:
        bad(e)
    return part_out(p, request)


@router.delete("/parts/{part_id}", summary="Delete a part")
def api_part_delete(part_id: int, request: Request, db: Session = Depends(get_db)):
    require_api_write(request)
    P.delete_part(db, part_or_404(db, part_id))
    return {"deleted": part_id}


@router.post("/parts/{part_id}/photo", summary="Set the photo: a file (multipart: file) or a link (url)")
async def api_part_photo(part_id: int, request: Request, file: UploadFile | None = File(None),
                         url: str = Form(""), db: Session = Depends(get_db)):
    require_api_write(request)
    p = part_or_404(db, part_id)
    try:
        if file is not None and file.filename:
            data = await file.read()
        elif url.strip():
            data = await run_in_threadpool(files.download_photo, url)
        else:
            raise ValidationError(_("Either file or url is needed"))
        await run_in_threadpool(files.save_photo, db, p, data)
    except ValidationError as e:
        bad(e)
    return part_out(p, request)


@router.post("/parts/{part_id}/attachments",
             summary="Add a datasheet: a file (multipart: file) or a link (url)")
async def api_part_attach(part_id: int, request: Request, file: UploadFile | None = File(None),
                          url: str = Form(""), title: str = Form(""), kind: str = Form("datasheet"),
                          db: Session = Depends(get_db)):
    require_api_write(request)
    p = part_or_404(db, part_id)
    try:
        if file is not None and file.filename:
            data, name, src = await file.read(), file.filename, ""
        elif url.strip():
            data, name = await run_in_threadpool(files.download_url, url.strip())
            src = url.strip()
        else:
            raise ValidationError(_("Either file or url is needed"))
        await run_in_threadpool(files.save_attachment, db, p, data, name, title=title, kind=kind[:20], source_url=src)
    except ValidationError as e:
        bad(e)
    return part_out(part_or_404(db, part_id), request, full=True)


@router.delete("/attachments/{att_id}", summary="Delete a file")
def api_attachment_delete(att_id: int, request: Request, db: Session = Depends(get_db)):
    require_api_write(request)
    att = db.get(Attachment, att_id)
    if not att:
        raise HTTPException(404, _("File not found"))
    files.delete_attachment(db, att)
    return {"deleted": att_id}
