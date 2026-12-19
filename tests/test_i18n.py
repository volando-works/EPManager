"""Interface languages: catalogs, choosing the language, translated pages and starter data."""
import os
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import i18n  # noqa: E402
from app.auth import set_password  # noqa: E402
from app.db import Base, SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

PW = "secret123"
UK = {"Cookie": "ecm_lang=uk"}  # the visitor chose Ukrainian in the side menu
UK_BROWSER = {"Accept-Language": "uk-UA,uk;q=0.9,en;q=0.5"}  # pages do not follow it, the API does


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})  # API changes need a login on the site


def test_catalogs_are_complete():
    from app.i18n.extract import report
    for lang, r in report().items():
        assert r == {"missing": [], "unused": [], "plural_mismatch": []}, (lang, r)


def test_placeholders_survive_translation():
    import re
    for lang, catalog in i18n.CATALOGS.items():
        for msg, tr in catalog.items():
            want = set(re.findall(r"\{\w+\}", msg))
            for form in tr if isinstance(tr, list) else [tr]:
                # a translation must not ask for values the code does not pass ({n} comes with plurals)
                allowed = want | ({"{n}"} if isinstance(tr, list) else set())
                assert set(re.findall(r"\{\w+\}", form)) <= allowed, (lang, msg, form)
                assert want <= set(re.findall(r"\{\w+\}", form)) | {"{n}"}, (lang, msg, form)  # nothing lost


def test_gettext_and_plurals():
    assert i18n.gettext("Saved", "uk") == "Збережено" and i18n.gettext("Saved", "en") == "Saved"
    assert i18n.gettext("Not in any catalog", "uk") == "Not in any catalog"
    assert i18n.gettext("Backup created: {name}", "uk", name="x") == "Резервну копію створено: x"
    forms = [i18n.ngettext("{n} file", "{n} files", n, "uk") for n in (1, 2, 5, 11, 21, 22, 112)]
    assert forms == ["1 файл", "2 файли", "5 файлів", "11 файлів", "21 файл", "22 файли", "112 файлів"]
    assert [i18n.ngettext("{n} file", "{n} files", n, "en") for n in (1, 2, 0)] == ["1 file", "2 files", "0 files"]
    assert i18n.ngettext("{n} item", "{n} items", 1200, "en", n="1 200") == "1 200 items"


def test_language_choice():
    assert i18n.pick_language("uk", "en-US") == "uk"  # the switcher wins
    assert i18n.pick_language(None, "uk-UA,uk;q=0.9,en;q=0.8") == "en"  # a page: the site's language, not the browser's
    assert i18n.pick_language(None, "uk-UA,uk;q=0.9,en;q=0.8", browser=True) == "uk"  # the API
    assert i18n.pick_language(None, "de-DE,en;q=0.5,uk;q=0.9", browser=True) == "uk"  # by q
    assert i18n.pick_language("xx", "fr", browser=True) == "en"
    assert i18n.pick_language(None, "") == "en"


def test_site_language_setting():
    guest = TestClient(app)
    assert '<html lang="en"' in guest.get("/", headers=UK_BROWSER).text  # English after the install
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    assert 'option value="en" selected' in adm.get("/settings").text
    r = adm.post("/settings/language", data={"language": "uk"}, follow_redirects=False)
    assert "ecm_lang=" in r.headers["set-cookie"]  # the admin's own choice is dropped, to see the change
    try:
        assert "Огляд майстерні" in guest.get("/").text
        assert "Workshop overview" in guest.get("/language/en", follow_redirects=True).text  # the visitor's own choice
        assert 'option value="uk" selected' in adm.get("/settings").text
        assert "Невідома мова" in adm.post("/settings/language", data={"language": "xx"}).text
    finally:
        adm.post("/settings/language", data={"language": "en"})
    assert "Workshop overview" in TestClient(app).get("/").text


