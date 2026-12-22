"""Production: upload a KiCad schematic or BOM (or make a list by hand), check it against the stock for N boards,
and take it all at once. The list travels in the form between the steps; nothing is stored until it is taken."""
import re
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from ..auth import require_admin
from ..config import MAX_UPLOAD_MB
from ..db import get_db
from ..domain import ValidationError, bom
from ..domain.kicad import names
from ..domain.parts import load_parts, part_query
from ..domain.pick import card_facts, ratings_differ
from ..i18n import _
from ..models import Part
from .common import flash, redirect, render

router = APIRouter(dependencies=[Depends(require_admin)])
NEW_ROWS = 3  # empty rows for adding parts by hand, at first; the page can add more
NEW_ROW = re.compile(r"new(\d{1,6})_part")
MAX_BOARDS = 100_000
MAX_FIELDS = 40 * bom.MAX_LINES  # a line of the list is a dozen fields, and one more for every card


def _boards(raw) -> int:
    try:
        n = int(str(raw or "1").strip())
    except ValueError:
        raise ValidationError(_("Boards: a whole number is needed"))
    if not 1 <= n <= MAX_BOARDS:
        raise ValidationError(_("Boards: from 1 to {n}", n=MAX_BOARDS))
    return n


def _qty(raw) -> int:
    try:
        n = int(str(raw or "0").strip() or 0)
    except ValueError:
        return 0
    return max(0, min(n, 1_000_000))


def _part_ref(text: str, by_name: dict[str, int]) -> int | None:
    """"15 · Resistor 10k" (from the list) → 15; a name typed in full works too."""
    text = (text or "").strip()
    m = re.match(r"#?(\d+)(?:\s*·|$)", text)
    if m:
        return int(m[1])
    return by_name.get(text)


def _lines_from_form(db: Session, form) -> tuple[list[bom.Line], list[str], bool]:
    """(the lines, names that are not in the stock, was anything changed since the page counted the pieces).
    The pieces of every card come back as they were shown; they are kept if the user typed other numbers, and
    counted anew if the number of boards, the part or "used ones" changed."""
    by_name = {n: pid for pid, n in names(db).items()}
    lines, unknown, changed = [], [], False
    boards = _qty(form.get("boards")) or 1
    used_changed = "used_was" in form and bool(form.get("used")) != (form.get("used_was") == "1")
    for i in range(min(_qty(form.get("n")), bom.MAX_LINES)):
        f = lambda k: str(form.get(f"l{i}_{k}") or "")  # noqa: E731
        line = bom.Line(refs=[r for r in f("refs").split(",") if r], qty=_qty(f("qty")), value=f("value"),
                        footprint=f("footprint"), mpn=f("mpn"), epm=f("epm"), how=f("how"))
        text = f("part") or f("pick")
        line.part_id = _part_ref(text, by_name)
        if text and line.part_id is None:
            unknown.append(text)
            line.how = ""
        same = f("was") != "" and str(line.part_id or "") == f("was").strip("-")
        if not same:
            line.how = "" if text else bom.SKIP  # chosen by hand, or emptied: not from the stock
        shown = dict(re.findall(r"(\d+):(\d+)", f("plan")))
        typed = {k: _qty(form.get(f"l{i}_a{k}", v)) for k, v in shown.items()}
        line.shown = {int(k): int(v) for k, v in shown.items() if int(v)}
        if f("was") and (not same or _qty(f("need")) != line.qty * boards):
            changed = True
        elif shown and (typed != {k: int(v) for k, v in shown.items()} or (f("fixed") and not used_changed)):
            line.fixed, line.takes = True, {int(k): n for k, n in typed.items()}
        lines.append(line)
    # rows added by hand: as many as the page sent (rows can be added and removed there), by their own numbers
    new = sorted({int(m[1]) for k in form.keys() if (m := NEW_ROW.fullmatch(k))})[:bom.MAX_LINES]
    for i in new:
        text, qty = str(form.get(f"new{i}_part") or ""), _qty(form.get(f"new{i}_qty"))
        if not text.strip():
            continue
        pid = _part_ref(text, by_name)
        if pid is None:
            unknown.append(text)
        lines.append(bom.Line(qty=qty or 1, part_id=pid))
        changed = True
    return lines, unknown, changed or used_changed


def _rows(lines: list[bom.Line], parts: dict[int, Part], boards: int) -> list[dict]:
    rows = []
    taken: dict[int, int] = {}
    for ln in lines:
        for pid, n in ln.takes.items():
            taken[pid] = taken.get(pid, 0) + n
    for ln in lines:
        # every card that fits, when there is a choice; the doubtful ones when something is missing or was typed there
        shown = [f for f in ln.fits if parts[f.part_id].quantity > 0 or ln.takes.get(f.part_id)]
        if ln.short or not ln.fits or any(f.part_id in ln.takes for f in ln.offers):
            shown += [f for f in ln.offers if parts[f.part_id].quantity > 0 or ln.takes.get(f.part_id)]
        cards = [{"part": parts[f.part_id], "take": ln.takes.get(f.part_id, 0), "why": f.why,
                  "about": card_facts(parts[f.part_id])} for f in shown]
        cards.sort(key=lambda c: (not c["take"], bool(c["why"]), c["part"].condition == "used"))
        if len(cards) < 2 and not any(c["part"].id != ln.part_id for c in cards):
            cards = []
        spare = sum(max(0, parts[f.part_id].quantity - taken.get(f.part_id, 0)) for f in ln.fits
                    if parts[f.part_id].condition == "used")
        rows.append({"line": ln, "part": parts.get(ln.part_id), "need": ln.qty * boards, "short": ln.short,
                     "stock": sum(parts[f.part_id].quantity for f in ln.fits),
                     "cards": cards if ln.part_id is not None else [], "used_spare": spare if ln.short else 0,
                     "differ": bool(ln.takes) and ratings_differ(ln, parts),
                     "cands": [{"part": parts[f.part_id], "why": f.why} for f in ln.offers] if ln.part_id is None else []})
    return rows


