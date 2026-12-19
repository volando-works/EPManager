"""The in-memory search index. There are thousands of parts, so this is fast; it is rebuilt
when something changed in the database (a change counter + the state of the parts table)."""
import re
import threading
from dataclasses import dataclass, field

from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from ...models import AttributeDef, Category, Location, Manufacturer, Part
from .normalize import TOKEN_SPLIT, bigrams, compact, norm

@dataclass
class Entry:
    id: int
    category_id: int
    text: str             # normalized search_text
    packed: str           # the same without spaces and punctuation
    nums: set             # {'v:4700', ...}
    values: list          # [(number, unit, is_main_field)]
    tokens: set           # separate words
    codes: str            # only words with letters ("bc547b lm358n …"), to find digits inside codes


@dataclass
class Index:
    key: tuple = ()
    entries: dict = field(default_factory=dict)
    vocab: dict = field(default_factory=dict)  # word -> {part ids}
    grams: dict = field(default_factory=dict)  # letter pair -> {words}, for quick preselection
    fuzzy_cache: dict = field(default_factory=dict)


_index = Index()
_lock = threading.Lock()


_changes = 0  # change counter in this process (change times are only precise to a second)


def _index_key(db: Session) -> tuple:
    row = db.execute(select(func.count(Part.id), func.max(Part.updated_at),
                            func.sum(func.length(Part.search_text)))).one()
    return (_changes, *row)


def _watch_changes():
    watched = (Part, Category, AttributeDef, Location, Manufacturer)

    @event.listens_for(Session, "after_flush")
    def _after_flush(session, _ctx):
        global _changes
        if any(isinstance(o, watched) for o in (*session.new, *session.dirty, *session.deleted)):
            _changes += 1


_watch_changes()


def get_index(db: Session) -> Index:
    global _index
    key = _index_key(db)
    if key == _index.key:
        return _index
    with _lock:
        if key == _index.key:
            return _index
        fields: dict[int, list[AttributeDef]] = {}
        for cat in db.scalars(select(Category)).all():
            fields[cat.id] = [a for a in cat.fields if a.kind == "number"]
        idx = Index(key=key)
        for pid, cid, st, attrs in db.execute(select(Part.id, Part.category_id, Part.search_text, Part.attrs)):
            text = norm(st or "")
            nums = set(re.findall(r"v:[^\s]+", text))
            values = []
            for i, adef in enumerate(fields.get(cid, [])):
                v = (attrs or {}).get(adef.key)
                try:
                    if v is not None and v != "":
                        values.append((float(v), adef.unit, i == 0))
                except (TypeError, ValueError):
                    pass
            tokens = {t for t in TOKEN_SPLIT.split(text) if t}
            codes = " ".join(t for t in tokens if not t.startswith("v:") and any(ch.isalpha() for ch in t))
            idx.entries[pid] = Entry(pid, cid, text, compact(text), nums, values, tokens, codes)
            for tok in tokens:
                if len(tok) >= 3 and not tok.startswith("v:"):
                    idx.vocab.setdefault(tok, set()).add(pid)
        for tok in idx.vocab:
            for g in bigrams(tok):
                idx.grams.setdefault(g, set()).add(tok)
        _index = idx
        return idx
