"""Production: which stock parts fit a line of a board's list, and how many to take of each.

The same part is often on several cards: new and used ones, from different makers. A line is therefore filled from
all the cards that are the same part for sure, in this order: new before used (used ones only if the user allowed
them), one card rather than several, the higher voltage or power if the list does not say it, the fullest card. LEDs are never mixed: batches shine differently.

"For sure" means the same value and the same body, with nothing in the list that the card contradicts (a lower
voltage, a wider tolerance), or the same marking. Everything else that looks alike is only offered, with the reason
why it was not taken by itself: a wrong part is worse than a question."""
import re
from dataclasses import dataclass, field

from .. import units
from ..i18n import _
from ..models import Part
from .kicad import FOOTPRINTS, _is, _num, _package, _slugs, footprint_of
from .packages import ALIASES
from .search.normalize import compact, norm

MAX_OFFERS = 8  # cards offered on a line besides the ones that fit for sure

# ---------- what kind of part a line is about ----------

REF_KINDS = {"R": "r", "C": "c", "L": "l", "D": "d", "LED": "led", "Y": "xtal", "X": "xtal", "XTAL": "xtal",
             "RV": "pot", "VR": "pot", "POT": "pot", "FB": "fb", "RN": "rn", "RM": "rn", "U": "ic", "IC": "ic",
             "Q": "q", "T": "q", "K": "k", "F": "f", "J": "j", "P": "j"}
FOOTPRINT_KINDS = [(re.compile(p, re.I), k) for p, k in (
    (r"(^|[^a-z])led", "led"), (r"potentiometer", "pot"), (r"crystal|xtal|hc-?49", "xtal"),
    (r"^r_|^r\d{4}|resistor", "r"), (r"^cp?_|^c\d{4}|^cpol|^cap|capacitor", "c"),
    (r"^l_|^l\d{4}|^ind[-_]|inductor", "l"), (r"^d_|^do-?\d|^diode|diode", "d"))]
PART_KINDS = (("resistor-arrays", "rn"), ("pots", "pot"), ("resistors", "r"), ("capacitors", "c"), ("inductors", "l"),
              ("leds", "led"), ("diodes", "d"), ("crystals", "xtal"), ("transistors", "q"), ("fuses", "f"), ("ics", "ic"))
NUMBER = {"r": "resistance", "pot": "resistance", "c": "capacitance", "l": "inductance", "xtal": "frequency"}
UNIT_KINDS = (("hz", "xtal"), ("гц", "xtal"), ("ohm", "r"), ("ohms", "r"), ("ω", "r"), ("ом", "r"), ("r", "r"),
              ("гн", "l"), ("h", "l"), ("ф", "c"), ("f", "c"))
COLORS = {"Red": ("red", "rot", "rojo", "roja", "czerwon", "kırmızı", "rouge", "vermelh", "červen", "червон"), "Green": ("green", "grün", "verde", "zielon", "yeşil", "vert", "zelen", "зелен"),
          "Blue": ("blue", "blau", "azul", "niebiesk", "mavi", "bleu", "modr", "син"), "Yellow": ("yellow", "gelb", "amarill", "żółt", "sarı", "jaune", "amarel", "žlut", "жовт"),
          "Orange": ("orange", "naranja", "pomarańcz", "turuncu", "laranja", "oranž", "оранж", "помаранч"),
          "White": ("white", "weiß", "blanc", "biał", "beyaz", "branc", "bíl", "біл")}

LIMITS = {  # what a value may also say: "22uF/6.3V/20%"
    "voltage": re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*([kк]?)[VВ](?:DC)?(?![\w])"),
    "power": re.compile(r"(?<![\w.,])(1/\d{1,2}|\d+(?:[.,]\d+)?)\s*([mм]?)(?:W|Вт)(?![\w])"),
    "current": re.compile(r"(?<![\w.,=])(\d+(?:[.,]\d+)?)\s*([mм]?)A(?![\w])"),
    "tolerance": re.compile(r"(?<![\w.,])(?:±\s*)?(\d+(?:[.,]\d+)?)\s*(%)"),
}
SCALE = {"m": 1e-3, "м": 1e-3, "k": 1e3, "к": 1e3}
# what is compared for each kind: a part with less voltage or a wider tolerance is not the same part
COMPARED = {"r": ("power", "tolerance", "voltage"), "c": ("voltage", "tolerance"), "l": ("current", "tolerance")}


