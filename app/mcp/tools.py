"""What Claude can do with the inventory through MCP. The same domain functions as the pages and the API:
the same checks, the same stock log. Deleting is left to the site on purpose."""
import json
import logging
import re
from dataclasses import dataclass
from typing import Callable

from sqlalchemy.orm import Session

from ..api.schemas import category_out, part_out
from ..db import SessionLocal
from ..domain import ValidationError, bom, files
from ..domain import categories as C
from ..domain import locations as L
from ..domain import parts as P
from ..domain.attributes import KINDS
from ..domain.duplicates import find_duplicates
from ..domain.guess import guess_category
from ..domain.search.query import search_parts
from ..i18n import _
from ..models import AttributeDef, Category, Location, Part
from ..units import canonical_unit
from . import upload

log = logging.getLogger(__name__)

INSTRUCTIONS = """EPManager is a home inventory of electronic components: parts with a category, typed fields \
(resistance, package…), a quantity, a storage location, a price and datasheets.

When the user tells you about parts they got, used or found:
- Search first (search_parts): if the part is already there, change its quantity (adjust_stock) instead of creating \
a second card. create_part refuses a likely duplicate and shows it; pass allow_duplicate only if the user confirms \
it is a different part.
- For a new part pick the most specific category (list_categories, or guess_category from the name) and fill its \
fields by the keys from get_category. Values may be written as people write them: 4k7, 100n, 2u2, 1/4, 0805.
- Try to fill every field of the category, the package above all: from what the user said, the marking (NE555P is \
DIP-8) and what you know of the part's datasheet. create_part and update_part return empty_fields: fill what you can \
with update_part, ask the user about the package if it does not follow from the marking, and leave the rest empty. \
Never guess a value.
- Locations are paths like "Storage / Cabinet / Drawer 2" (list_locations); create one only if the user asks. \
update_location renames one or changes its description (what is kept there): a description replaces the whole text, \
so keep what should stay.
- Create, rename or move a category, or change its fields, only when the user asks (list_categories and get_category \
first: a suitable one may be there already).
- From a photo of a part, read the marking and fill what you can; say what you could not read.
- To keep a photo the user sent in the chat, call photo_upload_link: the file itself cannot go through MCP.
- For production (a board, N boards, or "take these parts"): check_parts_list first, show the user what will be
  taken and what is short, and call take_parts only after they agree. It takes everything or nothing.
- Tell the user briefly what was changed, with the part's link."""


@dataclass
class Tool:
    name: str
    title: str
    description: str
    properties: dict
    required: tuple
    read_only: bool
    fn: Callable

    def spec(self) -> dict:
        return {"name": self.name, "title": self.title, "description": self.description,
                "inputSchema": {"type": "object", "properties": self.properties, "required": list(self.required)},
                "annotations": {"title": self.title, "readOnlyHint": self.read_only, "destructiveHint": False,
                                "openWorldHint": self.name in ("add_datasheet", "add_photo")}}


TOOLS: dict[str, Tool] = {}


def tool(name: str, title: str, description: str, properties: dict | None = None, required=(), read_only=True):
    def deco(fn):
        TOOLS[name] = Tool(name, title, description, properties or {}, tuple(required), read_only, fn)
        return fn
    return deco


class _Site:
    """part_out() builds links from request.base_url; here it is the site's address."""

    def __init__(self, url: str, own_url: str = ""):
        self.base_url = url.rstrip("/") + "/"
        self.own_url = (own_url or url).rstrip("/")  # this MCP server's address, as the client reached it


_int = P.whole_number  # 2.7 pieces or part 1.5 is a mistake to tell about, not 2 and 1


def _count(v) -> int:
    n = _int(v)
    if n < 1:
        raise ValueError("a quantity must be 1 or more")
    return n


def _part(db: Session, part_id) -> Part:
    p = P.get_part(db, _int(part_id), full=True)
    if not p:
        raise ValidationError(_("Part not found"))
    return p


def _category(db: Session, ref) -> Category:
    cat = C.get_category(db, ref)
    if not cat:
        raise ValidationError(_("Category “{category}” not found", category=ref))
    return cat


