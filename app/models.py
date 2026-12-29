from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, delete, event
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base
from .i18n import N_, gettext

# field kinds: code -> label (translated where shown)
ATTR_KINDS = {
    "number": N_("Number with unit"),
    "text": N_("Text"),
    "choice": N_("Choice from a list"),
    "bool": N_("Yes / no"),
}


# "Running low" means this many pieces or fewer (one rule for all parts).
# The value comes from the settings and is cached here for the whole process (loaded on start).
LOW_STOCK_DEFAULT = 5
low_stock_limit = LOW_STOCK_DEFAULT


# part condition: code in the database -> label (translated where shown)
CONDITIONS = {"new": N_("New"), "used": N_("Used")}


def now():
    return datetime.now().replace(microsecond=0)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class Category(Base):
    """A category or subcategory (a tree of any depth, like storage locations).
    Its own fields are in `attributes`; the full set for a part is `fields` (parents' + own)."""
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"), index=True)
    icon: Mapped[str] = mapped_column(String(16), default="📦")
    sort: Mapped[int] = mapped_column(Integer, default=100)
    description: Mapped[str] = mapped_column(Text, default="")

    parent: Mapped["Category | None"] = relationship(remote_side="Category.id", back_populates="children")
    children: Mapped[list["Category"]] = relationship(back_populates="parent", order_by="Category.sort, Category.name")
    attributes: Mapped[list["AttributeDef"]] = relationship(
        back_populates="category", cascade="all, delete-orphan",
        order_by="AttributeDef.sort, AttributeDef.id",
    )
    parts: Mapped[list["Part"]] = relationship(back_populates="category")

    @property
    def ancestors(self) -> list["Category"]:
        """From the root down to the parent (without the category itself)."""
        out, node, seen = [], self.parent, {self.id}
        while node is not None and node.id not in seen:
            seen.add(node.id)
            out.insert(0, node)
            node = node.parent
        return out

    @property
    def path(self) -> str:
        return " / ".join([a.name for a in self.ancestors] + [self.name])

    @property
    def fields(self) -> list["AttributeDef"]:
        """All fields of a part in this category: the parents' first, then its own."""
        out = []
        for c in self.ancestors + [self]:
            out.extend(c.attributes)
        return out


class AttributeDef(Base):
    """A field of a category: 'Resistance, Ω', 'Package', 'Transistor type'..."""
    __tablename__ = "attribute_defs"
    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(10), default="text")
    unit: Mapped[str] = mapped_column(String(16), default="")
    choices: Mapped[str] = mapped_column(Text, default="")  # one option per line
    in_list: Mapped[bool] = mapped_column(Boolean, default=True)  # show as a column in the parts table
    sort: Mapped[int] = mapped_column(Integer, default=100)

    category: Mapped[Category] = relationship(back_populates="attributes")

    @property
    def choice_list(self) -> list[str]:
        return [c.strip() for c in (self.choices or "").splitlines() if c.strip()]


class Location(Base):
    __tablename__ = "locations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="RESTRICT"), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    photo: Mapped[str] = mapped_column(String(200), default="")  # media/photos/loc…jpg: what the box looks like
    sort: Mapped[int] = mapped_column(Integer, default=0)  # the order on its level (dragged); by name when equal

    parent: Mapped["Location | None"] = relationship(remote_side="Location.id", back_populates="children")
    children: Mapped[list["Location"]] = relationship(back_populates="parent", order_by="Location.sort, Location.name")
    parts: Mapped[list["Part"]] = relationship(back_populates="location")

    @property
    def path(self) -> str:
        names, node, seen = [], self, set()
        while node is not None and node.id not in seen:
            seen.add(node.id)
            names.append(node.name)
            node = node.parent
        return " / ".join(reversed(names))


class Manufacturer(Base):
    __tablename__ = "manufacturers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    website: Mapped[str] = mapped_column(String(300), default="")


