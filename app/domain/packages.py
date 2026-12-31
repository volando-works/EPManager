"""Part packages: a picture for the value of the "Package" field and the catalog for the picker.

Pictures are renders of 3D models from the KiCad library (CC-BY-SA 4.0), in static/packages/<folder>/
(to redraw or add one: tools/render_packages.py; folders are by part type, picture names are unique).
The same "0805" looks different for resistors, capacitors, LEDs and inductors, so for chips the
picture depends on the category ("family")."""
import re

from ..config import BASE_DIR
from ..i18n import LANGUAGES, N_, _, gettext, ngettext
from ..models import Category

IMG_DIR = BASE_DIR / "static" / "packages"
# picture name → path inside static/packages (pictures are sorted into folders)
AVAILABLE = {p.stem: p.relative_to(IMG_DIR).as_posix() for p in sorted(IMG_DIR.rglob("*.png"))} if IMG_DIR.exists() else {}

# value in the field (no case, spaces, hyphens) → picture
ALIASES = {
    "to92": "to-92", "to126": "to-126", "to220": "to-220", "to220f": "to-220f", "to247": "to-247", "to3p": "to-3p",
    "sot23": "sot-23", "sot235": "sot-23-5", "sot236": "sot-23-6", "sot89": "sot-89", "sot223": "sot-223",
    "to3": "to-3", "to18": "to-18", "to39": "to-39", "to251": "to-251", "ipak": "to-251", "to262": "to-262",
    "i2pak": "to-262", "to264": "to-264", "to2474": "to-247-4", "sot323": "sot-323", "sc70": "sot-323",
    "sot363": "sot-363", "sc88": "sot-363", "sc706": "sot-363", "sot523": "sot-523", "sc75": "sot-416", "sc75a": "sot-416",
    "sot353": "sot-353", "sc705": "sot-353", "esop8": "esop-8", "soic8ep": "esop-8", "soic8pad": "esop-8",
    "dip24w": "dip-24w", "dip24wide": "dip-24w", "sip9": "sip-9", "dfn8": "dfn-8", "bga": "bga",
    "dpak": "dpak", "to252": "dpak", "d2pak": "d2pak", "to263": "d2pak", "dfn": "pqfn", "dfnpowerpak": "pqfn",
    "powerpak": "pqfn", "pqfn": "pqfn",
    "so8": "soic-8", "soic8": "soic-8", "soic14": "soic-14", "soic16": "soic-16", "soic20": "soic-20",
    "tssop": "tssop", "msop": "msop", "qfn": "qfn", "qfplqfp": "lqfp", "lqfp": "lqfp", "qfp": "lqfp",
    **{f"dip{n}": f"dip-{n}" for n in (8, 14, 16, 18, 20, 28, 40)},
    "do35": "do-35", "do41": "do-41", "do201": "do-201", "sod123": "sod-123", "sod323": "sod-323",
    "sod80": "minimelf", "minimelf": "minimelf", "sma": "sma", "smb": "smb", "smc": "smc",
    "db": "bridge-dip4", "mb": "bridge-mb", "mbs": "bridge-mb", "kbp": "bridge-kbp",
    "kbu": "bridge-kbu", "gbu": "bridge-gbu", "kbpc": "bridge-kbpc",
    "hc49u": "hc49u", "hc49s": "hc49s", "dip814": "osc-dip",
    "dip4smd": "smdip-4", "smd4": "smdip-4", "smdip4": "smdip-4", "dip6smd": "smdip-6", "smd6": "smdip-6",
    "smdip6": "smdip-6", "so4": "sop-4", "so6": "sop-6", "tsot235": "tsot-23-5", "tsot236": "tsot-23-6",
    "cd32": "l-cd", "cd43": "l-cd", "cd54": "l-cd", "cd": "l-cd",
    "cylinder26": "xtal-2x6", "cylinder38": "xtal-3x8",
    "to226aa": "to-92", "to226ae": "to-226", "to92l": "to-226",
    # ROHM's names, some with their JEITA or JEDEC twins
    "vmt3": "sot-723", "emt3": "sot-416", "emt5": "sot-553", "emt6": "sot-563", "umt3": "sot-323", "umt5": "sot-353",
    "sc88a": "sot-353", "umt6": "sot-363", "smt3": "sot-346", "sc59": "sot-346", "smt5": "sot-23-5", "sc74a": "sot-23-5",
    "smt6": "sot-457", "sc74": "sot-457", "tsmt3": "sot-346", "tsmt5": "tsot-23-5", "tsmt6": "tsot-23-6", "sst3": "sot-23",
    "mpt3": "sot-89", "sc62": "sot-89", "cpt3": "dpak", "sc63": "dpak", "sot428": "dpak", "lpts": "d2pak", "sop8": "soic-8",
    "to220fn": "to-220f", "to220fm": "to-220f", "spt": "to-92s", "sc72": "to-92s",
    "2x6": "xtal-2x6", "3x8": "xtal-3x8",
}

