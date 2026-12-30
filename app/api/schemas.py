"""What the API accepts and returns."""
from typing import Any

from fastapi import Request
from pydantic import BaseModel, Field

from ..domain import kicad
from ..domain.attributes import display_attr
from ..models import Category, Part


class PartIn(BaseModel):
    category: str | int | None = Field(None, description="The category's slug, name or id, e.g. 'resistors-tht'")
    name: str | None = Field(None, description="Name, e.g. 'Resistor 10 kΩ'")
    mpn: str | None = Field(None, description="Marking / part number, e.g. 'BC547B'")
    manufacturer: str | None = Field(None, description="Manufacturer (created automatically)")
    condition: str | None = Field(None, description="Condition: new or used; Ukrainian words like 'новий', 'б/у' work too")
    country: str | None = Field(None, description="Country of origin, e.g. 'China'")
    description: str | None = None
    quantity: int | None = None
    price: float | str | None = Field(None, description="Price per piece: 0.00005, or the price of a lot / pieces: '2.5/1000'")
    currency: str | None = Field(None, description="E.g. '$', 'USD', 'грн'; the default one from the settings if not given")
    supplier_url: str | None = None
    location: str | int | None = Field(None, description="The location's id or path, e.g. 'Storage / Cabinet'")
    notes: str | None = None
    kicad_symbol: str | None = Field(None, description="KiCad symbol, e.g. 'Timer:NE555P'; empty: picked automatically if possible")
    kicad_footprint: str | None = Field(None, description="KiCad footprint, e.g. 'Package_DIP:DIP-8_W7.62mm'; empty: by the package")
    attrs: dict[str, Any] | None = Field(None, description="Fields: {'resistance': '4k7', 'power': '1/4'}")


class AdjustIn(BaseModel):
    delta: int = Field(..., description="+400 to add, -3 to take")
    note: str = ""


class LocationIn(BaseModel):
    name: str
    parent: str | int | None = Field(None, description="The parent location's id or path")
    description: str = ""


class AttrDefIn(BaseModel):
    key: str = Field(..., description="A code in Latin letters: voltage, rds_on")
    name: str
    kind: str = Field("text", description="number | text | choice | bool")
    unit: str = Field("", description="For number: Ω, F, H, V, A, W, Hz, %… (Ukrainian Ом, Ф, В… are accepted too)")
    choices: list[str] = []
    in_list: bool = True


class CategoryIn(BaseModel):
    name: str
    slug: str = Field(..., description="A code in Latin letters, e.g. 'mosfet'")
    parent: str | int | None = Field(None, description="The parent category's slug or id")
    icon: str = Field("", description="A schematic symbol: resistors, capacitors, diodes, transistors, ics, mcu…; "
                                       "'letter' for the first letter of the name; empty: automatic")
    attributes: list[AttrDefIn] = []



def part_out(p: Part, request: Request, full: bool = False) -> dict:
    base = str(request.base_url).rstrip("/")
    attrs = {}
    for a in p.category.fields:
        v = (p.attrs or {}).get(a.key)
        if v is not None and v != "":
            attrs[a.key] = {"name": a.name, "value": v, "display": display_attr(a, v)}
    d = {
        "id": p.id,
        "url": f"{base}/p/{p.id}",
        "category": p.category.slug,
        "category_name": p.category.name,
        "category_path": p.category.path,
        "name": p.name,
        "mpn": p.mpn,
        "manufacturer": p.manufacturer.name if p.manufacturer else None,
        "condition": p.condition or None,
        "country": p.country or None,
        "quantity": p.quantity,
        "low_stock": p.low_stock,
        "price": p.price,
        "currency": p.currency,
        "location_id": p.location_id,
        "location": p.location.path if p.location else None,
        "location_deleted": p.former_location or None,  # where it was, if that location was deleted
        "attrs": attrs,
        "photo_url": f"{base}/media/{p.photo}" if p.photo else None,
    }
    if full:
        d.update({
            "description": p.description,
            "supplier_url": p.supplier_url,
            "notes": p.notes,
            "kicad_symbol": p.kicad_symbol,
            "kicad_footprint": p.kicad_footprint,
            "kicad": {"symbol": kicad.symbol_of(p) or None, "footprint": kicad.footprint_of(p) or None},  # what KiCad gets
            "attachments": [{"id": a.id, "title": a.title, "kind": a.kind, "size": a.size,
                             "url": f"{base}/media/{a.path}", "source_url": a.source_url}
                            for a in p.attachments],
            "movements": [{"delta": m.delta, "quantity_after": m.quantity_after, "note": m.note, "kind": m.kind,
                           "at": m.created_at.isoformat()} for m in p.movements[:20]],
            "created_at": p.created_at.isoformat(),
            "updated_at": p.updated_at.isoformat(),
        })
    return d


def category_symbol(c: Category) -> str:
    from ..web.common import _cat_symbol
    return _cat_symbol(c).removeprefix("cat-")


def category_out(c: Category, count: int | None = None) -> dict:
    own = {a.id for a in c.attributes}
    return {
        # the schematic symbol of the category ("resistors"…), "" for the first letter of its name
        "id": c.id, "slug": c.slug, "name": c.name, "path": c.path, "icon": category_symbol(c),
        "parent": c.parent.slug if c.parent else None,
        "children": [ch.slug for ch in c.children],
        "parts": count,
        "attributes": [{"key": a.key, "name": a.name, "kind": a.kind, "unit": a.unit,
                        "choices": a.choice_list, "in_list": a.in_list, "inherited": a.id not in own} for a in c.fields],
    }
