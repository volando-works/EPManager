"""Storage location pages."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.orm import Session

from ..auth import LOCATION_VIEW_COOKIE, LOCATION_VIEWS, location_view_default, require_admin
from ..db import get_db
from ..config import MAX_UPLOAD_MB
from ..domain import ValidationError, files
from ..domain import locations as L
from ..domain.listing import sort_for_location
from ..domain.parts import part_query
from ..i18n import _, ngettext
from ..models import Location, Part
from .common import flash, flash_errors, redirect, render

router = APIRouter()
admin = [Depends(require_admin)]


@router.get("/locations", response_class=HTMLResponse)
def locations(request: Request, view: str = "", db: Session = Depends(get_db)):
    # ?view= switches and is remembered for this browser; then the cookie; then the default from the settings
    chosen = view if view in LOCATION_VIEWS else None
    saved = request.cookies.get(LOCATION_VIEW_COOKIE)
    current = chosen or (saved if saved in LOCATION_VIEWS else location_view_default(db))
    counts = L.location_counts(db)
    resp = render(request, "locations.html", roots=L.root_locations(db), counts=counts, totals=L.subtree_counts(db),
                  tree=L.location_tree(db) if current in ("list", "compact") else [], no_loc=counts.get(None, 0),
                  view=current, views=LOCATION_VIEWS)
    if chosen:
        resp.set_cookie(LOCATION_VIEW_COOKIE, chosen, max_age=60 * 60 * 24 * 365 * 5, samesite="lax")
    return resp


@router.get("/locations/none", response_class=HTMLResponse)
def location_none(request: Request, db: Session = Depends(get_db)):
    parts = db.scalars(part_query().where(Part.location_id.is_(None)).order_by(Part.name)).all()
    return render(request, "search.html", parts=parts, title=_("No storage location"), locations=L.all_locations(db),
                  subtitle=_("Parts without a location set."))


@router.get("/locations/{loc_id}", response_class=HTMLResponse)
def location_view(loc_id: int, request: Request, db: Session = Depends(get_db)):
    loc = db.get(Location, loc_id)
    if not loc:
        raise HTTPException(404, _("Location not found"))
    parts = db.scalars(part_query().where(Part.location_id.in_(L.location_descendant_ids(loc)))).all()
    inside_parts, inside_locs = L.stored_inside(db, loc)
    return render(request, "location.html", loc=loc, parts=sort_for_location(list(parts), loc.id),
                  ancestors=L.ancestors(loc), all_locations=L.all_locations(db),
                  inside_parts=inside_parts, inside_locs=inside_locs)


# ---------- managing locations (admin): the tree, and one location's form ----------

@router.get("/settings/locations", response_class=HTMLResponse, dependencies=admin)
def locations_manage(request: Request, new: int | None = None, db: Session = Depends(get_db)):
    return render(request, "locations_manage.html", tree=L.location_tree(db), counts=L.subtree_counts(db), new_id=new)


@router.post("/settings/locations/sort-by-name", dependencies=admin)
def locations_sort_by_name(request: Request, db: Session = Depends(get_db)):
    L.sort_locations_by_name(db)
    flash(request, _("Locations are in alphabetical order on every level"))
    return redirect("/settings/locations")


@router.post("/settings/locations/reorder", dependencies=admin)
async def locations_reorder(request: Request, db: Session = Depends(get_db)):
    """The order after a drag on the manage page: parent ("" for the top level) and its locations in order."""
    form = await request.form()
    parent, ids = str(form.get("parent") or ""), [str(x) for x in form.getlist("ids")]
    if (parent and not parent.isdecimal()) or not ids or not all(x.isdecimal() for x in ids):
        return JSONResponse({"error": _("Invalid request")}, status_code=400)
    try:
        L.reorder_locations(db, int(parent) if parent else None, [int(x) for x in ids])
    except ValidationError as e:
        db.rollback()
        return JSONResponse({"error": str(e)}, status_code=409)
    return JSONResponse({"ok": True})


@router.get("/settings/locations/{loc_id}", response_class=HTMLResponse, dependencies=admin)
def location_manage(loc_id: int, request: Request, parent: int | None = None, db: Session = Depends(get_db)):
    loc = None
    if loc_id:
        loc = db.get(Location, loc_id)
        if not loc:
            raise HTTPException(404, _("Location not found"))
    inside_parts, inside_locs = L.stored_inside(db, loc) if loc else (0, 0)
    return render(request, "location_manage.html", loc=loc, all_locations=L.all_locations(db),
                  parent_default=parent if not loc else None, ancestors=L.ancestors(loc) if loc else [],
                  inside_parts=inside_parts, inside_locs=inside_locs)


@router.post("/locations/save", dependencies=admin)
async def location_save(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    loc_id, parent_id = str(form.get("id") or "").strip(), str(form.get("parent_id") or "").strip()
    if (loc_id and not loc_id.isdecimal()) or (parent_id and not parent_id.isdecimal()):
        raise HTTPException(400, _("Invalid location number"))
    loc = db.get(Location, int(loc_id)) if loc_id else None
    if loc_id and loc is None:
        raise HTTPException(404, _("Location not found"))
    parent = db.get(Location, int(parent_id)) if parent_id else None
    if parent_id and parent is None:  # the parent location was deleted while the form was open
        flash(request, _("The parent location was not found; it may have been deleted"), "err")
        return redirect(f"/settings/locations/{loc.id}" if loc else "/settings/locations/0")
    try:
        loc = L.save_location(db, loc, form.get("name", ""), parent, form.get("description", ""))
    except ValidationError as e:
        db.rollback()
        flash_errors(request, e)
        return redirect(f"/settings/locations/{loc.id}" if loc else
                        "/settings/locations/0" + (f"?parent={parent.id}" if parent else ""))
    photo, url = form.get("photo"), str(form.get("photo_url") or "").strip()
    if getattr(photo, "filename", "") or url:
        try:
            data = (await photo.read(MAX_UPLOAD_MB * 1024 * 1024 + 1) if getattr(photo, "filename", "")
                    else await run_in_threadpool(files.download_photo, url))
            await run_in_threadpool(files.save_location_photo, db, loc, data)
        except ValidationError as e:
            db.rollback()
            flash(request, _("The changes were saved, but {what} was not: {error}", what=_("the photo"), error=e), "err")
            return redirect(f"/settings/locations/{loc.id}")
    elif form.get("photo_remove"):
        files.remove_location_photo(db, loc)
    flash(request, _("Location saved"))
    if form.get("then") == "another":  # "Save and add another": a fresh form at the same place
        return redirect("/settings/locations/0" + (f"?parent={loc.parent_id}" if loc.parent_id else ""))
    return redirect(f"/settings/locations?new={loc.id}#loc-{loc.id}")


@router.post("/locations/{loc_id}/delete", dependencies=admin)
def location_delete(loc_id: int, request: Request, db: Session = Depends(get_db)):
    loc = db.get(Location, loc_id)
    if not loc:
        raise HTTPException(404)
    n = L.delete_location(db, loc)
    flash(request, ngettext("Location deleted. {n} item is now without a location, marked “Location deleted”.",
                            "Location deleted. {n} items are now without a location, marked “Location deleted”.", n)
          if n else _("Location deleted"))
    return redirect("/settings/locations")
