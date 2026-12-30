"""KiCad HTTP library: our parts in the KiCad symbol chooser.

KiCad does not get symbols or footprints from us, only their names in its own standard libraries
("Device:R", "Resistor_SMD:R_0805_2012Metric"). They are picked from the category and the package; what cannot
be known (the symbol of an IC, the pin order of a transistor) is set by hand in the part's fields.

Names are checked against the KiCad 9 libraries. A guess is made only where it is safe: no name is better than
a wrong one, because a wrong footprint is noticed only on the finished board.

Format: https://dev-docs.kicad.org/en/apis-and-binding/http-libraries/ (every value must be a string)."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import units
from ..i18n import LANGUAGES, _, gettext
from ..models import Category, Part
from .attributes import display_attr
from .packages import family, image_name
from .parts import part_query

# ---------- symbols ----------

# The nearest category up the tree wins, so a subcategory made by the user inherits the symbol. "" = do not guess.
SYMBOLS = {
    "resistors": "Device:R", "resistor-arrays": "",
    "pots": "Device:R_Potentiometer", "trimmers": "Device:R_Potentiometer_Trim", "encoders": "Device:RotaryEncoder",
    "capacitors": "Device:C", "caps-electrolytic": "Device:C_Polarized", "caps-tantalum": "Device:C_Polarized",
    "supercaps": "Device:C_Polarized",
    "inductors-tht": "Device:L", "inductors-smd": "Device:L",
    "diodes-rectifier": "Device:D", "diodes-signal": "Device:D", "diodes-schottky": "Device:D_Schottky",
    "zeners": "Device:D_Zener", "tvs": "Device:D_Zener",
    "leds-tht": "Device:LED", "leds-smd": "Device:LED",
    "crystals": "Device:Crystal", "fuses": "Device:Fuse",
}
FOUR_PIN_CRYSTALS = ("xtal-2016", "xtal-2520", "xtal-3225")  # pins 2 and 4 are the case


def _slugs(cat: Category) -> list[str]:
    """The category's slug and its parents', the nearest first."""
    return [cat.slug] + [c.slug for c in reversed(cat.ancestors)]


def _is(value, *words: str) -> bool:
    """Is a "choice" field set to one of the starter values, in whatever language it was created."""
    v = str(value or "").strip().lower()
    return any(v == gettext(w, code).lower() for w in words for code in LANGUAGES)


def _num(part: Part, key: str) -> float | None:
    """A numeric field. In the user's own categories it may be a text one ("10k")."""
    v = (part.attrs or {}).get(key)
    try:
        return None if v is None or isinstance(v, bool) else units.parse_value(v)
    except ValueError:
        return None


def _package(part: Part) -> str:
    return str((part.attrs or {}).get("package") or "").strip()


def auto_symbol(part: Part) -> str:
    attrs = part.attrs or {}
    slug = next((s for s in _slugs(part.category) if s in SYMBOLS), "")
    symbol = SYMBOLS.get(slug, "")
    if slug == "pots" and (_num(part, "gangs") or 1) > 1:
        return ""
    if slug == "encoders" and attrs.get("button"):
        return "Device:RotaryEncoder_Switch"
    if slug == "inductors-tht" and _is(attrs.get("type"), "Common mode"):
        return ""  # two windings, four pins
    if symbol.startswith("Device:D") and image_name(_package(part), "") == "sot-23":
        return ""  # three pins: it may be a double diode
    if slug == "tvs" and attrs.get("bidirectional"):
        return "Device:D_TVS"
    if symbol == "Device:LED" and _is(attrs.get("color"), "RGB", "Bicolor"):
        return ""
    if slug == "crystals":
        if _is(attrs.get("type"), "Oscillator", "Ceramic resonator"):
            return ""
        if image_name(_package(part), "xtal") in FOUR_PIN_CRYSTALS:
            return "Device:Crystal_GND24"
    if slug == "fuses" and _is(attrs.get("type"), "Resettable (PTC)"):
        return "Device:Polyfuse"
    return symbol