def _location_name(name, parent: Location | None) -> str:
    """The name alone: a whole path given by mistake would become "Storage / Storage / Drawer 2"."""
    name = str(name).strip()
    start = L._path_key(parent.path) + " / " if parent else ""
    if " / " in name or start and L._path_key(name).startswith(start):
        raise ValidationError(f"“{name}” is a path: give only the name of the location itself")
    return name


def _category_name(db: Session, name, parent: Category | None, cat: Category | None = None) -> str:
    """Two categories with one name side by side: the assistant has most likely missed the one that is there."""
    name = str(name).strip()
    for c in parent.children if parent else C.root_categories(db):
        if c is not cat and c.name.strip().casefold() == name.casefold():
            raise ValidationError(f"There is a category “{c.name}” here already: {c.slug}")
    return name


PREFIXED_UNIT = re.compile(r"([pnuµμmkMGпнмкМГ])(.+)")


def _unit(text: str) -> str:
    """Values are stored in the unit itself (4k7 → 4700 Ω), so in a field in kΩ "4k7" would be 4700 kΩ."""
    m = PREFIXED_UNIT.fullmatch(text)
    if m and canonical_unit(m[2]) in ("Ω", "F", "H", "V", "A", "W", "Hz"):
        raise ValidationError(f"Give the unit without a prefix: {canonical_unit(m[2])}, not {text}. "
                              "Values are then written as 4k7, 100n, 3.3m")
    return text


def _brief(p: Part, site: _Site) -> dict:
    """A part in a few words, for lists."""
    d = part_out(p, site)
    keep = ("id", "url", "name", "mpn", "category", "quantity", "location", "location_deleted", "price", "currency",
            "condition", "manufacturer")
    out = {k: d[k] for k in keep if d.get(k) not in (None, "")}
    out["attrs"] = {k: a["display"] for k, a in d["attrs"].items()}
    return out


def _empty_fields(p: Part) -> dict:
    """The fields of the category without a value. Nothing is required on the site; this only reminds the assistant."""
    empty = [a for a in p.category.fields if (p.attrs or {}).get(a.key) in (None, "")]
    if not empty:
        return {}
    return {"empty_fields": [{"key": a.key, "name": a.name, "kind": a.kind}
                             | ({"unit": a.unit} if a.unit else {})
                             | ({"choices": a.choice_list} if a.choice_list else {}) for a in empty],
            "empty_fields_hint": "Fill those you know for sure from the marking or the datasheet (update_part). If the "
                                 "package is among them and does not follow from the marking, ask the user. Do not guess; "
                                 "the rest may stay empty."}


S = {"type": "string"}
INT = {"type": "integer"}
PART_FIELDS = {
    "category": {**S, "description": "The category's slug (the most specific one, from list_categories), e.g. 'resistors-tht'"},
    "name": {**S, "description": "Name, e.g. 'Resistor 10 kΩ' or 'NE555P timer'"},
    "mpn": {**S, "description": "Marking / part number, e.g. 'BC547B'"},
    "manufacturer": {**S, "description": "Manufacturer (created if new)"},
    "condition": {**S, "enum": ["new", "used", ""], "description": "new or used; empty: not known"},
    "country": {**S, "description": "Country of origin"},
    "description": S,
    "quantity": {**INT, "minimum": 0, "description": "Pieces in stock"},
    "price": {"type": ["number", "string"], "description": "Price per piece: 0.05, or a lot price / pieces: '2.5/1000'"},
    "currency": {**S, "description": "E.g. 'UAH', 'USD', '$', 'грн'; the default one if not given"},
    "supplier_url": {**S, "description": "Where it was bought"},
    "location": {"type": ["string", "integer"], "description": "Storage location: path 'Storage / Cabinet' or id"},
    "notes": S,
    "kicad_symbol": {**S, "description": "KiCad symbol, e.g. 'Timer:NE555P' (resistors etc. get one automatically)"},
    "kicad_footprint": {**S, "description": "KiCad footprint, e.g. 'Package_DIP:DIP-8_W7.62mm'"},
    "attrs": {"type": "object", "additionalProperties": True,
              "description": "Field values by key from get_category, e.g. {'resistance': '4k7', 'power': '1/4', "
                             "'package': '0805'}. Fill all that are known, the package above all; in update_part an empty "
                             "value removes the field"},
}


