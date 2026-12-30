"""The category tree and its fields. Saving a category is one place for both pages and the API."""
import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..i18n import _
from ..models import AttributeDef, Category, Part
from ..units import canonical_unit, input_value, parse_value
from .attributes import KINDS
from .errors import ValidationError

MAX_DEPTH = 10  # levels of subcategories under a top-level category (a top-level one is level 0)
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,49}$")


# ---------- reading ----------

def get_category(db: Session, ref) -> Category | None:
    """By id, slug or (if unambiguous) name."""
    if ref is None or ref == "":
        return None
    if isinstance(ref, int):
        return db.get(Category, ref)
    c = db.scalar(select(Category).where(Category.slug == str(ref)))  # before the id: the code may be "74"
    if c is None and str(ref).isdecimal():
        c = db.get(Category, int(ref))
    if c:
        return c
    by_name = db.scalars(select(Category).where(Category.name == str(ref))).all()
    return by_name[0] if len(by_name) == 1 else None


def category_tree(db: Session) -> list[tuple[Category, int]]:
    """All categories in tree order: [(category, depth), ...]."""
    cats = db.scalars(select(Category).options(selectinload(Category.attributes))).all()
    by_parent: dict = {}
    for c in cats:
        by_parent.setdefault(c.parent_id, []).append(c)
    out = []

    def walk(pid, depth):
        for c in sorted(by_parent.get(pid, []), key=lambda c: (c.sort, c.name.lower())):
            out.append((c, depth))
            walk(c.id, depth + 1)
    walk(None, 0)
    return out


def root_categories(db: Session) -> list[Category]:
    return list(db.scalars(select(Category).where(Category.parent_id.is_(None))
                           .order_by(Category.sort, Category.name)))


def category_descendant_ids(cat: Category) -> list[int]:
    ids, stack = [], [cat]
    while stack:
        node = stack.pop()
        ids.append(node.id)
        stack.extend(node.children)
    return ids


def own_counts(db: Session) -> dict[int, int]:
    return dict(db.execute(select(Part.category_id, func.count()).group_by(Part.category_id)).all())


def subtree_stats(db: Session) -> dict[int, tuple[int, int]]:
    """{category id: (items, pieces)} including all subcategories."""
    own = {cid: (n, q or 0) for cid, n, q in db.execute(
        select(Part.category_id, func.count(), func.sum(Part.quantity)).group_by(Part.category_id))}
    parents = dict(db.execute(select(Category.id, Category.parent_id)).all())
    total = {cid: (0, 0) for cid in parents}
    for cid, (n, q) in own.items():
        node, seen = cid, set()
        while node is not None and node not in seen:
            seen.add(node)
            pn, pq = total.get(node, (0, 0))
            total[node] = (pn + n, pq + q)
            node = parents.get(node)
    return total


def subtree_counts(db: Session) -> dict[int, int]:
    """Number of items in a category including all subcategories."""
    own = own_counts(db)
    parents = dict(db.execute(select(Category.id, Category.parent_id)).all())
    total: dict[int, int] = {cid: 0 for cid in parents}
    for cid, n in own.items():
        node, seen = cid, set()
        while node is not None and node not in seen:
            seen.add(node)
            total[node] = total.get(node, 0) + n
            node = parents.get(node)
    return total


def subtree_height(cat: Category) -> int:
    """How many levels of subcategories are under it (0: none)."""
    return max((1 + subtree_height(ch) for ch in cat.children), default=0)


def subtree_fields(cat: Category) -> list[AttributeDef]:
    """The category's fields plus the fields of all its subcategories (no repeated keys)."""
    out, seen, stack = [], set(), [cat]
    while stack:
        node = stack.pop(0)
        for a in (node.fields if node is cat else node.attributes):
            if a.key not in seen:
                seen.add(a.key)
                out.append(a)
        stack.extend(node.children)
    return out


def field_key_conflicts(parent: Category | None, cat: Category | None, keys: list[str]) -> list[str]:
    """A field key cannot repeat along the line "parents → category → subcategories"
    (sibling subcategories may share keys: resistance in both THT and SMD)."""
    chain = (parent.ancestors + [parent]) if parent is not None else []
    inherited = {a.key: c.name for c in chain for a in c.attributes}
    errors = [_("The key “{key}” is already used in the category “{category}”", key=k, category=inherited[k])
              for k in keys if k in inherited]
    if cat is None:
        return errors
    own_name = cat.name or _("this category")

    def walk(node: Category, inh: dict):
        for a in node.attributes:
            if a.key in inh:
                errors.append(_("The key “{key}” of the subcategory “{sub}” is already in the category “{category}”",
                                key=a.key, sub=node.name, category=inh[a.key]))
        nxt = {**inh, **{a.key: node.name for a in node.attributes}}
        for ch in node.children:
            walk(ch, nxt)

    base = {**inherited, **{k: own_name for k in keys}}
    for ch in cat.children:
        walk(ch, base)
    return errors


