"""The MCP page: how to connect an AI assistant, what it can do, and which connections there are."""
import ipaddress
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from ..auth import is_admin, require_admin
from ..config import PUBLIC_URL
from ..db import get_db
from ..i18n import _
from ..mcp import oauth
from .common import flash, redirect, render

router = APIRouter()


def on_the_internet(url: str) -> bool:
    """Is the site opened at an https address that the internet can reach (a hosting server with a domain),
    rather than in the home network (localhost, 192.168.…, name.local, a tailnet name)?"""
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".ts.net")):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True  # a domain name
    return ip.is_global


@router.get("/mcp-setup", response_class=HTMLResponse)
def mcp_page(request: Request, db: Session = Depends(get_db)):
    base = str(request.base_url).rstrip("/")
    public = on_the_internet(base)
    # where the cloud apps (Claude's connectors, the phone) find the MCP server, if that is known
    internet = (base if public else PUBLIC_URL) if (public or PUBLIC_URL) else ""
    # a key just made: shown once, right here, then only its hash is left
    new_key = request.session.pop("mcp_key", None) if is_admin(request) else None
    key = new_key or "<key>"
    return render(request, "mcp.html", local_url=base + "/mcp", public=public, internet_url=internet and internet + "/mcp",
                  new_key=new_key, key_url=f"{base}/mcp/{key}", internet_key_url=internet and f"{internet}/mcp/{key}",
                  connected=oauth.connections(db) if is_admin(request) else None)


@router.post("/mcp-setup/keys", dependencies=[Depends(require_admin)])
async def mcp_new_key(request: Request, db: Session = Depends(get_db)):
    name = str((await request.form()).get("name") or "").strip()[:80] or _("An app")
    request.session["mcp_key"] = oauth.create_key(db, name)
    return redirect("/mcp-setup#key")


@router.post("/mcp-setup/disconnect/{client_id}", dependencies=[Depends(require_admin)])
def mcp_disconnect_one(client_id: str, request: Request, db: Session = Depends(get_db)):
    if oauth.disconnect(db, client_id[:64]):
        flash(request, _("The app is disconnected. To use it again, connect it and allow access."))
    else:
        flash(request, _("This connection has already ended"), "err")
    return redirect("/mcp-setup#access")


@router.post("/mcp-setup/disconnect", dependencies=[Depends(require_admin)])
def mcp_disconnect(request: Request, db: Session = Depends(get_db)):
    oauth.disconnect_all(db)
    flash(request, _("Every MCP connection has ended. To use MCP again, connect the app and allow access."))
    return redirect("/mcp-setup")
