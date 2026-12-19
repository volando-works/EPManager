"""Storage locations: the tree, paths like "Storage / Cabinet", saving with checks."""
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..i18n import _
from ..models import Location, Part
from .errors import ValidationError


def all_locations(db: Session) -> list[Location]:
    locs = db.scalars(select(Location).options(selectinload(Location.parent))).all()
    return sorted(locs, key=lambda loc: loc.path.lower())


def location_tree(db: Session) -> list[tuple[Location, int]]:
    """All locations in tree order, by name on each level: [(location, depth), ...]."""
    by_parent: dict = {}
    for loc in db.scalars(select(Location)).all():
        by_parent.setdefault(loc.parent_id, []).append(loc)
    out: list[tuple[Location, int]] = []

    def walk(pid, depth, seen):
        for loc in sorted(by_parent.get(pid, []), key=lambda x: (x.sort or 0, x.name.lower())):
            if loc.id not in seen:
                out.append((loc, depth))
                walk(loc.id, depth + 1, seen | {loc.id})
    walk(None, 0, frozenset())
    return out


def root_locations(db: Session) -> list[Location]:
    return list(db.scalars(select(Location).where(Location.parent_id.is_(None)).order_by(Location.sort, Location.name)))


def location_counts(db: Session) -> dict:
    """{location id (or None): number of items}."""
    return dict(db.execute(select(Part.location_id, func.count()).group_by(Part.location_id)).all())


def subtree_counts(db: Session) -> dict[int, tuple[int, int]]:
    """{location id: (items, pieces)} including everything inside."""
    own = {lid: (n, q or 0) for lid, n, q in db.execute(
        select(Part.location_id, func.count(), func.sum(Part.quantity)).group_by(Part.location_id)) if lid}
    parents = dict(db.execute(select(Location.id, Location.parent_id)).all())
    total = {lid: (0, 0) for lid in parents}
    for lid, (n, q) in own.items():
        node, seen = lid, set()
        while node is not None and node not in seen:
            seen.add(node)
            pn, pq = total.get(node, (0, 0))
            total[node] = (pn + n, pq + q)
            node = parents.get(node)
    return total


MAX_DEPTH = 10  # levels of locations inside a top-level one (a top-level one is level 0), as for categories


def subtree_height(loc: Location) -> int:
    """How many levels of locations are inside it (0: none)."""
    return max((1 + subtree_height(ch) for ch in loc.children), default=0)


def ancestors(loc: Location) -> list[Location]:
    out, node = [], loc.parent
    while node is not None and len(out) < 50:
        out.insert(0, node)
        node = node.parent
    return out


def location_descendant_ids(loc: Location) -> list[int]:
    ids, stack = [], [loc]
    while stack:
        node = stack.pop()
        ids.append(node.id)
        stack.extend(node.children)
    return ids


def _path_key(path: str) -> str:
    """"Storage/cabinet" = "Storage / Cabinet"; a name with a slash of its own ("Box 1/2") works too."""
    return " / ".join(p.strip() for p in re.split(r"[/>\\]", path) if p.strip()).lower()


def resolve_location(db: Session, ref) -> Location | None:
    """A location by id or by path "Storage / Cabinet / Drawer 2" (case-insensitive)."""
    if ref is None or ref == "":
        return None
    if isinstance(ref, int) or str(ref).isdecimal():
        loc = db.get(Location, int(ref))
        if loc:
            return loc
        if isinstance(ref, int):
            raise ValidationError(_("There is no location with id={id}", id=ref))
        # "12" as text and no location 12: it may be the name of one ("Drawer" boxes are often numbered)
    want = _path_key(str(ref))
    locs = all_locations(db)
    for loc in locs:
        if _path_key(loc.path) == want:
            return loc
    matches = [loc for loc in locs if _path_key(loc.name) == want]
    if len(matches) == 1:
        return matches[0]
    if str(ref).isdecimal():  # a number that is neither an id nor a name: say it as an id (the forms send ids)
        raise ValidationError(_("There is no location with id={id}", id=ref))
    raise ValidationError(_("Location “{ref}” not found. Available: {paths}",
                            ref=ref, paths="; ".join(loc.path for loc in locs)))


def location_name_taken(db: Session, name: str, parent_id: int | None, exclude_id: int | None = None) -> bool:
    """Two locations with the same name inside one parent are not allowed: the path would be ambiguous."""
    # compared in Python: SQLite's lower() does not know Cyrillic
    stmt = select(Location).where(Location.parent_id.is_(None) if parent_id is None else Location.parent_id == parent_id)
    want = name.strip().lower()
    return any(loc.id != exclude_id and loc.name.strip().lower() == want for loc in db.scalars(stmt))