# ---------- saving ----------

@dataclass
class AttrSpec:
    """A field as described in the form or in the API."""
    key: str
    name: str
    kind: str = "text"
    unit: str = ""
    choices: str = ""          # one option per line
    in_list: bool = True
    sort: int = 0
    id: int | None = None      # for an existing field
    delete: bool = False


@dataclass
class CategorySpec:
    name: str
    slug: str
    parent: Category | None = None
    icon: str = ""
    sort: int = 100
    description: str = ""


def validate_category(db: Session, cat: Category | None, spec: CategorySpec, attrs: list[AttrSpec]) -> None:
    errors = []
    if not spec.name.strip():
        errors.append(_("A name is required"))
    elif len(spec.name.strip()) > 100:
        errors.append(_("The name is too long: {n} characters at most", n=100))
    if not SLUG_RE.match(spec.slug):
        errors.append(_("The code (slug) may contain only lowercase Latin letters, digits and hyphens, e.g. 'resistors'"))
    elif db.scalar(select(Category).where(Category.slug == spec.slug, Category.id != (cat.id if cat else 0))):
        errors.append(_("A category with the code “{slug}” already exists", slug=spec.slug))
    if cat is not None and spec.parent is not None and spec.parent.id in category_descendant_ids(cat):
        errors.append(_("A category cannot be put inside itself"))
    elif spec.parent is not None:
        # its own level, plus how deep its subcategories go (when it is moved together with them)
        level = len(spec.parent.ancestors) + 1
        if level + (subtree_height(cat) if cat is not None and cat.id else 0) > MAX_DEPTH:
            errors.append(_("At most {n} levels of subcategories: this one would be deeper", n=MAX_DEPTH))
    keep = [a for a in attrs if not a.delete]
    for a in keep:
        if not KEY_RE.match(a.key):
            errors.append(_("Field key “{key}”: only Latin letters, digits and _, starting with a letter (e.g. 'voltage')",
                            key=a.key))
        if not a.name.strip():
            errors.append(_("The field “{key}” has no name", key=a.key))
        if a.kind not in KINDS:
            errors.append(_("The kind of the field “{key}” must be one of: {kinds}", key=a.key, kinds=", ".join(KINDS)))
    keys = [a.key for a in keep]
    dups = sorted({k for k in keys if keys.count(k) > 1})
    if dups:
        errors.append(_("Field keys repeat: {keys}", keys=", ".join(dups)))
    if not errors:
        errors.extend(field_key_conflicts(spec.parent, cat, keys))
    if errors:
        raise ValidationError(*errors)


