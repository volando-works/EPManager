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
from ..i18n import _
from ..models import Part
from .common import flash, redirect, render

router = APIRouter(dependencies=[Depends(require_admin)])
NEW_ROWS = 3  # empty rows for adding parts by hand, at first; the page can add more
NEW_ROW = re.compile(r"new(\d{1,6})_part")
MAX_BOARDS = 100_000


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


def _lines_from_form(db: Session, form) -> tuple[list[bom.Line], list[str]]:
    by_name = {n: pid for pid, n in names(db).items()}
    lines, unknown = [], []
    for i in range(min(_qty(form.get("n")), bom.MAX_LINES)):
        f = lambda k: str(form.get(f"l{i}_{k}") or "")  # noqa: E731
        line = bom.Line(refs=[r for r in f("refs").split(",") if r], qty=_qty(f("qty")), value=f("value"),
                        footprint=f("footprint"), mpn=f("mpn"), epm=f("epm"), how=f("how"))
        text = f("part") or f("pick")
        line.part_id = _part_ref(text, by_name)
        if text and line.part_id is None:
            unknown.append(text)
        if line.part_id is None:
            line.how = ""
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
    return lines, unknown


def _page(request: Request, db: Session, lines: list[bom.Line], boards: int, note: str, source: str = ""):
    ids = {ln.part_id for ln in lines if ln.part_id} | {c for ln in lines for c in ln.candidates}
    parts = {p.id: p for p in load_parts(db, sorted(ids))}
    want = bom.needs([ln for ln in lines if ln.part_id in parts], boards)
    short = bom.shortages(db, want)
    for ln in lines:
        if ln.part_id is not None and ln.part_id not in parts:
            ln.part_id, ln.how = None, ""  # a part that was deleted meanwhile
    all_parts = list(db.scalars(part_query().order_by(Part.name)))
    rows = [{"line": ln, "part": parts.get(ln.part_id), "need": ln.qty * boards,
             "short": short.get(ln.part_id, 0), "cands": [parts[c] for c in ln.candidates if c in parts]}
            for ln in lines]
    return render(request, "build.html", rows=rows, boards=boards, note=note, source=source, want=want,
                  short=short, all_parts=all_parts, new_rows=range(NEW_ROWS),
                  skipped=sum(1 for ln in lines if ln.part_id is None))


@router.get("/build", response_class=HTMLResponse)
def build_page(request: Request, db: Session = Depends(get_db), manual: bool = False):
    if manual:
        return _page(request, db, [], 1, "", source="manual")
    return render(request, "build.html", rows=None)


@router.post("/build", response_class=HTMLResponse)
async def build_upload(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    files = [f for f in form.getlist("files") if getattr(f, "filename", "")]
    if not files:
        flash(request, _("Choose a KiCad schematic (.kicad_sch) or a BOM (.csv)"), "err")
        return redirect("/build")
    try:
        data = [(f.filename, await f.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)) for f in files]
        if any(len(d) > MAX_UPLOAD_MB * 1024 * 1024 for _n, d in data):
            raise ValidationError(_("The file is larger than {mb} MB", mb=MAX_UPLOAD_MB))
        lines = bom.match(db, bom.read_files(data))
    except ValidationError as e:
        flash(request, str(e), "err")
        return redirect("/build")
    project = Path(files[0].filename).stem
    return _page(request, db, lines, 1, project, source=", ".join(f.filename for f in files))


@router.post("/build/check", response_class=HTMLResponse)
async def build_check(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    lines, unknown = _lines_from_form(db, form)
    try:
        boards = _boards(form.get("boards"))
    except ValidationError as e:
        flash(request, str(e), "err")
        boards = 1
    for text in unknown:
        flash(request, _("No such part: “{text}”. Choose it from the list.", text=text), "err")
    return _page(request, db, lines, boards, str(form.get("note") or ""), str(form.get("source") or ""))


@router.post("/build/take", response_class=HTMLResponse)
async def build_take(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    lines, unknown = _lines_from_form(db, form)
    note = str(form.get("note") or "").strip()
    try:
        if unknown:
            raise ValidationError(_("No such part: “{text}”. Choose it from the list.", text=unknown[0]))
        boards = _boards(form.get("boards"))
        if form.get("partial"):
            n, missing = bom.take_available(db, bom.needs(lines, boards), note)
        else:
            n, missing = bom.take(db, bom.needs(lines, boards), note), {}
    except ValidationError as e:
        flash(request, str(e), "err")
        return _page(request, db, lines, _qty(form.get("boards")) or 1, note, str(form.get("source") or ""))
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
