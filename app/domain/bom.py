"""Production: the parts of a board (from KiCad, or typed by hand) → what N boards take → taken from stock.

A KiCad schematic (.kicad_sch) is the best source: every part placed from the EPManager library carries the
"EPManager" field (the link to the part, with its id), and the file says which symbols are not in the BOM or
not fitted (DNP). A BOM exported from KiCad (CSV) works too; it usually has no EPManager column, so its parts
are found by the marking (MPN), or by the value and the footprint.

Taking is all or nothing: if one part is short, nothing is taken."""
import csv
import io
import re
from dataclasses import dataclass, field

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import units
from ..i18n import _
from ..models import Part, StockMovement, now
from .errors import ValidationError
from .kicad import footprint_of, names, value_of
from .parts import check_quantity, load_parts
from .search.normalize import compact, norm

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
    candidates: list[int] = field(default_factory=list)  # parts that may be it, when nothing was sure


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


def parse_schematic(text: str) -> list[dict]:
    """The fitted symbols of one sheet: [{ref, path, lib_id, value, footprint, mpn, epm}]. A symbol used on a
    sheet that appears twice counts twice (its instances); the units of one chip (U1A, U1B) count once."""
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
        lib_id = _child(sym, "lib_id")[1]
        refs = []
        inst = _child(sym, "instances")
        project = next((c for c in inst[1:] if isinstance(c, list) and c and c[0] == "project"), None) if inst else None
        for p in (project or [])[2:]:
            if isinstance(p, list) and p and p[0] == "path" and _child(p, "reference"):
                refs.append((p[1], _child(p, "reference")[1]))
        if not refs:
            refs = [("", props.get("Reference", ""))]
        epm = props.get("EPManager", "") or (lib_id if lib_id.startswith("EPManager:") else "")
        for path, ref in refs:
            if not ref or ref.startswith("#"):
                continue  # power symbols and flags
            out.append({"ref": ref, "path": path, "value": props.get("Value", ""),
                        "footprint": props.get("Footprint", ""), "mpn": props.get("MPN", ""), "epm": epm})
    return out


def lines_from_schematics(texts: list[str]) -> list[Line]:
    """Several sheets of one project (a hierarchical schematic): every instance once."""
    seen, symbols = set(), []
    for text in texts:
        for s in parse_schematic(text):
            if (s["path"], s["ref"]) not in seen:
                seen.add((s["path"], s["ref"]))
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
    "refs": ("reference", "references", "refs", "ref", "designator", "designators"),
    "qty": ("qty", "quantity", "${quantity}", "count", "кількість"),
    "value": ("value", "${value}", "номінал"),
    "footprint": ("footprint", "${footprint}"),
    "mpn": ("mpn", "part number", "manufacturer part number", "mfr part number"),
    "epm": ("epmanager",),
    "dnp": ("dnp", "${dnp}", "do not populate"),
}


def _expand(refs: str) -> list[str]:
    """"R1-R3,R7" → R1, R2, R3, R7 (KiCad writes ranges)."""
    out = []
    for item in re.split(r"[,;\s]+", refs.strip()):
        m = re.fullmatch(r"([A-Za-z_#]+)(\d+)-\1?(\d+)", item)
        if m and int(m[3]) >= int(m[2]) and int(m[3]) - int(m[2]) < 1000:
            out.extend(f"{m[1]}{n}" for n in range(int(m[2]), int(m[3]) + 1))
        elif item:
            out.append(item)
    return out


