"""Categories through MCP: created, renamed, moved, their fields added and changed; and a location renamed.
Nothing that parts have may get lost or hidden on the way."""
import json
import os
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.domain import categories as C  # noqa: E402
from app.domain import parts as P  # noqa: E402
from app.main import app  # noqa: E402
from app.mcp.tools import TOOLS, call  # noqa: E402


def setup_module():
    TestClient(app).__enter__()
    ok("create_category", name="Sensors X", slug="sx")
    ok("update_category", category="sx", add_fields=[{"key": "range_v", "name": "Range", "kind": "number", "unit": "V"},
                                                    {"key": "note_x", "name": "Note"}])
    ok("create_category", name="Hall X", slug="sx-hall", parent="sx")


def mcp(tool, /, **args):
    out = call(tool, args, "http://site")
    text = out["content"][0]["text"]
    return text if out["isError"] else json.loads(text)


def ok(tool, /, **args):
    out = mcp(tool, **args)
    assert not isinstance(out, str), out
    return out


def fails(tool, words, /, **args):
    out = mcp(tool, **args)
    assert isinstance(out, str) and words in out and "Internal" not in out, out


def fields(slug) -> dict:
    return {a["key"]: a for a in ok("get_category", category=slug)["attributes"]}


def attrs(pid) -> dict:
    with SessionLocal() as db:
        return dict(P.get_part(db, pid).attrs)


def test_create():
    a = ok("create_category", name="First", slug="cr-a", parent="sx")
    b = ok("create_category", name="Second", slug="cr-b", parent="sx")
    assert a["path"] == "Sensors X / First" and a["parent"] == "sx" and a["attributes"][0]["inherited"]
    with SessionLocal() as db:
        assert C.get_category(db, "cr-b").sort > C.get_category(db, "cr-a").sort  # after the last one, as in the form
    assert b["parts"] == 0
    fails("create_category", "already exists", name="Again", slug="cr-a")
    fails("create_category", "lowercase", name="Bad", slug="Bad Slug")
    fails("create_category", "not found", name="Lost", slug="lost", parent="no-such")
    fails("create_category", "slug", name="No code")


def test_rename_keeps_the_rest():
    ok("create_category", name="Old name", slug="rn", parent="sx")
    ok("update_category", category="rn", add_fields=[{"key": "rn_c", "name": "Kind", "kind": "choice", "choices": ["a", "b"]}])
    out = ok("update_category", category="rn", name="New name")
    assert out["path"] == "Sensors X / New name" and out["previous_path"] == "Sensors X / Old name" and out["slug"] == "rn"
    assert fields("rn")["rn_c"]["choices"] == ["a", "b"]
    fails("update_category", "name", category="rn", name=" ")
    fails("update_category", "Nothing to change", category="rn")
    fails("update_category", "not found", category="no-such", name="x")


def test_fields_are_changed_one_property_at_a_time():
    ok("create_category", name="Fields", slug="fl")
    ok("update_category", category="fl", add_fields=[
        {"key": "r", "name": "R", "kind": "number", "unit": "Ω"}, {"key": "t", "name": "T", "in_list": False}])
    pid = ok("create_part", category="fl", name="Field part", attrs={"r": "4k7", "t": "2k2"})["part"]["id"]
    ok("update_category", category="fl", change_fields=[{"key": "r", "name": "Resistance"}])
    f = fields("fl")
    assert f["r"]["name"] == "Resistance" and f["r"]["unit"] == "Ω" and f["r"]["kind"] == "number"
    assert list(f) == ["r", "t"] and f["t"]["in_list"] is False and attrs(pid) == {"r": 4700, "t": "2k2"}
    ok("update_category", category="fl", change_fields=[{"key": "r", "kind": "text"}, {"key": "t", "kind": "number"}])
    assert attrs(pid) == {"r": "4.7k", "t": 2200}


