"""First start, login, settings, backups, interface language."""
import asyncio
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy.orm import Session

from .. import backup, i18n
from ..auth import (SESSION_KEY, auto_category_enabled, check_password, check_recovery_code, has_recovery_code,
                    CATALOG_VIEW_COOKIE, CATALOG_VIEWS, LOCATION_VIEW_COOKIE, LOCATION_VIEWS, catalog_view_default,
                    home_summary_enabled, location_view_default, package_photos_enabled,
                    log_in,
                    new_recovery_code, password_is_set, password_problem, require_admin, set_default_language, set_password,
                    set_setting)
from ..config import BACKUP_DIR
from ..db import get_db
from ..domain import ValidationError, money, rates
from ..domain.search.document import reindex_parts
from ..i18n import _, ngettext
from ..security import attempt, check_attempts
from .common import flash, redirect, render, safe_next

router = APIRouter()
admin = [Depends(require_admin)]
SHOW_CODE_KEY = "recovery_code_to_show"  # a new code waits in the session until it is shown once


@router.get("/setup", response_class=HTMLResponse)
def setup(request: Request, db: Session = Depends(get_db)):
    if password_is_set(db):
        return redirect("/login")
    return render(request, "setup.html")


@router.post("/setup")
async def setup_post(request: Request, db: Session = Depends(get_db)):
    if password_is_set(db):
        return redirect("/login")
    form = await request.form()
    pw = form.get("password", "")
    problem = password_problem(pw, form.get("password2", ""))
    if problem:
        flash(request, problem, "err")
        return redirect("/setup")
    set_password(db, pw)
    log_in(request, db)
    return _show_new_code(request, db, _("Password set. You are logged in as admin"))


@router.get("/login", response_class=HTMLResponse)
def login(request: Request, next: str = "/", db: Session = Depends(get_db)):
    if not password_is_set(db):
        return redirect("/setup")
    return render(request, "login.html", next=next if safe_next(next) else "/")


