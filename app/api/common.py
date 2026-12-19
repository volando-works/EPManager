from typing import NoReturn

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..domain.parts import get_part
from ..i18n import _
from ..models import Part


def bad(e: Exception | str) -> NoReturn:
    raise HTTPException(status_code=400, detail=str(e))


def part_or_404(db: Session, part_id: int) -> Part:
    p = get_part(db, part_id, full=True)
    if not p:
        raise HTTPException(404, _("Part not found"))
    return p
