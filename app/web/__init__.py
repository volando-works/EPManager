"""HTML pages. A thin layer: read the form → call domain → render a template."""
from fastapi import APIRouter

from . import account, build, categories, locations, mcp_page, pages, parts

router = APIRouter()
for module in (pages, parts, locations, categories, account, mcp_page, build):
    router.include_router(module.router)
