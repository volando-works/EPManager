"""Production: the parts of a board (from KiCad, or typed by hand) → what N boards take → taken from stock.

A KiCad schematic (.kicad_sch) is the best source: every part placed from the EPManager library carries the
"EPManager" field (the link to the part, with its id), and the file says which symbols are not in the BOM or
not fitted (DNP). A BOM as a table (CSV from KiCad, EasyEDA, Altium) works too; it usually has no EPManager column,
so its parts are found by the marking (MPN), or by the value and the footprint: see pick.py.

Taking is all or nothing: if one part is short, nothing is taken."""
import csv
import io
import re
from dataclasses import dataclass, field

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..i18n import _
from ..models import Part, StockMovement, now
from .errors import ValidationError
from .kicad import names
from .parts import check_quantity, load_parts
from .pick import Fit, equals, find, line_spec, part_spec, share
from .search.normalize import norm

MAX_LINES = 2000
KIND_PRODUCTION = "production"  # the stock log marks what was taken for boards


@dataclass
class Line:
    """One row of the list: the same part on all the references."""
    refs: list[str] = field(default_factory=list)
    qty: int = 0                   # per board
    value: str = ""
    footprint: str = ""
    mpn: str = ""
    part_id: int | None = None     # the EPManager part (None: not from stock)
    how: str = ""                  # how it was found: epmanager, library, mpn, value; "" = by hand or not found
    epm: str = ""                  # the EPManager field or the library name, as they came
    fits: list[Fit] = field(default_factory=list)    # cards that are this part for sure: taken from by themselves
    offers: list[Fit] = field(default_factory=list)  # cards that may be it, with the reason of the doubt
    takes: dict[int, int] = field(default_factory=dict)  # {part id: pieces for all the boards}, see plan()
    fixed: bool = False            # the user typed the pieces of every card
    short: int = 0                 # how many are missing for all the boards
    shown: dict[int, int] = field(default_factory=dict)  # takes, as the page showed them to the user

    @property
    def candidates(self) -> list[int]:
        return [] if self.part_id is not None else [f.part_id for f in self.offers]


# ---------- reading a KiCad schematic ----------

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def _sexpr(text: str) -> list:
    """The s-expressions of a KiCad file as nested lists of strings."""
    stack: list[list] = [[]]
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip():
                raise ValidationError(_("This is not a KiCad schematic"))
            break
        pos = m.end()
        if m[1]:
            stack.append([])
        elif m[2]:
            if len(stack) < 2:
                raise ValidationError(_("This is not a KiCad schematic"))
            done = stack.pop()
            stack[-1].append(done)
        elif m[3] is not None:
            stack[-1].append(re.sub(r"\\(.)", lambda e: {"n": "\n", "t": "\t"}.get(e[1], e[1]), m[3]))
        else:
            stack[-1].append(m[4])
    if len(stack) != 1 or not stack[0]:
        raise ValidationError(_("This is not a KiCad schematic"))
    return stack[0][0]


def _child(node: list, name: str) -> list | None:
    return next((c for c in node if isinstance(c, list) and c and c[0] == name), None)


def _flag(node: list, name: str) -> bool | None:
    c = _child(node, name)
    return None if c is None or len(c) < 2 else c[1] == "yes"


# "NA(10k/R0402)", "DNP": written in the value by those who do not use KiCad's own flag
_NOT_FITTED = re.compile(r"\s*((NA|N/A|NS|NF)\s*([(/].*)?$|(DNP|DNI|DNF|not (fitted|mounted|populated)|do not (populate|place|fit))(?![A-Za-z0-9-]))", re.I)
_NOT_A_PART = re.compile(r"fiducial|testpoint_pad|mounting_?hole|solder_?jumper", re.I)


def _left_out(value: str, footprint: str) -> bool:
    return bool(_NOT_FITTED.match(value or "") or _NOT_A_PART.search(footprint or "") or
                re.match(r"fiducial|mounting_?hole", value or "", re.I))


def _property(props: dict, key: str) -> str:
    """A field of a symbol, under any of its usual names."""
    low = {k.strip().lower(): v for k, v in props.items()}
    return next((low[n].strip() for n in COLUMNS[key] if low.get(n, "").strip() not in ("", "~", "?", "-")), "")