# the picker's catalog: group → values (as written in the field); words are translated on display
CATALOG = [
    (N_("SMD chips"), ["0201", "0402", "0603", "0805", "1206", "1210", "2010", "2512"]),
    (N_("Transistors and regulators"), ["TO-92", "TO-92S", "TO-18", "TO-39", "TO-126", "TO-220", "TO-220F", "IPAK (TO-251)",
                                     "I2PAK (TO-262)", "TO-247", "TO-247-4", "TO-3P", "TO-264", "TO-3", "SOT-23",
                                     "SOT-323 (SC-70)", "SOT-523", "SOT-416 (SC-75)", "SOT-723", "SOT-553", "SOT-563",
                                     "SOT-346 (SC-59)", "SOT-457 (SC-74)", "SOT-89",
                                     "SOT-223", "DPAK (TO-252)", "D2PAK (TO-263)", "DFN/PowerPAK"]),
    (N_("Transistors: old and rare packages"), ["TO-5", "TO-8", "TO-36", "TO-46", "TO-52", "TO-66", "TO-72", "TO-202", "TO-218",
                                                "TO-226", "TO-254", "TO-257", "TO-258", "TO-259", "TO-267", "KT-13",
                                                "TUMT3", "TUMT5", "TUMT6", "PSOP8S", "ATV"]),
    (N_("ICs: through-hole"), ["DIP-4", "DIP-6", "DIP-8", "DIP-14", "DIP-16", "DIP-18", "DIP-20", "DIP-24", "DIP-24W", "DIP-28", "DIP-40",
                             "SIP-9", "TO-220-5"]),
    (N_("ICs: SOIC, SSOP, TSSOP"), ["SOIC-8", "ESOP-8", "SOIC-14", "SOIC-16", "SOIC-20", "SOIC-16W", "SOIC-18W", "SOIC-24W", "SOIC-28W",
                                       "SSOP-16", "SSOP-20", "SSOP-28", "TSSOP-8", "TSSOP-14", "TSSOP-16", "TSSOP-20",
                                       "TSSOP-24", "TSSOP-28"]),
    (N_("ICs: small SMD"), ["MSOP-8", "MSOP-10", "SOT-23-5", "SOT-23-6", "SOT-23-8", "TSOT-23-5", "TSOT-23-6", "SOT-353 (SC-70-5)",
                                "SOT-363 (SC-88)", "DFN-8", "TO-263-5"]),
    (N_("ICs: QFN, QFP, BGA"), ["QFN-16", "QFN-20", "QFN-24", "QFN-28", "QFN-32", "QFN-40", "QFN-48", "QFN-56", "QFN-64",
                                   "LQFP-32", "LQFP-44", "LQFP-48", "LQFP-64", "LQFP-100", "LQFP-144", "TQFP-32",
                                   "TQFP-44", "TQFP-48", "TQFP-64", "TQFP-100", "PLCC-28", "PLCC-44", "BGA"]),
    (N_("Optocouplers"), ["DIP-4 SMD", "SOP-4", "DIP-6 SMD", "SOP-6"]),
    (N_("Diodes"), ["DO-35", "DO-41", "DO-201", "SOD-123", "SOD-323", "SOD-80 (MiniMELF)", "SMA", "SMB", "SMC"]),
    (N_("Bridge rectifiers"), ["DB (DIP-4)", "MB (SMD)", "KBP", "KBU", "GBU", "KBPC (square)"]),
    (N_("SMD inductors"), ["CD32", "CD43", "CD54", "4018", "6045", "1260 (12×12)"]),
    (N_("Crystals"), ["HC-49/U", "HC-49/S", "Cylinder 2×6", "Cylinder 3×8", "2016", "2520", "3215", "3225", "5032", "7050", "DIP-8/14"]),
]

# short captions under a tile (translated on display)
CHIP_MM = {"0201": "0.6×0.3", "0402": "1.0×0.5", "0603": "1.6×0.8", "0805": "2.0×1.25", "1206": "3.2×1.6",
           "1210": "3.2×2.5", "2010": "5.0×2.5", "2512": "6.4×3.2"}