# ---------- footprints ----------

CHIP = {"0201": "0603", "0402": "1005", "0603": "1608", "0805": "2012", "1206": "3216", "1210": "3225",
        "2010": "5025", "2512": "6332"}
CHIP_LIBS = {"r": ("Resistor_SMD", "R"), "c": ("Capacitor_SMD", "C"), "l": ("Inductor_SMD", "L"), "led": ("LED_SMD", "LED")}
# KiCad has no capacitors in these sizes
NO_CHIP = {("c", "2010"), ("c", "2512")}

_THT, _SMD, _SO, _QFP = "Package_TO_SOT_THT:", "Package_TO_SOT_SMD:", "Package_SO:", "Package_QFP:"
# package (its picture name, see packages.py) → footprint. Packages that come in several sizes or with
# different thermal pads (QFN, DFN, ESOP, BGA, SOP-4, SSOP-16, TQFP-64) are left out on purpose.
FOOTPRINTS = {
    "to-92": _THT + "TO-92_Inline", "to-92s": _THT + "TO-92S",
    "to-126": _THT + "TO-126-3_Vertical", "to-220": _THT + "TO-220-3_Vertical",
    "to-220f": _THT + "TO-220F-3_Vertical", "to-220-5": _THT + "TO-220-5_Vertical",
    "to-247": _THT + "TO-247-3_Vertical", "to-247-4": _THT + "TO-247-4_Vertical", "to-3p": _THT + "TO-3P-3_Vertical",
    "to-264": _THT + "TO-264-3_Vertical", "to-3": _THT + "TO-3", "to-18": _THT + "TO-18-3", "to-39": _THT + "TO-39-3",
    "to-5": _THT + "TO-5-3", "to-8": _THT + "TO-8-3", "to-46": _THT + "TO-46-3", "to-52": _THT + "TO-52-3",
    "to-72": _THT + "TO-72-4", "to-218": _THT + "TO-218-3_Vertical", "to-226": _THT + "TO-92L_Inline",
    "to-251": _THT + "TO-251-3_Vertical", "to-262": _THT + "TO-262-3_Vertical",
    "sot-23": _SMD + "SOT-23", "sot-23-5": _SMD + "SOT-23-5", "sot-23-6": _SMD + "SOT-23-6", "sot-23-8": _SMD + "SOT-23-8",
    "tsot-23-5": _SMD + "TSOT-23-5", "tsot-23-6": _SMD + "TSOT-23-6", "sot-323": _SMD + "SOT-323_SC-70",
    "sot-353": _SMD + "SOT-353_SC-70-5", "sot-363": _SMD + "SOT-363_SC-70-6", "sot-523": _SMD + "SOT-523",
    "sot-416": _SMD + "SOT-416", "sot-723": _SMD + "SOT-723", "sot-553": _SMD + "SOT-553", "sot-563": _SMD + "SOT-563",
    "sot-346": _SMD + "SC-59", "sot-457": _SMD + "SC-74-6_1.55x2.9mm_P0.95mm",
    "sot-89": _SMD + "SOT-89-3", "sot-223": _SMD + "SOT-223-3_TabPin2",
    "dpak": _SMD + "TO-252-2", "d2pak": _SMD + "TO-263-2", "to-263-5": _SMD + "TO-263-5_TabPin3",
    **{f"dip-{n}": f"Package_DIP:DIP-{n}_W7.62mm" for n in (4, 6, 8, 14, 16, 18, 20, 24)},
    "dip-24w": "Package_DIP:DIP-24_W15.24mm", "dip-40": "Package_DIP:DIP-40_W15.24mm",
    "smdip-4": "Package_DIP:SMDIP-4_W9.53mm", "smdip-6": "Package_DIP:SMDIP-6_W9.53mm",
    "soic-8": _SO + "SOIC-8_3.9x4.9mm_P1.27mm", "soic-14": _SO + "SOIC-14_3.9x8.7mm_P1.27mm",
    "soic-16": _SO + "SOIC-16_3.9x9.9mm_P1.27mm", "soic-16w": _SO + "SOIC-16W_7.5x10.3mm_P1.27mm",
    "soic-18w": _SO + "SOIC-18W_7.5x11.6mm_P1.27mm", "soic-20": _SO + "SOIC-20W_7.5x12.8mm_P1.27mm",
    "soic-24w": _SO + "SOIC-24W_7.5x15.4mm_P1.27mm", "soic-28w": _SO + "SOIC-28W_7.5x17.9mm_P1.27mm",
    "ssop-20": _SO + "SSOP-20_5.3x7.2mm_P0.65mm",
    "ssop-28": _SO + "SSOP-28_5.3x10.2mm_P0.65mm",
    "tssop-8": _SO + "TSSOP-8_4.4x3mm_P0.65mm", "tssop-14": _SO + "TSSOP-14_4.4x5mm_P0.65mm",
    "tssop-16": _SO + "TSSOP-16_4.4x5mm_P0.65mm", "tssop-20": _SO + "TSSOP-20_4.4x6.5mm_P0.65mm",
    "tssop-24": _SO + "TSSOP-24_4.4x7.8mm_P0.65mm", "tssop-28": _SO + "TSSOP-28_4.4x9.7mm_P0.65mm",
    "msop-8": _SO + "MSOP-8_3x3mm_P0.65mm", "msop-10": _SO + "MSOP-10_3x3mm_P0.5mm",
    "lqfp-32": _QFP + "LQFP-32_7x7mm_P0.8mm", "lqfp-44": _QFP + "LQFP-44_10x10mm_P0.8mm",
    "lqfp-48": _QFP + "LQFP-48_7x7mm_P0.5mm", "lqfp-64": _QFP + "LQFP-64_10x10mm_P0.5mm",
    "lqfp-100": _QFP + "LQFP-100_14x14mm_P0.5mm", "lqfp-144": _QFP + "LQFP-144_20x20mm_P0.5mm",
    "tqfp-32": _QFP + "TQFP-32_7x7mm_P0.8mm", "tqfp-44": _QFP + "TQFP-44_10x10mm_P0.8mm",
    "tqfp-48": _QFP + "TQFP-48_7x7mm_P0.5mm",
    "tqfp-100": _QFP + "TQFP-100_14x14mm_P0.5mm",
    "plcc-28": "Package_LCC:PLCC-28", "plcc-44": "Package_LCC:PLCC-44",
}
DIODES = {
    "to-220": _THT + "TO-220-2_Vertical", "sot-23": _SMD + "SOT-23",
    "do-35": "Diode_THT:D_DO-35_SOD27_P7.62mm_Horizontal", "do-41": "Diode_THT:D_DO-41_SOD81_P10.16mm_Horizontal",
    "do-201": "Diode_THT:D_DO-201_P15.24mm_Horizontal", "minimelf": "Diode_SMD:D_MiniMELF",
    "sod-123": "Diode_SMD:D_SOD-123", "sod-323": "Diode_SMD:D_SOD-323",
    "sma": "Diode_SMD:D_SMA", "smb": "Diode_SMD:D_SMB", "smc": "Diode_SMD:D_SMC",
}
TANTALUM = {
    "tant-a": "Capacitor_Tantalum_SMD:CP_EIA-3216-18_Kemet-A", "tant-b": "Capacitor_Tantalum_SMD:CP_EIA-3528-21_Kemet-B",
    "tant-c": "Capacitor_Tantalum_SMD:CP_EIA-6032-28_Kemet-C", "tant-d": "Capacitor_Tantalum_SMD:CP_EIA-7343-31_Kemet-D",
    "tant-e": "Capacitor_Tantalum_SMD:CP_EIA-7343-43_Kemet-X",
}
CRYSTALS = {
    "hc49u": "Crystal:Crystal_HC49-U_Vertical", "hc49s": "Crystal:Crystal_HC49-4H_Vertical",
    "xtal-2x6": "Crystal:Crystal_C26-LF_D2.1mm_L6.5mm_Vertical", "xtal-3x8": "Crystal:Crystal_C38-LF_D3.0mm_L8.0mm_Vertical",
    "xtal-2016": "Crystal:Crystal_SMD_2016-4Pin_2.0x1.6mm", "xtal-2520": "Crystal:Crystal_SMD_2520-4Pin_2.5x2.0mm",
    "xtal-3215": "Crystal:Crystal_SMD_3215-2Pin_3.2x1.5mm", "xtal-3225": "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
}
# through-hole parts: the size follows from the power or the diameter
AXIAL = {0.125: "DIN0204_L3.6mm_D1.6mm_P7.62mm", 0.25: "DIN0207_L6.3mm_D2.5mm_P10.16mm",
         0.5: "DIN0309_L9.0mm_D3.2mm_P12.70mm", 1: "DIN0411_L9.9mm_D3.6mm_P15.24mm", 2: "DIN0414_L11.9mm_D4.5mm_P15.24mm"}