def next_sort(db: Session, parent: Category | None) -> int:
    """The place after the last category on a level (they go 0, 10, 20…)."""
    last = db.scalar(select(func.max(Category.sort)).where(
        Category.parent_id == parent.id if parent else Category.parent_id.is_(None)))
    return (last // 10 + 1) * 10 if last is not None else 0


def hidden_by_move(db: Session, cat: Category, parent: Category | None, keys: list[str]) -> dict[str, int]:
    """{field name: parts with a value in it} for the inherited fields that the category's parts would lose under
    another parent; keys: the category's own fields after the change."""
    stay = {a.key for a in parent.fields} | set(keys) if parent else set(keys)
    gone = {a.key: a.name for c in cat.ancestors for a in c.attributes if a.key not in stay}
    out: dict[str, int] = {}
    if gone:
        for attrs in db.scalars(select(Part.attrs).where(Part.category_id.in_(category_descendant_ids(cat)))):
            for k in gone.keys() & (attrs or {}).keys():
                out[gone[k]] = out.get(gone[k], 0) + 1
    return out


def values_not_fitting(db: Session, cat: Category, kinds: dict[str, tuple[str, str]]) -> dict[str, list[str]]:
    """{field name: values} of the category's parts that would lose their meaning with the new kinds of its fields
    ({key: (kind, unit)}): a text that is not a number, anything that becomes yes/no or was yes/no."""
    changed = {a.key: (a, *kinds[a.key]) for a in cat.fields if a.key in kinds and kinds[a.key][0] != a.kind}
    out: dict[str, list[str]] = {}
    if changed:
        for attrs in db.scalars(select(Part.attrs).where(Part.category_id.in_(category_descendant_ids(cat)))):
            for key in changed.keys() & (attrs or {}).keys():
                adef, kind, unit = changed[key]
                fits = "bool" not in (kind, adef.kind)
                if fits and kind == "number":
                    try:
                        parse_value(attrs[key], unit)
                    except ValueError:
                        fits = False
                if not fits:
                    out.setdefault(adef.name, []).append(str(attrs[key]))
    return out


def convert_value(value, adef: AttributeDef, old_unit: str):
    """A value after the kind of its field changed: the text "4k7" ↔ the number 4700."""
    if adef.kind == "number":
        try:
            return value if isinstance(value, bool) else parse_value(value, adef.unit)
        except ValueError:
            return value  # not a number: it stays as it was and is still shown
    if isinstance(value, (int, float)) and not isinstance(value, bool) and adef.kind in ("text", "choice"):
        return input_value(value, old_unit)
    return value


def save_category(db: Session, cat: Category | None, spec: CategorySpec, attrs: list[AttrSpec]) -> Category:
    """Creates (cat=None) or updates a category together with its fields.
    For an existing category `attrs` is the full list of its own fields (the rest stay as they are
    unless marked `delete`)."""
    from .search.document import reindex_parts
    validate_category(db, cat, spec, attrs)
    if cat is None:
        cat = Category()
        db.add(cat)
    inherited = {a.key: (a.kind, a.unit) for c in cat.ancestors for a in c.attributes} if cat.id else {}
    cat.name, cat.slug, cat.icon = spec.name.strip(), spec.slug, (spec.icon or "").strip()[:16]
    cat.parent, cat.sort, cat.description = spec.parent, spec.sort, spec.description or ""
    db.flush()
    existing = {a.id: a for a in cat.attributes}
    subtree = category_descendant_ids(cat)
    renamed, converted = {}, {}  # {old key: new key}, {new key: (the field, its unit before)}
    for spec_a in attrs:
        current = existing.get(spec_a.id) if spec_a.id else None
        if spec_a.delete:
            if current is not None:
                db.delete(current)
            continue
        if current is None:
            current = AttributeDef(category=cat)
            db.add(current)
        old_key, old_kind, old_unit = current.key, current.kind, current.unit
        current.key, current.name, current.kind = spec_a.key, spec_a.name.strip(), spec_a.kind
        current.unit, current.choices = canonical_unit(spec_a.unit), spec_a.choices
        current.in_list, current.sort = spec_a.in_list, spec_a.sort
        if old_key and old_key != spec_a.key:
            renamed[old_key] = spec_a.key
        if old_key and old_kind != spec_a.kind and "number" in (old_kind, spec_a.kind):
            converted[spec_a.key] = (current, old_unit)
    for a in cat.fields:  # moved: the same key may be of another kind under the new parent
        kind, unit = inherited.get(a.key, (a.kind, ""))
        if kind != a.kind and "number" in (kind, a.kind):
            converted[a.key] = (a, unit)
    if renamed or converted:
        for p in db.scalars(select(Part).where(Part.category_id.in_(subtree))):
            # all the keys at once, so that two fields can swap theirs; a renamed field wins over a leftover value
            values = {k: v for k, v in (p.attrs or {}).items() if k not in renamed}
            values.update({renamed[k]: v for k, v in (p.attrs or {}).items() if k in renamed})
            for key, (adef, unit) in converted.items():
                if key in values:
                    values[key] = convert_value(values[key], adef, unit)
            p.attrs = values
    db.commit()
    db.refresh(cat)
    reindex_parts(db, Part.category_id.in_(category_descendant_ids(cat)))
    return cat


def name_order(name: str) -> tuple:
    """A sort key for names as people read them: "Box 2" before "Box 10", case and ё/е ignored."""
    parts = re.split(r"(\d+)", (name or "").casefold().replace("ё", "е"))
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p)


def sort_categories_by_name(db: Session) -> int:
    """Puts every level in alphabetical order: the top level first, then inside each category, down to the
    bottom (0, 10, 20… on each level). Returns how many categories were put in place."""
    by_parent: dict = {}
    for c in db.scalars(select(Category)).all():
        by_parent.setdefault(c.parent_id, []).append(c)
    n = 0
    for kids in by_parent.values():
        for i, c in enumerate(sorted(kids, key=lambda c: (name_order(c.name), c.id))):
            c.sort = i * 10
            n += 1
    db.commit()
    return n


def reorder_categories(db: Session, parent_id: int | None, ids: list[int]) -> None:
    """A new order of the categories on one level (dragged on the settings page): 0, 10, 20…
    ids must be exactly the children of parent_id (None: the top level), so a stale page cannot move others."""
    siblings = db.scalars(select(Category).where(
        Category.parent_id == parent_id if parent_id is not None else Category.parent_id.is_(None))).all()
    by_id = {c.id: c for c in siblings}
    if len(ids) != len(set(ids)) or set(ids) != set(by_id):
        raise ValidationError(_("The categories have changed meanwhile: reload the page and try again"))
    for i, cid in enumerate(ids):
        by_id[cid].sort = i * 10
    db.commit()


def delete_category(db: Session, cat: Category) -> None:
    if cat.children:
        raise ValidationError(_("Delete or move the subcategories first"))
    if db.scalar(select(func.count()).select_from(Part).where(Part.category_id == cat.id)):
        raise ValidationError(_("The category has parts. Move or delete them first"))
    db.delete(cat)
    db.commit()
