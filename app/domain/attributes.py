"""Part fields: parsing what was typed and showing it."""
from .. import units
from ..i18n import _
from ..models import AttributeDef, Category
from .errors import ValidationError

KINDS = ("number", "text", "choice", "bool")
YES_WORDS = ("1", "true", "on", "yes", "y", "+", "так", "sí", "ja", "tak", "evet", "oui", "sim", "ano")


def normalize_attr(adef: AttributeDef, raw):
    """Turns a typed value into what is stored in the database."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if adef.kind == "number":
        try:
            return units.parse_value(raw, adef.unit)
        except ValueError:
            raise ValidationError(_("{field}: cannot understand the value “{value}” (examples: 4k7, 100n, 0.25, 1/4)",
                                    field=adef.name, value=raw))
    if adef.kind == "bool":
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in YES_WORDS
    return str(raw).strip()


def normalize_attrs(category: Category, raw: dict) -> dict:
    out, errors = {}, []
    known = {a.key: a for a in category.fields}
    for key, value in (raw or {}).items():
        adef = known.get(key)
        if adef is None:
            errors.append(_("Category “{category}” has no field “{key}”. Available: {keys}",
                            category=category.name, key=key, keys=", ".join(known) or _("none")))
            continue
        try:
            v = normalize_attr(adef, value)
        except ValidationError as e:
            errors.extend(e.messages)
            continue
        if v is not None:
            out[key] = v
    if errors:
        raise ValidationError(*errors)
    return out


def display_attr(adef: AttributeDef, value) -> str:
    if value is None or value == "":
        return ""
    if adef.kind == "number":
        try:
            return units.format_value(value, adef.unit)
        except (TypeError, ValueError):
            return str(value)
    if adef.kind == "bool":
        return _("yes") if value else _("no")
    return str(value)


def short_attr(adef: AttributeDef, value) -> str:
    """Short form for a list row: '4.7 kΩ', 'Channels: 2', 'Rail-to-rail' (for yes/no)."""
    if value is None or value == "":
        return ""
    if adef.kind == "bool":
        return adef.name if value else ""
    if adef.kind == "number" and not adef.unit:
        return f"{adef.name}: {display_attr(adef, value)}"
    return display_attr(adef, value)


def input_attr(adef: AttributeDef, value) -> str:
    """The value for a form input: 4700 -> '4.7k'."""
    if value is None or value == "":
        return ""
    if adef.kind == "number":
        try:
            return units.input_value(value, adef.unit)
        except (TypeError, ValueError):
            return str(value)
    return str(value)