RADIAL = {4: "D4.0mm_P1.50mm", 5: "D5.0mm_P2.00mm", 6.3: "D6.3mm_P2.50mm", 8: "D8.0mm_P3.50mm", 10: "D10.0mm_P5.00mm",
          12.5: "D12.5mm_P5.00mm", 13: "D13.0mm_P5.00mm", 16: "D16.0mm_P7.50mm", 18: "D18.0mm_P7.50mm"}
LED_ROUND = {3: "LED_D3.0mm", 5: "LED_D5.0mm", 8: "LED_D8.0mm", 10: "LED_D10.0mm"}


def _first_number(value) -> float | None:
    """The diameter in a size: "6,3×11 mm" → 6.3."""
    m = re.match(r"\D{0,3}(\d+(?:[.,]\d+)?)", str(value or "").strip())
    return float(m[1].replace(",", ".")) if m else None


def auto_footprint(part: Part) -> str:
    attrs, slugs = part.attrs or {}, _slugs(part.category)
    if "resistor-arrays" in slugs or "bridges" in slugs:
        return ""
    if "leds" in slugs and not auto_symbol(part):
        return ""  # RGB: more pins than the usual two
    if "crystals" in slugs and _is(attrs.get("type"), "Oscillator", "Ceramic resonator"):
        return ""
    if "resistors-tht" in slugs:
        size = AXIAL.get(_num(part, "power"))
        return f"Resistor_THT:R_Axial_{size}_Horizontal" if size else ""
    if "caps-electrolytic" in slugs:
        size = None if _is(attrs.get("mount"), "SMD") else RADIAL.get(_first_number(attrs.get("size")))
        return f"Capacitor_THT:CP_Radial_{size}" if size else ""
    if "leds-tht" in slugs:
        size = LED_ROUND.get(_first_number(attrs.get("size")))
        return f"LED_THT:{size}" if size else ""
    package, fam = _package(part), family(part.category)
    if fam in CHIP_LIBS:  # only chips: "2520" is also a crystal, and an inductor must not get its footprint
        if package not in CHIP or (fam, package) in NO_CHIP:
            return ""
        lib, prefix = CHIP_LIBS[fam]
        return f"{lib}:{prefix}_{package}_{CHIP[package]}Metric"
    name = image_name(package, fam) or ""
    if name == "dip-28":  # narrow for microcontrollers (ATmega328P), wide for memory (28C256)
        return "Package_DIP:DIP-28_W7.62mm" if "mcu" in slugs else ""
    if name == "soic-8" and "memory" in slugs:
        return ""  # 25-series flash is often in the wide body
    if name in ("to-5", "to-8", "to-72") and not {"transistors", "linear-regs"} & set(slugs):
        return ""  # three or four leads in a transistor, up to twelve in an op amp
    # a diode in a transistor package (DPAK) has its two pins on other pads than the symbol
    table = {"tant": TANTALUM, "xtal": CRYSTALS}.get(fam) or (DIODES if "diodes" in slugs else FOOTPRINTS)
    return table.get(name, "")