@dataclass
class Spec:
    """A line of the list, or a stock part, in comparable form."""
    kind: str = ""                               # r, c, l, …; "" = not known
    number: float | None = None                  # ohms, farads, …
    marks: list[str] = field(default_factory=list)
    exact: list[str] = field(default_factory=list)  # of the marks, the maker's part numbers (they name the package too)
    body: tuple = ()                             # (name, size) of the footprint; () = not known
    limits: dict = field(default_factory=dict)
    color: str = ""


@dataclass
class Fit:
    part_id: int
    sure: bool
    why: str = ""       # why it is only offered
    rank: int = 0       # the closer, the smaller
    spare: float = 0    # the rating the list says nothing about (volts, watts): the higher, the safer


# ---------- footprints ----------

_CHIP = re.compile(r"(?<![\d.])(0201|0402|0603|0805|1206|1210|2010|2512)(?![\d.])")
_SIZE = re.compile(r"[_L](\d+(?:\.\d+)?)(?:mm)?(?:x|-W)(\d+(?:\.\d+)?)", re.I)
_ROUND = re.compile(r"(?:^|[_-])D(\d+(?:\.\d+)?)", re.I)
_CASE = re.compile(r"(?<![A-Z])(TSOT|SOT|SOD|PDIP|DIP|HSOIC|ESOIC|ESOP|SOIC|TSSOP|SSOP|MSOP|VSSOP|SOP|SO|VQFN|WQFN|UQFN|QFN|LQFP|TQFP|"
                   r"PLCC|DO|TO|HC)-?(\d+[A-Z]*)(?:-(\d+))?", re.I)
_SAME_CASE = {"PDIP": "DIP", "SO": "SOIC", "HSOIC": "ESOP", "ESOIC": "ESOP", "LQFP": "QFP", "TQFP": "QFP",
              "VQFN": "QFN", "WQFN": "QFN", "UQFN": "QFN"}
_SAME_BODY = {"TO252-3": "TO252", "TO252-2": "TO252", "TO263-2": "TO263", "TO263-3": "TO263", "SOT23-3": "SOT23",
              "SOT223-3": "SOT223", "SOT89-3": "SOT89", "TO220-3": "TO220", "TO92-3": "TO92", "TO247-3": "TO247",
              "TO126-3": "TO126", "DO214AC": "SMA", "DO214AA": "SMB", "DO214AB": "SMC", "SOT25": "SOT23-5",
              "SOT26": "SOT23-6", "TO5-3": "TO5", "TO8-3": "TO8", "TO18-3": "TO18", "TO39-3": "TO39", "TO46-3": "TO46",
              "TO52-3": "TO52", "TO72-4": "TO72", "TO218-3": "TO218", "TO226": "TO92L", "TO226AE": "TO92L", "TO226AA": "TO92", "SOT428": "TO252", "TO220F-3": "TO220F",
              "TO220FN": "TO220F", "TO220FM": "TO220F"}