def _data(args: dict) -> dict:
    return {k: v for k, v in args.items() if k in PART_FIELDS}


# ---------- reading ----------

@tool("search_parts", "Search parts",
      "Search the inventory. query understands values (4k7 = 4.7k = 4700) and typos; similar and nearest-value "
      "parts are listed separately. Without a query: everything in a category or location.",
      {"query": S, "category": {**S, "description": "Category slug; includes its subcategories"},
       "location": {"type": ["string", "integer"], "description": "Location path or id; includes those inside"},
       "low_stock": {"type": "boolean", "description": "Only parts running low"},
       "limit": {**INT, "minimum": 1, "maximum": 200, "default": 30}})
def search(db: Session, site: _Site, args: dict) -> dict:
    stmt = P.part_query()
    cat = None
    if args.get("category"):
        cat = C.get_category(db, args["category"])
        if not cat:
            raise ValidationError(_("Category “{category}” not found", category=args["category"]))
        stmt = stmt.where(Part.category_id.in_(C.category_descendant_ids(cat)))
    if args.get("location") not in (None, ""):
        loc = L.resolve_location(db, args["location"])
        stmt = stmt.where(Part.location_id.in_(L.location_descendant_ids(loc)))
    if args.get("low_stock"):
        stmt = stmt.where(P.low_stock_condition(db))
    query = str(args.get("query") or "").strip()
    found = search_parts(db, query, cat) if query else None
    if found:
        stmt = stmt.where(Part.id.in_([p.id for p in found["exact"]]))
    parts = list(db.scalars(stmt.order_by(Part.name)).all())
    if found:
        order = {p.id: i for i, p in enumerate(found["exact"])}
        parts.sort(key=lambda p: order.get(p.id, 0))
    limit = max(1, min(_int(args.get("limit") or 30), 200))
    out = {"count": len(parts), "items": [_brief(p, site) for p in parts[:limit]]}
    if found:
        if found["similar"]:
            out["similar"] = [_brief(p, site) for p in found["similar"][:10]]
        if found["nearest"]:
            out["nearest_values"] = [_brief(p, site) for p, _v, _u in found["nearest"][:10]]
    return out


@tool("get_part", "Get a part", "A part in full: all fields, KiCad names, files and the last stock changes.",
      {"id": INT}, ["id"])
def get_part(db: Session, site: _Site, args: dict) -> dict:
    return part_out(_part(db, args["id"]), site, full=True)


@tool("list_categories", "List categories",
      "All categories in tree order: slug, path, parts inside, and whether it is a leaf (put parts into leaves).")
def list_categories(db: Session, site: _Site, args: dict) -> list:
    counts = C.subtree_counts(db)
    return [{"slug": c.slug, "path": c.path, "parts": counts.get(c.id, 0), "leaf": not c.children}
            for c, _depth in C.category_tree(db)]


@tool("get_category", "Get a category's fields",
      "The fields of a category (with the inherited ones): key, name, kind, unit and choices. Use the keys in attrs.",
      {"category": {**S, "description": "Slug, name or id"}}, ["category"])
def get_category(db: Session, site: _Site, args: dict) -> dict:
    cat = _category(db, args["category"])
    return category_out(cat, C.subtree_counts(db).get(cat.id, 0))


@tool("guess_category", "Guess a category", "Guess the category from a name or marking: '10k' → resistors, "
      "'BC547' → bipolar transistors. category is null if it cannot be guessed.", {"text": S}, ["text"])
def guess(db: Session, site: _Site, args: dict) -> dict:
    cat = guess_category(db, str(args["text"]))
    return {"category": cat.slug if cat else None, "path": cat.path if cat else None}