class Part(Base):
    __tablename__ = "parts"
    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    mpn: Mapped[str] = mapped_column(String(100), default="")  # marking / part number
    manufacturer_id: Mapped[int | None] = mapped_column(ForeignKey("manufacturers.id", ondelete="SET NULL"))
    condition: Mapped[str] = mapped_column(String(8), default="")  # new | used | "" (not specified)
    country: Mapped[str] = mapped_column(String(64), default="")   # country of origin
    description: Mapped[str] = mapped_column(Text, default="")
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    min_quantity: Mapped[int] = mapped_column(Integer, default=0)  # unused (the former per-part threshold)
    price: Mapped[float | None] = mapped_column(Float)  # price per piece
    currency: Mapped[str] = mapped_column(String(8), default="")
    supplier_url: Mapped[str] = mapped_column(String(500), default="")
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), index=True)
    # where it was, if that location was deleted: shown as "Location deleted" until the part gets a new place
    former_location: Mapped[str] = mapped_column(String(300), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    attrs: Mapped[dict] = mapped_column(JSON, default=dict)  # {key: number | string | bool}
    photo: Mapped[str] = mapped_column(String(300), default="")
    # names in the KiCad libraries ("Timer:NE555P"); empty = picked automatically, see domain/kicad.py
    kicad_symbol: Mapped[str] = mapped_column(String(200), default="")
    kicad_footprint: Mapped[str] = mapped_column(String(200), default="")
    search_text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    category: Mapped[Category] = relationship(back_populates="parts")
    manufacturer: Mapped[Manufacturer | None] = relationship()
    location: Mapped[Location | None] = relationship(back_populates="parts")
    attachments: Mapped[list["Attachment"]] = relationship(
        back_populates="part", cascade="all, delete-orphan", order_by="Attachment.id")
    movements: Mapped[list["StockMovement"]] = relationship(
        back_populates="part", cascade="all, delete-orphan", order_by="StockMovement.id.desc()")

    @property
    def condition_label(self) -> str:
        label = CONDITIONS.get(self.condition or "")
        return gettext(label) if label else ""

    @property
    def low_stock(self) -> bool:
        return self.quantity <= low_stock_limit


class Attachment(Base):
    """A datasheet or another file. The file itself is stored by its hash, so duplicates are kept once."""
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="datasheet")
    title: Mapped[str] = mapped_column(String(200), default="")
    path: Mapped[str] = mapped_column(String(300))  # relative to MEDIA_DIR
    original_name: Mapped[str] = mapped_column(String(300), default="")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size: Mapped[int] = mapped_column(Integer, default=0)
    source_url: Mapped[str] = mapped_column(String(1000), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    part: Mapped[Part] = relationship(back_populates="attachments")


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id", ondelete="CASCADE"), index=True)
    delta: Mapped[int] = mapped_column(Integer)
    quantity_after: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(300), default="")
    kind: Mapped[str] = mapped_column(String(16), default="", index=True)  # "production": taken for boards
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    part: Mapped[Part] = relationship(back_populates="movements")


class OAuthClient(Base):
    """A program that asked to use the MCP server (Claude registers itself, RFC 7591)."""
    __tablename__ = "oauth_clients"
    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    redirect_uris: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class OAuthToken(Base):
    """An authorization code, an access token or a refresh token of the MCP server. Only a hash is kept.
    `password_fp` ties it to the admin password: after a password change it stops working."""
    __tablename__ = "oauth_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))  # code | access | refresh
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), index=True)
    password_fp: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict] = mapped_column(JSON, default=dict)  # code: redirect_uri, code_challenge
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class UploadLink(Base):
    """A one-time link to add a photo to one part or location (app/mcp/upload.py). Only a hash is kept."""
    __tablename__ = "upload_links"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(8))  # part | location
    target_id: Mapped[int] = mapped_column(Integer)
    replace: Mapped[bool] = mapped_column(Boolean, default=False)
    password_fp: Mapped[str] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(DateTime)


@event.listens_for(Part, "after_delete")
@event.listens_for(Location, "after_delete")
def _end_upload_links(_mapper, conn, owner):
    """SQLite may give the id of the last deleted part to the next one: the link must not go over to it."""
    kind = "part" if isinstance(owner, Part) else "location"
    conn.execute(delete(UploadLink).where(UploadLink.kind == kind, UploadLink.target_id == owner.id))
