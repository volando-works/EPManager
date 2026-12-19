"""Finds every translatable string and compares it with the catalogs.

    python -m app.i18n.extract            # what is missing or unused in each catalog
    python -m app.i18n.extract --json     # the missing ones as a JSON skeleton to fill in

Strings are taken from `_()`, `gettext()`, `ngettext()` and `N_()` calls in app/**/*.py, the same
calls in templates, `t()` / `tn()` in app/static/app.js, and the starter data in app/seed.py.
Messages must be plain string literals (no f-strings), otherwise they cannot be found here.
"""
import ast
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
PY_FUNCS = {"_": 1, "gettext": 1, "N_": 1, "ngettext": 2}
JS_RE = re.compile(r"""\b(t|tn)\(\s*"((?:[^"\\]|\\.)*)"(?:\s*,\s*"((?:[^"\\]|\\.)*)")?""")


def _python_messages() -> dict[str, bool]:
    """{message: is_plural} from Python files."""
    out: dict[str, bool] = {}
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in PY_FUNCS):
                continue
            args = node.args[:PY_FUNCS[node.func.id]]
            if args and all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args):
                out[args[0].value] = out.get(args[0].value, False) or node.func.id == "ngettext"
    return out


def _template_messages() -> dict[str, bool]:
    from jinja2 import Environment
    from jinja2.ext import extract_from_ast
    env = Environment()
    out: dict[str, bool] = {}
    for path in sorted((APP / "templates").rglob("*.html")):
        parsed = env.parse(path.read_text(encoding="utf-8"))
        for _lineno, func, message in extract_from_ast(parsed, ("_", "gettext", "ngettext", "N_")):
            first = message[0] if isinstance(message, tuple) else message
            if isinstance(first, str):
                out[first] = out.get(first, False) or func == "ngettext"
    return out


@lru_cache(maxsize=1)
def _js() -> dict[str, bool]:
    text = (APP / "static" / "app.js").read_text(encoding="utf-8")
    return {json.loads(f'"{m[1]}"'): m[0] == "tn" for m in JS_RE.findall(text)}


def js_messages() -> list[str]:
    return list(_js())


def _seed_messages() -> dict[str, bool]:
    from ..seed import translatable_strings
    return {s: False for s in translatable_strings()}


def all_messages() -> dict[str, bool]:
    """{message: is_plural} for the whole application."""
    out: dict[str, bool] = {}
    for part in (_python_messages(), _template_messages(), _js(), _seed_messages()):
        for message, plural in part.items():
            out[message] = out.get(message, False) or plural
    return out


def report() -> dict[str, dict]:
    from . import CATALOGS
    messages = all_messages()
    out = {}
    for lang, catalog in CATALOGS.items():
        out[lang] = {
            "missing": sorted(m for m in messages if m not in catalog),
            "unused": sorted(m for m in catalog if m not in messages),
            "plural_mismatch": sorted(m for m, plural in messages.items()
                                      if m in catalog and plural != isinstance(catalog[m], list)),
        }
    return out


def main(argv: list[str]) -> int:
    result = report()
    if "--json" in argv:
        messages = all_messages()
        print(json.dumps({lang: {m: (["", "", ""] if messages[m] else "") for m in r["missing"]}
                          for lang, r in result.items()}, ensure_ascii=False, indent=2))
        return 0
    bad = False
    for lang, r in result.items():
        for kind, items in r.items():
            if items:
                bad = True
                print(f"{lang}: {len(items)} {kind}")
                for m in items:
                    print("   ", repr(m))
    if not bad:
        print("All catalogs are complete.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
