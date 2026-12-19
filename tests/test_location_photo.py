"""A photo of a storage location: added in the location form, replaced, removed, and deleted with the location."""
import io
import os
import re
import tempfile

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app.auth import set_password  # noqa: E402
from app.config import MEDIA_DIR  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Location  # noqa: E402

PW = "secret123"


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})


def png(color="red") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(buf, "PNG")
    return buf.getvalue()


def photo_of(loc_id: int) -> str:
    with SessionLocal() as db:
        return db.get(Location, loc_id).photo


def test_location_photo():
    r = c.post("/locations/save", data={"name": "Photo box"}, files={"photo": ("box.png", png(), "image/png")},
               follow_redirects=False)
    assert re.fullmatch(r"/settings/locations\?new=(\d+)#loc-\1", r.headers["location"])  # back to the tree
    loc_id = int(re.search(r"new=(\d+)", r.headers["location"])[1])
    first = photo_of(loc_id)
    assert first.startswith("photos/loc") and (MEDIA_DIR / first).exists()
    page = c.get(f"/settings/locations/{loc_id}").text
    assert f'/media/{first[:-4]}_t.jpg' in page and "Replace photo" in page and 'name="photo_remove"' in page
    view = c.get(f"/locations/{loc_id}").text  # the location itself: the photo, no form
    assert f'/media/{first[:-4]}_t.jpg' in view and 'name="photo_remove"' not in view
    assert f'href="/settings/locations/{loc_id}"' in view
    assert f'/media/{first}"' in c.get("/locations").text  # the card in the list too (large cards: the full photo)

    # saving without a file keeps the photo; a new one replaces it and the old files go
    c.post("/locations/save", data={"id": str(loc_id), "name": "Photo box 2"})
    assert photo_of(loc_id) == first
    c.post("/locations/save", data={"id": str(loc_id), "name": "Photo box 2"},
           files={"photo": ("b.png", png("blue"), "image/png")})
    second = photo_of(loc_id)
    assert second != first and (MEDIA_DIR / second).exists() and not (MEDIA_DIR / first).exists()

    # not an image: the rest is saved, the photo stays, and it says why
    r = c.post("/locations/save", data={"id": str(loc_id), "name": "Photo box 3"},
               files={"photo": ("x.png", b"not an image", "image/png")})
    assert "the photo was not" in r.text and photo_of(loc_id) == second
    with SessionLocal() as db:
        assert db.get(Location, loc_id).name == "Photo box 3"

    # remove it
    c.post("/locations/save", data={"id": str(loc_id), "name": "Photo box 3", "photo_remove": "1"})
    assert photo_of(loc_id) == "" and not (MEDIA_DIR / second).exists()

    # a deleted location takes its photo with it
    c.post("/locations/save", data={"id": str(loc_id), "name": "Photo box 3"},
           files={"photo": ("c.png", png("green"), "image/png")})
    third = photo_of(loc_id)
    c.post(f"/locations/{loc_id}/delete")
    assert not (MEDIA_DIR / third).exists() and not (MEDIA_DIR / f"{third[:-4]}_t.jpg").exists()

    # only the admin
    anon = TestClient(app)
    r = anon.post("/locations/save", data={"name": "Nope"}, files={"photo": ("n.png", png(), "image/png")},
                  follow_redirects=False)
    assert r.status_code in (303, 401, 403)


def test_locations_are_managed_on_their_own_page():
    view = c.get("/locations").text
    assert 'action="/locations/save"' not in view and 'href="/settings/locations"' in view  # no form, a button
    assert 'href="/settings/locations"' not in TestClient(app).get("/locations").text  # visitors: no button
    r = c.post("/locations/save", data={"name": "Managed top"}, follow_redirects=False)
    top = int(re.search(r"new=(\d+)", r.headers["location"])[1])
    r = c.post("/locations/save", data={"name": "Managed in", "parent_id": str(top), "then": "another"},
               follow_redirects=False)
    assert r.headers["location"] == f"/settings/locations/0?parent={top}"  # a fresh form at the same place
    page = c.get(f"/settings/locations/0?parent={top}").text
    assert f'<option value="{top}" selected' in page
    tree = c.get("/settings/locations").text
    assert "Managed top" in tree and "Managed in" in tree and f'href="/settings/locations/0?parent={top}"' in tree
    assert TestClient(app).get("/settings/locations", follow_redirects=False).status_code == 303  # admin only
    c.post(f"/locations/{top}/delete")


def test_location_views_are_remembered():
    top = int(re.search(r"new=(\d+)", c.post("/locations/save", data={"name": "View box"},
                                              files={"photo": ("v.png", png(), "image/png")},
                                              follow_redirects=False).headers["location"])[1])
    v = TestClient(app)
    page = v.get("/locations").text
    assert 'class="loc-tile"' in page and f'/media/{photo_of(top)}' in page  # large cards: the full photo
    r = v.get("/locations", params={"view": "list"})
    assert 'class="cat-list loc-list"' in r.text and r.cookies.get("ecm_locview") == "list"
    assert 'class="cat-list loc-list"' in v.get("/locations").text  # remembered
    assert 'class="loc-grid small"' in v.get("/locations", params={"view": "small"}).text
    adm = TestClient(app)
    adm.post("/login", data={"password": PW})
    try:
        adm.post("/settings/location-view", data={"view": "list"})
        assert 'class="cat-list loc-list"' in TestClient(app).get("/locations").text  # the default for newcomers
        assert "Choose a view" in adm.post("/settings/location-view", data={"view": "x"}).text
    finally:
        adm.post("/settings/location-view", data={"view": "large"})
    c.post(f"/locations/{top}/delete")