def test_mistakes_in_fields_change_nothing():
    before = fields("sx")
    fails("update_category", "belongs to the category “sx”", category="sx-hall", change_fields=[{"key": "range_v", "name": "X"}])
    fails("update_category", "There is no field “nope”", category="sx", change_fields=[{"key": "nope", "name": "X"}])
    fails("update_category", "delete", category="sx", change_fields=[{"key": "note_x", "delete": True}])
    fails("update_category", "twice", category="sx", change_fields=[{"key": "note_x"}, {"key": "note_x"}])
    fails("update_category", "Missing: name", category="sx", add_fields=[{"key": "z"}])
    fails("update_category", "Missing: key", category="sx", change_fields=[{"name": "z"}])
    fails("update_category", "note_x", category="sx", add_fields=[{"key": "note_x", "name": "Second"}])
    fails("update_category", "range_v", category="sx-hall", add_fields=[{"key": "range_v", "name": "Second"}])
    fails("update_category", "kind", category="sx", name="Changed", add_fields=[{"key": "z", "name": "Z", "kind": "date"}])
    for bad in ("x", ["x"], {"key": "z"}):
        fails("update_category", "lists of objects", category="sx", add_fields=bad)
    fails("update_category", "choices", category="sx", add_fields=[{"key": "z", "name": "Z", "choices": "a, b"}])
    assert fields("sx") == before and ok("get_category", category="sx")["name"] == "Sensors X"


def test_a_move_takes_everything_along():
    ok("create_category", name="To move", slug="mv", parent="sx")
    ok("create_category", name="Inside", slug="mv-in", parent="mv")
    ok("create_category", name="Target", slug="mv-to")
    pid = ok("create_part", category="mv-in", name="Moved part")["part"]["id"]
    out = ok("update_category", category="mv", parent="mv-to")
    assert out["path"] == "Target / To move" and out["children"] == ["mv-in"] and out["parts"] == 1
    assert ok("get_part", id=pid)["category_path"] == "Target / To move / Inside"
    assert ok("update_category", category="mv", name="Moved")["parent"] == "mv-to"  # not said: stays where it is
    assert ok("update_category", category="mv", parent="")["parent"] is None
    fails("update_category", "inside itself", category="mv", parent="mv-in")
    fails("update_category", "not found", category="mv", parent="no-such")


def test_a_move_that_would_hide_values_is_refused():
    ok("create_category", name="Hider", slug="hd", parent="sx")
    pid = ok("create_part", category="hd", name="With range", attrs={"range_v": "5"})["part"]["id"]
    fails("update_category", "Range (1 parts)", category="hd", parent="", name="Changed")
    out = ok("get_category", category="hd")
    assert out["parent"] == "sx" and out["name"] == "Hider" and attrs(pid) == {"range_v": 5}
    # the same field in the new place: nothing is hidden, and the value follows the kind it has there
    ok("create_category", name="Hider to", slug="hd-to")
    ok("update_category", category="hd-to", add_fields=[{"key": "range_v", "name": "Range as text"}])
    ok("update_category", category="hd", parent="hd-to")
    assert attrs(pid) == {"range_v": "5"}


def test_a_location_is_renamed():
    loc = ok("create_location", name="Shelf A", parent="Storage", description="diodes")
    ok("create_location", name="Shelf B", parent="Storage")
    pid = ok("create_part", category="sx", name="On the shelf", location=loc["path"])["part"]["id"]
    out = ok("update_location", location=loc["id"], name="Shelf C")
    assert out["path"] == "Storage / Shelf C" and out["previous_path"] == "Storage / Shelf A"
    assert out["description"] == "diodes"  # not said: stays
    assert ok("get_part", id=pid)["location"] == "Storage / Shelf C"
    assert [p["id"] for p in ok("search_parts", query="Shelf C")["items"]] == [pid]
    out = ok("update_location", location=loc["id"], name="Shelf D", description="LEDs")
    assert (out["path"], out["description"]) == ("Storage / Shelf D", "LEDs")
    fails("update_location", "already exists", location=loc["id"], name="shelf b")
    fails("update_location", "name", location=loc["id"], name="")
    fails("update_location", "Nothing to change", location=loc["id"])