@tool("list_locations", "List storage locations", "All storage locations: id, path and how many parts are there.")
def list_locations(db: Session, site: _Site, args: dict) -> list:
    counts = L.location_counts(db)
    return [{"id": loc.id, "path": loc.path, "parts": counts.get(loc.id, 0), "description": loc.description or None,
             "has_photo": bool(loc.photo)}
            for loc in L.all_locations(db)]


# ---------- changing ----------

@tool("create_part", "Create a part",
      "Add a new part. If a part with the same name or marking (and nothing telling them apart) exists, nothing "
      "is created and the existing ones are returned: then change their quantity instead, or repeat with "
      "allow_duplicate=true if the user says it is a different part. Give attrs too: get_category lists the fields."
      " Those left empty come back in empty_fields.",
      {**PART_FIELDS, "allow_duplicate": {"type": "boolean", "default": False}}, ["category", "name"], read_only=False)
def create_part(db: Session, site: _Site, args: dict) -> dict:
    data = _data(args)
    if not args.get("allow_duplicate"):
        cat = C.get_category(db, data.get("category"))
        try:
            condition = P._condition(str(data.get("condition") or ""))
        except ValidationError:
            condition = ""
        same = find_duplicates(db, name=str(data.get("name") or ""), mpn=str(data.get("mpn") or ""),
                               condition=condition, category=cat, attrs=data.get("attrs") or {})
        if same:
            return {"created": False,
                    "reason": "Looks like a part that is already there; adjust its quantity, or pass allow_duplicate",
                    "existing": [_brief(m.part, site) | {"sure": m.sure} for m in same]}
    p = P.create_part(db, data, note=P.NOTE_CREATED_API)
    p = _part(db, p.id)
    return {"created": True, "part": part_out(p, site, full=True), **_empty_fields(p)}


@tool("update_part", "Update a part", "Change only the fields given. A quantity set here goes to the stock log as "
      "'Edited'; to add or take pieces use adjust_stock.", {"id": INT, **PART_FIELDS}, ["id"], read_only=False)
def update_part(db: Session, site: _Site, args: dict) -> dict:
    p = _part(db, args["id"])
    P.update_part(db, p, _data(args), partial=True)
    p = _part(db, p.id)
    return {**part_out(p, site, full=True), **_empty_fields(p)}


@tool("adjust_stock", "Add or take pieces", "Add (+100) or take (-3) pieces, with a note for the stock log "
      "('for the power supply').", {"id": INT, "delta": INT, "note": S}, ["id", "delta"], read_only=False)
def adjust_stock(db: Session, site: _Site, args: dict) -> dict:
    p = P.adjust_quantity(db, _part(db, args["id"]), _int(args["delta"]), str(args.get("note") or ""))
    return _brief(p, site)


@tool("set_stock", "Set the count", "After a recount: exactly this many pieces. The difference goes to the stock log.",
      {"id": INT, "quantity": {**INT, "minimum": 0}, "note": S}, ["id", "quantity"], read_only=False)
def set_stock(db: Session, site: _Site, args: dict) -> dict:
    p = _part(db, args["id"])
    diff = P.set_quantity(db, p, _int(args["quantity"]), str(args.get("note") or ""))
    return {**_brief(p, site), "difference": diff}


@tool("move_parts", "Move parts", "Move parts to another storage location (an empty location: none).",
      {"ids": {"type": "array", "items": INT, "minItems": 1}, "location": {"type": ["string", "integer"]}},
      ["ids", "location"], read_only=False)
def move_parts(db: Session, site: _Site, args: dict) -> dict:
    loc = L.resolve_location(db, args.get("location"))
    n = P.move_parts(db, [_int(i) for i in args["ids"]], loc)
    return {"moved": n, "location": loc.path if loc else None}


@tool("create_location", "Create a storage location", "A new storage location, inside another one if parent is given.",
      {"name": S, "parent": {"type": ["string", "integer"], "description": "Parent location's path or id"},
       "description": S}, ["name"], read_only=False)
def create_location(db: Session, site: _Site, args: dict) -> dict:
    parent = L.resolve_location(db, args.get("parent"))
    loc = L.save_location(db, None, _location_name(args["name"], parent), parent, str(args.get("description") or ""))
    return {"id": loc.id, "path": loc.path}


