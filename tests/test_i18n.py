"""Interface languages: catalogs, choosing the language, translated pages and starter data."""
import os
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

import pytest  # noqa: E402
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
    assert i18n.pick_language(None, "it-IT,en;q=0.5,uk;q=0.9", browser=True) == "uk"  # by q
    assert i18n.pick_language("xx", "it", browser=True) == "en"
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
    assert '<option value="/language/uk?next=/c/resistors%3Fstock%3D1"' in page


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


def test_german():
    assert i18n.pick_language(None, "de-AT,de;q=0.9", browser=True) == "de"
    de = TestClient(app, cookies={"ecm_lang": "de"})
    page = de.get("/").text
    assert '<html lang="de"' in page and "Werkstattübersicht" in page and "Deutsch" in page
    assert "Alle Kategorien" in de.get("/catalog").text
    assert [i18n.ngettext("{n} file", "{n} files", n, "de") for n in (1, 2, 21)] == ["1 Datei", "2 Dateien", "21 Dateien"]
    from app.domain.parts import _condition
    assert (_condition("gebraucht"), _condition("neu")) == ("used", "new")
    _guesses((("Elektrolytkondensator 100uF", "caps-electrolytic"), ("Potentiometer 10k", "pots"), ("Sicherung 1A", "fuses"),
              ("Optokoppler PC817", "optocouplers"), ("Relais 5V", "relays"), ("Kippschalter", "switches"), ("Steckverbinder", "connectors"),
              ("Temperatursensor", "sensors"), ("Brückengleichrichter", "bridges")))


def test_polish():
    assert i18n.pick_language(None, "pl-PL,pl;q=0.9", browser=True) == "pl"
    pl = TestClient(app, cookies={"ecm_lang": "pl"})
    page = pl.get("/").text
    assert '<html lang="pl"' in page and "Przegląd warsztatu" in page and "Polski" in page
    assert "Wszystkie kategorie" in pl.get("/catalog").text
    forms = [i18n.ngettext("{n} file", "{n} files", n, "pl") for n in (0, 1, 2, 5, 12, 21, 22, 112)]
    assert forms == ["0 plików", "1 plik", "2 pliki", "5 plików", "12 plików", "21 plików", "22 pliki", "112 plików"]
    from app.domain.parts import _condition
    assert (_condition("używany"), _condition("nowa")) == ("used", "new")
    _guesses((("kondensator elektrolityczny 100uF", "caps-electrolytic"), ("potencjometr 10k", "pots"),
              ("bezpiecznik 1A", "fuses"), ("transoptor PC817", "optocouplers"), ("przekaźnik 5V", "relays"),
              ("mostek prostowniczy", "bridges"), ("dioda prostownicza", "diodes-rectifier"), ("potencjometr montażowy", "trimmers"),
              ("rezonator ceramiczny", "crystals")))
    _guesses((("cewka ekranowana 10uH", "inductors-tht"), ("dioda LED", "leds-tht")))


def test_turkish():
    assert i18n.pick_language(None, "tr-TR,tr;q=0.9", browser=True) == "tr"
    tr = TestClient(app, cookies={"ecm_lang": "tr"})
    page = tr.get("/").text
    assert '<html lang="tr"' in page and "Atölyeye genel bakış" in page and "Türkçe" in page
    assert "Tüm kategoriler" in tr.get("/catalog").text
    assert [i18n.ngettext("{n} file", "{n} files", n, "tr") for n in (1, 5)] == ["1 dosya", "5 dosya"]  # no plural after a number
    from app.domain.money import canonical_currency
    from app.domain.parts import _condition
    from app.domain.search.normalize import norm
    assert (_condition("kullanılmış"), _condition("yeni")) == ("used", "new")
    assert canonical_currency("₺") == canonical_currency("TL") == canonical_currency("try") == "TRY"
    assert norm("İzole") == norm("izole") and i18n.lower("İŞ") == "iş"  # "İ" is one letter, not "i" with a separate dot
    _guesses((("elektrolitik kondansatör 100uF", "caps-electrolytic"), ("potansiyometre 10k", "pots"), ("sigorta 1A", "fuses"),
              ("optokuplör PC817", "optocouplers"), ("röle 5V", "relays"), ("köprü diyot", "bridges")))