def test_a_kind_that_would_spoil_values_is_refused():
    ok("create_category", name="Kinds", slug="kd")
    ok("update_category", category="kd", add_fields=[{"key": "t", "name": "T"}, {"key": "b", "name": "B", "kind": "bool"},
                                                    {"key": "empty", "name": "E"}])
    pid = ok("create_part", category="kd", name="Kinds part", attrs={"t": "about 5", "b": True})["part"]["id"]
    fails("update_category", "about 5", category="kd", change_fields=[{"key": "t", "kind": "number"}])
    fails("update_category", "T (1 parts", category="kd", name="Changed", change_fields=[{"key": "t", "kind": "bool"}])
    fails("update_category", "B (1 parts", category="kd", change_fields=[{"key": "b", "kind": "text"}])
    assert fields("kd")["t"]["kind"] == "text" and attrs(pid) == {"t": "about 5", "b": True}
    ok("update_category", category="kd", change_fields=[{"key": "t", "kind": "choice"}, {"key": "empty", "kind": "bool"}])
    ok("update_part", id=pid, attrs={"t": "5"})
    ok("update_category", category="kd", change_fields=[{"key": "t", "kind": "number"}])
    assert attrs(pid)["t"] == 5


def test_a_unit_has_no_prefix():
    ok("create_category", name="Units", slug="un")
    for unit in ("kΩ", "кОм", "mV", "MHz", "µF"):
        fails("update_category", "without a prefix", category="un", add_fields=[{"key": "u", "name": "U", "kind": "number", "unit": unit}])
    units = ("Ω", "Ом", "ohm", "mm", "мм", "mAh", "°C", "%", "A", "")
    ok("update_category", category="un", add_fields=[
        {"key": f"u{i}", "name": "U", "kind": "number", "unit": u} for i, u in enumerate(units)])
    fails("update_category", "without a prefix", category="un", change_fields=[{"key": "u0", "unit": "kΩ"}])


def test_a_path_is_not_a_name():
    loc = ok("create_location", name="Path box", parent="Storage")
    for name in ("Storage / Path box 2", "storage/Path box 2", "A / B"):
        fails("update_location", "is a path", location=loc["id"], name=name)
        fails("create_location", "is a path", name=name, parent="Storage")
    assert ok("update_location", location=loc["id"], name="Box 1/4")["path"] == "Storage / Box 1/4"


def test_no_two_categories_with_one_name_side_by_side():
    ok("create_category", name="Twin", slug="tw", parent="sx")
    fails("create_category", "already: tw", name="twin", slug="tw-2", parent="sx")
    other = ok("create_category", name="Twin", slug="tw-3")  # in another place it may be
    fails("update_category", "already: tw", category=other["slug"], parent="sx")
    ok("update_category", category="tw", name="TWIN")  # its own name in another case


def test_empty_fields_are_told_but_not_required():
    out = ok("create_part", category="bjt", name="Reminder part", attrs={"polarity": "NPN"})
    empty = {f["key"]: f for f in out["empty_fields"]}
    assert out["created"] and "polarity" not in empty and "TO-92" in empty["package"]["choices"]
    assert empty["vceo"] == {"key": "vceo", "name": empty["vceo"]["name"], "kind": "number", "unit": "V"}
    assert "ask the user" in out["empty_fields_hint"]
    out = ok("update_part", id=out["part"]["id"], attrs={"package": "TO-92"})
    assert "package" not in {f["key"] for f in out["empty_fields"]}
    # everything is filled, a "no" and a zero too: nothing to remind of
    ok("create_category", name="Reminder", slug="rem")
    ok("update_category", category="rem", add_fields=[{"key": "b", "name": "B", "kind": "bool"},
                                                      {"key": "n", "name": "N", "kind": "number"}])
    out = ok("create_part", category="rem", name="Full", attrs={"b": False, "n": 0})
    assert "empty_fields" not in out and "empty_fields_hint" not in out


def test_nothing_can_be_deleted():
    assert not [t for t in TOOLS if "delete" in t or "remove" in t]
