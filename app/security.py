"""Protection that is the same for the whole site: requests from other sites, huge requests, guessing the
password, uploaded files that a browser could run."""
import time
from collections import OrderedDict
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.staticfiles import StaticFiles

from .config import MAX_UPLOAD_MB, PUBLIC_URL
from .i18n import _

MB = 1024 * 1024
HEADERS = {
    "X-Content-Type-Options": "nosniff",      # a file is what its type says, not what it looks like
    "X-Frame-Options": "SAMEORIGIN",          # the site cannot be hidden inside a page of another one
    "Referrer-Policy": "same-origin",
}


def _body_limit(path: str) -> int:
    """Uploads to the API are read before the password in them can be checked, so anybody can send them."""
    if path == "/build":
        return MAX_UPLOAD_MB * MB  # a KiCad schematic (admin only, checked first)
    if path.startswith("/p/"):
        return 8 * MAX_UPLOAD_MB * MB  # the part form (admin only, checked first): a photo, a datasheet, several files
    if path.startswith("/upload/"):
        return (MAX_UPLOAD_MB + 1) * MB  # a photo by a one-time link (the link is checked first)
    if path == "/locations/save":
        return (MAX_UPLOAD_MB + 1) * MB  # a location with its photo (admin only, checked first)
    if path.startswith("/api/") and path.endswith(("/photo", "/attachments")):
        return (MAX_UPLOAD_MB + 1) * MB
    return 2 * MB


class SecurityMiddleware:
    """A plain ASGI middleware: refuses foreign and huge requests, adds the headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                for k, v in HEADERS.items():
                    out.setdefault(k, v)
            await send(message)

        if scope["method"] not in ("GET", "HEAD", "OPTIONS") and _foreign(headers):
            # the login cookie is sent from pages on other ports of the same computer too (SameSite ignores ports)
            return await PlainTextResponse(_("This request came from another site"), 403)(scope, receive, send_with_headers)
        limit, size = _body_limit(scope["path"]), headers.get("content-length", "")
        if size.isdecimal() and int(size) > limit:
            return await PlainTextResponse(_("The request is too large"), 413)(scope, receive, send_with_headers)
        got = 0

        async def counted_receive():  # the size may be missing or wrong
            nonlocal got
            message = await receive()
            got += len(message.get("body", b""))
            if got > limit:
                raise HTTPException(413, _("The request is too large"))
            return message
        await self.app(scope, counted_receive, send_with_headers)


def _foreign(headers: Headers) -> bool:
    """Browsers say where a form was sent from; programs (curl, Claude) do not send Origin."""
    origin = headers.get("origin")
    if origin is None:
        return False
    ours = {headers.get("host", ""), headers.get("x-forwarded-host", ""), urlsplit(PUBLIC_URL).netloc} - {""}
    return urlsplit(origin).netloc.lower() not in {h.lower() for h in ours}


class MediaFiles(StaticFiles):
    """Uploaded files. Only harmless types open in the browser; anything else is downloaded."""
    INLINE = {".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".txt"}

    def file_response(self, full_path, *args, **kwargs):
        response = super().file_response(full_path, *args, **kwargs)
        if PurePosixPath(str(full_path)).suffix.lower() not in self.INLINE:
            response.headers["Content-Disposition"] = "attachment"
        return response


# ---------- guessing the password ----------

MAX_FAILS, WINDOW = 10, 300  # wrong passwords from one address, seconds
_fails: OrderedDict[str, list[float]] = OrderedDict()


def _address(request: Request) -> str:
    return request.client.host if request.client else ""


def check_attempts(request: Request) -> None:
    """Call before checking a password or a recovery code."""
    recent = [t for t in _fails.get(_address(request), []) if time.monotonic() - t < WINDOW]
    if len(recent) >= MAX_FAILS:
        raise HTTPException(429, _("Too many wrong passwords. Try again in {n} minutes.", n=WINDOW // 60))


def attempt(request: Request, ok: bool) -> bool:
    """Remembers the result of a check; returns it."""
    who = _address(request)
    if ok:
        _fails.pop(who, None)
    else:
        _fails[who] = [t for t in _fails.get(who, []) if time.monotonic() - t < WINDOW] + [time.monotonic()]
        _fails.move_to_end(who)
        while len(_fails) > 1000:
            _fails.popitem(last=False)
    return ok