def body(footprint: str, kind: str = "") -> tuple:
    """What must match for a part to fit the pads, whoever drew the footprint:
    "Resistor_SMD:R_0805_2012Metric_Pad1.2x1.4mm_HandSolder", "R0805" and "0805" → ("0805", None)."""
    name = (footprint or "").split(":")[-1].strip()
    if not name:
        return ()
    up = re.sub(r"(?<![A-Z\d])D2PAK", "TO-263", re.sub(r"(?<![A-Z\d])DPAK", "TO-252", name.upper()))
    for sc, sot in (("59", "346"), ("74A(?:-5)?", "23-5"), ("74(?:-6)?", "457"), ("75A?", "416")):  # KiCad names some pads by JEITA
        up = re.sub(rf"(?<![A-Z\d])SC-?{sc}(?![\dA-Z])", f"SOT-{sot}", up)
    size = _SIZE.search(name)
    size = tuple(sorted((float(size[1]), float(size[2])))) if size else None
    if kind == "d" and (m := re.search(r"(?<![A-Z])(SM[ABC])(?![A-Z])", up)):
        return m[1], None
    if "AXIAL" in up:
        m = re.search(r"DIN\d{4}", up)
        return (m[0], None) if m else ("AXIAL", size)
    case = _CASE.search(up)
    if not case and (pads := FOOTPRINTS.get(ALIASES.get(re.sub(r"[^a-z0-9]", "", name.lower()), ""))):
        return body(pads, kind)  # another name of a known package: "UMT3" and "SC-70" are SOT-323
    if not case and kind in ("", "r", "c", "l", "d", "led", "fb") and (m := _CHIP.search(up)):
        return m[1], None
    if case:
        family, pins, tail = _SAME_CASE.get(case[1], case[1]), case[2], case[3]
        if family in ("SOP", "SOIC") and re.search(r"[_-]\d?EP(?![A-Z])", up):
            family = "ESOP"  # with a thermal pad
        code = f"{family}{pins}" + (f"-{tail}" if tail and family in ("TO", "SOT", "TSOT") else "")
        code = _SAME_BODY.get(code, code)
        if family == "HC":
            return "HC49" + ("SMD" if "SMD" in up or re.search(r"49-?/?SM?D", up) else
                             "S" if re.search(r"4H|49-?/?S", up) else "U"), None
        if family == "DIP" and (w := re.search(r"_W(\d+(?:\.\d+)?)", up)) and float(w[1]) > 8:
            code += "W" if not code.endswith("W") else ""
        if family == "SOIC":  # narrow and wide bodies share a name
            wide = code.endswith("W") or "208" in up or (size and size[0] >= 5 and size[1] >= 5) or None
            return code.removesuffix("W"), ("wide" if wide else "narrow" if size else None)
        return code, size if family not in ("TO", "SOT", "TSOT", "SOD", "DO", "DIP") else None
    if m := re.search(r"(?:CPOL|RADIAL|ELEC).*?(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", name, re.I):
        if "SMD" not in up and float(m[2]) > float(m[1]) and float(m[2]) >= 7:
            return f"ROUND{float(m[1]):g}", None
    if m := _ROUND.search(name):
        disc = "DISC" if "DISC" in up else "NONPOLAR" if up.startswith("C_") else "ROUND"
        return f"{disc}{float(m[1]):g}" + (f"-{p[1]}" if (p := re.search(r"mm-(\d)", name)) else ""), None
    if m := re.search(r"EIA-\d{4}-\d+", up):
        return m[0], None
    if kind == "xtal" and (m := re.search(r"(?<!\d)(\d{4})(?!\d)", up)):
        return m[1], None
    return re.sub(r"^(R|CP?|L|D|LED|CRYSTAL)_", "", up), None


_CHIPS = {"0201", "0402", "0603", "0805", "1206", "1210", "2010", "2512"}
_RATING = {"r": ("power",), "c": ("voltage",), "l": ("current",)}


def _same_body(a: tuple, b: tuple) -> bool | None:
    """None = one of them is not known."""
    if not a or not b:
        return None
    if a[0] != b[0]:
        return False
    x, y = a[1], b[1]
    if x is None or y is None or x == y:
        return True
    return not isinstance(x, str) and not isinstance(y, str) and all(abs(i - j) <= 0.3 for i, j in zip(x, y))


# ---------- reading a line and a part ----------

