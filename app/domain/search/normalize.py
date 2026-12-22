"""Text normalization for search: look-alike Cyrillic/Latin letters, keyboard layout, values."""
import re

from ... import units
from ...i18n import lower


# Cyrillic letters that look like Latin ones (after lowercasing)
LOOKALIKE = str.maketrans({
    "а": "a", "в": "b", "с": "c", "е": "e", "є": "e", "і": "i", "ї": "i", "к": "k", "м": "m",
    "н": "h", "о": "o", "р": "p", "т": "t", "у": "y", "х": "x", "ѕ": "s", "ј": "j",
})

EN = "qwertyuiop[]asdfghjkl;'zxcvbnm,./`"
UA = "йцукенгшщзхїфівапролджєячсмитьбю.'"
EN_TO_UA = str.maketrans(EN, UA)
UA_TO_EN = str.maketrans(UA, EN)
UA_TO_EN.update({ord("ы"): "s", ord("э"): "'", ord("ъ"): "]", ord("ё"): "`"})

COMPACT_RE = re.compile(r"[\s\-_./,:;()\[\]+#'\"]+")
TOKEN_SPLIT = re.compile(r"[\s/,;()\[\]]+")
HAS_CYR = re.compile(r"[а-яіїєґё]")
HAS_LAT = re.compile(r"[a-z]")


def norm(s: str) -> str:
    return lower(s).replace("ё", "е").translate(LOOKALIKE)


def compact(s: str) -> str:
    return COMPACT_RE.sub("", s)


def layout_variants(word_lower: str) -> list[str]:
    """A word typed in the wrong keyboard layout."""
    out = []
    letters = sum(ch.isalpha() for ch in word_lower)
    if letters < 2:
        return out
    if HAS_CYR.search(word_lower) and not HAS_LAT.search(word_lower):
        out.append(word_lower.translate(UA_TO_EN))
    elif HAS_LAT.search(word_lower) and not HAS_CYR.search(word_lower):
        out.append(word_lower.translate(EN_TO_UA))
    return [v for v in out if v != word_lower]


def edit_distance(a: str, b: str, limit: int) -> int:
    """Damerau–Levenshtein distance (with adjacent transpositions), with an early exit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2 = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        best = cur[0]
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, prev2[j - 2] + 1)
            cur[j] = v
            best = min(best, v)
        if best > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[-1]


# a unit in the query: "4.8kOhm", "100nF", "12V" (or Ukrainian units) → the stored unit symbol
UNIT_HINTS = [
    (("ohms", "ohm", "ом", "om", "Ω", "Ω", "ω"), "Ω"), (("вт", "w"), "W"), (("гц", "hz"), "Hz"),
    (("гн", "h"), "H"), (("f", "ф"), "F"), (("v", "в"), "V"), (("a", "а"), "A"),
]


def unit_hint(word: str) -> str | None:
    low = word.lower()
    if not low or not (low[0].isdigit() or low[0] in ".,"):  # a value starts with a digit: a word that merely ends like a unit ("...ka") is not kiloamps
        return None if not re.fullmatch(r"[rR]\d+", word) else "Ω"
    for suffixes, unit in UNIT_HINTS:
        for s in suffixes:
            if low.endswith(s) and len(low) > len(s) and (low[-len(s) - 1].isdigit() or low[-len(s) - 1] in "pnuµμmkKMGRrпнмкМГ"):
                return unit
    if re.fullmatch(r"\d+[rRЕ]\d*|[rR]\d+", word):
        return "Ω"
    return None


CODE_LIKE = re.compile(r"^\d+[a-zA-Zа-яА-ЯіІїЇєЄµμ]+\d{3,}")


def looks_like_value(word: str) -> bool:
    """"4.8k", "4k7", "100n", "1/4", "12V": yes; "547", "NE555", "1n4148", "2n2222": no (those are codes)."""
    if not any(ch.isdigit() for ch in word) or word.isdigit():
        return False
    if CODE_LIKE.match(word):  # 1n4148: 3+ digits after the "prefix" make it a marking, not a value
        return False
    try:
        units.parse_value(word)
    except ValueError:
        return False
    return True


def bigrams(s: str) -> set:
    return {s[i:i + 2] for i in range(len(s) - 1)}
