"""Guesses the category of a new part from what has been typed into its name and marking.

Hints, from stronger to weaker:
- words from category names: "ceramic capacitor" → Capacitors / Ceramic;
- units: "10kom", "4.7uF", "10uH" → categories whose main number is in Ω, F, H;
  without a unit, by the prefix: "4k7" looks like a resistor, "100n" like a capacitor;
  volts, amps and watts are almost everywhere, so they weigh little;
- magnitude: "1000uF" is an electrolytic, "22pF" ceramic, "10F" a supercapacitor, "5 W" of resistance a power resistor;
- a marking that is already in the database: "BC547" → wherever BC547B is.
- the dictionary of markings and words (guess_rules.py): "AMS1117" → LDO, "elko" → electrolytic capacitors,
  and a package like "0805" / "TO-92" hints at the SMD or the through-hole variant.
The most specific subcategory (without children) wins; on a tie, the one with more parts."""
import re
from collections import Counter

from sqlalchemy.orm import Session

from ..models import Category
from .categories import category_tree, own_counts
from .guess_rules import CODES, SMD_PACKAGES, SMD_SLUGS, THT_PACKAGES, THT_SLUGS, WORDS
from .. import units
from ..i18n import lower
from .search.normalize import looks_like_value, unit_hint

WORD_RE = re.compile(r"\w+", re.U)
# "de" in "Réseaux de résistances" says nothing: otherwise it would match "capteur de température"
SMALL_WORDS = {"and", "of", "the", "de", "del", "la", "y", "und", "des", "du", "d", "l", "et", "à", "da", "do", "e",
               "a", "i", "z", "s", "ve", "й", "і", "та", "и", "з", "с"}
CODE_RE = re.compile(r"^(?=.*[a-zа-яіїє])(?=.*\d)[\w-]{3,}$", re.I)  # BC547, NE555, 1N4148, AMS1117
RES_PREFIX = re.compile(r"[kKкКMМRrЕ]")  # 4k7, 1M, 4R7: how resistance is written
CAP_PREFIX = re.compile(r"[pпnнuµμ]")    # 100n, 22p, 4u7: how capacitance is written
# "100 uF", "5 W", "10 kOhm" (or Ukrainian units): a number and a unit separated by a space are glued together: "100uF"
SPACED_UNIT = re.compile(r"(\d)\s+((?:к|м|мк|н|п|k|m|u|µ|n|p|M|G)?(?:ом|ohm|ω|ω|ф|f|гн|h|гц|hz|вт|w|в|v|а|a))(?![\w])", re.I)
MIN_SCORE = 0.5
KEY_UNITS = {"Ω", "F", "H", "Hz"}  # units that almost certainly tell the kind of part
# magnitude of the value: (unit, from, to) → category and bonus
MAGNITUDE = [
    ("F", 0.1, None, "supercaps", 2.0),           # 1 F and more: a supercapacitor
    ("F", 4.7e-6, 0.1, "caps-electrolytic", 0.75),  # tens to thousands of µF: most often an electrolytic
    ("F", None, 1e-9, "caps-ceramic", 0.5),       # picofarads: ceramic
    ("W", 2.0, None, "resistors-power", 0.75),    # from 2 W: a power resistor (with a resistance)
]
_BOUND = r"(?:^|[^a-z0-9а-яіїєґ])"  # a marking starts at a word start: "lm358", but not "xlm358"
CODE_RES = {slug: [re.compile(_BOUND + p, re.I) for p in pats] for slug, pats in CODES.items()}
SMD_RE = re.compile(_BOUND + SMD_PACKAGES, re.I)
CHIP_RE = re.compile(_BOUND + r"(0201|0402|0603|0805|1206|1210)\b")
THT_RE = re.compile(_BOUND + THT_PACKAGES, re.I)


def _similarity(word: str, name_word: str) -> float:
    """How similar a word of the text is to a word of a category name: "resistor" ~ "resistors"."""
    if name_word.isdigit():  # a category named "2000" or "Box 0": only that number, not "0603" or "20001"
        return 1.0 if word == name_word else 0.0
    if len(name_word) < 4:  # SMD, THT, ESP, AVR: exact only (or "esp32" for "esp")
        rest = word[len(name_word):]
        return 1.0 if word == name_word or (word.startswith(name_word) and rest.isdigit()) else 0.0
    if len(name_word) >= 5 and word.startswith(name_word):  # a dictionary stem: "supercap" → "supercapacitor"
        return 1.0
    common = 0
    for a, b in zip(word, name_word):
        if a != b:
            break
        common += 1
    if common < 4:
        return 0.0
    sim = common / max(len(word), len(name_word))
    return sim if sim >= 0.6 else 0.0