def lines_from_csv(text: str) -> list[Line]:
    text = text.lstrip("﻿")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        raise ValidationError(_("The file is empty"))
    head = [h.strip().lower() for h in rows[0]]
    col = {k: next((i for i, h in enumerate(head) if h in names_), None) for k, names_ in COLUMNS.items()}
    if col["refs"] is None and col["qty"] is None:
        raise ValidationError(_("No Reference or Quantity column: this does not look like a BOM from KiCad"))
    if col["value"] is None and col["epm"] is None and col["mpn"] is None:
        raise ValidationError(_("No Value, MPN or EPManager column: the parts cannot be found"))
    symbols, lines = [], []
    for row in rows[1:]:
        get = lambda k: row[col[k]].strip() if col[k] is not None and col[k] < len(row) else ""  # noqa: E731
        if not any(c.strip() for c in row) or get("dnp").lower() not in ("", "0", "no", "false"):
            continue
        refs = [r for r in _expand(get("refs")) if not r.startswith("#")]
        if col["refs"] is not None and get("refs") and not refs:
            continue  # only power symbols
        qty = get("qty")
        n = int(qty) if qty.isdecimal() else len(refs)
        if n <= 0:
            continue
        if col["qty"] is not None and len(refs) != n:  # grouped rows: keep them as they are
            lines.append(Line(refs=refs, qty=n, value=get("value"), footprint=get("footprint"), mpn=get("mpn"),
                              epm=get("epm")))
            continue
        for r in refs or [""] * n:
            symbols.append({"ref": r, "path": "", "value": get("value"), "footprint": get("footprint"),
                            "mpn": get("mpn"), "epm": get("epm")})
    return _group(symbols) + lines


def read_files(files: list[tuple[str, bytes]]) -> list[Line]:
    """Uploaded files: schematics of one project, or one BOM."""
    sch, bom = [], []
    for name, data in files:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("cp1251", errors="replace")  # a BOM saved by Excel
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


def _same_value(a: str, b: str) -> bool:
    if norm(a) == norm(b):
        return True
    try:
        x, y = units.parse_value(a), units.parse_value(b)
    except ValueError:
        return False
    return abs(x - y) <= max(abs(x), abs(y)) * 1e-9


def _same_footprint(ours: str, theirs: str) -> bool:
    """KiCad's full name, or the same without the library ("R_0805_2012Metric"), or its start ("R_0805")."""
    if not ours or not theirs:
        return False
    if ours == theirs:
        return True
    a, b = ours.split(":")[-1].lower(), theirs.split(":")[-1].lower()
    return a == b or a.startswith(b + "_")


def match(db: Session, lines: list[Line]) -> list[Line]:
    """Fills part_id (and how) where the part is known for sure, candidates where it is not."""
    parts = load_parts(db, list(db.scalars(select(Part.id))))
    exists = {p.id for p in parts}
    by_name = {n: pid for pid, n in names(db).items()}
    by_mpn: dict[str, list[Part]] = {}
    for p in parts:
        if p.mpn:
            by_mpn.setdefault(compact(norm(p.mpn)), []).append(p)
    for line in lines:
        if line.part_id is not None:
            continue
        pid, how = _part_id_in(line.epm, by_name)
        if pid in exists:
            line.part_id, line.how = pid, how
            continue
        same_mpn = by_mpn.get(compact(norm(line.mpn)), []) if line.mpn else []
        if len(same_mpn) == 1:
            line.part_id, line.how = same_mpn[0].id, "mpn"
            continue
        # the same value (10k = 10000), or the value is the part's marking (BC547B)
        same = [p for p in (same_mpn or parts) if line.value and (
            _same_value(value_of(p), line.value) or (p.mpn and compact(norm(p.mpn)) == compact(norm(line.value))))]
        exact = [p for p in same if line.footprint and _same_footprint(footprint_of(p), line.footprint)]
        if len(exact) == 1:
            line.part_id, line.how = exact[0].id, "value"
        else:
            # a footprint written differently (TO-92, R_0805) must not hide the part: offered to choose from
            in_stock_first = sorted(exact or same, key=lambda p: (p.quantity <= 0, p.name))
            line.candidates = [p.id for p in in_stock_first[:8]]
    return lines


# ---------- what it takes, and taking it ----------

def needs(lines: list[Line], boards: int) -> dict[int, int]:
    """{part id: pieces for all the boards}; one part may be on several lines."""
    out: dict[int, int] = {}
    for line in lines:
        if line.part_id is not None and line.qty > 0:
            out[line.part_id] = out.get(line.part_id, 0) + line.qty * boards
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


class _Short(Exception):
    pass
