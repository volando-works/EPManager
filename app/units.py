"""Smart values: '4k7' -> 4700, '100n' -> 1e-7, '1/4' -> 0.25, and back to '4.7 kΩ' (or the same in Ukrainian).

Units are stored as international symbols (Ω, F, H, V, A, W, Hz, mm) and shown in the interface
language. Input may use Latin or Cyrillic prefixes and units: 4k7, 4,7k, 10 kOhm, 100nF, and their Ukrainian spellings.
"""
import math
import re
from decimal import Decimal

from .i18n import get_lang

# Prefixes. Case matters: m is milli, M is mega (the Cyrillic letters likewise).
PREFIXES = {
    "p": 1e-12, "п": 1e-12,
    "n": 1e-9, "н": 1e-9,
    "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "мк": 1e-6,
    "m": 1e-3, "м": 1e-3,
    "R": 1.0, "r": 1.0, "Е": 1.0,  # 4R7 = 4.7 Ω
    "k": 1e3, "K": 1e3, "к": 1e3, "К": 1e3,
    "M": 1e6, "М": 1e6,
    "G": 1e9, "Г": 1e9,
}

# Unit symbols dropped while parsing (longer ones first).
UNIT_SUFFIXES = sorted(
    ["ohms", "ohm", "ом", "om", "Ω", "Ω", "ω", "вт", "w", "f", "ф", "v", "в", "a", "а",
     "hz", "гц", "гн", "h", "%", "°c", "°", "c", "s", "с"],
    key=len, reverse=True,
)