def test_pages_in_both_languages():
    en = c.get("/").text
    assert '<html lang="en"' in en and "Workshop overview" in en and "ECM_I18N" not in en
    uk = c.get("/", headers=UK).text
    assert '<html lang="uk"' in uk and "Огляд майстерні" in uk and "window.ECM_I18N" in uk
    import json
    js = json.loads(uk.split("window.ECM_I18N = ")[1].split(";</script>")[0])
    assert js["Cancel"] == "Скасувати" and js["{n} file"] == ["{n} файл", "{n} файли", "{n} файлів"]  # what app.js needs
    assert "Workshop overview" not in js  # only app.js strings, not the whole catalog
    for url in ("/catalog", "/c/resistors", "/locations", "/movements", "/restock", "/search?q=4.8k",
                "/login", "/forgot", "/nope"):
        for headers in ({}, UK):
            r = c.get(url, headers=headers)
            assert r.status_code in (200, 404), url
    assert "Сторінку не знайдено" in c.get("/nope", headers=UK).text
    adm = TestClient(app, cookies={"ecm_lang": "uk"})
    adm.post("/login", data={"password": PW})
    for url in ("/settings", "/settings/categories", "/settings/categories/1", "/p/new", "/p/new?category=bjt"):
        page = adm.get(url).text
        assert "Налаштування" in page, url
    assert "Ом" in adm.get("/p/new?category=resistors-tht").text  # unit labels in Ukrainian