def _limits(text: str) -> tuple[dict, str]:
    out = {}
    for key, rx in LIMITS.items():
        if m := rx.search(text):
            raw = m[1].replace(",", ".")
            out[key] = (1 / int(raw[2:]) if raw.startswith("1/") and int(raw[2:]) else
                        0.0 if "/" in raw else float(raw)) * SCALE.get(m[2], 1)
            text = rx.sub(" ", text)
    return out, text


_SPACED = re.compile(r"(?<=\d)\s+(?=(?:(?:мк|[pnuµμmkKMGRпнмкКМГ])(?:ohms?|Ω|Ω|F|H|Hz|Ом|Ф|Гн|Гц)?|"
                     r"ohms?|Ω|Ω|F|H|Hz|Ом|Ф|Гн|Гц)(?!\w))", re.I)


def _number(token: str, kind: str) -> tuple[float | None, str]:
    """(the number, the kind its unit speaks of): "100nF" → 1e-7, "c"."""
    low = token.lower()
    unit = next((k for u, k in UNIT_KINDS if low.endswith(u) and len(low) > len(u)), "")
    if unit and kind and unit != kind and not (unit == "r" and kind == "pot"):
        return None, unit
    try:
        return units.parse_value(token), unit
    except ValueError:
        return None, ""


def _mark(text: str) -> str:
    return compact(norm(text))


def _marks(*texts: str) -> list[str]:
    """Markings in a text. There may be several ("DW01A or FS312F-G", "1N5822/SS34/SMA", two makers in one cell):
    a piece of the text counts only if it looks like a marking, with both letters and digits."""
    out = []
    for text in texts:
        if not text or "://" in text:
            continue
        for i, item in enumerate([text, re.split(r"[/(]", text)[0], *re.split(r"[\s,;|/()]+", text)]):
            m = _mark(item)
            piece = i > 0 and not (len(m) >= 4 and re.search(r"\d", m) and re.search(r"[^\W\d_]", m))
            if len(m) >= 2 and not piece and m not in out:
                out.append(m)
    return out


def _color(text: str) -> str:
    words = re.findall(r"[^\W\d_]+", text.lower())
    return next((c for c, starts in COLORS.items() if any(w.startswith(starts) for w in words)), "")


def line_spec(value: str, footprint: str, mpn: str, refs: list[str]) -> Spec:
    m = re.match(r"[A-Za-z]+", refs[0]) if refs else None
    by_ref = REF_KINDS.get(m[0].upper(), "") if m else ""  # "CIN1", "RSENSE1": the footprint tells
    fp = (footprint or "").split(":")[-1]
    by_fp = next((k for rx, k in FOOTPRINT_KINDS if rx.search(fp)), "")
    kind = by_fp if by_fp == "led" else by_ref or by_fp  # a varistor D1 drawn as a capacitor is not a capacitor
    spec = Spec(kind=kind, body=body(footprint, kind))
    if kind == "d" and _color(value) and "schottky" not in value.lower():
        spec.kind = "led"  # "RED-LED" on D8
    spec.limits, rest = _limits(value or "")
    rest = _SPACED.sub("", rest)  # "10 kOhm", "4,7 мкФ"
    tokens = [t for t in re.split(r"[\s/|;()\[\]_@]+|,(?=\s|$)", rest) if t]
    if tokens and spec.kind in ("", *NUMBER):
        spec.number, unit = _number(tokens[0], spec.kind)
        if spec.number is None and not unit and spec.kind in ("c", "l"):
            spec.number, unit = _number(tokens[0].lower(), spec.kind)  # "100NF", "10UH"
        spec.kind = spec.kind or unit
    if spec.kind == "led":
        spec.color = _color(value)
    # for a resistor or a capacitor the value is the value; for the others it is often the marking
    spec.exact = _marks(mpn)
    spec.marks = spec.exact + ([] if spec.number is not None else [x for x in _marks(value) if x not in _marks(mpn)])
    return spec