def parse_schematic(text: str) -> list[dict]:
    """The fitted symbols of one sheet: [{ref, path, unit, value, footprint, mpn, epm}]. A symbol used on a
    sheet that appears twice comes twice (its instances), and so do the units of one chip (U1A, U1B)."""
    root = _sexpr(text)
    if not root or root[0] != "kicad_sch":
        raise ValidationError(_("This is not a KiCad schematic"))
    out = []
    for sym in root[1:]:
        if not (isinstance(sym, list) and sym and sym[0] == "symbol" and _child(sym, "lib_id")):
            continue  # the cached library symbols are (symbol "Name" …), placed ones have lib_id
        if _flag(sym, "in_bom") is False or _flag(sym, "dnp"):
            continue
        props = {c[1]: c[2] for c in sym if isinstance(c, list) and len(c) > 2 and c[0] == "property"}
        if _left_out(props.get("Value", ""), props.get("Footprint", "")) or \
                _property(props, "dnp").lower() not in ("", "0", "no", "false"):  # a field, as before KiCad 7
            continue
        lib_id = _child(sym, "lib_id")[1]
        refs = []
        inst = _child(sym, "instances")
        project = next((c for c in inst[1:] if isinstance(c, list) and c and c[0] == "project"), None) if inst else None
        for p in (project or [])[2:]:
            if isinstance(p, list) and p and p[0] == "path" and _child(p, "reference"):
                refs.append((p[1], _child(p, "reference")[1], (_child(p, "unit") or ["", "1"])[1]))
        if not refs:
            refs = [("", props.get("Reference", ""), (_child(sym, "unit") or ["", "1"])[1])]
        epm = props.get("EPManager", "") or (lib_id if lib_id.startswith("EPManager:") else "")
        for path, ref, unit in refs:
            if not ref or ref.startswith("#"):
                continue  # power symbols and flags
            out.append({"ref": ref, "path": path, "unit": unit, "value": props.get("Value", ""),
                        "footprint": props.get("Footprint", ""), "mpn": _property(props, "mpn"), "epm": epm})
    return out


def lines_from_schematics(texts: list[str]) -> list[Line]:
    """Several sheets of one project (a hierarchical schematic): every instance once, and one chip for all its
    units, even when they are on different sheets."""
    seen, symbols = set(), []
    units: dict[tuple, int] = {}
    chips: dict[tuple, int] = {}
    for text in texts:
        for s in parse_schematic(text):
            if (s["path"], s["ref"], s["unit"]) in seen:
                continue
            seen.add((s["path"], s["ref"], s["unit"]))
            chip = (s["ref"], s["value"], s["footprint"], s["epm"])
            units[chip, s["unit"]] = units.get((chip, s["unit"]), 0) + 1
            if units[chip, s["unit"]] > chips.get(chip, 0):
                chips[chip] = chips.get(chip, 0) + 1
                symbols.append(s)
    return _group(symbols)


def _group(symbols: list[dict]) -> list[Line]:
    by_key: dict[tuple, Line] = {}
    for s in symbols:
        key = (s["epm"] or "", norm(s["value"]), s["footprint"], norm(s["mpn"]))
        line = by_key.setdefault(key, Line(value=s["value"], footprint=s["footprint"], mpn=s["mpn"], epm=s["epm"]))
        line.refs.append(s["ref"])
        line.qty += 1
    lines = list(by_key.values())
    for line in lines:
        line.refs.sort(key=_ref_order)
    return sorted(lines, key=lambda x: _ref_order(x.refs[0]) if x.refs else ("", 0))


def _ref_order(ref: str):
    m = re.match(r"(\D*)(\d*)", ref)
    return (m[1], int(m[2]) if m[2] else 0)


# ---------- reading a BOM exported from KiCad (CSV) ----------