@tool("update_location", "Rename a location or change its description",
      "Change only what is given: the name, the description, or both. The description is replaced as a whole "
      "(list_locations shows the current one); an empty text clears it. The parts stay in the location. "
      "It is moved to another place in the tree only on the site.",
      {"location": {"type": ["string", "integer"], "description": "Location path or id"},
       "name": {**S, "description": "The new name of this location alone, not a path: 'Drawer 2'"}, "description": S},
      ["location"], read_only=False)
def update_location(db: Session, site: _Site, args: dict) -> dict:
    loc = L.resolve_location(db, args["location"])
    name, text = args.get("name"), args.get("description")
    if name is None and text is None:
        raise ValidationError("Nothing to change: give a new name, a description, or both")
    path, before = loc.path, loc.description or ""
    loc = L.save_location(db, loc, loc.name if name is None else _location_name(name, loc.parent), loc.parent,
                          before if text is None else str(text).strip())
    return {"id": loc.id, "path": loc.path, "previous_path": path,
            "description": loc.description, "previous_description": before}


FIELD = {"key": {**S, "description": "A code in Latin letters: voltage, rds_on. It cannot be changed later here"},
         "name": S,
         "kind": {**S, "enum": list(KINDS), "description": "Values are converted when a number becomes text or back"},
         "unit": {**S, "description": "For a number: Ω, F, H, V, A, W, Hz, %, mm… without a prefix: Ω, not kΩ"},
         "choices": {"type": "array", "items": S, "description": "For kind=choice: the whole list of options"},
         "in_list": {"type": "boolean", "description": "Show it in the lists of parts (default true)"}}


def _field(given, old: AttributeDef | None, sort: int) -> C.AttrSpec:
    """A new field, or an old one with only the given properties changed."""
    unknown = set(given) - set(FIELD)
    if unknown:
        raise ValidationError(f"Unknown properties of a field: {', '.join(sorted(map(str, unknown)))}")
    given = {k: v for k, v in given.items() if v is not None}
    if not isinstance(given.get("in_list", True), bool):
        raise ValidationError("in_list must be true or false")
    if not isinstance(given.get("choices", []), list):
        raise ValidationError("choices must be a list of texts")
    spec = (C.AttrSpec(key=old.key, name=old.name, kind=old.kind, unit=old.unit, choices=old.choices,
                       in_list=old.in_list, sort=old.sort, id=old.id) if old else
            C.AttrSpec(key=str(given["key"]).strip(), name=str(given["name"]), sort=sort))
    for k in ("name", "kind", "unit"):
        if k in given:
            setattr(spec, k, str(given[k]).strip())
    if spec.unit != (old.unit if old else ""):
        _unit(spec.unit)
    if "choices" in given:
        spec.choices = "\n".join(str(x) for x in given["choices"])
    spec.in_list = given.get("in_list", spec.in_list)
    return spec


@tool("create_category", "Create a category",
      "A new category, inside another one if parent is given; it has the parent's fields from the start. "
      "Its own fields are added with update_category.",
      {"name": S, "slug": {**S, "description": "A unique code: lowercase Latin letters, digits and hyphens, e.g. 'mosfet'"},
       "parent": {**S, "description": "The parent category's slug; empty: a top-level one"}},
      ["name", "slug"], read_only=False)
def create_category(db: Session, site: _Site, args: dict) -> dict:
    parent = _category(db, args["parent"]) if args.get("parent") not in (None, "") else None
    cat = C.save_category(db, None, C.CategorySpec(name=_category_name(db, args["name"], parent), slug=str(args["slug"]).strip(),
                                                   parent=parent, sort=C.next_sort(db, parent)), [])
    return category_out(cat, 0)