@router.post("/login")
async def login_post(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    nxt = form.get("next") or "/"
    if not safe_next(nxt):
        nxt = "/"
    check_attempts(request)
    if attempt(request, check_password(db, form.get("password"))):
        log_in(request, db)
        return redirect(nxt)
    await asyncio.sleep(1)  # a pause after a failed attempt, so the password cannot be guessed quickly
    # the error is shown right in the form, not as a notification that disappears
    return render(request, "login.html", next=nxt, error=_("Wrong password. Check the keyboard layout and Caps Lock."))


def _show_new_code(request: Request, db: Session, message: str, next_url: str = "/"):
    """Creates a new recovery code and goes to the page where it is shown once."""
    request.session[SHOW_CODE_KEY] = new_recovery_code(db)
    flash(request, message)
    return redirect("/recovery-code?" + urlencode({"next": next_url}))


@router.get("/recovery-code", response_class=HTMLResponse)
def recovery_code_page(request: Request, next: str = "/"):
    code = request.session.pop(SHOW_CODE_KEY, None)
    if not code:  # already shown (the page was reloaded): it is not shown twice
        return redirect(next if safe_next(next) else "/")
    resp = render(request, "recovery_code.html", code=code, next=next if safe_next(next) else "/")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.get("/forgot", response_class=HTMLResponse)
def forgot(request: Request, db: Session = Depends(get_db)):
    if not password_is_set(db):
        return redirect("/setup")
    return render(request, "forgot.html", has_code=has_recovery_code(db))


@router.post("/forgot")
async def forgot_post(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    pw = form.get("new", "")
    check_attempts(request)
    if not attempt(request, check_recovery_code(db, form.get("code"))):
        error = _("The recovery code does not match") if has_recovery_code(db) else _("No recovery code has been created yet")
    else:
        error = password_problem(pw, form.get("new2", ""))
    if error:
        await asyncio.sleep(1)
        return render(request, "forgot.html", has_code=has_recovery_code(db), error=error, code=form.get("code", ""))
    set_password(db, pw)
    log_in(request, db)  # other logins (with the old password) stop working after this
    # the used code no longer works, so a new one is issued right away
    return _show_new_code(request, db, _("Password changed. You are logged in as admin"))


@router.post("/logout")
def logout(request: Request):
    request.session.pop(SESSION_KEY, None)
    return redirect("/")


@router.get("/language/{code}")
def set_language(code: str, request: Request, next: str = "/"):
    """The language switcher in the side menu: remembers the choice in a cookie and goes back."""
    resp = redirect(next if safe_next(next) else "/")
    if code in i18n.LANGUAGES:
        resp.set_cookie(i18n.COOKIE, code, max_age=60 * 60 * 24 * 365 * 5, samesite="lax")
    return resp


@router.get("/settings", response_class=HTMLResponse, dependencies=admin)
def settings_page(request: Request, db: Session = Depends(get_db)):
    from ..domain.parts import low_stock_limit
    hours = backup.interval_hours()
    return render(request, "settings.html", backups=backup.list_backups()[:10],
                  backup_interval=hours, backup_intervals=backup.INTERVALS, backup_next=backup.next_backup_time(hours),
                  backup_keep=backup.BACKUP_KEEP,
                  base=str(request.base_url).rstrip("/"), low_limit=low_stock_limit(db),
                  has_code=has_recovery_code(db), auto_category=auto_category_enabled(db),
                  home_summary=home_summary_enabled(db), package_photos=package_photos_enabled(db),
                  catalog_view=catalog_view_default(db), catalog_views=CATALOG_VIEWS,
                  location_view=location_view_default(db), location_views=LOCATION_VIEWS,
                  # what this browser shows now, if it was switched on the page itself
                  my_catalog_view=request.cookies.get(CATALOG_VIEW_COOKIE),
                  my_location_view=request.cookies.get(LOCATION_VIEW_COOKIE),
                  money=money.settings_view(db),
                  site_language=i18n.site_default(), languages=i18n.LANGUAGES)


@router.post("/settings/password", dependencies=admin)
async def settings_password(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    problem = password_problem(form.get("new", ""), form.get("new2", ""))
    if not check_password(db, form.get("old", "")):
        flash(request, _("The current password is wrong"), "err")
    elif problem:
        flash(request, problem, "err")
    else:
        set_password(db, form.get("new"))
        log_in(request, db)  # this login stays, all the others are reset
        flash(request, _("Password changed. Other logins were reset and need to log in again"))
    return redirect("/settings")


@router.post("/settings/recovery-code", dependencies=admin)
def settings_recovery_code(request: Request, db: Session = Depends(get_db)):
    return _show_new_code(request, db, _("A new recovery code was created; the old one no longer works"), "/settings")


@router.post("/settings/auto-category", dependencies=admin)
async def settings_auto_category(request: Request, db: Session = Depends(get_db)):
    on = bool((await request.form()).get("on"))
    set_setting(db, "auto_category", "1" if on else "0")
    flash(request, _("Category guessing is on") if on else _("Category guessing is off"))
    return redirect("/settings")


@router.post("/settings/package-photos", dependencies=admin)
async def settings_package_photos(request: Request, db: Session = Depends(get_db)):
    on = bool((await request.form()).get("on"))
    set_setting(db, "package_photos", "1" if on else "0")
    flash(request, _("Parts without a photo show the picture of their package") if on
          else _("Package pictures are not shown instead of photos"))
    return redirect("/settings")


@router.post("/settings/home-summary", dependencies=admin)
async def settings_home_summary(request: Request, db: Session = Depends(get_db)):
    on = bool((await request.form()).get("show"))
    set_setting(db, "home_summary", "1" if on else "0")
    flash(request, _("The summary is shown on the dashboard") if on else _("The summary is hidden from the dashboard"))
    return redirect("/settings")


@router.post("/settings/catalog-view", dependencies=admin)
async def settings_catalog_view(request: Request, db: Session = Depends(get_db)):
    view = str((await request.form()).get("view") or "")
    if view not in CATALOG_VIEWS:
        flash(request, _("Choose a view"), "err")
        return redirect("/settings")
    set_setting(db, "catalog_view", view)
    flash(request, _("Saved"))
    resp = redirect("/settings")
    resp.set_cookie(CATALOG_VIEW_COOKIE, view, max_age=60 * 60 * 24 * 365 * 5, samesite="lax")  # and in this browser
    return resp


@router.post("/settings/location-view", dependencies=admin)
async def settings_location_view(request: Request, db: Session = Depends(get_db)):
    view = str((await request.form()).get("view") or "")
    if view not in LOCATION_VIEWS:
        flash(request, _("Choose a view"), "err")
        return redirect("/settings")
    set_setting(db, "location_view", view)
    flash(request, _("Saved"))
    resp = redirect("/settings")
    resp.set_cookie(LOCATION_VIEW_COOKIE, view, max_age=60 * 60 * 24 * 365 * 5, samesite="lax")  # and in this browser
    return resp


@router.post("/settings/language", dependencies=admin)
async def settings_language(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        code = set_default_language(db, str(form.get("language", "")))
    except ValidationError as e:
        flash(request, str(e), "err")
        return redirect("/settings")
    resp = redirect("/settings")
    resp.delete_cookie(i18n.COOKIE)  # the admin sees the site the way visitors will
    i18n.set_lang(code)
    flash(request, _("The site's language is now {language}", language=i18n.LANGUAGES[code]))
    return resp


@router.post("/settings/low-stock", dependencies=admin)
async def settings_low_stock(request: Request, db: Session = Depends(get_db)):
    from ..domain.parts import set_low_stock_limit
    form = await request.form()
    try:
        n = set_low_stock_limit(db, form.get("limit"))
        flash(request, _("“Running low” now means {n} pcs or fewer", n=n))
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect("/settings")


@router.post("/settings/currency", dependencies=admin)
async def settings_currency(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    typed = dict(zip(form.getlist("rate_currency"), form.getlist("rate")))
    auto, was_auto = bool(form.get("auto")), money.auto_rates(db)
    try:
        cur = money.save_settings(db, form.get("currency", ""), auto=auto, rates=typed,
                                  local=form.get("local") if "local" in form else None)
        flash(request, _("Saved. The default currency is {currency}", currency=cur))
        if auto and not was_auto:  # do not wait for the background check
            await run_in_threadpool(rates.update, db)
    except ValidationError as e:
        db.rollback()
        flash(request, str(e), "err")
    return redirect("/settings#money")


@router.post("/settings/rates", dependencies=admin)
def settings_rates(request: Request, db: Session = Depends(get_db)):
    """"Update now": today's exchange rates."""
    try:
        rates.update(db)
        flash(request, _("The exchange rates are updated"))
    except ValidationError as e:
        db.rollback()
        flash(request, str(e), "err")
    return redirect("/settings#money")


@router.post("/settings/backup-interval", dependencies=admin)
async def settings_backup_interval(request: Request, db: Session = Depends(get_db)):
    raw = str((await request.form()).get("hours") or "")
    if not raw.isdecimal() or int(raw) not in backup.INTERVALS:
        flash(request, _("Choose how often"), "err")
        return redirect("/settings#backups")
    set_setting(db, backup.SETTING, raw)
    flash(request, _("Automatic backups are off") if raw == "0" else _("Saved"))
    return redirect("/settings#backups")


@router.post("/settings/backup", dependencies=admin)
def settings_backup(request: Request):
    try:
        path = backup.make_backup()
    except backup.ERRORS as e:
        flash(request, _("The backup was not made: {error}. Check the free space on the disk.", error=e), "err")
    else:
        flash(request, _("Backup created: {name}", name=path.name))
    return redirect("/settings")


@router.get("/settings/backup/{name}", dependencies=admin)
def settings_backup_download(name: str):
    if not re.match(r"^ecm-[0-9-]+\.tar\.gz$", name) or not (BACKUP_DIR / name).exists():
        raise HTTPException(404)
    return FileResponse(BACKUP_DIR / name, filename=name)


@router.post("/settings/reindex", dependencies=admin)
def settings_reindex(request: Request, db: Session = Depends(get_db)):
    n = reindex_parts(db)
    flash(request, ngettext("Search index rebuilt ({n} item)", "Search index rebuilt ({n} items)", n))
    return redirect("/settings")
