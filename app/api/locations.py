"""Storage locations."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..auth import require_api_write
from ..db import get_db
from ..domain import ValidationError
from ..domain import locations as L
from .common import bad
from .schemas import LocationIn

router = APIRouter()


@router.get("/locations", summary="Storage locations")
def api_locations(db: Session = Depends(get_db)):
    counts = L.location_counts(db)
    return [{"id": loc.id, "name": loc.name, "path": loc.path, "parent_id": loc.parent_id,
             "description": loc.description, "parts": counts.get(loc.id, 0)} for loc in L.all_locations(db)]


@router.post("/locations", summary="Create a storage location")
def api_location_create(body: LocationIn, request: Request, db: Session = Depends(get_db)):
    require_api_write(request)
    try:
        parent = L.resolve_location(db, body.parent)
        loc = L.save_location(db, None, body.name, parent, body.description)
    except ValidationError as e:
        db.rollback()
        bad(e)
    return {"id": loc.id, "name": loc.name, "path": loc.path, "parent_id": loc.parent_id}