def known_footprints(db: Session) -> list[tuple[str, int]]:
    """Footprints to choose from in the part form: those already set in your parts (with how many use each),
    then every one EPManager picks by itself (all checked against KiCad 10). [(name, parts using it)]"""
    used: dict[str, int] = {}
    for name in db.scalars(select(Part.kicad_footprint).where(Part.kicad_footprint != "")):
        used[name] = used.get(name, 0) + 1
    auto = {*FOOTPRINTS.values(), *DIODES.values(), *TANTALUM.values(), *CRYSTALS.values(),
            "Package_DIP:DIP-28_W7.62mm",
            *(f"Resistor_THT:R_Axial_{s}_Horizontal" for s in AXIAL.values()),
            *(f"Capacitor_THT:CP_Radial_{s}" for s in RADIAL.values()),
            *(f"LED_THT:{s}" for s in LED_ROUND.values()),
            *(f"{lib}:{prefix}_{size}_{metric}Metric" for fam, (lib, prefix) in CHIP_LIBS.items()
              for size, metric in CHIP.items() if (fam, size) not in NO_CHIP)}
    return sorted(used.items(), key=lambda x: (-x[1], x[0])) + [(n, 0) for n in sorted(auto - used.keys())]


def known_symbols(db: Session) -> list[tuple[str, int]]:
    """Symbols to choose from: those already set in your parts, then the ones EPManager uses by itself."""
    used: dict[str, int] = {}
    for name in db.scalars(select(Part.kicad_symbol).where(Part.kicad_symbol != "")):
        used[name] = used.get(name, 0) + 1
    auto = {s for s in SYMBOLS.values() if s} | {"Device:Polyfuse", "Device:Crystal_GND24"}
    return sorted(used.items(), key=lambda x: (-x[1], x[0])) + [(n, 0) for n in sorted(auto - used.keys())]