def part_spec(part: Part) -> Spec:
    slugs, attrs = _slugs(part.category), part.attrs or {}
    kind = next((k for slug, k in PART_KINDS if slug in slugs), "")
    spec = Spec(kind=kind, exact=_marks(part.mpn), marks=_marks(part.mpn) or _marks(part.name)[:1])
    spec.body = body(footprint_of(part), kind) or body(_package(part), kind)
    if _is(_package(part), "Through-hole", "THT"):
        spec.body = body(footprint_of(part), kind)
    if kind in NUMBER:
        spec.number = _num(part, NUMBER[kind])
    for key in COMPARED.get(kind, ()):
        if (v := _num(part, key)) is not None:
            spec.limits[key] = v
    if kind == "led":
        spec.color = next((c for c in COLORS if _is(attrs.get("color"), c)), "")
    return spec


# ---------- comparing ----------

def _limit_text(key: str, v: float) -> str:
    return units.format_value(v, {"voltage": "V", "power": "W", "current": "A", "tolerance": "%"}[key])


def _against(want: Spec, have: Spec) -> str:
    """The reason why the ratings of the part are not enough for the line ("" = they are)."""
    for key in COMPARED.get(have.kind, ()):
        need, got = want.limits.get(key), have.limits.get(key)
        if need is None:
            continue
        if got is None:
            if (have.kind, key) in (("c", "voltage"), ("r", "tolerance"), ("l", "current")):
                return _("the card does not say {what}, {need} is needed", what=_LIMIT_NAMES[key](), need=_limit_text(key, need))
            continue
        if (got > need * 1.0001) if key == "tolerance" else (got < need * 0.9999):
            return _("{got}, but {need} is needed", got=_limit_text(key, got), need=_limit_text(key, need))
    return ""


_LIMIT_NAMES = {"voltage": lambda: _("the voltage"), "power": lambda: _("the power"),
                "current": lambda: _("the current"), "tolerance": lambda: _("the tolerance")}


def _similar(a: str, b: str) -> bool:
    """NE555 and NE555P, 7805 and L7805CV; not LM358 and LM3580."""
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 4 and short in long and any(ch.isdigit() for ch in short) and \
        re.search(r"(?<!\d)" + re.escape(short) + r"(?!\d)", long) is not None


def _equal(a: float, b: float) -> bool:
    return abs(a - b) <= max(abs(a), abs(b)) * 1e-6


def compare(want: Spec, have: Spec, part_id: int) -> Fit | None:
    """Does the part fit the line: for sure, maybe (with the reason), or not at all (None)."""
    same = _same_body(want.body, have.body)
    why_body = "" if same else \
        _("the package is different") if same is False else \
        _("the list does not say the package") if not want.body else _("the card does not say the package")
    if have.marks and set(want.marks) & set(have.marks):
        # the marking is the part; without a footprint in the list it is still the same part
        if want.number is not None and have.number is not None and not _equal(want.number, have.number):
            return Fit(part_id, False, _("the marking is the same, but the value is different"), rank=4)
        # a marking like NE555 comes in several packages: if the list says which, the card must say it too
        sure = same is not False and not (want.body and not have.body and not set(want.exact) & set(have.exact))
        return Fit(part_id, sure, "" if sure else why_body, rank=0 if sure else 3)
    if want.number is not None and have.number is not None and _equal(want.number, have.number):
        if want.kind and have.kind != want.kind:
            return None
        why = _("the list does not say what kind of part it is") if not want.kind else why_body or _against(want, have)
        if same is False and (want.body[0] in _CHIPS) != (have.body[0] in _CHIPS):
            return None  # a through-hole resistor is no answer for an 0402
        silent = next((k for k in _RATING.get(have.kind, ()) if k not in want.limits), "")
        return Fit(part_id, not why, why, rank=1 if not why else 3 if same is not False else 5,
                   spare=have.limits.get(silent, 0) if silent else 0)
    if want.number is not None:
        return None
    if want.kind == "led" == have.kind and same is not False:
        if want.color and want.color == have.color:
            return Fit(part_id, bool(same), why_body, rank=1 if same else 3)
        if not want.color and same:
            return Fit(part_id, False, _("the list does not say the color"), rank=4)
        return None
    if any(_similar(a, b) for a in want.marks for b in have.marks):
        return Fit(part_id, False, _("the marking is similar, not the same"), rank=2 if same is not False else 4)
    return None