def test_french():
    assert i18n.pick_language(None, "fr-CA,fr;q=0.9", browser=True) == "fr"
    fr = TestClient(app, cookies={"ecm_lang": "fr"})
    page = fr.get("/").text
    assert '<html lang="fr"' in page and "Vue d&#39;ensemble de l&#39;atelier" in page and "Français" in page
    assert "Toutes les catégories" in fr.get("/catalog").text
    assert [i18n.ngettext("{n} file", "{n} files", n, "fr") for n in (0, 1, 2)] == ["0 fichier", "1 fichier", "2 fichiers"]
    from app.domain.parts import _condition
    assert (_condition("d'occasion"), _condition("neuf")) == ("used", "new")
    _guesses((("condensateur électrolytique 100uF", "caps-electrolytic"), ("potentiomètre 10k", "pots"), ("fusible 1A", "fuses"),
              ("optocoupleur PC817", "optocouplers"), ("relais 5V", "relays"), ("interrupteur", "switches"), ("connecteur", "connectors"),
              ("capteur de température", "sensors"), ("pont redresseur", "bridges"), ("diode de redressement", "diodes-rectifier"),
              ("résonateur céramique", "crystals"), ("condensateur céramique", "caps-ceramic"), ("résistance bobinée 5W", "resistors-power"),
              ("amplificateur opérationnel", "opamps"), ("LED rouge", "leds-tht")))


def test_portuguese():
    assert i18n.pick_language(None, "pt-BR,pt;q=0.9", browser=True) == "pt"
    pt = TestClient(app, cookies={"ecm_lang": "pt"})
    page = pt.get("/").text
    assert '<html lang="pt"' in page and "Visão geral da oficina" in page and "Português (Brasil)" in page
    assert "Todas as categorias" in pt.get("/catalog").text
    assert [i18n.ngettext("{n} file", "{n} files", n, "pt") for n in (1, 2)] == ["1 arquivo", "2 arquivos"]
    from app.domain.money import canonical_currency
    from app.domain.parts import _condition
    assert (_condition("usado"), _condition("novo")) == ("used", "new")
    assert canonical_currency("R$") == canonical_currency("reais") == canonical_currency("brl") == "BRL"
    _guesses((("capacitor eletrolítico 100uF", "caps-electrolytic"), ("potenciômetro 10k", "pots"), ("fusível 1A", "fuses"),
              ("optoacoplador PC817", "optocouplers"), ("relé 5V", "relays"), ("botão", "switches"), ("conector", "connectors"),
              ("sensor de temperatura", "sensors"), ("ponte retificadora", "bridges"), ("diodo retificador", "diodes-rectifier"),
              ("ressonador cerâmico", "crystals"), ("capacitor cerâmico", "caps-ceramic"), ("amplificador operacional", "opamps")))


def test_czech():
    assert i18n.pick_language(None, "cs-CZ,cs;q=0.9", browser=True) == "cs"
    cs = TestClient(app, cookies={"ecm_lang": "cs"})
    page = cs.get("/").text
    assert '<html lang="cs"' in page and "Přehled dílny" in page and "Čeština" in page
    assert "Všechny kategorie" in cs.get("/catalog").text
    forms = [i18n.ngettext("{n} file", "{n} files", n, "cs") for n in (0, 1, 2, 4, 5, 21, 22)]
    assert forms == ["0 souborů", "1 soubor", "2 soubory", "4 soubory", "5 souborů", "21 souborů", "22 souborů"]
    from app.domain.money import canonical_currency
    from app.domain.parts import _condition
    assert (_condition("použitá"), _condition("nový")) == ("used", "new")
    assert canonical_currency("Kč") == canonical_currency("korun") == canonical_currency("czk") == "CZK"
    _guesses((("elektrolytický kondenzátor 100uF", "caps-electrolytic"), ("potenciometr 10k", "pots"), ("pojistka 1A", "fuses"),
              ("optočlen PC817", "optocouplers"), ("relé 5V", "relays"), ("tlačítko", "switches"), ("konektor", "connectors"),
              ("teplotní čidlo", "sensors"), ("usměrňovací můstek", "bridges"), ("usměrňovací dioda", "diodes-rectifier"),
              ("keramický rezonátor", "crystals"), ("keramický kondenzátor", "caps-ceramic"), ("operační zesilovač", "opamps"),
              ("tlumivka 10uH", "inductors-tht")))


def test_every_language_is_complete():
    """The same placeholders and tags as in English, all plural forms, and an own date and unit format."""
    import re
    marks = re.compile(r"\{\w+\}|</?\w+>")
    from app.units import PREFIX_LABELS
    for lang, catalog in i18n.CATALOGS.items():
        forms = 1 + max(i18n.plural_index(n, lang) for n in range(30))
        assert lang in i18n.DATE_FORMATS and lang in PREFIX_LABELS, lang
        for key, text in catalog.items():
            assert not isinstance(text, list) or len(text) == forms, (lang, key)
            for one in text if isinstance(text, list) else [text]:
                assert sorted(marks.findall(one)) == sorted(marks.findall(key)), (lang, key)