NOTES = {
    "to-92": N_("3 pins · through-hole"), "to-92s": N_("3 pins · through-hole"),
    "to-126": N_("3 pins · through-hole"), "to-220": N_("3 pins · with tab"),
    "to-220f": N_("insulated"), "to-247": N_("high power"), "to-3p": N_("high power"), "sot-23": N_("3 pins · SMD"),
    "sot-23-5": N_("5 pins · SMD"), "sot-23-6": N_("6 pins · SMD"), "sot-89": N_("3 pins · SMD"), "sot-223": N_("4 pins · SMD"),
    "to-3": N_("metal · high power"), "to-18": N_("metal · small"), "to-39": N_("metal"), "to-251": N_("through-hole DPAK"),
    "to-262": N_("through-hole D2PAK"), "to-264": N_("very high power"), "to-247-4": N_("4 pins"), "sot-323": N_("3 pins · small"),
    "sot-363": N_("6 pins · small"), "sot-523": N_("3 pins · small"),
    "sot-416": N_("3 pins · small"), "sot-723": N_("3 pins · smallest"), "sot-553": N_("5 pins · SMD"), "sot-563": N_("6 pins · small"),
    "sot-346": N_("3 pins · SMD"), "sot-457": N_("6 pins · SMD"), "tumt3": N_("3 pins · SMD"), "tumt5": N_("5 pins · SMD"),
    "tumt6": N_("6 pins · SMD"), "psop8s": N_("8 pins · SMD"), "atv": N_("3 pins · through-hole"),
    "to-5": N_("metal"), "to-8": N_("metal"), "to-36": N_("metal · high power"), "to-46": N_("metal · small"),
    "to-52": N_("metal · small"), "to-66": N_("metal · high power"), "to-72": N_("4 pins"), "to-202": N_("3 pins · with tab"),
    "to-218": N_("high power"), "to-226": N_("3 pins · through-hole"), "to-254": N_("metal · high power"),
    "to-257": N_("metal · high power"), "to-258": N_("metal · high power"), "to-259": N_("metal · high power"),
    "to-267": N_("metal · high power"), "kt-13": "КТ-13 · КТ315, КТ361",
    "dpak": N_("SMD · high power"), "d2pak": N_("SMD · high power"), "pqfn": N_("SMD · leadless"), "soic-8": N_("8 pins · SMD"),
    "tssop": N_("thin SMD"), "msop": N_("miniature SMD"), "qfn": N_("leadless"), "lqfp": N_("4 sides"),
    "do-35": N_("glass"), "do-41": "1 A", "do-201": "3 A", "minimelf": N_("SMD cylinder"), "osc-dip": N_("oscillator"),
    "hc49u": N_("tall"), "hc49s": N_("low"),
    "smdip-4": N_("4 pins · SMD"), "smdip-6": N_("6 pins · SMD"), "sop-4": N_("4 pins · SMD"), "sop-6": N_("6 pins · SMD"),
    "tsot-23-5": N_("5 pins · thin"), "tsot-23-6": N_("6 pins · thin"),
    "l-cd": N_("open coil"), "l-4018": N_("4×4 mm · shielded"), "l-6045": N_("6×6 mm · shielded"),
    "l-1260": N_("12×12 mm · shielded"), "xtal-2x6": N_("32.768 kHz"), "xtal-3x8": N_("32.768 kHz"),
    "xtal-2016": N_("2.0×1.6 mm"), "xtal-2520": N_("2.5×2.0 mm"),
}


_LOOKALIKES = str.maketrans("авекмнорстухі", "abekmhopctyxi")  # "ТО-92" typed on a Cyrillic keyboard; the same in app.js


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9а-яіїє]", "", (s or "").lower()).translate(_LOOKALIKES)


# values that are words are stored in the language the categories were created in: "Zylinder 2×6"
for _lang in LANGUAGES:
    for _word, _name in (("Cylinder 2×6", "xtal-2x6"), ("Cylinder 3×8", "xtal-3x8")):
        ALIASES.setdefault(_norm(gettext(_word, _lang)), _name)
_THROUGH_HOLE = {"tht"} | {_norm(gettext("Through-hole", _lang)) for _lang in LANGUAGES}

# every picture is also found by its own name: "TSSOP-16", "tssop16" → tssop-16
for _name in AVAILABLE:
    ALIASES.setdefault(_norm(_name), _name)


def _pins(n: int) -> str:
    return ngettext("{n} pin", "{n} pins", n)


