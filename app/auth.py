"""One admin with a password. Everyone on the network can browse, only the admin can change things.
The password and the recovery code are stored as scrypt hashes in the settings table.

If the password is forgotten: "Forgot password?" on the login page (needs the recovery code)
or the command `python -m app.reset_password` where the site runs.

A login is tied to the password: the session holds a fingerprint of its hash. When the password changes
(in the settings, with the recovery code or by the command), all other logins stop working."""
import hashlib
import hmac
import secrets
import time
from urllib.parse import urlencode, urlsplit

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from .config import DATA_DIR
from .db import SessionLocal
from .domain.errors import ValidationError
from .i18n import DEFAULT, LANGUAGES, _
from .models import Setting

SESSION_KEY = "is_admin"
MIN_PASSWORD = 8  # for new passwords; one set earlier keeps working
# recovery code: 16 characters without look-alikes (0/O, 1/I/L), ≈ 79 bits, impossible to guess
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
_CODE_LEN = 16


def secret_key() -> str:
    """The key that signs cookies. Created once and kept in DATA_DIR."""
    path = DATA_DIR / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip()


def _hash(password: str, salt: bytes) -> str:
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def get_setting(db: Session, key: str, default: str = "") -> str:
    s = db.get(Setting, key)
    return s.value if s else default


def set_setting(db: Session, key: str, value: str) -> None:
    s = db.get(Setting, key)
    if s:
        s.value = value
    else:
        db.add(Setting(key=key, value=value))
    db.commit()


def auto_category_enabled(db: Session) -> bool:
    """The settings checkbox: guess the category of a new part from its name (on by default)."""
    return get_setting(db, "auto_category", "1") == "1"


def home_summary_enabled(db: Session) -> bool:
    """The settings checkbox: the summary at the top of the dashboard (items, pieces, value, running low; on by default)."""
    return get_setting(db, "home_summary", "1") == "1"


def package_photos_enabled(db: Session) -> bool:
    """The settings checkbox: a part without a photo shows the picture of its package (off by default).
    Asked for every row of a list, so the answer is kept for the request."""
    if "package_photos" not in db.info:
        db.info["package_photos"] = get_setting(db, "package_photos", "0") == "1"
    return db.info["package_photos"]


CATALOG_VIEWS = ("large", "small", "list", "compact")  # big cards with subcategories, small cards, a table, its sections only
CATALOG_VIEW_COOKIE = "ecm_catview"  # each visitor's own choice, remembered in the browser


LOCATION_VIEWS = ("large", "small", "list", "compact")  # photo cards, small cards, a table of the tree, its top level only
LOCATION_VIEW_COOKIE = "ecm_locview"


def location_view_default(db: Session) -> str:
    """The view of storage locations for visitors who have not picked one (Settings; photo cards until changed)."""
    v = get_setting(db, "location_view", "large")
    return v if v in LOCATION_VIEWS else "large"


def catalog_view_default(db: Session) -> str:
    """The catalog view for visitors who have not picked one (Settings; big cards until changed)."""
    v = get_setting(db, "catalog_view", "large")
    return v if v in CATALOG_VIEWS else "large"


_language = (0.0, "")  # (when read, code): read again now and then, so the MCP service sees a change too


def default_language() -> str:
    """The site's language for visitors who did not pick one: English after the install (or ECM_LANG)."""
    global _language
    read_at, code = _language
    if not code or time.monotonic() - read_at > 5:
        with SessionLocal() as db:
            code = get_setting(db, "language", DEFAULT)
        _language = (time.monotonic(), code)
    return code


def set_default_language(db: Session, code: str) -> str:
    global _language
    if code not in LANGUAGES:
        raise ValidationError(_("Unknown language: {code}", code=code))
    set_setting(db, "language", code)
    _language = (time.monotonic(), code)
    return code


def password_is_set(db: Session) -> bool:
    return bool(get_setting(db, "admin_password"))


def set_password(db: Session, password: str) -> None:
    set_setting(db, "admin_password", _hash(password, secrets.token_bytes(16)))


def password_problem(password: str | None, again: str | None) -> str | None:
    """Why a new password will not do (or None if it is fine)."""
    if len(password or "") < MIN_PASSWORD:
        return _("The password must be at least {n} characters long", n=MIN_PASSWORD)
    if password != again:
        return _("The passwords in the two fields do not match")
    return None


def _matches(stored: str, secret: str | None) -> bool:
    if not stored or not secret:
        return False
    try:
        _, salt_hex, _ = stored.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(_hash(secret, bytes.fromhex(salt_hex)), stored)


def check_password(db: Session, password: str | None) -> bool:
    return _matches(get_setting(db, "admin_password"), password)


def _normalize_code(code: str | None) -> str:
    """Hyphens, spaces and case do not matter: "k7qf 2m9x…" = "K7QF-2M9X-…"."""
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def new_recovery_code(db: Session) -> str:
    """Creates a new recovery code (the old one stops working) and returns it, to be shown once."""
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LEN))
    set_setting(db, "recovery_code", _hash(raw, secrets.token_bytes(16)))
    return "-".join(raw[i:i + 4] for i in range(0, _CODE_LEN, 4))


def has_recovery_code(db: Session) -> bool:
    return bool(get_setting(db, "recovery_code"))


def check_recovery_code(db: Session, code: str | None) -> bool:
    return _matches(get_setting(db, "recovery_code"), _normalize_code(code))


def _fingerprint(stored: str) -> str:
    """A fingerprint of the password hash for the session: the hash itself never goes into the cookie."""
    return hashlib.sha256(("ecm-session:" + stored).encode()).hexdigest()[:32] if stored else ""


def password_fingerprint(db: Session | None = None) -> str:
    if db is not None:
        return _fingerprint(get_setting(db, "admin_password"))
    with SessionLocal() as own:
        return _fingerprint(get_setting(own, "admin_password"))


def log_in(request: Request, db: Session) -> None:
    """Marks the session as the admin's, for the current password."""
    request.session[SESSION_KEY] = password_fingerprint(db)


def is_admin(request: Request) -> bool:
    """Admin if the session was opened with the current password (old logins stop working after a change).
    Checked once per request: the result is remembered in request.state."""
    cached = getattr(request.state, "is_admin", None)
    if cached is not None:
        return cached
    mark = request.session.get(SESSION_KEY)
    ok = isinstance(mark, str) and bool(mark) and hmac.compare_digest(mark, password_fingerprint())
    if mark and not ok:
        request.session.pop(SESSION_KEY, None)  # an outdated login: remove it from the cookie
    request.state.is_admin = ok
    return ok


def back_after_login(request: Request) -> str:
    """Where to go back after login. For a GET, this same page (with its filters). For an action (POST:
    "Delete", "Take"), the page it was clicked on: the action itself would open as a 405 error."""
    if request.method == "GET":
        url = request.url
    else:
        url = urlsplit(request.headers.get("referer", ""))
        if url.netloc != request.url.netloc or not url.path.startswith("/"):
            return "/"
    return url.path + (f"?{url.query}" if url.query else "")


def require_admin(request: Request) -> None:
    if not is_admin(request):
        raise HTTPException(status_code=303,
                            headers={"Location": "/login?" + urlencode({"next": back_after_login(request)})})


def require_api_write(request: Request) -> None:
    """Changes through the API: only for the admin logged in on the site (the session cookie). Programs use
    the MCP server (app/mcp), which has its own login."""
    if not is_admin(request):
        raise HTTPException(status_code=401, detail=_("Log in to the site as the admin to change things"))
