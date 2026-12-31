"""Home, search, category page, export."""
import csv
import io
import re
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..auth import CATALOG_VIEW_COOKIE, CATALOG_VIEWS, catalog_view_default, home_summary_enabled, password_is_set
from ..db import get_db
from ..domain import categories as C
from ..domain import listing, money
from ..domain import locations as L
from ..domain.attributes import display_attr
from ..domain import parts as P
from ..domain.parts import part_query
from ..domain.search.query import search_parts
from ..i18n import _
from ..models import Category, Location, Part
from .common import redirect, render

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    if not password_is_set(db):
        return redirect("/setup")
    stats = C.subtree_stats(db)
    totals = None  # the summary panel, unless it is turned off in the settings
    if home_summary_enabled(db):
        totals = {"parts": db.scalar(select(func.count()).select_from(Part)),
                  "pcs": db.scalar(select(func.coalesce(func.sum(Part.quantity), 0))),
                  "values": money.totals(db),
                  "low": P.low_stock_count(db)}
    # at most 5 sections with the most pieces in stock (then the most items); none with nothing in stock
    in_stock = sorted((c for c in C.root_categories(db) if stats.get(c.id, (0, 0))[1]),
                      key=lambda c: (-stats[c.id][1], -stats[c.id][0], c.sort))[:5]
    return render(request, "home.html", cats=in_stock, stats=stats, totals=totals,
                  movements=P.recent_movements(db, 6),
                  places=L.root_locations(db), place_stats=L.subtree_counts(db))


@router.get("/catalog", response_class=HTMLResponse)
def catalog(request: Request, view: str = "", db: Session = Depends(get_db)):
    # ?view= switches and is remembered for this browser; then the cookie; then the default from the settings
    chosen = view if view in CATALOG_VIEWS else None
    saved = request.cookies.get(CATALOG_VIEW_COOKIE)
    current = chosen or (saved if saved in CATALOG_VIEWS else catalog_view_default(db))
    resp = render(request, "catalog.html", tree=C.category_tree(db), stats=C.subtree_stats(db), view=current,
                  views=CATALOG_VIEWS)
    if chosen:
        resp.set_cookie(CATALOG_VIEW_COOKIE, chosen, max_age=60 * 60 * 24 * 365 * 5, samesite="lax")
    return resp


@router.get("/restock", response_class=HTMLResponse)
def restock(request: Request, db: Session = Depends(get_db)):
    parts = db.scalars(P.low_stock_query(db)).all()
    limit = P.low_stock_limit(db)
    return render(request, "search.html", parts=parts, title=_("Running low"), locations=L.all_locations(db),
                  subtitle=_("Parts with {limit} pcs or fewer left. You can change this number in the settings.",
                             limit=limit),
                  empty_text=_("All good: nothing is running low."))