def test_ukrainian_is_last_in_the_list():
    assert list(i18n.LANGUAGES)[0] == "en" and list(i18n.LANGUAGES)[-1] == "uk"


def _guesses(cases):
    from app.domain.guess import guess_category
    with SessionLocal() as db:
        for text, slug in cases:
            got = guess_category(db, text)
            assert got and got.slug == slug, (text, got and got.slug)


@pytest.mark.parametrize("lang, path, storage", [
    ("de", "Widerstände / Bedrahtet (THT)", "Lager"), ("pl", "Rezystory / Przewlekane (THT)", "Magazyn"),
    ("tr", "Dirençler / Delik tipi (THT)", "Depo"), ("fr", "Résistances / Traversant (THT)", "Stockage"),
    ("pt", "Resistores / Furo passante (THT)", "Depósito"), ("cs", "Rezistory / Vývodové (THT)", "Sklad")])
def test_starter_data_in_other_languages(lang, path, storage):
    from app.models import AttributeDef, Category, Location
    from app.seed import seed
    with _fresh_db() as db:
        seed(db, lang)
        assert db.scalar(select(Category).where(Category.slug == "resistors-tht")).path == path
        assert db.scalar(select(Location.name)) == storage
        for a in db.scalars(select(AttributeDef)):  # two options must not become the same word
            assert len(a.choice_list) == len(set(a.choice_list)), (a.key, a.choice_list)
        seen = [(c.parent_id, c.name) for c in db.scalars(select(Category))]
        assert len(seen) == len(set(seen))


def test_small_words_do_not_guess_a_category():
    """"de" of "Réseaux de résistances" is not a hint for "capteur de température"."""
    from app.domain.guess import guess_category
    from app.seed import seed
    for lang, text in (("fr", "capteur de température"), ("es", "sensor de temperatura"), ("pt", "sensor de temperatura")):
        with _fresh_db() as db:
            seed(db, lang)
            assert guess_category(db, text).slug == "sensors", lang


def test_usual_currency_of_the_language():
    from app.domain.money import default_currency
    with _fresh_db() as db:
        for lang, cur in (("en", "$"), ("de", "€"), ("pl", "zł"), ("tr", "TRY"), ("fr", "€"), ("pt", "BRL"), ("cs", "CZK")):
            token = i18n.set_lang(lang)
            try:
                assert default_currency(db) == cur
            finally:
                i18n.reset_lang(token)


def test_package_pictures_in_every_language():
    """A package written in words ("Zylinder 2×6") has the same picture as the English one."""
    from app.domain.packages import image_name
    for lang in i18n.LANGUAGES:
        assert image_name(i18n.gettext("Cylinder 2×6", lang), "xtal") == "xtal-2x6", lang
        assert image_name(i18n.gettext("Cylinder 3×8", lang), "xtal") == "xtal-3x8", lang
        assert image_name(i18n.gettext("Through-hole", lang), "tant") == "tant-tht", lang


def test_names_in_the_middle_of_a_line():
    from app.web.common import templates
    midline = templates.env.filters["midline"]
    for lang, want in (("en", "ceramic"), ("de", "Ceramic")):  # German nouns keep their capital
        token = i18n.set_lang(lang)
        try:
            assert midline("Ceramic") == want
        finally:
            i18n.reset_lang(token)


def test_new_languages_reach_the_search_text():
    from app.models import Category, Part, Setting
    from app.seed import seed
    with _fresh_db() as db:
        seed(db, "en")
        cat = db.scalar(select(Category).where(Category.slug == "resistors-tht"))
        db.add(Part(name="Old one", category=cat, condition="used", search_text=" old one used "))
        db.merge(Setting(key="search_languages", value="en uk"))  # as left by an older version
        db.commit()
        seed(db, "en")
        text = db.scalar(select(Part.search_text).where(Part.name == "Old one"))
        assert " gebraucht " in text and " kullanılmış " in text and " używane " in text


def test_field_names_do_not_repeat():
    from app.models import Category
    from app.seed import seed
    for lang in i18n.LANGUAGES:
        with _fresh_db() as db:
            seed(db, lang)
            for cat in db.scalars(select(Category)):
                names = [a.name for a in cat.attributes]
                assert len(names) == len(set(names)), (lang, cat.slug, names)
