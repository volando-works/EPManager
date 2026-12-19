"""JSON API. Anyone on the network can read; changes only for the admin logged in on the site.
Programs that change the inventory (Claude) use the MCP server, app/mcp."""
from fastapi import APIRouter

from . import catalog, kicad, locations, parts

router = APIRouter(prefix="/api", tags=["api"])
for module in (catalog, locations, parts, kicad):
    router.include_router(module.router)