@router.get("/movements", response_class=HTMLResponse)
def movements(request: Request, page: int = 1, db: Session = Depends(get_db)):
    per = 50
    page = max(1, min(page, 1_000_000))
    # the filter by comment, like an autofilter: ?c=… for each value ticked; ?f=1 says the filter is on
    # (so that "nothing ticked" shows nothing instead of everything)
    params = request.query_params
    chosen = [c[:300] for c in params.getlist("c")][:500] if params.get("f") else None
    total = P.count_movements(db, chosen)
    pages = max(1, -(-total // per))
    page = min(page, pages)  # past the last page (the filter left fewer rows): the last one
    items = P.recent_movements(db, per, (page - 1) * per, chosen)
    options = P.comment_options(db)
    keep = "&".join(["f=1", *(f"c={quote(c)}" for c in chosen)]) if chosen is not None else ""
    return render(request, "movements.html", movements=items, page=page, pages=pages, total=total,
                  page_numbers=P.page_numbers(page, pages), options=options,
                  chosen=set(chosen) if chosen is not None else None, keep=keep)


@router.get("/search", response_class=HTMLResponse)
def search(request: Request, q: str = "", db: Session = Depends(get_db)):
    found = {"exact": [], "similar": [], "nearest": [], "missing": None}
    if q.strip():
        found = search_parts(db, q)
    if len(found["exact"]) == 1 and not found["similar"]:
        return redirect(f"/p/{found['exact'][0].id}")
    return render(request, "search.html", q=q, parts=found["exact"], found=found, locations=L.all_locations(db))


@router.get("/c/{slug}", response_class=HTMLResponse)
def category_view(slug: str, request: Request, db: Session = Depends(get_db)):
    cat = db.scalar(select(Category).options(selectinload(Category.attributes)).where(Category.slug == slug))
    if not cat:
        raise HTTPException(404, _("Category not found"))
    params = dict(request.query_params)
    q = params.get("q", "")
    found = None
    if q.strip():
        found = search_parts(db, q, cat)
        all_parts = found["exact"]
    else:
        all_parts = list(db.scalars(part_query().where(Part.category_id.in_(C.category_descendant_ids(cat)))))
    parts = listing.filter_by_attrs(all_parts, cat, params)
    if params.get("stock") == "1":
        parts = [p for p in parts if p.quantity > 0]
    loc_id = params.get("loc")
    if loc_id and loc_id.isdecimal():
        loc = db.get(Location, int(loc_id))
        if loc:
            ids = set(L.location_descendant_ids(loc))
            parts = [p for p in parts if p.location_id in ids]
    sort = params.get("sort", "")
    if not (found and not sort):  # search results keep their relevance order
        parts = listing.sort_parts(parts, sort, cat)
    choices = {a.key: sorted(set(a.choice_list) | set(listing.distinct_values(all_parts, a.key)), key=str.lower)
               for a in cat.fields if a.kind in ("choice", "text")}
    active = any(v for k, v in params.items() if (k.startswith("f_") or k in ("stock", "loc")) and v)
    return render(request, "category.html", cat=cat, parts=parts, total=len(all_parts), params=params,
                  q=q, choices=choices, sort=sort, sorts=listing.SORTS, active=active, found=found,
                  locations=L.all_locations(db), counts=C.subtree_counts(db),
                  filter_fields=C.subtree_fields(cat),
                  columns=[a for a in cat.fields if a.in_list])


def _csv_text(value) -> str:
    """Excel runs a cell that starts like a formula; with an apostrophe in front it is text. "-12V" stays as it is."""
    s = str(value or "")
    return "'" + s if s[:1] in tuple("=@\t\r") or (s[:1] in tuple("+-") and re.search(r"[(|!]", s)) else s


@router.get("/export/parts.csv")
def export_csv(db: Session = Depends(get_db)):
    parts = db.scalars(part_query().order_by(Part.category_id, Part.name)).all()
    buf = io.StringIO()
    buf.write("\ufeff")  # a byte order mark, so that Excel opens non-Latin text correctly
    w = csv.writer(buf, delimiter=";")
    w.writerow(["id", _("Category"), _("Name"), _("Marking"), _("Manufacturer"), _("Condition"), _("Country"),
                _("Quantity"), _("Price"), _("Currency"), _("Location"), _("Specifications"), _("Description"),
                _("Notes"), _("Where to buy")])
    for p in parts:
        attrs = "; ".join(f"{a.name}: {display_attr(a, (p.attrs or {}).get(a.key))}"
                          for a in p.category.fields if (p.attrs or {}).get(a.key) not in (None, ""))
        x = _csv_text
        w.writerow([p.id, x(p.category.path), x(p.name), x(p.mpn), x(p.manufacturer.name if p.manufacturer else ""),
                    p.condition_label, x(p.country),
                    p.quantity, money.price_input(p.price), p.currency,
                    x(p.location.path if p.location else ""), x(attrs), x(p.description), x(p.notes), p.supplier_url])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             # the date and time in the name: exports made on different days do not overwrite each other
                             headers={"Content-Disposition": "attachment; filename="
                                      f"epmanager-parts-{datetime.now():%Y-%m-%d_%H-%M}.csv"})

