"""Search that forgives mistakes.

- Cyrillic letters that look like Latin ones (BC547 typed with a Cyrillic B and C is BC547);
- the wrong keyboard layout (BC547 typed with the Ukrainian layout on → bc547);
- spaces, hyphens, dots in codes do not matter (LM-358 = lm 358 = LM358);
- typos of 1–2 characters ("Did you mean");
- several words: parts with all of them first, then those with some;
- values: 4k7 = 4.7k = 4700 = 472; if there is no exact one, the nearest.

A home inventory has thousands of parts, not millions, so the index is kept in memory
and rebuilt when something changed in the database."""
import math
import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ...models import Category, Part
from .index import Entry, Index, get_index
from .normalize import (bigrams, compact, edit_distance, layout_variants, looks_like_value, norm,
                        unit_hint)
from ... import units

@dataclass
class Word:
    raw: str
    variants: list        # normalized text of the word (1 variant)
    packed: list          # without punctuation, only if it had some ("LM-358" → "lm358")
    num: str | None       # 'v:4700'
    value: float | None   # if the word is a value (4k7, 100n): search by the value, not the text
    unit: str | None
    alt: list = field(default_factory=list)  # the same word in the other keyboard layout


# "4.7 kΩ", "100 nF", "10 кОм": a number and its unit written apart are one value, not "4.7" and "kΩ"
# (alone, "4.7" would find 47k and "10" would find 100k). A bare one-letter "в"/"а"/"v"/"a" without a prefix is
# not glued: in Ukrainian these are words ("10k в шухляді"), and "12 V" works without it anyway.
SPACED_UNIT = re.compile(
    r"(\d)\s+((?:мк|[pпnнuµμmмkкKMМGГ])?(?:ом|ohm|ω|Ω|ф|f|гн|h|гц|hz|вт|w)|(?:мк|[pпnнuµμmмkкKMМ])(?:в|v|а|a))(?!\w)",
    re.I)


def parse_query(q: str) -> list[Word]:
    words = []
    for raw in SPACED_UNIT.sub(r"\1\2", q).split():
        v = norm(raw)
        packed = [compact(v)] if compact(v) != v and len(compact(v)) >= 3 else []
        num = value = None
        try:
            parsed = units.parse_value(raw)
            num = f"v:{units.canon(parsed)}"
            if looks_like_value(raw):
                value = parsed
        except ValueError:
            pass
        alt = [norm(x) for x in layout_variants(raw.lower())]
        words.append(Word(raw, [v], packed, num, value, unit_hint(raw), alt))
    return words


def _value_match(word: Word, e: Entry) -> bool:
    tol = abs(word.value) * 1e-6 + 1e-15
    return any(abs(val - word.value) <= tol and (not word.unit or unit == word.unit) for val, unit, _ in e.values)


def _exact(word: Word, e: Entry) -> bool:
    if word.value is not None:
        # a value: 1k must not find 11k, 51k or 1.5k
        return _value_match(word, e) or any(v in e.tokens for v in word.variants)
    if word.num and word.num in e.nums:
        return True
    if word.raw.isdigit():
        # digits: a whole word (0805) or part of a code (547 → BC547), but not 4700 inside 47000
        return any(v in e.tokens or v in e.codes for v in word.variants)
    if any(v in e.text for v in word.variants if v):
        return True
    return any(p in e.packed for p in word.packed)


def _alt_match(word: Word, e: Entry) -> bool:
    """The other layout: only as the start of a word, so that "ne" does not find every word that starts with the same
    two keys in the Ukrainian layout."""
    return any(tok.startswith(a) for a in word.alt for tok in e.tokens)


def _candidates(v: str, limit: int, idx: Index) -> list[str]:
    """Words with enough common letter pairs to differ by at most `limit` edits."""
    grams = bigrams(v)
    need = max(1, len(grams) - 3 * limit)
    counts: dict[str, int] = {}
    for g in grams:
        for tok in idx.grams.get(g, ()):
            counts[tok] = counts.get(tok, 0) + 1
    return [t for t, n in counts.items() if n >= need]


def _fuzzy_ids(word: Word, idx: Index) -> dict[int, float]:
    """{id: score} for words that look like the query with a typo of 1–2 characters."""
    cache_key = (tuple(word.variants), tuple(word.packed))
    if cache_key in idx.fuzzy_cache:
        return idx.fuzzy_cache[cache_key]
    out: dict[int, float] = {}
    for v in {*word.variants, *word.packed, *word.alt}:
        if len(v) < 3 or v.startswith("v:"):
            continue
        limit = 1 if len(v) <= 5 else 2
        digits_only = v.isdigit()
        for tok in _candidates(v, limit, idx):
            if digits_only and (not any(ch.isalpha() for ch in tok) or looks_like_value(tok)):
                continue  # "4700" is not "corrected" to "47000": those are values, they have "nearest"
            ids = idx.vocab[tok]
            if abs(len(tok) - len(v)) > limit and len(tok) < len(v):
                continue
            d = edit_distance(v, tok, limit)
            if d > limit and len(tok) > len(v):  # BC574 ~ bc547b: compare with the start of the word
                d = min(edit_distance(v, tok[:len(v)], limit), edit_distance(v, tok[:len(v) + 1], limit))
            if d <= limit:
                score = 0.75 if d == 1 else 0.55
                for pid in ids:
                    if out.get(pid, 0) < score:
                        out[pid] = score
    if len(idx.fuzzy_cache) > 500:
        idx.fuzzy_cache.clear()
    idx.fuzzy_cache[cache_key] = out
    return out


