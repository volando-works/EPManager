"""Production: reading KiCad schematics and BOMs, finding the parts, taking them for N boards."""
import json
import os
import tempfile
from pathlib import Path

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import set_password  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.domain import ValidationError, bom  # noqa: E402
from app.main import app  # noqa: E402

PW = "secret123"
# saved by KiCad 10.0.8: R1, R2 (EPManager part 15) and C1 (part 21), placed from the EPManager library
BOARD = (Path(__file__).parent / "fixtures" / "board.kicad_sch").read_text(encoding="utf-8")


def setup_module():
    global c, R, C
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})
    R = c.post("/api/parts", json={"category": "resistors-smd", "name": "BOM resistor 10k", "quantity": 100,
                                   "attrs": {"resistance": "10k", "package": "0805"}}).json()
    C = c.post("/api/parts", json={"category": "caps-ceramic", "name": "BOM cap 100n", "quantity": 5,
                                   "attrs": {"capacitance": "100n", "package": "0805"}}).json()


def teardown_module():
    for p in (R, C):
        c.request("DELETE", f"/api/parts/{p['id']}")


@pytest.fixture(autouse=True)
def logged_in():
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})
    yield


def board() -> str:
    """The real schematic, pointing at this test's parts."""
    return BOARD.replace("/p/15\"", f"/p/{R['id']}\"").replace("/p/21\"", f"/p/{C['id']}\"")


def qty(part) -> int:
    return c.get(f"/api/parts/{part['id']}").json()["quantity"]


def symbol(ref, *, value="1k", lib="Device:R", dnp="no", in_bom="yes", unit=1, paths=("/root",), extra=""):
    inst = "".join(f'(path "{p}" (reference "{ref}") (unit {unit}))' for p in paths)
    return (f'(symbol (lib_id "{lib}") (at 0 0 0) (unit {unit}) (in_bom {in_bom}) (dnp {dnp}) '
            f'(property "Reference" "{ref}") (property "Value" "{value}") '
            f'(property "Footprint" "Resistor_SMD:R_0805_2012Metric") {extra} '
            f'(instances (project "x" {inst})))')


def test_real_kicad_schematic():
    lines = bom.lines_from_schematics([board()])
    assert [(ln.refs, ln.qty, ln.value) for ln in lines] == [(["C1"], 1, "100n"), (["R1", "R2"], 2, "10k")]
    with SessionLocal() as db:
        bom.match(db, lines)
    assert {ln.part_id for ln in lines} == {R["id"], C["id"]} and {ln.how for ln in lines} == {"epmanager"}


def test_what_is_left_out_and_what_counts_twice():
    text = "(kicad_sch (version 20250114) (lib_symbols (symbol \"Device:R\" (property \"Reference\" \"R\"))) " + " ".join([
        symbol("R1"), symbol("R2", dnp="yes"), symbol("R3", in_bom="no"),
        symbol("#PWR01", lib="power:GND", value="GND"),
        symbol("U1", lib="Amplifier_Operational:LM358", value="LM358", unit=1),
        symbol("U1", lib="Amplifier_Operational:LM358", value="LM358", unit=2),  # the second half of the same chip
        symbol("R9", paths=("/root/sheetA", "/root/sheetB")),  # a sheet used twice: two resistors
    ]) + ")"
    got = {tuple(ln.refs): ln.qty for ln in bom.lines_from_schematics([text, text])}  # the same file twice: once
    assert got == {("R1", "R9", "R9"): 3, ("U1",): 1}
    with pytest.raises(ValidationError):
        bom.lines_from_schematics(["not a schematic"])


def test_bom_from_kicad_csv():
    default = ('"Refs","Value","Footprint","Qty","DNP"\n'
               '"C1","100n","Capacitor_SMD:C_0805_2012Metric","1",""\n'
               '"R1-R3","10k","Resistor_SMD:R_0805_2012Metric","3",""\n'
               '"R4","10k","Resistor_SMD:R_0805_2012Metric","1","DNP"\n'
               '"#PWR01","GND","","1",""\n')
    lines = bom.read_files([("board.csv", default.encode())])
    assert [(ln.refs, ln.qty) for ln in lines] == [(["C1"], 1), (["R1", "R2", "R3"], 3)]
    with SessionLocal() as db:
        bom.match(db, lines)
    assert [(ln.part_id, ln.how) for ln in lines] == [(C["id"], "value"), (R["id"], "value")]
    semicolons = "Reference;Value;Footprint;Quantity;EPManager\nR1,R2;10k;;2;http://x/p/%d\n" % R["id"]
    line, = bom.read_files([("b.csv", semicolons.encode())])
    assert line.qty == 2 and line.epm.endswith(f"/p/{R['id']}")
    with pytest.raises(ValidationError):
        bom.read_files([("b.csv", b"name,colour\nx,red\n")])


