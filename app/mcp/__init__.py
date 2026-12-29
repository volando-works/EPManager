"""An MCP server, so that Claude (also on a phone) can search and fill in the inventory.
`server` is the endpoint (/mcp), `tools` what it can do, `oauth` the login with the admin password,
`public` an app with only these, for the internet."""
import logging
import re

from fastapi import APIRouter

from . import oauth, server, upload

router = APIRouter(include_in_schema=False)


class _HideKeys(logging.Filter):
    """The access log must not keep the keys of personal addresses (/mcp/<key>) and of upload links."""
    KEY = re.compile(r"/(mcp|upload)/[^/?\s]+")

    def filter(self, record):
        if isinstance(record.args, tuple):
            record.args = tuple(self.KEY.sub(r"/\1/***", a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(_HideKeys())
router.include_router(oauth.router)
router.include_router(server.router)
router.include_router(upload.router)