def _page(request: Request, db: Session, lines: list[bom.Line], boards: int, note: str, source: str = "",
          allow_used: bool = False):
    parts = bom.plan(db, lines, boards, allow_used)
    want = bom.needs(lines)
    rows = _rows(lines, parts, boards)
    all_parts = list(db.scalars(part_query().order_by(Part.name)))
    # typed by hand more than there is: also "short", though the line itself has enough
    short = sum(ln.short for ln in lines) or sum(bom.shortages(db, want).values())
    return render(request, "build.html", rows=rows, boards=boards, note=note, source=source, want=want,
                  short=short, allow_used=allow_used, any_used=any(p.condition == "used" for p in all_parts), all_parts=all_parts, new_rows=range(NEW_ROWS),
                  skipped=sum(1 for ln in lines if ln.part_id is None))


@router.get("/build", response_class=HTMLResponse)
def build_page(request: Request, db: Session = Depends(get_db), manual: bool = False):
    if manual:
        return _page(request, db, [], 1, "", source="manual")
    return render(request, "build.html", rows=None)


@router.post("/build", response_class=HTMLResponse)
async def build_upload(request: Request, db: Session = Depends(get_db)):
    form = await request.form(max_fields=MAX_FIELDS)
    files = [f for f in form.getlist("files") if getattr(f, "filename", "")]
    if not files:
        flash(request, _("Choose a KiCad schematic (.kicad_sch) or a BOM (.csv)"), "err")
        return redirect("/build")
    try:
        data = [(f.filename, await f.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)) for f in files]
        if any(len(d) > MAX_UPLOAD_MB * 1024 * 1024 for _n, d in data):
            raise ValidationError(_("The file is larger than {mb} MB", mb=MAX_UPLOAD_MB))
        lines = bom.read_files(data)
    except ValidationError as e:
        flash(request, str(e), "err")
        return redirect("/build")
    project = Path(files[0].filename).stem
    return _page(request, db, lines, 1, project, source=", ".join(f.filename for f in files))


@router.post("/build/check", response_class=HTMLResponse)
async def build_check(request: Request, db: Session = Depends(get_db)):
    form = await request.form(max_fields=MAX_FIELDS)
    lines, unknown, _changed = _lines_from_form(db, form)
    try:
        boards = _boards(form.get("boards"))
    except ValidationError as e:
        flash(request, str(e), "err")
        boards = 1
    for text in unknown:
        flash(request, _("No such part: “{text}”. Choose it from the list.", text=text), "err")
    return _page(request, db, lines, boards, str(form.get("note") or ""), str(form.get("source") or ""),
                 bool(form.get("used")))


@router.post("/build/take", response_class=HTMLResponse)
async def build_take(request: Request, db: Session = Depends(get_db)):
    form = await request.form(max_fields=MAX_FIELDS)
    lines, unknown, changed = _lines_from_form(db, form)
    note, allow_used = str(form.get("note") or "").strip(), bool(form.get("used"))
    try:
        if unknown:
            raise ValidationError(_("No such part: “{text}”. Choose it from the list.", text=unknown[0]))
        boards = _boards(form.get("boards"))
        bom.plan(db, lines, boards, allow_used)
        if "used_was" in form and (changed or any(not ln.fixed and ln.takes != ln.shown for ln in lines)):
            # never take anything else than what was on the page
            raise ValidationError(_("The list or the stock has changed: check the numbers and take again"))
        if form.get("partial"):
            n, missing = bom.take_planned(db, lines, note)
        else:
            n, missing = bom.take(db, bom.needs(lines), note), {}
    except ValidationError as e:
        flash(request, str(e), "err")
        return _page(request, db, lines, _qty(form.get("boards")) or 1, note, str(form.get("source") or ""), allow_used)
    if missing:
        names_ = {p.id: p.name for p in load_parts(db, list(missing))}
        flash(request, _("Taken what was in stock for “{note}”: kinds of parts {n}. Still missing: {parts}.",
                         note=note or _("Production"), n=n, parts=", ".join(
                             _("{name} (short by {n})", name=names_.get(pid, f"#{pid}"), n=k) for pid, k in missing.items())),
              "err")
        return redirect("/movements")
    flash(request, _("Taken from stock for “{note}”: boards {boards}, kinds of parts {n}. Every change is in the stock log.",
                     note=note or _("Production"), boards=boards, n=n))
    return redirect("/movements")