COLUMNS = {
    "refs": ("reference", "references", "refs", "ref", "designator", "designators", "reference designator", "refdes"),
    "qty": ("qty", "quantity", "${quantity}", "count", "кількість", "qnty", "quantity per pcb"),
    "value": ("value", "${value}", "номінал", "val", "designation", "comment", "name"),
    "footprint": ("footprint", "${footprint}", "package", "case", "корпус"),
    "mpn": ("mpn", "part number", "manufacturer part number", "mfr part number", "manufacturer part", "mfr. part #",
            "manufacturer_part_number", "mfr_pn", "mfr part #", "manf#"),
    "epm": ("epmanager",),
    "dnp": ("dnp", "${dnp}", "do not populate"),
}


def _expand(refs: str) -> list[str]:
    """"R1-R3,R7" → R1, R2, R3, R7 (KiCad writes ranges)."""
    out = []
    for item in re.split(r"[,;\s]+", refs.strip()):
        m = re.fullmatch(r"([A-Za-z_#]+)(\d+)(?:[-–—]|\.\.+|…)\1?(\d+)", item)
        if m and int(m[3]) >= int(m[2]) and int(m[3]) - int(m[2]) < 1000:
            out.extend(f"{m[1]}{n}" for n in range(int(m[2]), int(m[3]) + 1))
        elif item:
            out.append(item)
    return out


def _pieces(text: str) -> int | None:
    """The quantity cell: "10", "10.0" (from Excel), "1 000", "1,000", "10 pcs"."""
    text = re.sub(r"(?<=\d)\s*[^\W\d_]+\.?$", "", text.strip())
    if re.fullmatch(r"\d{1,3}([ \u00a0\u202f,]\d{3})+", text):
        text = re.sub(r"\D", "", text)
    m = re.fullmatch(r"(\d+)(?:[.,]0*)?", text)
    return int(m[1]) if m else None