def symbol_of(part: Part) -> str:
    return part.kicad_symbol or auto_symbol(part)


def footprint_of(part: Part) -> str:
    return part.kicad_footprint or auto_footprint(part)


# ---------- what KiCad sees ----------

def value_of(part: Part) -> str:
    """The Value field in the schematic: 10k, 4.7u, 16MHz; for other parts, the marking or the name."""
    slugs = _slugs(part.category)
    if "crystals" in slugs and (f := _num(part, "frequency")):
        return units.schematic_value(f) + "Hz"
    if {"resistors", "potentiometers"} & set(slugs) and (r := _num(part, "resistance")) is not None:
        return f"{r:g}" if r < 1 else units.schematic_value(r)  # 0.1, not "100m"
    if "capacitors" in slugs and (c := _num(part, "capacitance")):
        if c >= 0.1:
            return f"{c:g}F"  # supercapacitors
        return f"{c * 1e6:.6g}u" if c >= 1e-3 else units.schematic_value(c)  # 4700u, not "4.7m"
    if "inductors" in slugs and (ind := _num(part, "inductance")):
        return units.schematic_value(ind)
    return part.mpn or part.name


def _specs(part: Part, lang: str) -> list[str]:
    """Specifications in brief, and the spellings of the value people search for that the name lacks (10k, 4k7)."""
    out = [_("used", lang)] if part.condition == "used" else []
    for a in part.category.fields:
        v = (part.attrs or {}).get(a.key)
        if v is None or v == "" or v is False or not (a.in_list or a.key == "package"):
            continue
        if a.kind == "bool":
            out.append(a.name)
        elif a.kind == "number" and _num(part, a.key) is not None:
            text = units.format_value(_num(part, a.key), a.unit, lang)
            out.append(text if a.unit else f"{a.name}: {text}")
        else:
            out.append(display_attr(a, v))
    value = value_of(part)
    words = [part.mpn, value]
    if re.fullmatch(r"\d+\.\d+[pnukMG]", value):
        words.append(value[:-1].replace(".", value[-1]))
    have = part.name.lower()
    out.extend(w for w in dict.fromkeys(words) if w and w.lower() not in have)
    return out