def test_at_most_ten_levels_of_locations():
    from app.domain.locations import MAX_DEPTH
    assert MAX_DEPTH == 10
    chain = [c.post("/api/locations", json={"name": "Lvl 0"}).json()]
    for n in range(1, MAX_DEPTH + 1):  # levels 1…10 are fine
        r = c.post("/api/locations", json={"name": f"Lvl {n}", "parent": chain[-1]["id"]})
        assert r.status_code == 200, (n, r.text)
        chain.append(r.json())
    r = c.post("/api/locations", json={"name": "Lvl 11", "parent": chain[-1]["id"]})
    assert r.status_code in (400, 422) and "At most 10 levels" in r.text
    # moving a location with one inside under level 9 would put the inner one at level 11
    side = c.post("/api/locations", json={"name": "Side box"}).json()
    c.post("/api/locations", json={"name": "Side inner", "parent": side["id"]})
    page = c.post("/locations/save", data={"id": str(side["id"]), "name": "Side box",
                                           "parent_id": str(chain[MAX_DEPTH - 1]["id"])}, follow_redirects=True).text
    assert "At most 10 levels" in page
    with SessionLocal() as db:
        assert db.get(Location, side["id"]).parent_id is None  # it stayed where it was
    tree = c.get("/settings/locations").text
    assert f'href="/settings/locations/0?parent={chain[MAX_DEPTH]["id"]}"' not in tree  # no "+ inside" at the last level
    assert f'href="/settings/locations/0?parent={chain[MAX_DEPTH - 1]["id"]}"' in tree
    c.post(f"/locations/{chain[0]['id']}/delete")
    c.post(f"/locations/{side['id']}/delete")


def test_sort_by_name_keeps_every_level_in_its_place():
    from app.domain.categories import name_order
    assert sorted(["Box 10", "box 2", "Ящик", "Box 1"], key=name_order) == ["Box 1", "box 2", "Box 10", "Ящик"]
    adm = c
    top = int(re.search(r"new=(\d+)", adm.post("/locations/save", data={"name": "Sort top"},
                                               follow_redirects=False).headers["location"])[1])
    ids = {}
    for n in ("Box 10", "Box 2", "Box 1"):  # added in this order: each new one goes last on its level
        ids[n] = int(re.search(r"new=(\d+)", adm.post("/locations/save", data={"name": n, "parent_id": str(top)},
                                                      follow_redirects=False).headers["location"])[1])
    inner = int(re.search(r"new=(\d+)", adm.post("/locations/save", data={"name": "Zeta", "parent_id": str(ids["Box 1"])},
                                                 follow_redirects=False).headers["location"])[1])
    adm.post("/locations/save", data={"name": "Alpha", "parent_id": str(ids["Box 1"])})
    def kids(pid):
        with SessionLocal() as db:
            return [x.name for x in db.get(Location, pid).children]
    assert kids(top) == ["Box 10", "Box 2", "Box 1"] and kids(ids["Box 1"]) == ["Zeta", "Alpha"]
    # drag: Box 1 to the top of its level
    r = adm.post("/settings/locations/reorder", data={"parent": str(top), "ids": [str(ids["Box 1"]), str(ids["Box 10"]),
                                                                                str(ids["Box 2"])]})
    assert r.status_code == 200 and kids(top) == ["Box 1", "Box 10", "Box 2"]
    assert adm.post("/settings/locations/reorder", data={"parent": str(top), "ids": [str(ids["Box 1"])]}).status_code == 409
    # one button: every level in alphabetical order on its own, nothing changes its parent
    adm.post("/settings/locations/sort-by-name")
    assert kids(top) == ["Box 1", "Box 2", "Box 10"] and kids(ids["Box 1"]) == ["Alpha", "Zeta"]
    with SessionLocal() as db:
        assert db.get(Location, inner).parent_id == ids["Box 1"]
    assert TestClient(app).post("/settings/locations/sort-by-name", follow_redirects=False).status_code == 303
    page = adm.get("/settings/locations").text
    assert 'data-reorder="/settings/locations/reorder"' in page and 'action="/settings/locations/sort-by-name"' in page
    adm.post(f"/locations/{top}/delete")


def test_a_location_named_by_a_number_is_found_by_its_name():
    from app.domain.errors import ValidationError
    from app.domain.locations import resolve_location
    loc = c.post("/api/locations", json={"name": "987654"}).json()
    with SessionLocal() as db:
        assert resolve_location(db, "987654").id == loc["id"]  # no location with that id: the name
        assert resolve_location(db, loc["id"]).id == loc["id"]
        try:
            resolve_location(db, "987653")
            raise AssertionError("must fail")
        except ValidationError as e:
            assert "id=987653" in str(e)
    c.post(f"/locations/{loc['id']}/delete")