def family(cat: Category | None) -> str:
    """The category's family for chip pictures and special values: r, c, tant, led, l, xtal."""
    if cat is None:
        return ""
    slugs = [c.slug for c in cat.ancestors + [cat]]
    if "caps-tantalum" in slugs:
        return "tant"
    for root, fam in (("resistors", "r"), ("capacitors", "c"), ("leds", "led"), ("inductors", "l"), ("crystals", "xtal")):
        if root in slugs:
            return fam
    return ""


def image_name(value: str, fam: str = "") -> str | None:
    """The picture name for a value of the "Package" field (or None if there is none)."""
    v = (value or "").strip()
    if not v:
        return None
    head, _sep, tail = v.partition("(")
    head_n, tail_n = _norm(head), _norm(tail)
    candidates = []
    if fam == "tant":
        letter = head_n[:1] if len(head_n) == 1 else ""
        if letter in "abcde" and letter:
            candidates.append(f"tant-{letter}")
        if head_n in _THROUGH_HOLE:
            candidates.append("tant-tht")
    if fam == "c" and head_n == "tht":
        candidates.append("cap-disc")
    if re.fullmatch(r"\d{4}", head_n):
        prefix = {"r": "r", "c": "c", "led": "led", "l": "l", "xtal": "xtal"}.get(fam, "r")
        candidates.append(f"{prefix}-{head_n}")
        if head_n in CHIP_MM:
            if not fam:  # unknown family: at least a resistor of the same size
                candidates.append(f"r-{head_n}")
        else:  # 3215, 5032, 3528, 4018… are not inch chip sizes: a crystal, an LED or an inductor
            candidates += [f"xtal-{head_n}", f"led-{head_n}", f"l-{head_n}"]
    candidates += [ALIASES.get(head_n), ALIASES.get(tail_n), ALIASES.get(_norm(v))]
    return next((c for c in candidates if c and c in AVAILABLE), None)


def image_url(value: str, cat: Category | None = None) -> str:
    name = image_name(value, family(cat))
    return f"/static/packages/{AVAILABLE[name]}" if name else ""


def other_names(value: str, cat: Category | None = None) -> str:
    """Other names of the same package for the picker's search: "SOT-323 (SC-70)" → "sc70 umt3"."""
    name = image_name(value, family(cat))
    return " ".join(k for k, v in ALIASES.items() if v == name and k != _norm(value)) if name else ""


def note(value: str, cat: Category | None = None) -> str:
    v = (value or "").strip()
    if re.fullmatch(r"\d{4}", v) and family(cat) not in ("xtal",) and v in CHIP_MM:
        return _("{size} mm", size=CHIP_MM[v])
    name = image_name(v, family(cat))
    if name in NOTES:
        return gettext(NOTES[name])
    m = re.fullmatch(r"(dip|sip|soic|esop|ssop|tssop|msop|dfn|qfn|lqfp|tqfp|sot-23)-(\d+)w?", name or "")
    if m:
        kind = {"dip": N_("through-hole"), "sip": N_("single row"), "dfn": N_("leadless"), "qfn": N_("leadless")}.get(m[1])
        return f"{_pins(int(m[2]))} · {gettext(kind) if kind else 'SMD'}"
    pl = re.fullmatch(r"plcc(\d+)", _norm(v))
    return f"{_pins(int(pl[1]))} · {_('J-leads')}" if pl else ""


def _value(v: str) -> str:
    """A catalog value in the interface language: 'Cylinder 2×6' is translated in a Ukrainian interface; codes stay as they are."""
    return gettext(v) if any(ch.islower() for ch in v) else v


def picker(cat: Category | None, choices: list[str]) -> list[tuple[str, list[str]]]:
    """Groups for the picker: this category's options first (a long list is split by the catalog's
    groups), then the rest of the catalog without repeats."""
    choices = list(choices)
    seen = {_norm(c) for c in choices}
    long = len(choices) > 16
    groups = []
    if choices and not long:
        groups.append((_("For this category"), choices))
    elif long:
        placed, small = set(), []
        for title, values in CATALOG:
            norms = {_norm(_value(v)) for v in values}
            own = [c for c in choices if _norm(c) in norms and _norm(c) not in placed]
            if own:
                # groups with only 1–2 of the category's options (TO-92 among ICs) go last
                (groups if len(own) > 2 else small).append((gettext(title), own))
                placed |= {_norm(c) for c in own}
        groups += small
        rest = [c for c in choices if _norm(c) not in placed]
        if rest:
            groups.append((_("Other for this category"), rest))
    for title, values in CATALOG:
        extra = [_value(v) for v in values if _norm(_value(v)) not in seen]
        if extra:
            groups.append((_("More: {group}", group=gettext(title)) if long else gettext(title), extra))
    return groups