def test_switcher_sets_cookie_and_goes_back():
    guest = TestClient(app)
    r = guest.get("/language/uk", params={"next": "/catalog?x=1"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/catalog?x=1"
    assert "ecm_lang=uk" in r.headers["set-cookie"]
    assert "Усі категорії" in guest.get("/catalog").text
    r = guest.get("/language/en", params={"next": "//evil.com"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    assert "All categories" in guest.get("/catalog").text
    assert "ecm_lang" not in guest.get("/language/xx", follow_redirects=False).headers.get("set-cookie", "")
    page = guest.get("/c/resistors?stock=1").text  # the switcher links back to the same page
    assert 'href="/language/uk?next=/c/resistors%3Fstock%3D1"' in page


def test_api_errors_follow_accept_language():
    body = {"category": "nope", "name": "X"}
    assert "not found" in c.post("/api/parts", json=body).json()["detail"]
    assert "не знайдено" in c.post("/api/parts", json=body, headers=UK_BROWSER).json()["detail"]
    assert c.get("/api/parse", params={"value": "4k7", "unit": "Ом"}).json()["display"] == "4.7 kΩ"
    assert c.get("/api/parse", params={"value": "4k7", "unit": "Ω"}, headers=UK_BROWSER).json()["display"] == "4.7 кОм"


def test_flash_messages_are_translated():
    adm = TestClient(app, cookies={"ecm_lang": "uk"})
    adm.post("/login", data={"password": PW})
    assert "Тепер «закінчується» — це 5 шт або менше" in adm.post("/settings/low-stock", data={"limit": "5"}).text


def _fresh_db():
    from app import models  # noqa: F401
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return Session(engine)


def test_starter_data_in_ukrainian():
    from app.models import AttributeDef, Category, Location
    from app.seed import seed
    with _fresh_db() as db:
        seed(db, "uk")
        tht = db.scalar(select(Category).where(Category.slug == "resistors-tht"))
        assert tht.path == "Резистори / Вивідні (THT)"
        res = next(a for a in tht.attributes if a.key == "resistance")
        assert res.name == "Опір" and res.unit == "Ω"  # units are symbols in every language
        typ = next(a for a in tht.attributes if a.key == "type")
        assert typ.choice_list == ["Металоплівковий", "Вуглецевий", "Металооксидний"]
        ic = db.scalar(select(AttributeDef).where(AttributeDef.key == "package", AttributeDef.category_id == db.scalar(
            select(Category.id).where(Category.slug == "opamps"))))
        assert ic.choice_list[-1] == "Модуль" and "DIP-8" in ic.choice_list
        assert db.scalar(select(Location.name)) == "Склад"


def test_starter_data_in_english():
    from app.models import Category
    from app.seed import seed
    with _fresh_db() as db:
        seed(db, "en")
        assert db.scalar(select(Category).where(Category.slug == "resistors-tht")).path == "Resistors / Through-hole (THT)"


def test_old_ukrainian_units_and_notes_are_upgraded():
    from app.models import AttributeDef, Category, Part, StockMovement
    from app.seed import seed
    with _fresh_db() as db:
        seed(db, "uk")
        res = db.scalar(select(AttributeDef).where(AttributeDef.key == "resistance"))
        res.unit = "Ом"  # as stored by older versions
        part = Part(category=res.category, name="R", attrs={"resistance": 4700.0}, quantity=1, search_text=" r 4.7 ком ")
        db.add(part)
        db.flush()
        db.add(StockMovement(part=part, delta=1, quantity_after=1, note="Створено"))
        db.add(StockMovement(part=part, delta=1, quantity_after=2, note="мій коментар"))
        db.commit()
        seed(db)
        db.refresh(res)
        db.refresh(part)
        assert res.unit == "Ω"
        assert " 4.7 kω " in part.search_text and " 4.7 ком " in part.search_text  # reindexed with both spellings
        assert sorted(m.note for m in db.scalars(select(StockMovement))) == ["Created", "мій коментар"]
        assert db.scalar(select(Category.name).where(Category.slug == "resistors")) == "Резистори"  # data stays


def test_system_notes_are_shown_in_the_interface_language():
    from app.domain.parts import note_label
    token = i18n.set_lang("uk")
    try:
        assert note_label("Created via API") == "Створено через API" and note_label("my note") == "my note"
    finally:
        i18n.reset_lang(token)
    assert note_label("Edited") == "Edited"


def test_spanish():
    assert i18n.pick_language(None, "es-ES,es;q=0.9", browser=True) == "es"
    assert i18n.pick_language("es", "") == "es"
    es = TestClient(app, cookies={"ecm_lang": "es"})
    page = es.get("/").text
    assert '<html lang="es"' in page and "Resumen del taller" in page and "Español" in page
    assert "Todas las categorías" in es.get("/catalog").text
    assert i18n.ngettext("{n} file", "{n} files", 1, "es") == "1 archivo"
    assert i18n.ngettext("{n} file", "{n} files", 5, "es") == "5 archivos"
    assert i18n.date_format("es") == "%d/%m/%Y"
    msg = es.post("/api/parts", json={"category": "nope", "name": "X"}, headers={"Accept-Language": "es"}).json()["detail"]
    assert "Entra en el sitio" in msg  # API messages follow Accept-Language
    from app.domain.parts import _condition
    assert (_condition("usado"), _condition("nueva")) == ("used", "new")
    from app.domain.guess import guess_category
    with SessionLocal() as db:
        for text, slug in (("condensador electrolítico 100uF", "caps-electrolytic"), ("potenciómetro 10k", "pots"),
                           ("fusible 1A", "fuses"), ("optoacoplador PC817", "optocouplers")):
            assert guess_category(db, text).slug == slug, text


def test_starter_data_in_spanish():
    from app.models import AttributeDef, Category, Location
    from app.seed import seed
    with _fresh_db() as db:
        seed(db, "es")
        tht = db.scalar(select(Category).where(Category.slug == "resistors-tht"))
        assert tht.path == "Resistencias / De inserción (THT)"
        res = next(a for a in tht.attributes if a.key == "resistance")
        assert res.name == "Resistencia" and res.unit == "Ω"
        typ = next(a for a in tht.attributes if a.key == "type")
        assert typ.choice_list == ["Película metálica", "Carbón", "Óxido metálico"]
        assert db.scalar(select(Location.name)) == "Almacén"
        opamps = db.scalar(select(Category.id).where(Category.slug == "opamps"))
        pkg = db.scalar(select(AttributeDef).where(AttributeDef.key == "package", AttributeDef.category_id == opamps))
        assert pkg.name == "Encapsulado" and pkg.choice_list[-1] == "Módulo" and "DIP-8" in pkg.choice_list