@tool("update_category", "Rename or move a category, change its fields",
      "Change only what is given. Its parts and subcategories stay in it. A field is changed in the category it belongs "
      "to (inherited=true in get_category: in a parent), and the change applies to all subcategories. Nothing is "
      "deleted: fields are removed only on the site, and a change that would hide or spoil filled values of parts is "
      "refused.",
      {"category": {**S, "description": "Slug, name or id"}, "name": {**S, "description": "A new name"},
       "parent": {**S, "description": "Move it into this category (slug); an empty text: to the top level"},
       "add_fields": {"type": "array", "description": "New fields; kind is text if not given",
                      "items": {"type": "object", "properties": FIELD, "required": ["key", "name"]}},
       "change_fields": {"type": "array", "description": "Fields found by key, with only the properties to change",
                         "items": {"type": "object", "properties": FIELD, "required": ["key"]}}},
      ["category"], read_only=False)
def update_category(db: Session, site: _Site, args: dict) -> dict:
    cat = _category(db, args["category"])
    add, change = args.get("add_fields") or [], args.get("change_fields") or []
    if args.get("name") is None and args.get("parent") is None and not add and not change:
        raise ValidationError("Nothing to change: give a name, a parent, add_fields or change_fields")
    if not all(isinstance(x, list) and all(isinstance(f, dict) for f in x) for x in (add, change)):
        raise ValidationError("add_fields and change_fields must be lists of objects")
    own = {a.key: a for a in cat.attributes}
    changes = {str(f["key"]).strip(): f for f in change}
    if len(changes) < len(change):
        raise ValidationError("A field is given twice in change_fields")
    for key in changes.keys() - own.keys():
        owner = next((c for c in cat.ancestors if any(a.key == key for a in c.attributes)), None)
        raise ValidationError(f"The field “{key}” belongs to the category “{owner.slug}”: change it there" if owner else
                              f"There is no field “{key}” here. The fields: {', '.join(own) or 'none'}")
    last = max((a.sort for a in own.values()), default=-10)
    specs = [_field(changes.get(k, {}), a, a.sort) for k, a in own.items()]
    specs += [_field(f, None, last + 10 * i) for i, f in enumerate(add, 1)]
    parent = cat.parent if args.get("parent") is None else _category(db, args["parent"]) if args["parent"] != "" else None
    path, moved = cat.path, parent is not cat.parent
    name = cat.name if args.get("name") is None else str(args["name"]).strip()
    if moved or name != cat.name:
        _category_name(db, name, parent, cat)
    spec = C.CategorySpec(name=name, slug=cat.slug, parent=parent, icon=cat.icon, sort=C.next_sort(db, parent) if moved else cat.sort, description=cat.description)
    C.validate_category(db, cat, spec, specs)
    kinds = {a.key: (a.kind, a.unit) for a in (parent.fields if parent else [])} | {s.key: (s.kind, s.unit) for s in specs}
    bad = C.values_not_fitting(db, cat, kinds)
    if bad:
        raise ValidationError("Not changed: parts have values that do not fit the new kind of the field: "
                              + "; ".join(f"{f} ({len(v)} parts, e.g. {', '.join(v[:3])})" for f, v in bad.items())
                              + ". Correct the values first, or tell the user; it can be done on the site.")
    if moved:
        hidden = C.hidden_by_move(db, cat, parent, [s.key for s in specs])
        if hidden:
            raise ValidationError("Not moved: its parts have values in fields that come from the parent categories and "
                                  "are not there in the new place: "
                                  + ", ".join(f"{name} ({n} parts)" for name, n in hidden.items())
                                  + ". Tell the user; it can be moved on the site.")
    cat = C.save_category(db, cat, spec, specs)
    return {**category_out(cat, C.subtree_counts(db).get(cat.id, 0)), "previous_path": path}


@tool("add_photo", "Set a part's photo", "Download a picture (a direct link to a JPG, PNG, WEBP or GIF, not to a web "
      "page) and make it the part's photo. If the part has a photo already, ask the user and pass replace=true: "
      "the old one is gone for good.",
      {"id": INT, "url": S, "replace": {"type": "boolean", "default": False}}, ["id", "url"], read_only=False)
