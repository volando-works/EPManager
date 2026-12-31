"""OAuth 2.1 for the MCP server, as much as Claude's connectors (and Claude Code) need: discovery (RFC 9728,
RFC 8414), dynamic client registration (RFC 7591), the authorization code with PKCE (S256), and refresh tokens
that change on every use. The admin allows a client once, with the admin password.

Tokens are random; only their SHA-256 is stored. A token is tied to the password (its fingerprint), so after a
password change every connected client has to be allowed again."""
import base64
import hashlib
import hmac
import logging
import os
import secrets
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..auth import check_password, password_fingerprint, password_is_set
from ..config import PUBLIC_URL
from ..db import SessionLocal
from ..i18n import _
from ..models import OAuthClient, OAuthToken, UploadLink, now
from ..security import attempt, check_attempts
from ..web.common import templates

router = APIRouter(include_in_schema=False)

CODE_TTL = timedelta(minutes=10)
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=90)  # a connector not used for this long has to be allowed again
MAX_CLIENTS = 200  # registration is open to anybody, so the table must not grow without end
MAX_URIS, MAX_URI_LEN = 10, 500  # …nor a row of it
# Wrong passwords on the login page from all addresses together: the page is on the internet, where an address
# is cheap. Past this, nobody can log in here for a while (the site at home is not affected).
MAX_FAILS_ALL, FAILS_WINDOW = 30, 600
_fails_all: list[float] = []
# Claude on the web, on the desktop and on the phone; more with ECM_MCP_REDIRECTS (comma-separated).
# The Claude app's own connectors (in its Code tab too) come back through its claude:// link, which only the app opens.
# Programs on the same computer (Claude Code) use http://localhost:<any port>/…
REDIRECTS = {"https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback",
             "claude://claude.ai/mcp-auth-callback/sdk",
             *(u.strip() for u in os.environ.get("ECM_MCP_REDIRECTS", "").split(",") if u.strip())}
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
# what the authorization request carries; kept in the form between the two steps
PARAMS = ("response_type", "client_id", "redirect_uri", "state", "code_challenge", "code_challenge_method",
          "scope", "resource")


def base_url(request: Request) -> str:
    """This server's address as the client sees it: ECM_PUBLIC_URL, or the request's own."""
    if PUBLIC_URL:
        return PUBLIC_URL
    url = str(request.base_url).rstrip("/")
    if url.startswith("http://") and (request.url.hostname or "").endswith(".ts.net"):
        url = "https://" + url[len("http://"):]  # Tailscale Funnel only speaks HTTPS, the proxy may not say so
    return url


def redirect_allowed(uri: str) -> bool:
    if uri in REDIRECTS:
        return True
    u = urlsplit(uri)
    return u.scheme == "http" and u.hostname in LOOPBACK and not u.username and not u.password


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _issue(db: Session, kind: str, client_id: str, ttl: timedelta, data: dict | None = None) -> str:
    raw = secrets.token_urlsafe(32)
    db.add(OAuthToken(kind=kind, token_hash=_hash(raw), client_id=client_id, password_fp=password_fingerprint(db),
                      data=data or {}, expires_at=now() + ttl))
    return raw


def _find(db: Session, kind: str, raw: str | None) -> OAuthToken | None:
    """A live token of this kind, issued under the current password."""
    if not raw:
        return None
    row = db.scalar(select(OAuthToken).where(OAuthToken.token_hash == _hash(raw), OAuthToken.kind == kind))
    if not row or row.expires_at <= now():
        return None
    if not hmac.compare_digest(row.password_fp, password_fingerprint(db)):
        return None
    return row


def _cleanup(db: Session) -> None:
    """Expired tokens, and clients that registered but did not log in within an hour (Claude registers on every
    connection, and anybody can register, so leftovers must not fill the table)."""
    db.execute(delete(OAuthToken).where(OAuthToken.expires_at <= now()))
    db.execute(delete(OAuthClient).where(OAuthClient.created_at <= now() - timedelta(hours=1),
                                         OAuthClient.client_id.not_in(select(OAuthToken.client_id))))


# ---------- access keys: the simple way, no login in a browser ----------
# A key is made on the site's MCP page and goes into the app's settings, as a header (Authorization: Bearer <key>)
# or as a personal address (/mcp/<key>) for apps that take nothing but an address. Only its hash is kept; like every
# login here it ends when the admin password changes, and it can be ended alone on the MCP page.
KEY_PREFIX, KEY_TTL = "epm_", timedelta(days=3650)
KEY_USE_STEP = timedelta(minutes=5)  # how often "last active" is written


def create_key(db: Session, name: str) -> str:
    client = OAuthClient(client_id=secrets.token_urlsafe(16), name=name.strip()[:80], redirect_uris=[])
    db.add(client)
    db.flush()
    raw = KEY_PREFIX + secrets.token_urlsafe(24)
    db.add(OAuthToken(kind="key", token_hash=_hash(raw), client_id=client.client_id,
                      password_fp=password_fingerprint(db), data={"used": None}, expires_at=now() + KEY_TTL))
    db.commit()
    return raw


