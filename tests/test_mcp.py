import base64
import re
import hashlib
import json
import os
import secrets
import tempfile
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())  # never the real data/, also when run alone

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import set_password  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.mcp.public import app as public_app  # noqa: E402

PW = "secret123"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"


def client(the_app=app):
    c = TestClient(the_app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    return c


def connect(c) -> dict:
    """What Claude does: register, send the admin to the login page, swap the code for tokens."""
    reg = c.post("/oauth/register", json={"redirect_uris": [CALLBACK], "client_name": "Claude"})
    assert reg.status_code == 201, reg.text
    cid = reg.json()["client_id"]
    verifier = secrets.token_urlsafe(40)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {"response_type": "code", "client_id": cid, "redirect_uri": CALLBACK, "state": "xyz",
              "code_challenge": challenge, "code_challenge_method": "S256"}
    page = c.get("/oauth/authorize", params=params)
    assert page.status_code == 200 and "“Claude”" in page.text
    r = c.post("/oauth/authorize", data={**params, "password": PW, "decision": "allow"}, follow_redirects=False)
    assert r.status_code == 303
    to = urlsplit(r.headers["location"])
    assert f"{to.scheme}://{to.netloc}{to.path}" == CALLBACK
    q = parse_qs(to.query)
    assert q["state"] == ["xyz"]
    form = {"grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": CALLBACK, "client_id": cid}
    assert c.post("/oauth/token", data={**form, "code_verifier": "wrong"}).status_code == 400
    tok = c.post("/oauth/token", data={**form, "code_verifier": verifier})
    assert tok.status_code == 200, tok.text
    again = c.post("/oauth/token", data={**form, "code_verifier": verifier})
    assert again.json()["error"] == "invalid_grant"  # a code works once
    return {"client_id": cid, **tok.json()}


def rpc(c, token, method, params=None, msg_id=1):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}},
               headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    return r.json()


def tool(c, token, tool_name, **args):
    res = rpc(c, token, "tools/call", {"name": tool_name, "arguments": args})["result"]
    text = res["content"][0]["text"]
    return (text if res["isError"] else json.loads(text)), res["isError"]


def test_discovery_and_refusals():
    c = client()
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r.status_code == 401
    assert 'resource_metadata="http://testserver/.well-known/oauth-protected-resource/mcp"' in r.headers["www-authenticate"]
    meta = c.get("/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"] == "http://testserver/mcp"
    server = c.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == meta["authorization_servers"][0]
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert c.post("/mcp", json={}, headers={"Authorization": "Bearer nonsense"}).status_code == 401

    # only Claude's callback and programs on this computer may get a code
    assert c.post("/oauth/register", json={"redirect_uris": ["https://evil.example/cb"]}).status_code == 400
    assert c.post("/oauth/register", json={"redirect_uris": ["http://localhost:5123/callback"]}).status_code == 201
    # an unknown client is not sent anywhere
    r = c.get("/oauth/authorize", params={"client_id": "nope", "redirect_uri": "https://evil.example/cb"})
    assert r.status_code == 400 and "evil" not in r.text

    reg = c.post("/oauth/register", json={"redirect_uris": [CALLBACK]}).json()
    params = {"response_type": "code", "client_id": reg["client_id"], "redirect_uri": CALLBACK,
              "code_challenge": "x" * 43, "code_challenge_method": "S256", "state": "s"}
    r = c.post("/oauth/authorize", data={**params, "password": "wrong!", "decision": "allow"}, follow_redirects=False)
    assert r.status_code == 400 and 'name="client_id"' in r.text  # the form again, with the error
    r = c.post("/oauth/authorize", data={**params, "decision": "deny"}, follow_redirects=False)
    assert parse_qs(urlsplit(r.headers["location"]).query) == {"error": ["access_denied"], "state": ["s"]}