# Display prefixes; the key is the ASCII prefix that is also used in form inputs (4.7k, 2.2u).
DISPLAY_PREFIXES = [
    (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""),
    (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p"),
]
PREFIX_LABELS = {
    "en": {"u": "µ"},
    "es": {"u": "µ"},
    "de": {"u": "µ"},
    "fr": {"u": "µ"},
    "pt": {"u": "µ"},
    "pl": {"u": "µ"},
    "cs": {"u": "µ"},
    "tr": {"u": "µ"},
    "uk": {"G": "Г", "M": "М", "k": "к", "m": "м", "u": "мк", "n": "н", "p": "п"},
}

# Stored unit symbol -> how Ukrainian writes it. Older versions stored the Ukrainian symbols,
# so they are also accepted as input (see canonical_unit) and migrated on start (see seed.py).
UNIT_LABELS = {
    "uk": {"Ω": "Ом", "F": "Ф", "H": "Гн", "V": "В", "A": "А", "W": "Вт", "Hz": "Гц", "mm": "мм", "pcs": "шт"},
}
LEGACY_UNITS = {uk: unit for unit, uk in UNIT_LABELS["uk"].items()}
LEGACY_UNITS.update({"Ω": "Ω", "ohm": "Ω", "Ohm": "Ω"})
COMMON_UNITS = ["Ω", "F", "H", "V", "A", "W", "Hz", "%", "mm", "°C"]

# Units shown without prefixes (0.25 W, not 250 mW).
NO_PREFIX_UNITS = {"W", "%", "°C", "pcs", "pin", "mm", ""}

_PFX = "мк|[pпnнuµμmмRrЕkKкКMМGГ]"
_NUM = r"\d+(?:\.\d+)?|\.\d+"
RE_PLAIN = re.compile(rf"^(?P<num>{_NUM})(?:e(?P<exp>[+-]?\d{{1,2}}))?(?P<pfx>{_PFX})?(?P<frac>\d+)?$")
RE_LEADING = re.compile(rf"^(?P<pfx>{_PFX})(?P<frac>\d+)$")
RE_FRACTION = re.compile(rf"^(?P<a>\d+)/(?P<b>\d+)(?P<pfx>{_PFX})?$")


def canonical_unit(unit: str | None) -> str:
    """'Ohm' -> 'Ω', 'hz' -> 'Hz' (Ukrainian names too); unknown units are kept as typed."""
    unit = (unit or "").strip()
    return LEGACY_UNITS.get(unit, unit)


def unit_label(unit: str | None, lang: str | None = None) -> str:
    """How a stored unit is written in the interface language: 'Ω' -> its Ukrainian name in Ukrainian."""
    unit = unit or ""
    return UNIT_LABELS.get(lang or get_lang(), {}).get(unit, unit)


def prefix_label(prefix: str, lang: str | None = None) -> str:
    return PREFIX_LABELS.get(lang or get_lang(), {}).get(prefix, prefix)


def _strip_unit(s: str) -> str:
    low = s.lower()
    for u in UNIT_SUFFIXES:
        if low.endswith(u) and len(s) > len(u):
            # the Ukrainian micro prefix before farads: keep the prefix; never strip down to an empty string
            return s[: -len(u)]
    return s


def _strip_own_unit(raw, unit: str):
    """"5 mm" in a field in mm → "5"; "2 pcs", "2000 mAh". The usual electric units are handled by _parse."""
    if not isinstance(raw, str) or not unit or unit.lower() in UNIT_SUFFIXES:
        return raw
    text = raw.strip()
    for u in (unit, *(labels[unit] for labels in UNIT_LABELS.values() if unit in labels)):
        if text.lower().endswith(u.lower()) and re.search(r"\d\s*$", text[: -len(u)]):
            return text[: -len(u)]
    return raw


def parse_value(raw, unit: str = "") -> float:
    """Parses a value; unit: the field's own one. Raises ValueError if it cannot (1/0 and endless numbers too)."""
    try:
        v = _parse(_strip_own_unit(raw, unit))
    except (ZeroDivisionError, OverflowError):
        v = math.inf
    if not math.isfinite(v):
        raise ValueError(f"cannot parse value: {raw!r}")
    return v


def _parse(raw) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    s = str(raw).strip().replace(",", ".").replace(" ", "").replace(" ", "")
    if not s:
        raise ValueError("empty value")
    sign = 1.0
    if s[0] in "+-":
        sign = -1.0 if s[0] == "-" else 1.0
        s = s[1:]
    for _attempt in range(2):  # 'kOhm' -> 'k'; 'mA' -> 'm'
        stripped = _strip_unit(s)
        if stripped == s:
            break
        s = stripped
    m = RE_FRACTION.match(s)
    if m:
        v = int(m["a"]) / int(m["b"])
        return sign * v * PREFIXES.get(m["pfx"] or "", 1.0)
    m = RE_LEADING.match(s)
    if m:
        return sign * float("0." + m["frac"]) * PREFIXES[m["pfx"]]
    m = RE_PLAIN.match(s)
    if m:
        num = m["num"]
        if m["frac"]:
            if not m["pfx"] or "." in num:
                raise ValueError(f"cannot parse value: {raw!r}")
            num = f"{num}.{m['frac']}"
        v = float(num)
        if m["exp"]:
            v *= 10 ** int(m["exp"])
        return sign * v * PREFIXES.get(m["pfx"] or "", 1.0)
    raise ValueError(f"cannot parse value: {raw!r}")


def _fmt_num(x: float) -> str:
    s = f"{x:.6g}" if abs(x) >= 1 else f"{x:.4g}"  # 11.0592 MHz in full, but 1/3 W is 0.3333
    if "e" in s:
        s = f"{x:f}".rstrip("0").rstrip(".")
    return s


def _exact_num(x: float) -> str:
    """For a form: nothing is rounded off, or saving the form would change the value."""
    text = format(Decimal(f"{x:.12g}"), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _split(v: float) -> tuple[float, str]:
    """4700 -> (4.7, 'k'): the number and its ASCII prefix."""
    if v == 0:
        return 0.0, ""
    a = abs(v)
    for mult, pfx in DISPLAY_PREFIXES:
        if a >= mult * 0.9999:
            return v / mult, pfx
    return v / 1e-12, "p"


def format_value(v, unit: str = "", lang: str | None = None) -> str:
    """4700, 'Ω' -> '4.7 kΩ' (English) or the same in Ukrainian."""
    if v is None or v == "":
        return ""
    v = float(v)
    unit = unit or ""
    label = unit_label(unit, lang)
    if unit in NO_PREFIX_UNITS or label in NO_PREFIX_UNITS:
        return f"{_fmt_num(v)} {label}".strip()
    m, pfx = _split(v)
    return f"{_fmt_num(m)} {prefix_label(pfx, lang)}{label}".strip()


def input_value(v, unit: str = "") -> str:
    """The value as typed into a form: 4700 -> '4.7k', 0.25 W -> '0.25'."""
    v = float(v)
    if (unit or "") in NO_PREFIX_UNITS:
        return _exact_num(v)
    m, pfx = _split(v)
    return _exact_num(m) + pfx


def schematic_value(v) -> str:
    """The value as written on a schematic: 4700 -> '4.7k', 32768 -> '32.768k' (more digits than on the site)."""
    m, pfx = _split(float(v))
    return f"{m:.6g}{pfx}"


def canon(v: float) -> str:
    """Canonical number for search: the same for 4k7, 4.7k and 4700."""
    return f"{float(v):.6g}"


def search_variants(v: float, unit: str = "") -> list[str]:
    """Every way of writing a value that should find it, in Latin and Cyrillic."""
    v = float(v)
    out = {f"v:{canon(v)}", _fmt_num(v)}
    m, pfx = _split(v)
    if pfx:
        mn = _fmt_num(m)
        for lang in ("en", "uk"):
            p, u = prefix_label(pfx, lang), unit_label(unit, lang)
            out |= {mn + p, mn + p + u, f"{mn} {p}{u}"}
        out.add(mn + pfx)
        if "." in mn:  # 4.7k -> 4k7 (with a Cyrillic k in Ukrainian)
            a, b = mn.split(".")
            out |= {a + pfx + b, a + prefix_label(pfx, "uk") + b}
    elif unit == "Ω" and v < 1000:  # 4.7 Ω -> 4R7
        mn = _fmt_num(v)
        out.add(mn.replace(".", "r") if "." in mn else mn + "r")
    if unit in ("Ω", "F") and v > 0:
        base = v if unit == "Ω" else v * 1e12  # capacitors: in picofarads
        code = smd_code(base)
        if code:
            out.add(code)
    if unit:
        out |= {format_value(v, unit, "en"), format_value(v, unit, "uk")}
    return [x.lower() for x in out if x]


def smd_code(v: float) -> str | None:
    """Three-digit code: 4700 -> '472', 100000 pF -> '104'."""
    if v < 10 or v >= 1e10:
        return None
    exp = int(math.floor(math.log10(v))) - 1
    sig = v / 10**exp
    if abs(sig - round(sig)) > 1e-6:
        return None
    return f"{int(round(sig)):02d}{exp}"