def key_ok(db: Session, raw: str | None) -> bool:
    if not raw or not raw.startswith(KEY_PREFIX) or len(raw) > 100:
        return False
    row = _find(db, "key", raw)
    if row is None:
        return False
    used = row.data.get("used")
    if not used or now() - datetime.fromisoformat(used) >= KEY_USE_STEP:
        row.data = {**row.data, "used": now().isoformat()}
        db.commit()
    return True


def access_ok(request: Request, key: str | None = None) -> bool:
    """A key in the address (/mcp/<key>), or a bearer token: one from the login, or a key."""
    with SessionLocal() as db:
        if key is not None:
            return key_ok(db, key)
        scheme, _sep, raw = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            return False
        raw = raw.strip()
        return _find(db, "access", raw) is not None or key_ok(db, raw)


def unauthorized(request: Request) -> JSONResponse:
    """The answer that starts the login: Claude follows resource_metadata to find out where to log in."""
    meta = base_url(request) + "/.well-known/oauth-protected-resource/mcp"
    return JSONResponse({"error": "invalid_token", "error_description": "Authorization needed"}, 401,
                        headers={"WWW-Authenticate": f'Bearer error="invalid_token", resource_metadata="{meta}"'})


def _oauth_error(error: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status, headers={"Cache-Control": "no-store"})


# ---------- discovery ----------

@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource(request: Request):
    base = base_url(request)
    return {"resource": base + "/mcp", "authorization_servers": [base], "bearer_methods_supported": ["header"],
            "resource_name": "EPManager"}


@router.get("/.well-known/oauth-authorization-server")
def authorization_server(request: Request):
    base = base_url(request)
    return {
        "issuer": base,
        "authorization_endpoint": base + "/oauth/authorize",
        "token_endpoint": base + "/oauth/token",
        "registration_endpoint": base + "/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
    }


# ---------- registration ----------

@router.post("/oauth/register")
async def register(request: Request):
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return _oauth_error("invalid_client_metadata", "A JSON object is needed")
    uris = body.get("redirect_uris")
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) for u in uris):
        return _oauth_error("invalid_redirect_uri", "redirect_uris: a list of addresses is needed")
    if len(uris) > MAX_URIS or any(len(u) > MAX_URI_LEN for u in uris):
        return _oauth_error("invalid_redirect_uri", "redirect_uris: too many or too long")
    refused = [u for u in uris if not redirect_allowed(u)]
    if refused:  # in the server's log too: the address to add to ECM_MCP_REDIRECTS if the app is trusted
        logging.getLogger("uvicorn.error").warning("MCP login refused for %r: not allowed return address %s",
                                                   str(body.get("client_name") or "")[:80], ", ".join(refused)[:300])
        return _oauth_error("invalid_redirect_uri", "Not allowed: " + ", ".join(refused)[:300])
    name = str(body.get("client_name") or "")[:200]
    with SessionLocal() as db:
        _cleanup(db)
        if db.scalar(select(func.count()).select_from(OAuthClient)) >= MAX_CLIENTS:
            db.commit()
            return _oauth_error("temporarily_unavailable", "Too many registered clients, try again tomorrow", 503)
        client = OAuthClient(client_id=secrets.token_urlsafe(16), name=name, redirect_uris=uris)
        db.add(client)
        db.commit()
        return JSONResponse({
            "client_id": client.client_id, "client_id_issued_at": int(time.time()), "client_name": name,
            "redirect_uris": uris, "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none",
        }, 201)


# ---------- authorization: the page where the admin allows access ----------

def _check(db: Session, p: dict) -> tuple[str | None, OAuthClient | None]:
    """What is wrong with an authorization request (shown on the page, never sent to an unknown address)."""
    if not password_is_set(db):
        return _("Set the admin password on the site first."), None
    client = db.get(OAuthClient, p.get("client_id") or "")
    if not client:
        return _("This program is not registered. Connect it again."), None
    if p.get("redirect_uri") not in client.redirect_uris:
        return _("This program is not registered. Connect it again."), None
    if p.get("response_type") != "code" or not p.get("code_challenge") or p.get("code_challenge_method") != "S256":
        return _("The request of this program is not supported."), None
    return None, client


def _page(request: Request, *, error: str = "", client: OAuthClient | None = None, params: dict | None = None,
          status: int = 200) -> HTMLResponse:
    response = templates.TemplateResponse(request, "mcp_authorize.html", {
        "error": error, "client_name": (client.name if client else "") or _("MCP app"), "params": params or {},
        "fatal": client is None}, status_code=status)
    response.headers["Cache-Control"] = "no-store"
    return response


def _back(p: dict, **values) -> RedirectResponse:
    uri = p["redirect_uri"]
    if p.get("state"):
        values["state"] = p["state"]
    return RedirectResponse(uri + ("&" if "?" in uri else "?") + urlencode(values), 303)


@router.get("/oauth/authorize", response_class=HTMLResponse)
def authorize(request: Request):
    p = {k: request.query_params[k] for k in PARAMS if k in request.query_params}
    with SessionLocal() as db:
        problem, client = _check(db, p)
    return _page(request, error=problem or "", client=client, params=p, status=400 if problem else 200)