def names(db: Session) -> dict[int, str]:
    """{part id: its name in KiCad}. KiCad finds a part by name in the whole library, so names must be unique:
    the oldest part keeps its name, the others get "#id". Characters that KiCad forbids become "_"."""
    out, used = {}, set()
    for part_id, name in db.execute(select(Part.id, Part.name).order_by(Part.id)):
        clean = re.sub(r'[\x00-\x1f:/\\<>"{}]', "_", name).strip() or f"#{part_id}"
        while clean in used:
            clean = f"{clean} #{part_id}"
        used.add(clean)
        out[part_id] = clean
    return out


def list_categories(db: Session) -> list[dict]:
    """Categories that hold parts."""
    cats = db.scalars(select(Category).where(Category.id.in_(select(Part.category_id))))
    return [{"id": str(c.id), "name": c.path, "description": c.description or ""} for c in sorted(cats, key=lambda c: c.path)]


def _entry(part: Part, name: str, description: str, base: str) -> dict:
    """A part in the KiCad format."""
    sheet = next((a for a in part.attachments if a.kind == "datasheet"), None)
    hidden = {
        "footprint": footprint_of(part),
        "datasheet": f"{base}/media/{sheet.path}" if sheet else "",
        "description": description,  # KiCad 8 reads it only from here
        "MPN": part.mpn,
        "Manufacturer": part.manufacturer.name if part.manufacturer else "",
        "EPManager": f"{base}/p/{part.id}",
    }
    return {
        "id": str(part.id),
        "name": name,
        "symbolIdStr": symbol_of(part),
        "description": description,
        "exclude_from_bom": "False", "exclude_from_board": "False", "exclude_from_sim": "False",
        "fields": {"value": {"value": value_of(part), "visible": "True"},
                   **{k: {"value": v, "visible": "False"} for k, v in hidden.items() if v}},
    }


def list_parts(db: Session, category_id: int, base: str, lang: str) -> list[dict]:
    """The rows of the chooser. KiCad shows and searches their name and description, so the description has
    everything needed to choose: whether there are any, the place and the specifications.

    KiCad 10 copies this description into the schematic, where it stays: so it says only "in stock" or
    "out of stock", which rarely changes, never the count. The count is on the part's page (the EPManager field).

    KiCad 8 and 9 take only that from here and ask for part_detail() when a part is selected. KiCad 10 takes
    the whole part from here; if a row had no fields, it would ask for every part and lose this description."""
    known, out = names(db), []
    stmt = part_query().options(selectinload(Part.attachments)).where(Part.category_id == category_id).order_by(Part.name)
    for p in db.scalars(stmt):
        stock = _("in stock", lang) if p.quantity > 0 else _("out of stock", lang)
        bits = [stock, p.location.path if p.location else "", *_specs(p, lang)]
        if not symbol_of(p):
            bits.append(_("no KiCad symbol set", lang))
        out.append(_entry(p, known[p.id], " · ".join(b for b in bits if b), base))
    return out


def part_detail(db: Session, part: Part, base: str, lang: str) -> dict:
    """A selected part (KiCad 8 and 9). Without the stock and the place: the description is saved in the
    project, where they would become outdated."""
    return _entry(part, names(db)[part.id], " · ".join(_specs(part, lang)), base)


def library_file(base: str, lang: str) -> dict:
    """epmanager.kicad_httplib: the file that is added to KiCad. KiCad appends "v1/" to root_url itself."""
    return {
        "meta": {"version": 1.0},
        "name": "EPManager",
        "description": _("Parts in stock", lang),
        "source": {
            "type": "REST_API",
            "api_version": "v1",
            "root_url": f"{base}/api/kicad/{lang}",
            "token": "not-needed",  # reading is open; KiCad always sends some token
            "timeout_parts_seconds": 30,
            "timeout_categories_seconds": 60,  # how long KiCad may show an old quantity
        },
    }