@dataclass
class Result:
    exact: list = field(default_factory=list)     # ids of parts where all words were found
    similar: list = field(default_factory=list)   # [(id, score)]: similar / partial
    nearest: list = field(default_factory=list)   # [(id, value, unit)]: the nearest values
    missing_value: tuple | None = None            # (value, unit) that is not there exactly


def search(db: Session, q: str, allowed_ids: set | None = None, *, similar_limit: int = 30,
           with_extras: bool = True) -> Result:
    idx = get_index(db)
    words = parse_query(q)
    res = Result()
    if not words:
        return res
    entries = [e for e in idx.entries.values() if allowed_ids is None or e.category_id in allowed_ids]
    # the query glued together: "lm 358" == "lm358"
    joined = compact(norm("".join(w.raw for w in words))) if len(words) > 1 else ""

    scores: dict[int, float] = {}
    full: list[int] = []
    per_word_exact: list[set] = []
    for w in words:
        hit = {e.id for e in entries if _exact(w, e)}
        if not hit and w.alt:  # nothing found: maybe it was typed in the wrong layout
            hit = {e.id for e in entries if _alt_match(w, e)}
        per_word_exact.append(hit)
    for e in entries:
        hits = sum(1 for s in per_word_exact if e.id in s)
        if hits == len(words) or (joined and len(joined) >= 4 and joined in e.packed):
            full.append(e.id)
        elif hits:
            scores[e.id] = hits
    res.exact = full

    if with_extras and len(full) < 3:
        allowed = {e.id for e in entries}
        for i, w in enumerate(words):
            if w.value is not None:
                continue  # values are not "corrected": they have the nearest ones
            fz = _fuzzy_ids(w, idx)
            for pid, sc in fz.items():
                if pid in allowed and pid not in per_word_exact[i]:
                    scores[pid] = scores.get(pid, 0) + sc
        need = len(words) * 0.5
        sim = [(pid, sc) for pid, sc in scores.items() if pid not in full and sc >= need]
        sim.sort(key=lambda x: -x[1])
        res.similar = sim[:similar_limit]

    if with_extras:
        _nearest(res, words, entries, per_word_exact)
    return res


def _nearest(res: Result, words: list[Word], entries: list[Entry], per_word_exact: list[set]):
    """If the search was for a value that is not there, show the nearest ones."""
    for i, w in enumerate(words):
        if w.value is None or w.value <= 0 or per_word_exact[i] & set(res.exact):
            continue
        if any(_value_match(w, e) for e in entries):
            continue  # the value is there, the other words just did not match
        others = [s for j, s in enumerate(per_word_exact) if j != i]
        cands = []
        for e in entries:
            if others and not all(e.id in s for s in others):
                continue
            for val, unit, primary in e.values:
                if val <= 0 or (w.unit and unit != w.unit) or (not w.unit and not primary):
                    continue
                dist = abs(math.log(val / w.value))
                if dist <= math.log(2.2):
                    cands.append((dist, e.id, val, unit))
                    break
        cands.sort()
        if cands:
            res.missing_value = (w.value, w.unit or cands[0][3])
            seen, out = set(), []
            for dist, pid, val, unit in cands:
                if pid not in seen:
                    seen.add(pid)
                    out.append((pid, val, unit))
            # the nearest below and above are the most useful
            below = sorted([x for x in out if x[1] < w.value], key=lambda x: -x[1])[:3]
            above = sorted([x for x in out if x[1] > w.value], key=lambda x: x[1])[:3]
            res.nearest = below[::-1] + above
        return


# ---------- for pages and the API ----------

def rank_exact(parts: list[Part], q: str) -> list[Part]:
    """Those with the query in their name or marking first, then the rest; by name within each."""
    words = [norm(w) for w in q.split()]

    def key(p):
        head = norm(f"{p.name} {p.mpn}")
        in_head = all(w in head or compact(w) in compact(head) for w in words)
        starts = head.startswith(words[0]) if words else False
        return (not in_head, not starts, p.name.lower())
    return sorted(parts, key=key)


def search_parts(db: Session, q: str, cat: Category | None = None, *, extras: bool = True) -> dict:
    """The full search: {'exact': [...], 'similar': [...], 'nearest': [(part, value, unit)], 'missing': (v, unit)}."""
    from ..categories import category_descendant_ids
    from ..parts import load_parts
    allowed = set(category_descendant_ids(cat)) if cat else None
    res = search(db, q, allowed, with_extras=extras)
    exact = rank_exact(load_parts(db, res.exact), q)
    similar = load_parts(db, [pid for pid, _ in res.similar])
    near_parts = {p.id: p for p in load_parts(db, [pid for pid, _, _ in res.nearest])}
    nearest = [(near_parts[pid], v, u) for pid, v, u in res.nearest if pid in near_parts]
    return {"exact": exact, "similar": similar, "nearest": nearest, "missing": res.missing_value}
