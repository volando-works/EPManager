"""The MCP server alone, for the internet (Tailscale Funnel). Nothing of the site is here: only /mcp, the login
page that allows a client, the page of a one-time photo link, and the static files those pages use.
The site itself stays in the home network.

    uvicorn app.mcp.public:app --port 8001 --proxy-headers --forwarded-allow-ips=127.0.0.1,172.16.0.0/12

Trust X-Forwarded-For only from the proxy's own addresses: with "*" a client could write any address there and
get around the limit on wrong passwords.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .. import i18n
from ..auth import default_language
from ..config import BASE_DIR
from ..db import Base, engine, migrate
from ..i18n import LanguageMiddleware
from ..security import SecurityMiddleware
from . import router


@asynccontextmanager
async def lifespan(_app):
    Base.metadata.create_all(engine)  # usually the site has done it already
    migrate(engine)
    yield


i18n.set_default_source(default_language)
app = FastAPI(title="EPManager MCP", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(SecurityMiddleware)
app.add_middleware(LanguageMiddleware)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.include_router(router)


@app.get("/", include_in_schema=False)
def index():
    return PlainTextResponse("EPManager MCP server. Connect an MCP client to /mcp on this address.\n")