@router.post("/oauth/authorize", response_class=HTMLResponse)
async def authorize_post(request: Request):
    form = await request.form()
    p = {k: str(form[k]) for k in PARAMS if k in form}
    with SessionLocal() as db:
        problem, client = _check(db, p)
        if problem:
            return _page(request, error=problem, status=400)
        if form.get("decision") == "deny":
            return _back(p, error="access_denied")
        try:
            _check_fails()
            check_attempts(request)
        except HTTPException as e:
            return _page(request, error=str(e.detail), client=client, params=p, status=429)
        if not attempt(request, check_password(db, str(form.get("password") or ""))):
            _fails_all.append(time.monotonic())
            return _page(request, error=_("Wrong password. Check the keyboard layout and Caps Lock."),
                         client=client, params=p, status=400)
        code = _issue(db, "code", client.client_id, CODE_TTL,
                      {"redirect_uri": p["redirect_uri"], "code_challenge": p["code_challenge"]})
        db.commit()
    return _back(p, code=code)


# ---------- tokens ----------

def _check_fails() -> None:
    _fails_all[:] = [t for t in _fails_all if time.monotonic() - t < FAILS_WINDOW]
    if len(_fails_all) >= MAX_FAILS_ALL:
        raise HTTPException(429, _("Too many wrong passwords. Try again in {n} minutes.", n=FAILS_WINDOW // 60))


def _pkce_ok(verifier: str, challenge: str) -> bool:
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return bool(verifier) and hmac.compare_digest(digest, challenge)


@router.post("/oauth/token")
async def token(request: Request):
    form = await request.form()
    grant, client_id = form.get("grant_type"), form.get("client_id")
    with SessionLocal() as db:
        if grant == "authorization_code":
            row = _find(db, "code", form.get("code"))
            if (not row or (client_id and client_id != row.client_id)
                    or form.get("redirect_uri") != row.data.get("redirect_uri")
                    or not _pkce_ok(str(form.get("code_verifier") or ""), row.data.get("code_challenge", ""))):
                return _oauth_error("invalid_grant", "The code is wrong, used or expired")
        elif grant == "refresh_token":
            row = _find(db, "refresh", form.get("refresh_token"))
            if not row or (client_id and client_id != row.client_id):
                return _oauth_error("invalid_grant", "The refresh token is wrong, used or expired")
        else:
            return _oauth_error("unsupported_grant_type", "authorization_code or refresh_token")
        db.delete(row)  # a code and a refresh token work once
        access = _issue(db, "access", row.client_id, ACCESS_TTL)
        refresh = _issue(db, "refresh", row.client_id, REFRESH_TTL)
        _cleanup(db)
        db.commit()
    return JSONResponse({"access_token": access, "token_type": "Bearer", "expires_in": int(ACCESS_TTL.total_seconds()),
                         "refresh_token": refresh}, headers={"Cache-Control": "no-store"})


# ---------- for the MCP page of the site ----------

def connections(db: Session) -> list[dict]:
    """The apps that are connected now: the name they gave when they registered (their own words: shown escaped,
    cut short), where they take the login back to, since when and when they last got a fresh token."""
    fp = password_fingerprint(db)
    rows = db.execute(select(OAuthToken.client_id, func.max(OAuthToken.created_at))
                      .where(OAuthToken.kind == "refresh", OAuthToken.expires_at > now(), OAuthToken.password_fp == fp)
                      .group_by(OAuthToken.client_id)).all()
    out = []
    for client_id, last in rows:
        client = db.get(OAuthClient, client_id)
        if client is None:
            continue
        hosts = list(dict.fromkeys(urlsplit(u).hostname or u for u in (client.redirect_uris or [])))
        out.append({"id": client_id, "name": (client.name or "").strip()[:80], "where": ", ".join(hosts)[:120],
                    "since": client.created_at, "last": last, "key": False})
    for row in db.scalars(select(OAuthToken).where(OAuthToken.kind == "key", OAuthToken.expires_at > now(),
                                                   OAuthToken.password_fp == fp)):
        client = db.get(OAuthClient, row.client_id)
        used = row.data.get("used")
        out.append({"id": row.client_id, "name": (client.name if client else "").strip()[:80], "where": "",
                    "since": row.created_at, "last": datetime.fromisoformat(used) if used else None, "key": True})
    return sorted(out, key=lambda c: c["last"] or c["since"], reverse=True)


def disconnect(db: Session, client_id: str) -> bool:
    """Ends one app's access (it has to be allowed again); False if there was no such app."""
    client = db.get(OAuthClient, client_id)
    if client is None:
        return False
    db.execute(delete(UploadLink))  # it is not known whose they are; they live for minutes anyway
    db.execute(delete(OAuthToken).where(OAuthToken.client_id == client_id))
    db.delete(client)
    db.commit()
    return True


def disconnect_all(db: Session) -> None:
    """Ends every MCP access at once; each Claude has to be allowed again."""
    db.execute(delete(UploadLink))
    db.execute(delete(OAuthToken))
    db.commit()
