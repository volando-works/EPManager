"""The MCP endpoint: JSON-RPC over Streamable HTTP, stateless. Every POST is answered with plain JSON
(no event stream: nothing here takes long), so the server keeps no sessions between requests."""
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from ..config import SITE_URL
from . import oauth
from .tools import INSTRUCTIONS, TOOLS, call

router = APIRouter(include_in_schema=False)

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # newest first


def _reply(msg_id, result=None, error: tuple[int, str] | None = None) -> dict:
    if error:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": error[0], "message": error[1]}}
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


async def _handle(request: Request, msg) -> dict | None:
    """One JSON-RPC message; None for notifications and responses, which get no reply."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _reply(None, error=(-32600, "Invalid request"))
    if "method" not in msg:
        return None  # a response to something we never ask
    method, params, msg_id = msg["method"], msg.get("params") or {}, msg.get("id")
    if "id" not in msg:
        return None  # notifications/initialized, notifications/cancelled…
    if not isinstance(params, dict):
        return _reply(msg_id, error=(-32602, "params must be an object"))
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _reply(msg_id, {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "epmanager", "title": "EPManager", "version": "1.0"},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _reply(msg_id, {})
    if method == "tools/list":
        return _reply(msg_id, {"tools": [t.spec() for t in TOOLS.values()]})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in TOOLS:
            return _reply(msg_id, error=(-32602, f"Unknown tool: {name}"))
        if not isinstance(args, dict):
            return _reply(msg_id, error=(-32602, "arguments must be an object"))
        site = SITE_URL or str(request.base_url)
        return _reply(msg_id, await run_in_threadpool(call, name, args, site, oauth.base_url(request)))
    return _reply(msg_id, error=(-32601, f"Method not found: {method}"))


@router.post("/mcp")
async def mcp(request: Request):
    if not await run_in_threadpool(oauth.access_ok, request):
        return oauth.unauthorized(request)
    return await _serve(request)


@router.post("/mcp/{key}")
async def mcp_with_key(key: str, request: Request):
    """The personal address with an access key in it: for apps that take nothing but an address."""
    if not await run_in_threadpool(oauth.access_ok, request, key):
        return JSONResponse({"error": "invalid_key", "error_description": "This key does not work (ended, or mistyped)"},
                            404)
    return await _serve(request)


async def _serve(request: Request):
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(_reply(None, error=(-32700, "Parse error")), 400)
    if isinstance(body, list):
        replies = [r for m in body if (r := await _handle(request, m)) is not None]
        return JSONResponse(replies) if replies else Response(status_code=202)
    reply = await _handle(request, body)
    return JSONResponse(reply) if reply is not None else Response(status_code=202)


@router.get("/mcp")
@router.delete("/mcp")
@router.get("/mcp/{key}")
@router.delete("/mcp/{key}")
def mcp_other():
    """No event stream and no sessions to close."""
    return Response(status_code=405, headers={"Allow": "POST"})