def find(want: Spec, parts: list[Part], specs: dict[int, Spec]) -> tuple[list[Fit], list[Fit]]:
    """(cards that fit for sure, cards to offer), the best first."""
    sure, offer = [], []
    for p in parts:
        fit = compare(want, specs[p.id], p.id)
        if fit:
            (sure if fit.sure else offer).append(fit)
    if not want.body and len({specs[f.part_id].body for f in sure}) > 1:
        # the same marking in two packages, and the list does not say which
        for f in sure:
            f.sure, f.why = False, _("the list does not say the package")
        offer, sure = sure + offer, []
    qty = {p.id: p.quantity for p in parts}
    offer.sort(key=lambda f: (qty[f.part_id] <= 0, f.rank, -qty[f.part_id], f.part_id))
    return sure, offer[:MAX_OFFERS]


def equals(part: Part, parts: list[Part], specs: dict[int, Spec]) -> list[Fit]:
    """Other cards of the same part as a given one: no worse in anything the card says."""
    me = specs[part.id]
    if me.kind == "led" or not (me.body or me.marks):
        return []
    want = Spec(kind=me.kind, number=me.number, body=me.body, limits=me.limits, color=me.color,
                marks=[] if me.number is not None else me.marks)
    return [f for p in parts if p.id != part.id and (f := compare(want, specs[p.id], p.id)) and f.sure]


# ---------- how many of each ----------

def share(need: int, fits: list[Fit], parts: dict[int, Part], left: dict[int, int], allow_used: bool,
          first: int | None = None, mix: bool = True) -> dict[int, int]:
    """{part id: pieces}, out of what is left of each. Fewer than needed if there is not enough."""
    def used(pid): return parts[pid].condition == "used"
    ok = [f for f in fits if left.get(f.part_id, 0) > 0 and (allow_used or f.part_id == first or not used(f.part_id))]
    ok.sort(key=lambda f: (f.part_id != first, used(f.part_id), f.rank, -f.spare, -left[f.part_id], f.part_id))
    if first is None or not any(f.part_id == first for f in ok):
        one = next((f for f in ok if left[f.part_id] >= need and not used(f.part_id)), None)
        if one is None and not mix:
            one = next((f for f in ok if left[f.part_id] >= need), None)
        if one:
            return {one.part_id: need}
    if not mix:
        ok = ok[:1]
    out: dict[int, int] = {}
    for f in ok:
        n = min(need, left[f.part_id])
        if n > 0:
            out[f.part_id] = n
            need -= n
    return out


# ---------- what the page says about a card ----------

def card_facts(part: Part) -> str:
    """What tells the cards of one part apart: "0.25 W · 5% · China"."""
    spec = part_spec(part)
    facts = [_limit_text(k, spec.limits[k]) for k in ("voltage", "power", "current", "tolerance") if k in spec.limits]
    return " · ".join([*facts, *filter(None, (part.mpn if part.mpn != part.name else "",
                                              part.manufacturer.name if part.manufacturer else "", part.country))])


def ratings_differ(line, parts: dict[int, Part]) -> bool:
    """The list does not say the voltage (power, current), and the cards that fit have different ones."""
    if line.how not in ("mpn", "value"):
        return False  # this very card was chosen, in KiCad or by hand
    stated = line_spec(line.value, line.footprint, line.mpn, line.refs).limits
    seen = [part_spec(parts[f.part_id]).limits for f in line.fits]
    return any(len({s.get(k) for s in seen}) > 1 for k in ("voltage", "power", "current")
               if k not in stated and any(k in s for s in seen))