def test_tools():
    c = client()
    tok = connect(c)["access_token"]
    init = rpc(c, tok, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "test", "version": "1"}})["result"]
    assert init["protocolVersion"] == "2025-06-18" and "tools" in init["capabilities"]
    assert c.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                  headers={"Authorization": f"Bearer {tok}"}).status_code == 202
    names = {t["name"] for t in rpc(c, tok, "tools/list")["result"]["tools"]}
    assert {"search_parts", "create_part", "adjust_stock", "get_category"} <= names
    assert "delete_part" not in names

    fields, err = tool(c, tok, "get_category", category="resistors-tht")
    assert not err and "resistance" in {a["key"] for a in fields["attributes"]}
    loc, err = tool(c, tok, "create_location", name="MCP drawer", parent="Storage")
    assert not err and loc["path"] == "Storage / MCP drawer"

    spec = dict(category="resistors-tht", name="Resistor 6.8 kΩ", quantity=50, location="storage / mcp drawer",
                attrs={"resistance": "6k8", "power": "1/4"})
    made, err = tool(c, tok, "create_part", **spec)
    assert not err and made["created"] and made["part"]["attrs"]["resistance"]["display"] == "6.8 kΩ"
    pid = made["part"]["id"]
    same, err = tool(c, tok, "create_part", **spec)
    assert not err and not same["created"] and same["existing"][0]["id"] == pid

    found, _ = tool(c, tok, "search_parts", query="6k8")
    assert [p["id"] for p in found["items"]] == [pid]
    part, _ = tool(c, tok, "adjust_stock", id=pid, delta=-5, note="amp")
    assert part["quantity"] == 45
    msg, err = tool(c, tok, "adjust_stock", id=pid, delta=-1000)
    assert err and "45" in msg
    part, _ = tool(c, tok, "set_stock", id=pid, quantity=40)
    assert part["difference"] == -5
    msg, err = tool(c, tok, "update_part", id=pid, location="Nowhere at all")
    assert err and "Nowhere at all" in msg
    msg, err = tool(c, tok, "get_part", id=999999)
    assert err
    msg, err = tool(c, tok, "create_part", name="No category")
    assert err and "category" in msg
    bad = rpc(c, tok, "tools/call", {"name": "delete_everything", "arguments": {}})
    assert bad["error"]["code"] == -32602


def test_refresh_and_password_change():
    c = client()
    t = connect(c)
    new = c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"],
                                       "client_id": t["client_id"]})
    assert new.status_code == 200
    old = c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"]})
    assert old.json()["error"] == "invalid_grant"  # a refresh token works once
    tok = new.json()["access_token"]
    assert rpc(c, tok, "ping")["result"] == {}
    with SessionLocal() as db:
        set_password(db, PW)  # a new password (even the same text: a new hash) ends every access
    assert c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                  headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_public_app_has_only_mcp():
    c = client(public_app)
    assert c.get("/api/parts").status_code == 404
    assert c.get("/login").status_code == 404
    assert c.get("/media/anything").status_code == 404
    assert c.post("/mcp", json={}).status_code == 401
    tok = connect(c)["access_token"]
    assert rpc(c, tok, "tools/list")["result"]["tools"]


def test_mcp_page_and_disconnect():
    c = client()
    page = TestClient(app).get("/mcp-setup")
    assert page.status_code == 200 and "claude mcp add --transport http epmanager http://testserver/mcp" in page.text
    assert "Disconnect all" not in page.text  # visitors do not see the connections
    tok = connect(c)["access_token"]
    c.post("/login", data={"password": PW})
    assert "connection works now" in c.get("/mcp-setup").text
    assert TestClient(app).post("/mcp-setup/disconnect", follow_redirects=False).status_code == 303  # to the login
    assert rpc(c, tok, "ping")["result"] == {}
    c.post("/mcp-setup/disconnect")
    assert c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                  headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_wrong_passwords_from_everywhere_are_limited(monkeypatch):
    from app import security
    from app.mcp import oauth
    monkeypatch.setattr(oauth, "MAX_FAILS_ALL", 3)
    security._fails.clear()
    oauth._fails_all.clear()
    c = client(public_app)
    cid = c.post("/oauth/register", json={"redirect_uris": [CALLBACK]}).json()["client_id"]
    params = {"response_type": "code", "client_id": cid, "redirect_uri": CALLBACK, "code_challenge": "x" * 43,
              "code_challenge_method": "S256"}
    try:
        for _n in range(3):
            assert c.post("/oauth/authorize", data={**params, "password": "nope!", "decision": "allow"}).status_code == 400
        r = c.post("/oauth/authorize", data={**params, "password": PW, "decision": "allow"}, follow_redirects=False)
        assert r.status_code == 429 and 'name="password"' in r.text  # the page with the message, not bare JSON
    finally:
        security._fails.clear()
        oauth._fails_all.clear()


def test_the_login_page_works_from_a_browser():
    """A browser sends Origin with the form; with "no-referrer" it sent "null" and the login was refused as
    coming from another site. The page keeps the referrer to its own site, so the form gets a real Origin."""
    c = client()
    page = c.get("/oauth/authorize", params={"response_type": "code", "client_id": "x", "redirect_uri": CALLBACK}).text
    assert 'content="no-referrer"' not in page and 'name="referrer" content="same-origin"' in page
    r = c.post("/oauth/authorize", data={"client_id": "x"}, headers={"Origin": "http://testserver"})
    assert r.status_code != 403  # the same site: on to the checks of the request itself
    assert c.post("/oauth/authorize", data={}, headers={"Origin": "null"}).status_code == 403


