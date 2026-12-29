"""Interface languages.

Source strings are written in English right in the code: `_("Saved")` in Python, `{{ _("Saved") }}`
in templates, `t("Saved")` in app.js. Other languages are JSON catalogs next to this file
(`uk.json`): English text -> translation. A plural entry is a list of forms, see `ngettext`.
Missing or extra entries: `python -m app.i18n.extract`.

The language of a page comes from the `ecm_lang` cookie (the switcher in the side menu), then from the
site's default language (Settings; English until changed, or ECM_LANG). The API also follows the
Accept-Language header of the program that asks. The language is kept in a context variable, so domain
code can translate its error messages without passing the request around.
"""
import json
import os
from contextvars import ContextVar
from pathlib import Path
from typing import Callable

# code -> name of the language in that language (shown in the switcher, in this order)
LANGUAGES = {"en": "English", "es": "Español", "de": "Deutsch", "fr": "Français", "pt": "Português (Brasil)",
             "pl": "Polski", "cs": "Čeština", "tr": "Türkçe", "uk": "Українська"}
SOURCE = "en"
COOKIE = "ecm_lang"
DEFAULT = os.environ.get("ECM_LANG", SOURCE).strip().lower()
if DEFAULT not in LANGUAGES:
    DEFAULT = SOURCE

_DIR = Path(__file__).resolve().parent
CATALOGS: dict[str, dict] = {
    code: json.loads((_DIR / f"{code}.json").read_text(encoding="utf-8"))
    for code in LANGUAGES if code != SOURCE
}

_current: ContextVar[str] = ContextVar("ecm_lang", default=DEFAULT)


def get_lang() -> str:
    return _current.get()


def set_lang(code: str):
    """Make `code` the language of the current request (or task). Returns a token for reset_lang."""
    return _current.set(code if code in LANGUAGES else DEFAULT)


def reset_lang(token) -> None:
    _current.reset(token)


def plural_index(n: int, lang: str) -> int:
    """Which plural form to use: English has 2 (1 item / 2 items), Ukrainian, Polish and Czech 3 (1 / 2–4 / 5+)."""
    n = abs(int(n))
    if lang == "uk":
        if n % 10 == 1 and n % 100 != 11:
            return 0
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return 1
        return 2
    if lang == "pl":  # unlike Ukrainian, 21, 31… take the last form: 21 plików
        if n == 1:
            return 0
        return 1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2
    if lang == "cs":  # Czech looks at the whole number: 2–4, but 22 is as 5
        return 0 if n == 1 else 1 if 2 <= n <= 4 else 2
    if lang == "fr":  # 0 is singular too: 0 fichier
        return 0 if n < 2 else 1
    return 0 if n == 1 else 1


def lower(text: str | None) -> str:
    """Lower case for searching and comparing. Python turns the Turkish "İ" into "i" plus a separate dot, which
    then matches nothing that people type; here it is a plain "i"."""
    return (text or "").replace("İ", "i").lower()


def gettext(message: str, lang: str | None = None, **values) -> str:
    """Translate `message`; `{name}` placeholders are filled from `values` after translation."""
    lang = lang or get_lang()
    text = CATALOGS.get(lang, {}).get(message, message)
    if isinstance(text, list):  # a plural entry used without a number
        text = text[0]
    return text.format(**values) if values else text


def ngettext(singular: str, plural: str, count, lang: str | None = None, **values) -> str:
    """'{n} item' / '{n} items' in the right form for `count`. {n} is the count itself unless
    given in values (e.g. already formatted: n="1 200")."""
    lang = lang or get_lang()
    values.setdefault("n", count)
    forms = CATALOGS.get(lang, {}).get(singular)
    if isinstance(forms, list) and forms:
        text = forms[min(plural_index(count, lang), len(forms) - 1)]
    else:
        text = singular if plural_index(count, SOURCE) == 0 else plural
    return text.format(**values)


def N_(message: str) -> str:
    """Marks a string for translation without translating it (it is translated where it is shown)."""
    return message


_ = gettext


def from_accept_language(header: str) -> str | None:
    """The first supported language in an Accept-Language header ('uk-UA,uk;q=0.9,en;q=0.8')."""
    ranked = []
    for i, part in enumerate((header or "").split(",")):
        code, _sep, params = part.strip().partition(";")
        q = 1.0
        if params.strip().startswith("q="):
            try:
                q = float(params.strip()[2:])
            except ValueError:
                q = 0.0
        ranked.append((-q, i, code.strip().lower().split("-")[0]))
    return next((code for q, _i, code in sorted(ranked) if q < 0 and code in LANGUAGES), None)


_default_source: Callable[[], str] = lambda: DEFAULT


def set_default_source(source: Callable[[], str]) -> None:
    """Where the site's default language comes from (the settings, see auth.default_language)."""
    global _default_source
    _default_source = source


def site_default() -> str:
    try:
        code = _default_source()
    except Exception:  # no database yet (the very first start)
        code = DEFAULT
    return code if code in LANGUAGES else DEFAULT


def pick_language(cookie: str | None, accept_language: str, *, browser: bool = False) -> str:
    """The visitor's own choice, then (for programs: browser=True) their Accept-Language, then the site's default.
    Pages do not follow the browser: the site speaks the language chosen in the settings."""
    if cookie in LANGUAGES:
        return cookie
    return (from_accept_language(accept_language) if browser else None) or site_default()


class LanguageMiddleware:
    """Sets the language of every HTTP request (a plain ASGI middleware, so the context variable
    reaches the endpoint, its dependencies and the error handlers)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        cookies = {}
        for item in headers.get("cookie", "").split(";"):
            name, _sep, value = item.strip().partition("=")
            cookies[name] = value
        token = set_lang(pick_language(cookies.get(COOKIE), headers.get("accept-language", ""),
                                       browser=scope["path"].startswith("/api/")))
        try:
            await self.app(scope, receive, send)
        finally:
            reset_lang(token)


def js_catalog(lang: str | None = None) -> dict:
    """Translations of the strings app.js uses (`t("…")`), for the current language."""
    lang = lang or get_lang()
    if lang == SOURCE:
        return {}
    from .extract import js_messages
    catalog = CATALOGS.get(lang, {})
    return {m: catalog[m] for m in js_messages() if m in catalog}


DATE_FORMATS = {"en": "%d %b %Y", "uk": "%d.%m.%Y", "es": "%d/%m/%Y", "de": "%d.%m.%Y", "fr": "%d/%m/%Y",
                "pt": "%d/%m/%Y", "pl": "%d.%m.%Y", "cs": "%d.%m.%Y", "tr": "%d.%m.%Y"}


def date_format(lang: str | None = None) -> str:
    return DATE_FORMATS.get(lang or get_lang(), DATE_FORMATS[SOURCE])
