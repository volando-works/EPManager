from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import api, mcp, web
from . import i18n
from .auth import default_language, is_admin, secret_key
from .config import BASE_DIR, MEDIA_DIR
from .db import Base, SessionLocal, engine, migrate
from .domain import money, rates
from .domain.parts import low_stock_limit
from .i18n import LanguageMiddleware, _
from .security import MediaFiles, SecurityMiddleware
from .seed import seed
from .web.common import templates


@asynccontextmanager
async def lifespan(_app):
    Base.metadata.create_all(engine)
    migrate(engine)
    with SessionLocal() as db:
        seed(db)
        low_stock_limit(db)  # load the "running low" limit from the settings now, not on the first home page visit
        money.keep_default(db)
    stop_rates = rates.start()
    yield
    if stop_rates:
        stop_rates.set()


i18n.set_default_source(default_language)  # the language chosen in the settings
app = FastAPI(
    title="EPManager — electronic components inventory",
    description="Anyone on the network can read. Changes only for the admin logged in on the site (the session "
                "cookie); programs use the MCP server at /mcp. Messages follow the `Accept-Language` header; "
                "English by default.",
    lifespan=lifespan,
)
app.add_middleware(SessionMiddleware, secret_key=secret_key(), session_cookie="ecm_session",
                   max_age=60 * 60 * 24 * 90, same_site="lax")
app.add_middleware(SecurityMiddleware)
app.add_middleware(LanguageMiddleware)  # added last, so it runs first and every handler sees the language
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.mount("/media", MediaFiles(directory=MEDIA_DIR), name="media")
app.include_router(api.router)
app.include_router(mcp.router)  # Claude in the home network; for the internet see app/mcp/public.py
app.include_router(web.router)


@app.exception_handler(OverflowError)
async def number_too_large(request: Request, _exc: OverflowError):
    """An id in the address that does not even fit into the database: there is nothing like that."""
    return await http_error(request, StarletteHTTPException(404))


@app.exception_handler(RequestValidationError)
async def bad_address(request: Request, exc: RequestValidationError):
    """/p/abc, ?page=x: a page for people says that there is no such page; the API says what is wrong."""
    if request.url.path.startswith("/api"):
        from fastapi.exception_handlers import request_validation_exception_handler
        return await request_validation_exception_handler(request, exc)
    return await http_error(request, StarletteHTTPException(404))


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code in (301, 302, 303, 307) or request.url.path.startswith("/api"):
        from fastapi.exception_handlers import http_exception_handler
        return await http_exception_handler(request, exc)
    detail = _("Page not found") if exc.detail == "Not Found" else exc.detail
    html = templates.get_template("error.html").render(
        request=request, admin=is_admin(request), flashes=[], q="", code=exc.status_code, detail=detail)
    return HTMLResponse(html, status_code=exc.status_code)