def test_each_connection_is_listed_and_can_be_ended_alone():
    from app.mcp import oauth
    c = client()
    first, second = connect(c)["access_token"], connect(c)["access_token"]
    c.post("/login", data={"password": PW})
    page = c.get("/mcp-setup").text
    assert "2 connections work now" in page and "Returns to" in page and page.count('action="/mcp-setup/disconnect/') == 2
    with SessionLocal() as db:
        apps = oauth.connections(db)
    assert {a["name"] for a in apps} == {"Claude"}
    assert TestClient(app).post(f"/mcp-setup/disconnect/{apps[0]['id']}", follow_redirects=False).status_code == 303
    c.post(f"/mcp-setup/disconnect/{apps[0]['id']}")
    alive = [t for t in (first, second) if c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                                    headers={"Authorization": f"Bearer {t}"}).status_code == 200]
    assert len(alive) == 1  # the other app still works
    assert "already ended" in c.post(f"/mcp-setup/disconnect/{apps[0]['id']}").text
    c.post("/mcp-setup/disconnect")


def test_the_page_gives_a_ready_config_for_claude_desktop():
    page = TestClient(app).get("/mcp-setup").text
    assert '&#34;mcp-remote&#34;' in page or '"mcp-remote"' in page
    assert "--allow-http" in page and "http://testserver/mcp" in page  # a plain http address in the home network
    assert page.count("data-copy") >= 4


def test_a_site_on_the_internet_needs_no_tailscale():
    from app.web.mcp_page import on_the_internet
    assert on_the_internet("https://parts.example.com") and on_the_internet("https://8.8.8.8")
    for home in ("http://parts.example.com", "https://localhost", "https://192.168.1.20", "https://opi.local",
                 "https://opi.tail1234.ts.net", "http://testserver"):
        assert not on_the_internet(home), home
    public = TestClient(app, base_url="https://parts.example.com").get("/mcp-setup").text
    assert "https://parts.example.com/mcp" in public and "tailscale funnel" not in public and "mcp-remote" not in public
    home = TestClient(app).get("/mcp-setup").text
    assert "tailscale funnel" in home and "mcp-remote" in home


def test_the_claude_app_comes_back_through_its_own_link():
    from app.mcp.oauth import redirect_allowed
    assert redirect_allowed("claude://claude.ai/mcp-auth-callback/sdk")
    assert not redirect_allowed("claude://evil.example/cb") and not redirect_allowed("otherapp://claude.ai/mcp-auth-callback/sdk")
    c = client()
    reg = c.post("/oauth/register", json={"redirect_uris": ["claude://claude.ai/mcp-auth-callback/sdk"],
                                          "client_name": "Claude Code (epmanager)"})
    assert reg.status_code == 201, reg.text


def test_an_access_key_connects_without_a_browser():
    import logging
    from app.mcp import _HideKeys
    adm = client()
    adm.post("/login", data={"password": PW})
    page = adm.post("/mcp-setup/keys", data={"name": "Claude on the laptop"}).text  # back on the MCP page
    key = re.search(r"/mcp/(epm_[A-Za-z0-9_-]+)", page).group(1)
    assert f"claude mcp add --transport http epmanager http://testserver/mcp/{key}" in page
    assert key not in adm.get("/mcp-setup").text  # shown once
    anyone = TestClient(app)
    ping = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert anyone.post(f"/mcp/{key}", json=ping).json()["result"]["tools"]  # by the address
    assert anyone.post("/mcp", json=ping, headers={"Authorization": f"Bearer {key}"}).status_code == 200  # by a header
    assert anyone.post("/mcp/epm_wrong", json=ping).status_code == 404
    assert anyone.post(f"/mcp/{key}x", json=ping).status_code == 404
    listed = adm.get("/mcp-setup").text
    assert "Claude on the laptop" in listed and "access key" in listed
    # the access log does not keep the key
    rec = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s"', ("1.2.3.4", "POST", f"/mcp/{key}"), None)
    _HideKeys().filter(rec)
    assert key not in rec.getMessage() and "/mcp/***" in rec.getMessage()
    # ended alone
    with SessionLocal() as db:
        from app.mcp import oauth
        kid = next(a["id"] for a in oauth.connections(db) if a["key"])
    adm.post(f"/mcp-setup/disconnect/{kid}")
    assert anyone.post(f"/mcp/{key}", json=ping).status_code == 404
    # a new password ends every key
    key2 = re.search(r"/mcp/(epm_[A-Za-z0-9_-]+)", adm.post("/mcp-setup/keys", data={"name": "x"}).text).group(1)
    with SessionLocal() as db:
        set_password(db, PW)
    assert anyone.post(f"/mcp/{key2}", json=ping).status_code == 404


def test_only_the_admin_makes_keys():
    r = TestClient(app).post("/mcp-setup/keys", data={"name": "x"}, follow_redirects=False)
    assert r.status_code == 303 and "/login" in r.headers["location"]
    assert "Log in as the admin to make a key." in TestClient(app).get("/mcp-setup").text