def _phrase_in(phrase: str, low: str) -> bool:
    """"step-down" is found as "step down" and as "stepdown" too."""
    pat = re.escape(phrase).replace(r"\-", r"[-\s]?").replace(r"\ ", r"[-\s]?")
    return re.search(_BOUND + pat, low) is not None


def _first_unit(cat: Category) -> str | None:
    return next((a.unit for a in cat.fields if a.kind == "number"), None)


def guess_category(db: Session, text: str) -> Category | None:
    text = SPACED_UNIT.sub(r"\1\2", text or "")
    words = [w for w in WORD_RE.findall(lower(text)) if w]
    raw_words = (text or "").split()
    if not words:
        return None
    tree = category_tree(db)
    order = {c.id: i for i, (c, _depth) in enumerate(tree)}
    leaves = [c for c, _depth in tree if not c.children]
    name_words = {c.id: [w for w in WORD_RE.findall(lower(c.name)) if w not in SMALL_WORDS] for c, _depth in tree}

    # units: explicit (10kom, 50V) and by the value's prefix (4k7, 100n)
    units_strong, units_weak, values = [], [], []
    for w in raw_words:
        u = unit_hint(w)
        if u:
            units_strong.append(u)
            try:
                values.append((u, units.parse_value(w)))
            except ValueError:
                pass
        elif looks_like_value(w):
            body = w.lstrip("0123456789.,")
            if RES_PREFIX.match(body):
                units_weak.append("Ω")
            elif CAP_PREFIX.match(body):
                units_weak.append("F")

    low = lower(text)
    has_ohm = "Ω" in units_strong + units_weak
    magnitude = Counter()
    for unit, lo_, hi_, slug, bonus in MAGNITUDE:
        if unit == "W" and not has_ohm and "резист" not in low and "resist" not in low:
            continue
        if slug == "caps-electrolytic" and CHIP_RE.search(low):
            continue  # "10uF 0805" is chip ceramic: there are no electrolytics in 0805
        if any(u == unit and (lo_ is None or v >= lo_) and (hi_ is None or v < hi_) for u, v in values):
            magnitude[slug] += bonus
    rule_slugs = {slug for slug, pats in CODE_RES.items() if any(p.search(low) for p in pats)}
    smd_pkg, tht_pkg = bool(SMD_RE.search(low)), bool(THT_RE.search(low))

    # a marking that is already in the database (your own classification matters most)
    code_votes: Counter = Counter()
    codes = [w for w in raw_words if CODE_RE.match(w) and not looks_like_value(w)]
    if codes:
        from .search.query import search_parts
        for code in codes:
            for p in search_parts(db, code, extras=False)["exact"]:
                code_votes[p.category_id] += 1

    scores = {}
    for leaf in leaves:
        chain = leaf.ancestors + [leaf]
        chain_words = [nw for c in chain for nw in name_words.get(c.id, [])]
        keywords = [kw for c in chain for kw in WORDS.get(c.slug, [])]
        chain_words += [kw for kw in keywords if WORD_RE.fullmatch(kw)]
        score = 0.0
        for w in words:  # every word counts by its best match in the branch's names or the dictionary
            score += max((_similarity(w, nw) for nw in chain_words), default=0.0)
        # phrases with a hyphen or a space ("step-down", "n-channel") are searched in the whole text
        score += sum(1.0 for kw in keywords if not WORD_RE.fullmatch(kw) and _phrase_in(kw, low))
        score += magnitude.get(leaf.slug, 0.0)
        if leaf.slug in rule_slugs:
            score += 2.0
        first = _first_unit(leaf)
        all_units = {a.unit for a in leaf.fields if a.kind == "number"}
        for u in units_strong:
            if u in KEY_UNITS:
                score += 1.0 if u == first else (0.25 if u in all_units else 0.0)
            else:  # volts, amps, watts are in most categories: only a slight hint
                score += 0.2 if u == first else 0.0
        for u in units_weak:
            score += 0.5 if u == first else 0.0
        if code_votes:
            top = code_votes.most_common(1)[0][1]
            score += 2.5 if code_votes.get(leaf.id) == top else (0.5 if leaf.id in code_votes else 0.0)
        # the package only chooses between the variants of what is already likely: "100n 0603" is not a resistor
        if score > 0 and smd_pkg != tht_pkg:
            score += 0.75 if leaf.slug in (SMD_SLUGS if smd_pkg else THT_SLUGS) else 0.0
        if score > 0:
            scores[leaf.id] = (score, leaf)
    if not scores:
        return None
    counts = own_counts(db)
    best_score, best = max(scores.values(),
                           key=lambda x: (round(x[0], 6), counts.get(x[1].id, 0), -order[x[1].id]))
    return best if best_score >= MIN_SCORE else None