def add_photo(db: Session, site: _Site, args: dict) -> dict:
    p = _part(db, args["id"])
    if p.photo and args.get("replace") is not True:
        raise ValidationError(_("There is a photo already: ask the user, and pass replace=true to replace it"))
    files.save_photo(db, p, files.download_photo(str(args["url"])))
    return {"id": p.id, "name": p.name, "photo_url": part_out(p, site)["photo_url"]}


@tool("photo_upload_link", "Get a link to upload a photo",
      "For a photo the user has (sent in the chat, on the phone, in a file): a one-time link that adds it to one part "
      "(id) or one storage location (location). If you can run commands and have the file, send it yourself: "
      "curl -F photo=@FILE URL. Otherwise give the user the link: they open it and choose the photo. "
      "For a picture that is on the internet use add_photo. If there is a photo already, ask the user and pass "
      "replace=true: the old one is gone for good.",
      {"id": {**INT, "description": "The part's id"},
       "location": {"type": ["string", "integer"], "description": "Or a storage location: path or id"},
       "replace": {"type": "boolean", "default": False}}, read_only=False)
def photo_upload_link(db: Session, site: _Site, args: dict) -> dict:
    has_part, has_place = args.get("id") not in (None, ""), args.get("location") not in (None, "")
    if has_part == has_place:
        raise ValidationError("Give either id (a part) or location")
    target = _part(db, args["id"]) if has_part else L.resolve_location(db, args["location"])
    if target.photo and args.get("replace") is not True:
        raise ValidationError(_("There is a photo already: ask the user, and pass replace=true to replace it"))
    raw = upload.create_link(db, target, args.get("replace") is True)
    return {"url": f"{site.own_url}/upload/{raw}", "for": target.name if has_part else target.path,
            "valid_minutes": upload.MINUTES, "uses": 1}


@tool("add_datasheet", "Attach a datasheet", "Download a file (a direct link to a PDF) and attach it to a part.",
      {"id": INT, "url": S, "title": S}, ["id", "url"], read_only=False)
def add_datasheet(db: Session, site: _Site, args: dict) -> dict:
    p = _part(db, args["id"])
    url = str(args["url"]).strip()
    data, name = files.download_url(url)
    files.save_attachment(db, p, data, name, title=str(args.get("title") or ""), kind="datasheet", source_url=url)
    return part_out(_part(db, p.id), site, full=True)["attachments"]


# ---------- production ----------

LINE = {"type": "object", "properties": {
    "id": {**INT, "description": "The EPManager part id, if known"},
    "value": {**S, "description": "From a BOM: the value, e.g. '10k', '100n'"},
    "footprint": {**S, "description": "From a BOM: the KiCad footprint, e.g. 'Resistor_SMD:R_0805_2012Metric' or just 'R_0805'"},
    "mpn": {**S, "description": "From a BOM: the marking / part number"},
    "refs": {**S, "description": "References, e.g. 'R1,R2' (only to show)"},
    "qty": {**INT, "minimum": 1, "description": "Pieces per board"}}, "required": ["qty"]}


@tool("check_parts_list", "Check a parts list against the stock",
      "For a board's parts list (from a KiCad BOM or said by the user): which stock parts they are, how many "
      "the boards need, and what is short. Lines without an id are found by mpn, or by value and footprint; "
      "unclear ones come back with candidates and the reason. A line may be filled from several cards of the same "
      "part (see take): new ones first, used ones only with allow_used. Changes nothing.",
      {"lines": {"type": "array", "items": LINE, "minItems": 1}, "boards": {**INT, "minimum": 1, "default": 1},
       "allow_used": {"type": "boolean", "default": False, "description": "Take used parts when new ones are not enough: ask the user"}},
      ["lines"])