def lines_from_csv(text: str) -> list[Line]:
    text = text.lstrip("﻿")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not any(c.strip() for row in rows for c in row):
        raise ValidationError(_("The file is empty"))
    # there may be a title above the table: the heading is the first row that names the references or the quantity
    known = {*COLUMNS["refs"], *COLUMNS["qty"]}
    top = next((i for i, row in enumerate(rows[:20]) if sum(bool(c.strip()) for c in row) > 1
                and any(c.strip().lower() in known for c in row)), 0)
    head, rows = [h.strip().lower() for h in rows[top]], rows[top:]
    col = {k: next((head.index(n) for n in names_ if n in head), None) for k, names_ in COLUMNS.items()}
    if col["refs"] is None and col["qty"] is None:
        raise ValidationError(_("No Reference or Quantity column: this does not look like a BOM from KiCad"))
    if col["value"] is None and col["epm"] is None and col["mpn"] is None:
        raise ValidationError(_("No Value, MPN or EPManager column: the parts cannot be found"))
    symbols, lines = [], []
    for row in rows[1:]:
        get = lambda k: row[col[k]].strip() if col[k] is not None and col[k] < len(row) else ""  # noqa: E731
        if not any(c.strip() for c in row) or get("dnp").lower() not in ("", "-", "0", "n", "no", "false"):
            continue
        if _left_out(get("value"), get("footprint")):
            continue
        mpn = "" if get("mpn") in ("?", "-", "~") else get("mpn")
        refs = [r for r in _expand(get("refs")) if not r.startswith("#")]
        if col["refs"] is not None and get("refs") and not refs:
            continue  # only power symbols
        n = _pieces(get("qty"))
        if n is None:
            n = len(refs)
        if n <= 0:
            continue
        if col["qty"] is not None and len(refs) != n:  # grouped rows: keep them as they are
            lines.append(Line(refs=refs, qty=n, value=get("value"), footprint=get("footprint"), mpn=mpn,
                              epm=get("epm")))
            continue
        for r in refs or [""] * n:
            symbols.append({"ref": r, "path": "", "value": get("value"), "footprint": get("footprint"),
                            "mpn": mpn, "epm": get("epm")})
    return _group(symbols) + lines


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # EasyEDA and "Unicode text" of Excel
        return data.decode("utf-16", errors="replace")
    if b"\0" in data[:200]:
        return data.decode("utf-16-le" if data[1:2] == b"\0" else "utf-16-be", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1251", errors="replace")  # a BOM saved by Excel


def read_files(files: list[tuple[str, bytes]]) -> list[Line]:
    """Uploaded files: schematics of one project, or one BOM."""
    sch, bom = [], []
    for name, data in files:
        text = _decode(data)
        (sch if name.lower().endswith(".kicad_sch") or text.lstrip().startswith("(kicad_sch") else bom).append(text)
    lines = (lines_from_schematics(sch) if sch else []) + [ln for t in bom for ln in lines_from_csv(t)]
    if not lines:
        raise ValidationError(_("No parts found in the file"))
    if len(lines) > MAX_LINES:
        raise ValidationError(_("Too many lines: {n}", n=len(lines)))
    return lines


# ---------- finding the parts ----------

def _part_id_in(epm: str, by_name: dict[str, int]) -> tuple[int | None, str]:
    m = re.search(r"/p/(\d+)\b", epm or "")
    if m:
        return int(m[1]), "epmanager"
    if (epm or "").startswith("EPManager:"):
        return by_name.get(epm.split(":", 1)[1]), "library"
    return None, ""


BY_THE_FILE = ("epmanager", "library", "mpn", "value")  # found by us, so other cards of the same part may be added
BY_VALUE = ("mpn", "value")
SKIP = "skip"  # the user emptied the line: it is not from the stock, do not find it again


def match(db: Session, lines: list[Line]) -> dict[int, Part]:
    """Finds the parts of every line: fits (for sure) and offers. A part already set stays. Returns the parts."""
    parts = load_parts(db, list(db.scalars(select(Part.id))))
    by_id, specs = {p.id: p for p in parts}, {p.id: part_spec(p) for p in parts}
    by_name = {n: pid for pid, n in names(db).items()}
    for line in lines:
        line.fits, line.offers = [], []
        if line.part_id is not None and line.part_id not in by_id:
            line.part_id, line.how = None, ""  # deleted meanwhile
        if line.how == SKIP and line.part_id is None:
            continue
        if line.part_id is None:
            pid, how = _part_id_in(line.epm, by_name)
            if pid in by_id:
                line.part_id, line.how = pid, how
        if line.part_id is not None and line.how not in BY_VALUE:
            others = equals(by_id[line.part_id], parts, specs)
            line.fits = [Fit(line.part_id, True)]
            if line.how in BY_THE_FILE:
                line.fits += others
            else:
                line.offers = others  # chosen by hand: the rest is only shown
            continue
        line.part_id, line.how = None, ""
        if line.value or line.mpn:
            line.fits, line.offers = find(line_spec(line.value, line.footprint, line.mpn, line.refs), parts, specs)
        if line.fits:
            best = min(line.fits, key=lambda f: (f.rank, by_id[f.part_id].condition == "used",
                                                 -by_id[f.part_id].quantity, f.part_id))
            line.part_id = best.part_id
            line.how = "mpn" if best.rank == 0 and line.mpn else "value"
    return by_id


# ---------- what it takes, and taking it ----------

def plan(db: Session, lines: list[Line], boards: int, allow_used: bool = False) -> dict[int, Part]:
    """match(), then how many pieces every line takes of every card. The lines share one stock: what the user
    typed goes first, then parts set by a link or by hand, then the lines with the least choice."""
    parts = match(db, lines)
    left = {pid: p.quantity for pid, p in parts.items()}

    def turn(line):
        return (not line.fixed, line.how in BY_VALUE, len(line.fits))
    for line in sorted(lines, key=turn):
        need = line.qty * boards
        if line.fixed:
            known = {f.part_id for f in line.fits + line.offers}
            line.takes = {pid: n for pid, n in line.takes.items() if n > 0 and pid in known}
        elif line.part_id is None:
            line.takes = {}
        else:
            mix = not any("leds" in (c.slug for c in [parts[f.part_id].category, *parts[f.part_id].category.ancestors])
                          for f in line.fits)
            line.takes = share(need, line.fits, parts, left, allow_used,
                               first=None if line.how in BY_VALUE else line.part_id, mix=mix)
            if line.takes and line.how in BY_VALUE:
                line.part_id = next(iter(line.takes))
        for pid, n in line.takes.items():
            left[pid] = left.get(pid, 0) - n
        if line.part_id is None and line.takes:
            line.part_id = next(iter(line.takes))
        line.short = max(0, need - sum(line.takes.values())) if line.part_id is not None else 0
    return parts


def needs(lines: list[Line]) -> dict[int, int]:
    """{part id: pieces} after plan(). What is missing is counted on the line's main card, so that taking fails."""
    out: dict[int, int] = {}
    for line in lines:
        for pid, n in line.takes.items():
            out[pid] = out.get(pid, 0) + n
        if line.part_id is not None and line.short:
            out[line.part_id] = out.get(line.part_id, 0) + line.short
    return out


def shortages(db: Session, want: dict[int, int]) -> dict[int, int]:
    """{part id: how many are missing}."""
    have = dict(db.execute(select(Part.id, Part.quantity).where(Part.id.in_(want))).all())
    return {pid: n - have.get(pid, 0) for pid, n in want.items() if n > have.get(pid, 0)}


def take(db: Session, want: dict[int, int], note: str) -> int:
    """Takes the pieces of every part at once, or none if anything is short. Returns how many parts."""
    want = {pid: check_quantity(int(n), _("Quantity")) for pid, n in want.items() if int(n) > 0}
    if not want:
        raise ValidationError(_("Nothing to take: no line has a part from the stock"))
    note = (note or "").strip()[:300]
    try:
        for pid, n in sorted(want.items()):
            res = db.execute(update(Part).where(Part.id == pid, Part.quantity >= n)
                             .values(quantity=Part.quantity - n, updated_at=now()).returning(Part.quantity))
            row = res.first()
            if row is None:
                raise _Short()
            db.add(StockMovement(part_id=pid, delta=-n, quantity_after=row[0], note=note,
                                 kind=KIND_PRODUCTION))
        db.commit()
    except _Short:
        db.rollback()
        short = shortages(db, want)
        names_ = {p.id: p.name for p in load_parts(db, list(short))}
        raise ValidationError(_("Nothing was taken: not enough {parts}", parts=", ".join(
            _("{name} (short by {n})", name=names_.get(pid, f"#{pid}"), n=n) for pid, n in short.items())))
    return len(want)


def take_available(db: Session, want: dict[int, int], note: str) -> tuple[int, dict[int, int]]:
    """Takes what there is: of each part as many as needed, but no more than in stock.
    Returns (how many parts something was taken of, {part id: how many are still missing})."""
    want = {pid: check_quantity(int(n), _("Quantity")) for pid, n in want.items() if int(n) > 0}
    if not want:
        raise ValidationError(_("Nothing to take: no line has a part from the stock"))
    note = (note or "").strip()[:300]
    taken, missing = 0, {}
    for pid, n in sorted(want.items()):
        while True:
            have = db.scalar(select(Part.quantity).where(Part.id == pid))
            if have is None:  # deleted meanwhile
                missing[pid] = n
                break
            k = min(n, have)
            if k <= 0:
                missing[pid] = n
                break
            # only if nobody changed it meanwhile, otherwise the log would have a wrong difference
            res = db.execute(update(Part).where(Part.id == pid, Part.quantity == have)
                             .values(quantity=have - k, updated_at=now()))
            if res.rowcount:
                db.add(StockMovement(part_id=pid, delta=-k, quantity_after=have - k, note=note,
                                             kind=KIND_PRODUCTION))
                taken += 1
                if k < n:
                    missing[pid] = n - k
                break
    if not taken:
        db.rollback()
        raise ValidationError(_("Nothing was taken: none of these parts is in stock"))
    db.commit()
    return taken, missing


def take_planned(db: Session, lines: list[Line], note: str) -> tuple[int, dict[int, int]]:
    """After plan(): takes the pieces it found, not more. Returns (how many parts, {part id: how many are missing})."""
    want: dict[int, int] = {}
    for line in lines:
        for pid, n in line.takes.items():
            want[pid] = want.get(pid, 0) + n
    if not want and any(line.short for line in lines):
        raise ValidationError(_("Nothing was taken: none of these parts is in stock"))
    taken, missing = take_available(db, want, note)
    for line in lines:
        if line.short:
            missing[line.part_id] = missing.get(line.part_id, 0) + line.short
    return taken, missing


class _Short(Exception):
    pass
