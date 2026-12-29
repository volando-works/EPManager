"""Part lists: filters by field and sorting."""
from .. import units
from ..i18n import N_
from ..models import Category, Part
from .attributes import YES_WORDS
from .categories import subtree_fields

# sort code -> label in "Sort: by …" (translated where shown)
SORTS = {"name": N_("by name"), "qty": N_("by quantity"), "new": N_("newest first"), "loc": N_("by location")}


def num_attr(p: Part, key: str) -> float | None:
    v = (p.attrs or {}).get(key)
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def tree_key(cat: Category) -> tuple:
    """The category's place in the tree: the order of every ancestor and of the category itself.
    cat.sort alone is not enough: subcategories of different sections share it (0, 10…)."""
    return tuple((c.sort, c.name.lower(), c.id) for c in cat.ancestors + [cat])


def first_number_field(cat: Category):
    return next((a for a in cat.fields if a.kind == "number"), None)


def filter_by_attrs(parts: list[Part], category: Category, params: dict) -> list[Part]:
    """Category filters: f_<key> (exact match), f_<key>_min / f_<key>_max (range).
    A parent category also filters by its subcategories' fields (e.g. f_resistance in "Resistors")."""
    result = parts
    for adef in subtree_fields(category):
        if adef.kind == "number":
            lo, hi = params.get(f"f_{adef.key}_min"), params.get(f"f_{adef.key}_max")
            exact = params.get(f"f_{adef.key}")
            try:
                if exact:
                    v = units.parse_value(exact, adef.unit)
                    result = [p for p in result if num_attr(p, adef.key) is not None
                              and abs(num_attr(p, adef.key) - v) <= abs(v) * 1e-6 + 1e-15]
                if lo:
                    v = units.parse_value(lo, adef.unit)
                    # "from 0" must keep zero values too (a 0 Ω jumper)
                    result = [p for p in result if num_attr(p, adef.key) is not None
                              and num_attr(p, adef.key) >= v - abs(v) * 1e-9]
                if hi:
                    v = units.parse_value(hi, adef.unit)
                    result = [p for p in result if num_attr(p, adef.key) is not None
                              and num_attr(p, adef.key) <= v + abs(v) * 1e-9]
            except ValueError:
                continue
        else:
            val = params.get(f"f_{adef.key}")
            if val:
                if adef.kind == "bool":
                    want = val.lower() in YES_WORDS
                    result = [p for p in result if bool((p.attrs or {}).get(adef.key)) == want]
                else:
                    result = [p for p in result if str((p.attrs or {}).get(adef.key, "")).lower() == val.lower()]
    return result


def distinct_values(parts: list[Part], key: str) -> list[str]:
    vals = {str(p.attrs.get(key)) for p in parts if p.attrs and p.attrs.get(key) not in (None, "")}
    return sorted(vals, key=str.lower)


def sort_parts(parts: list[Part], sort: str, category: Category | None) -> list[Part]:
    """sort: name | qty | new | loc | a_<field key> | '' (by the first value field, then by name)."""
    if sort == "qty":
        return sorted(parts, key=lambda p: p.quantity)
    if sort == "new":
        return sorted(parts, key=lambda p: p.id, reverse=True)
    if sort == "loc":
        return sorted(parts, key=lambda p: (p.location.path.lower() if p.location else "\uffff", p.name.lower()))
    if sort.startswith("a_") and category:
        key = sort[2:]
        adef = next((a for a in category.fields if a.key == key), None)
        if adef:
            def k(p):
                v = (p.attrs or {}).get(key)
                if v is None or v == "":
                    return (1, 0, "")
                if adef.kind == "number":
                    n = num_attr(p, key)  # after the field kind changed, text may still be there
                    return (0, n, "") if n is not None else (0, float("inf"), str(v).lower())
                return (0, 0, str(v).lower())
            return sorted(parts, key=k)
    if category and sort != "name":
        # by value: for each part, the first number field of its own category
        # (in a parent category: by subcategory first, then by value inside it)
        def by_value(p):
            f = first_number_field(p.category)
            v = num_attr(p, f.key) if f else None
            return (() if p.category_id == category.id else tree_key(p.category), v is None, v or 0, p.name.lower())
        return sorted(parts, key=by_value)
    return sorted(parts, key=lambda p: p.name.lower())


def sort_for_location(parts: list[Part], loc_id: int) -> list[Part]:
    """A location page: by category, what lies right here first, then by value and name."""
    def key(p):
        f = first_number_field(p.category)
        v = num_attr(p, f.key) if f else None
        return (tree_key(p.category), p.location_id != loc_id, v is None, v or 0, p.name.lower())
    return sorted(parts, key=key)