def test_taking_is_all_or_nothing():
    r0, c0 = qty(R), qty(C)
    with SessionLocal() as db:
        with pytest.raises(ValidationError) as e:
            bom.take(db, {R["id"]: 2, C["id"]: c0 + 1}, "Too many")
        assert "BOM cap 100n" in str(e.value)
    assert (qty(R), qty(C)) == (r0, c0)  # nothing was taken
    with SessionLocal() as db:
        assert bom.take(db, {R["id"]: 2, C["id"]: 1}, "Board A × 1") == 2
    assert (qty(R), qty(C)) == (r0 - 2, c0 - 1)
    log = c.get(f"/api/parts/{R['id']}").json()["movements"][0]
    assert log["delta"] == -2 and log["note"] == "Board A × 1"
    c.post(f"/api/parts/{R['id']}/adjust", json={"delta": 2})
    c.post(f"/api/parts/{C['id']}/adjust", json={"delta": 1})


def test_production_page():
    assert TestClient(app).get("/build", follow_redirects=False).status_code == 303  # admin only
    assert "Production" in c.get("/").text
    page = c.post("/build", files={"files": ("board.kicad_sch", board().encode())})
    assert page.status_code == 200 and "BOM resistor 10k" in page.text and "from the EPManager library" in page.text
    form = {"n": "2", "boards": "3", "note": "Board B", "source": "board.kicad_sch",
            "l0_refs": "C1", "l0_qty": "1", "l0_part": f"{C['id']} · BOM cap 100n",
            "l1_refs": "R1,R2", "l1_qty": "2", "l1_part": f"{R['id']} · BOM resistor 10k"}
    page = c.post("/build/check", data=form).text
    assert ">6<" in page and "Take from stock" in page  # 2 per board × 3
    short = c.post("/build/check", data={**form, "boards": "10"}).text
    assert "short by 5" in short and "Take from stock<" not in short  # 10 caps, 5 in stock: only the partial take
    assert 'name="partial"' in short and 'name="partial"' not in page  # offered only when something is short
    assert "Short by 5 pcs:" in short  # pieces, not kinds of parts
    r0, c0 = qty(R), qty(C)
    assert c.post("/build/take", data={**form, "boards": "10"}).status_code == 200  # refused, the page again
    assert (qty(R), qty(C)) == (r0, c0)
    r = c.post("/build/take", data=form, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/movements"
    assert (qty(R), qty(C)) == (r0 - 6, c0 - 3)
    c.post(f"/api/parts/{R['id']}/adjust", json={"delta": 6})
    c.post(f"/api/parts/{C['id']}/adjust", json={"delta": 3})

    # what is in stock: all the resistors needed (20), and the caps there are (5 of 10)
    r0, c0 = qty(R), qty(C)
    r = c.post("/build/take", data={**form, "boards": "10", "partial": "1"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/movements"
    assert (qty(R), qty(C)) == (r0 - 20, 0)
    assert "Still missing: BOM cap 100n (short by 5)" in c.get("/movements").text
    log = c.get(f"/api/parts/{C['id']}").json()["movements"][0]
    assert log["delta"] == -c0 and log["note"] == "Board B"
    page = c.post("/build/take", data={**form, "boards": "1", "l1_qty": "0", "partial": "1"}).text
    assert "none of these parts is in stock" in page  # only caps asked for, and there are none
    c.post(f"/api/parts/{R['id']}/adjust", json={"delta": 20})
    c.post(f"/api/parts/{C['id']}/adjust", json={"delta": c0})

    # by hand, without KiCad
    assert "Add parts" in c.get("/build?manual=1").text
    page = c.post("/build/check", data={"n": "0", "boards": "2", "new0_part": f"{R['id']} · x", "new0_qty": "4",
                                        "new1_part": "No such thing"}).text
    assert "No such part" in page and ">8<" in page


def test_claude_can_check_and_take():
    from test_mcp import connect, tool
    tok = connect(c)["access_token"]
    res, err = tool(c, tok, "check_parts_list", boards=2, lines=[
        {"value": "10k", "footprint": "Resistor_SMD:R_0805_2012Metric", "qty": 3, "refs": "R1-R3"},
        {"id": C["id"], "qty": 1}, {"value": "47u", "qty": 1}])
    assert not err and res["can_take"]
    assert res["lines"][0]["part"]["id"] == R["id"] and res["lines"][0]["needed"] == 6
    assert res["lines"][2]["part"] is None
    r0 = qty(R)
    done, err = tool(c, tok, "take_parts", items=res["to_take"], note="Claude board × 2")
    assert not err and done["taken"] == 2 and qty(R) == r0 - 6
    msg, err = tool(c, tok, "take_parts", items=[{"id": C["id"], "quantity": 1000}], note="x")
    assert err and "Nothing was taken" in msg
    c.post(f"/api/parts/{R['id']}/adjust", json={"delta": 6})
    c.post(f"/api/parts/{C['id']}/adjust", json={"delta": 2})
    json.dumps(res)  # all of it can be sent back to Claude


def test_production_takes_are_marked_in_the_stock_log():
    r0 = qty(R)
    c.post("/build/take", data={"n": "1", "boards": "1", "note": "", "l0_qty": "1", "l0_part": f"{R['id']} · x"})
    log = c.get(f"/api/parts/{R['id']}").json()["movements"][0]
    assert log["kind"] == "production" and log["note"] == ""  # the badge says it; no word in the comment
    c.post(f"/api/parts/{R['id']}/adjust", json={"delta": 1, "note": "back"})
    assert qty(R) == r0
    page = c.get("/movements", params={"f": "1", "c": "@production"}).text
    assert 'class="kind-badge"' in page and "<td class=\"sub\">back</td>" not in page  # only production
    page = c.get("/movements").text
    assert "back" in page and 'value="@production" checked' in page and 'value="n:back" checked' in page
    page = c.get("/movements", params=[("f", "1"), ("c", "n:back")]).text
    assert "<td class=\"sub\">back</td>" in page and 'value="@production" checked' not in page
    assert "Nothing matches the filter." in c.get("/movements", params={"f": "1"}).text  # nothing ticked


def test_old_production_notes_become_the_mark():
    import sqlite3
    import tempfile
    from pathlib import Path
    from sqlalchemy import create_engine
    from app.db import migrate
    path = Path(tempfile.mkdtemp()) / "old.sqlite3"
    con = sqlite3.connect(path)
    for t in ("categories (id INTEGER PRIMARY KEY, parent_id INTEGER)", "parts (id INTEGER PRIMARY KEY)",
              "locations (id INTEGER PRIMARY KEY)",
              "stock_movements (id INTEGER PRIMARY KEY, delta INTEGER, note VARCHAR(300) NOT NULL DEFAULT '')"):
        con.execute(f"CREATE TABLE {t}")
    con.executemany("INSERT INTO stock_movements (delta, note) VALUES (?, ?)",
                    [(-2, "Production"), (-1, "Виробництво"), (-1, "Board B"), (5, "Production"), (-1, "")])
    con.commit()
    con.close()
    migrate(create_engine(f"sqlite:///{path}"))
    rows = sqlite3.connect(path).execute("SELECT delta, note, kind FROM stock_movements ORDER BY id").fetchall()
    assert rows == [(-2, "", "production"), (-1, "", "production"), (-1, "Board B", ""), (5, "Production", ""), (-1, "", "")]


def test_a_category_chooses_its_icon():
    from app.models import Category
    from app.web.common import _cat_symbol
    adm = c  # the admin of this file (a new password would log it out)
    form = adm.get("/settings/categories/0").text
    assert 'name="icon" value="capacitors"' in form and 'name="icon" value="letter"' in form
    adm.post("/settings/categories/0", data={"name": "Icon test", "slug": "icon-test", "sort": "900", "icon": "relays"})
    adm.post("/settings/categories/0", data={"name": "Icon child", "slug": "icon-child", "sort": "0", "icon": "",
                                             "parent_id": str(SessionLocal().query(Category).filter_by(slug="icon-test").one().id)})
    with SessionLocal() as db:
        top = db.query(Category).filter_by(slug="icon-test").one()
        child = db.query(Category).filter_by(slug="icon-child").one()
        assert _cat_symbol(top) == "cat-relays" and _cat_symbol(child) == ""  # a subcategory: its own letter
        res = db.query(Category).filter_by(slug="resistors").one()
        assert _cat_symbol(res) == "cat-resistors"  # nothing chosen: by the code
        top_id, child_id = top.id, child.id
    adm.post(f"/settings/categories/{top_id}", data={"name": "Icon test", "slug": "icon-test", "sort": "900", "icon": "<x>"})
    with SessionLocal() as db:
        assert db.get(Category, top_id).icon == ""  # only values from the picker are kept
    adm.post(f"/settings/categories/{child_id}/delete")
    adm.post(f"/settings/categories/{top_id}/delete")
