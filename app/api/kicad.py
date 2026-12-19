"""KiCad HTTP library (read only). The address has the language, because KiCad does not send one."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..db import get_db
from ..domain import kicad as K
from ..i18n import DEFAULT, LANGUAGES, get_lang
from .common import part_or_404

router = APIRouter(prefix="/kicad")


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _lang(lang: str) -> str:
    return lang if lang in LANGUAGES else DEFAULT


@router.get("/epmanager.kicad_httplib", summary="The library file to add to KiCad",
            description="KiCad 8 or newer: Preferences → Manage Symbol Libraries.")
def kicad_library_file(request: Request):
    return JSONResponse(K.library_file(_base(request), get_lang()),
                        headers={"Content-Disposition": "attachment; filename=epmanager.kicad_httplib"})


@router.get("/{lang}/v1/", summary="KiCad: the list of endpoints")
def kicad_root(lang: str):
    return {"categories": "", "parts": ""}


@router.get("/{lang}/v1/categories.json", summary="KiCad: categories that hold parts")
def kicad_categories(lang: str, db: Session = Depends(get_db)):
    return K.list_categories(db)


@router.get("/{lang}/v1/parts/category/{category_id}.json", summary="KiCad: parts of a category")
def kicad_parts(lang: str, category_id: int, request: Request, db: Session = Depends(get_db)):
    return K.list_parts(db, category_id, _base(request), _lang(lang))


@router.get("/{lang}/v1/parts/{part_id}.json", summary="KiCad: a part with its symbol and footprint")
def kicad_part(lang: str, part_id: int, request: Request, db: Session = Depends(get_db)):
    return K.part_detail(db, part_or_404(db, part_id), _base(request), _lang(lang))
