"""A one-time link for a photo. An assistant sees a photo from the chat but cannot pass the file on through MCP,
so it asks for a link (the tool photo_upload_link): the user opens it on the phone and chooses the photo, or a
program with the file sends it there by itself. The link is good for one photo of one part or location, for a
short time; it gives no other access. Only its hash is stored, and it ends when the admin password changes."""
import hmac
import secrets
from datetime import timedelta

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..auth import password_fingerprint
from ..config import MAX_UPLOAD_MB
from ..db import SessionLocal
from ..domain import ValidationError, files
from ..i18n import _
from ..models import Location, Part, UploadLink, now
from ..web.common import templates
from .oauth import _hash

router = APIRouter(include_in_schema=False)
TTL = timedelta(minutes=15)
MINUTES = int(TTL.total_seconds() // 60)


def create_link(db: Session, target: Part | Location, replace: bool) -> str:
    """The secret part of the address: /upload/<it>."""
    db.execute(delete(UploadLink).where(UploadLink.expires_at <= now()))
    raw = secrets.token_urlsafe(24)
    db.add(UploadLink(token_hash=_hash(raw), kind="part" if isinstance(target, Part) else "location",
                      target_id=target.id, replace=replace, password_fp=password_fingerprint(db),
                      expires_at=now() + TTL))
    db.commit()
    return raw


def _find(db: Session, raw: str) -> tuple[UploadLink | None, Part | Location | None]:
    link = db.scalar(select(UploadLink).where(UploadLink.token_hash == _hash(raw)))
    if link is None or link.expires_at <= now() or not hmac.compare_digest(link.password_fp, password_fingerprint(db)):
        return None, None
    target = db.get(Part if link.kind == "part" else Location, link.target_id)
    return (link, target) if target is not None else (None, None)


def _check_replace(link: UploadLink, target: Part | Location) -> None:
    if target.photo and not link.replace:  # it got a photo after the link was made
        raise ValidationError(_("There is a photo already, and this link is not for replacing it"))


def _answer(request: Request, status: int = 200, **ctx):
    """A page for a person; short JSON for a program (curl)."""
    if "text/html" in request.headers.get("accept", ""):
        out = templates.TemplateResponse(request, "photo_upload.html", {"minutes": MINUTES, **ctx}, status_code=status)
    elif status == 200:
        out = JSONResponse({"saved": bool(ctx.get("saved")), "name": ctx["name"]})
    else:
        out = JSONResponse({"error": ctx.get("error") or _("This link has ended")}, status)
    out.headers["Cache-Control"] = "no-store"
    return out


@router.get("/upload/{raw}", response_class=HTMLResponse)
def upload_page(raw: str, request: Request):
    """Only shows the form: a messenger that opens links for a preview does not use the link up."""
    with SessionLocal() as db:
        link, target = _find(db, raw)
        if link is None:
            return _answer(request, 404)
        try:
            _check_replace(link, target)
        except ValidationError as e:
            return _answer(request, 400, name=target.name, error=str(e), closed=True)
        return _answer(request, name=target.name, replaces=bool(target.photo))


def _save(raw: str, data: bytes) -> str | None:
    """Uses the link up and saves the photo, both or neither. The name of the part; None: the link has ended."""
    with SessionLocal() as db:
        link, target = _find(db, raw)
        if link is None:
            return None
        _check_replace(link, target)
    path = files.store_photo(target, data)  # seconds for a large photo: before the database is locked for writing
    done = False
    try:
        with SessionLocal() as db:
            link, target = _find(db, raw)
            # deleted by whoever is first, so two photos sent at once cannot both get through
            if link is None or not db.execute(delete(UploadLink).where(UploadLink.id == link.id)).rowcount:
                return None
            _check_replace(link, target)
            files.set_photo(db, target, path)
            done = True
            return target.name
    finally:
        if not done:
            files.remove_photo_files(path)


@router.post("/upload/{raw}", response_class=HTMLResponse)
async def upload_photo(raw: str, request: Request):
    def look():
        with SessionLocal() as db:
            link, target = _find(db, raw)
            return (target.name, bool(target.photo), bool(target.photo) and not link.replace) if link else None
    found = await run_in_threadpool(look)
    if found is None:  # before the file is read: anybody on the internet can send one here
        return _answer(request, 404)
    name, replaces, closed = found
    try:
        photo = (await request.form()).get("photo")
        if not getattr(photo, "filename", ""):
            raise ValidationError(_("Choose a photo"))
        saved = await run_in_threadpool(_save, raw, await photo.read(MAX_UPLOAD_MB * 1024 * 1024 + 1))
    except ValidationError as e:
        return _answer(request, 400, name=name, replaces=replaces, closed=closed, error=str(e))
    return _answer(request, name=saved, saved=True) if saved is not None else _answer(request, 404)