def check_parts_list(db: Session, site: _Site, args: dict) -> dict:
    boards = max(1, _int(args.get("boards") or 1))
    lines = [bom.Line(refs=bom._expand(str(x.get("refs") or "")), qty=_count(x["qty"]), value=str(x.get("value") or ""),
                      footprint=str(x.get("footprint") or ""), mpn=str(x.get("mpn") or ""),
                      part_id=_int(x["id"]) if x.get("id") not in (None, "") else None,
                      how="id" if x.get("id") not in (None, "") else "") for x in args["lines"]]
    for line in lines:
        if line.part_id is not None and not P.get_part(db, line.part_id):
            if not line.value and not line.mpn:  # nothing else to find it by
                raise ValidationError(_("Part not found") + f": {line.part_id}")
            line.part_id, line.how = None, ""
    parts = bom.plan(db, lines, boards, bool(args.get("allow_used")))
    want: dict[int, int] = {}
    short: dict[int, int] = {}
    for line in lines:
        for pid, n in line.takes.items():
            want[pid] = want.get(pid, 0) + n
        if line.short:
            short[line.part_id] = short.get(line.part_id, 0) + line.short
    out = []
    for line in lines:
        row = {"refs": ",".join(line.refs), "qty_per_board": line.qty, "value": line.value or None}
        if line.part_id is not None:
            row |= {"part": _brief(_part(db, line.part_id), site), "found_by": line.how or "id",
                    "needed": line.qty * boards, "short_by": line.short,
                    "take": [{"id": pid, "name": parts[pid].name, "quantity": n, "condition": parts[pid].condition or None}
                             for pid, n in line.takes.items()]}
            if line.short:  # what else there is: used ones, and doubtful ones with the reason
                row["also"] = [_brief(_part(db, f.part_id), site) | {"why_not": f.why or "used"} for f in line.fits + line.offers
                               if f.part_id not in line.takes and parts[f.part_id].quantity > 0]
        else:
            row["part"] = None
            row["candidates"] = [_brief(_part(db, f.part_id), site) | {"why_unsure": f.why} for f in line.offers]
        out.append(row)
    return {"boards": boards, "lines": out, "to_take": [{"id": k, "quantity": v} for k, v in want.items()],
            "short": [{"id": k, "short_by": v} for k, v in short.items()], "can_take": bool(want) and not short}


@tool("take_parts", "Take parts from stock",
      "Take several parts at once (e.g. what check_parts_list gave as to_take), with one note for the stock log. "
      "All or nothing: if one part is short, nothing is taken. Ask the user before calling it.",
      {"items": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
          "id": INT, "quantity": {**INT, "minimum": 1}}, "required": ["id", "quantity"]}},
       "note": {**S, "description": "For the stock log, e.g. 'Power supply rev.2 × 5'"}},
      ["items", "note"], read_only=False)
def take_parts(db: Session, site: _Site, args: dict) -> dict:
    want: dict[int, int] = {}
    for item in args["items"]:
        pid = _int(item["id"])
        want[pid] = want.get(pid, 0) + _count(item["quantity"])
    n = bom.take(db, want, str(args.get("note") or ""))
    return {"taken": n, "parts": [_brief(p, site) for p in P.load_parts(db, list(want))]}


# ---------- calling ----------

def _text(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def call(name: str, args: dict, site_url: str, own_url: str = "") -> dict:
    """Runs a tool; a mistake in the data comes back as a tool error Claude can read and fix."""
    t = TOOLS[name]
    missing = [k for k in t.required if args.get(k) in (None, "") and not (k == "location" and k in args)]
    if missing:
        return _text("Missing: " + ", ".join(missing), True)
    with SessionLocal() as db:
        try:
            P.low_stock_limit(db)  # this may be a process of its own: the limit is changed in the site's one
            out = t.fn(db, _Site(site_url, own_url), args)
        except ValidationError as e:
            db.rollback()
            return _text(str(e), True)
        except KeyError as e:
            db.rollback()
            return _text(f"Missing: {e.args[0]}" if e.args else "Bad arguments", True)
        except (AttributeError, TypeError, ValueError, OverflowError) as e:
            if isinstance(e, AttributeError):  # text where an object should be; but it may be our own mistake too
                log.exception("MCP tool %s failed", name)
            db.rollback()
            db.rollback()
            return _text(f"Bad arguments: {e}", True)
        except Exception:
            db.rollback()
            log.exception("MCP tool %s failed", name)
            return _text("Internal error, see the server log", True)
    return _text(json.dumps(out, ensure_ascii=False, default=str))