def save_location(db: Session, loc: Location | None, name: str, parent: Location | None,
                  description: str = "") -> Location:
    """Creates (loc=None) or updates a location."""
    from .search.document import reindex_parts
    name = (name or "").strip()
    if not name:
        raise ValidationError(_("A location name is required"))
    if len(name) > 100:
        raise ValidationError(_("The name is too long: {n} characters at most", n=100))
    if loc is not None and loc.id and parent is not None and parent.id in location_descendant_ids(loc):
        raise ValidationError(_("A location cannot be put inside itself"))
    if parent is not None:
        # its own level, plus how deep the locations inside it go (when it is moved together with them)
        level = len(ancestors(parent)) + 1
        if level + (subtree_height(loc) if loc is not None and loc.id else 0) > MAX_DEPTH:
            raise ValidationError(_("At most {n} levels of locations inside one another: this one would be deeper",
                                    n=MAX_DEPTH))
    if location_name_taken(db, name, parent.id if parent else None, loc.id if loc else None):
        raise ValidationError(_("The location “{name}” already exists here", name=name))
    new_parent_id = parent.id if parent is not None else None
    if loc is None or loc.parent_id != new_parent_id:
        # a new one, or one moved to another place, goes after the last one on its level (0, 10, 20…), not into
        # the middle of its new neighbours with the number it had among the old ones
        last = db.scalar(select(func.max(Location.sort)).where(
            Location.parent_id == new_parent_id if new_parent_id is not None else Location.parent_id.is_(None)))
        sort = (last // 10 + 1) * 10 if last is not None else 0
        if loc is None:
            loc = Location(sort=sort)
            db.add(loc)
        else:
            loc.sort = sort
    loc.name, loc.parent, loc.description = name, parent, description or ""
    db.commit()
    reindex_parts(db, Part.location_id.in_(location_descendant_ids(loc)))  # the path changed, so did the search text
    return loc


def reorder_locations(db: Session, parent_id: int | None, ids: list[int]) -> None:
    """A new order of the locations on one level (dragged on the manage page): 0, 10, 20…
    ids must be exactly the locations inside parent_id (None: the top level), so a stale page cannot move others."""
    siblings = db.scalars(select(Location).where(
        Location.parent_id == parent_id if parent_id is not None else Location.parent_id.is_(None))).all()
    by_id = {x.id: x for x in siblings}
    if len(ids) != len(set(ids)) or set(ids) != set(by_id):
        raise ValidationError(_("The locations have changed meanwhile: reload the page and try again"))
    for i, lid in enumerate(ids):
        by_id[lid].sort = i * 10
    db.commit()


def sort_locations_by_name(db: Session) -> int:
    """Every level in alphabetical order: the top level first, then inside each location, down to the bottom."""
    from .categories import name_order
    by_parent: dict = {}
    for x in db.scalars(select(Location)).all():
        by_parent.setdefault(x.parent_id, []).append(x)
    n = 0
    for kids in by_parent.values():
        for i, x in enumerate(sorted(kids, key=lambda x: (name_order(x.name), x.id))):
            x.sort = i * 10
            n += 1
    db.commit()
    return n


def delete_location(db: Session, loc: Location) -> int:
    """Deletes a location with the locations inside it. Their parts stay without a location; each remembers
    where it was (former_location), so it shows "Location deleted" until it gets a new place.
    Returns how many parts lost their location."""
    from .search.document import reindex_parts
    ids = location_descendant_ids(loc)
    parts = list(db.scalars(select(Part).where(Part.location_id.in_(ids))))
    for p in parts:
        p.former_location = p.location.path[:300]
        p.location = None
    db.flush()
    by_id = {x.id: x for x in db.scalars(select(Location).where(Location.id.in_(ids)))}
    photos = [x.photo for x in by_id.values() if x.photo]
    depth = {i: len(ancestors(by_id[i])) for i in by_id}
    for i in sorted(by_id, key=lambda i: -depth[i]):  # the innermost first: a parent cannot go while it has children
        db.delete(by_id[i])
        db.flush()
    db.commit()
    from .files import remove_photo_files
    for photo in photos:
        remove_photo_files(photo)
    if parts:
        reindex_parts(db, Part.id.in_([p.id for p in parts]))  # parts are found by their location too
    return len(parts)


def stored_inside(db: Session, loc: Location) -> tuple[int, int]:
    """(parts, locations) inside a location, with everything nested: what deleting it touches."""
    ids = location_descendant_ids(loc)
    return db.scalar(select(func.count()).select_from(Part).where(Part.location_id.in_(ids))) or 0, len(ids) - 1
