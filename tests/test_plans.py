"""Plans of the building: reading models and pictures, and that nothing changes before a person says so."""

import io
import json
import re

import pytest
from fastapi.testclient import TestClient

from copilot.api.app import create_app
from copilot.api.building import Building, Home
from copilot.api.plans import BadPlan, InUse, Plans, ready
from copilot.api.service import Service
from copilot.api.twin import brick
from copilot.contracts.plans import BuildingPlan, PictureRooms, PlanFloor, PlanRoom, PlanThing
from copilot.policy import config_dir

if not ready():
    pytest.skip('needs pip install -e ".[plans]"', allow_module_level=True)

from copilot.api import ifc, sketch  # noqa: E402

WORDS = config_dir(None) / "plans.yaml"
CODE = "correct horse"
# Looked up in Brick 1.4.4 on 2026-12-31.
BRICK = {"Terminal_Unit", "Air_Diffuser", "Sensor_Equipment", "HVAC_Equipment", "Boiler", "Chiller", "Fan", "Pump", "Radiator", "Valve", "Damper",
         "Heat_Exchanger", "Coil", "Cooling_Tower", "Humidifier", "Compressor", "Equipment", "Luminaire", "Electrical_Equipment",
         "Fire_Safety_Equipment", "Meter"}


@pytest.fixture(scope="module")
def model(tmp_path_factory):
    """A flat with an L-shaped living room and a kitchen beside it, in millimetres, turned by 30 degrees, with one lamp."""
    import ifcopenshell
    import ifcopenshell.guid
    f = ifcopenshell.file(schema="IFC4")
    new = lambda kind, **kw: f.create_entity(kind, **({"GlobalId": ifcopenshell.guid.new()} if kind.startswith("IfcRel") or kind in ROOTED else {}), **kw)
    ROOTED = {"IfcProject", "IfcBuilding", "IfcBuildingStorey", "IfcSpace", "IfcLightFixture", "IfcElementQuantity"}
    point = lambda *c: f.create_entity("IfcCartesianPoint", Coordinates=[float(x) for x in c])
    axis = lambda *c: f.create_entity("IfcAxis2Placement3D", Location=point(*c), RefDirection=f.create_entity("IfcDirection", DirectionRatios=(0.8660254, 0.5, 0.0)))
    upright = f.create_entity("IfcAxis2Placement3D", Location=point(0, 0, 0))
    context = f.create_entity("IfcGeometricRepresentationContext", ContextType="Model", CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=upright)
    units = f.create_entity("IfcUnitAssignment", Units=[f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE"),
                                                        f.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")])
    project = new("IfcProject", Name="Test", RepresentationContexts=[context], UnitsInContext=units)
    building, storey = new("IfcBuilding", Name="House"), new("IfcBuildingStorey", Name="Ground floor", Elevation=0.0)

    def solid(kind, corners, base, high, **kw):
        line = f.create_entity("IfcPolyline", Points=[point(*c) for c in [*corners, corners[0]]])
        body = f.create_entity("IfcExtrudedAreaSolid", SweptArea=f.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=line), Position=upright,
                               ExtrudedDirection=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)), Depth=float(high))
        shape = f.create_entity("IfcShapeRepresentation", ContextOfItems=context, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[body])
        # Turned around the origin of the building, so all parts turn together.
        place = f.create_entity("IfcLocalPlacement", RelativePlacement=axis(0, 0, base))
        return new(kind, ObjectPlacement=place, Representation=f.create_entity("IfcProductDefinitionShape", Representations=[shape]), **kw)

    living = solid("IfcSpace", [(0, 0), (6000, 0), (6000, 2000), (4000, 2000), (4000, 5000), (0, 5000)], 0, 2600, Name="1", LongName="Living room")
    kitchen = solid("IfcSpace", [(4100, 2100), (6000, 2100), (6000, 5000), (4100, 5000)], 0, 2600, Name="2", LongName="Küche")
    double = solid("IfcSpace", [(4100, 2100), (6000, 2100), (6000, 5000), (4100, 5000)], 0, 2600, Name="2-M", LongName="Küche MEP Space")
    lamp = solid("IfcLightFixture", [(4900, 3400), (5100, 3400), (5100, 3600), (4900, 3600)], 2400, 100, Name="Lamp")
    area = new("IfcElementQuantity", Name="Qto_SpaceBaseQuantities", Quantities=[f.create_entity("IfcQuantityArea", Name="NetFloorArea", AreaValue=24.0)])
    new("IfcRelDefinesByProperties", RelatedObjects=[living], RelatingPropertyDefinition=area)
    for whole, parts in ((project, [building]), (building, [storey]), (storey, [living, kitchen, double])):
        new("IfcRelAggregates", RelatingObject=whole, RelatedObjects=parts)
    new("IfcRelContainedInSpatialStructure", RelatedElements=[lamp], RelatingStructure=storey)
    path = tmp_path_factory.mktemp("ifc") / "flat.ifc"
    f.write(str(path))
    return path


@pytest.fixture
def plans(tmp_path):
    return Plans(tmp_path / "plans", WORDS)


def add(plans, data: bytes, name="Flat") -> int:
    path = plans.folder / "upload-x"
    path.write_bytes(data)
    return plans.add(path, name)


def picture() -> bytes:
    """Two rooms with thick walls and a door between them."""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1000, 700), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((100, 100, 900, 600), outline="black", width=16)
    d.rectangle((492, 100, 508, 600), fill="black")
    d.rectangle((492, 320, 508, 390), fill="white")
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def test_a_model_gives_rooms_sizes_neighbours_and_equipment(model):
    plan = ifc.read_ifc(model, WORDS)
    rooms = {r.name: r for r in plan.floors[0].rooms}
    assert set(rooms) == {"Living room, 1", "Küche, 2"} and plan.floors[0].name == "Ground floor"
    living, kitchen = rooms["Living room, 1"], rooms["Küche, 2"]
    assert living.area_m2 == pytest.approx(24, abs=0.05) and living.stated_m2 == 24 and living.kind == "living"
    assert kitchen.area_m2 == pytest.approx(1.9 * 2.9, abs=0.05) and kitchen.kind == "kitchen" and len(kitchen.twins) == 1
    assert living.next_to == [kitchen.room_id] and kitchen.next_to == [living.room_id]
    assert len(living.shape[0][0]) == 6                              # still an L, and turned to lie along the page
    assert all(abs(a[0] - b[0]) < 0.01 or abs(a[1] - b[1]) < 0.01 for a, b in zip(living.shape[0][0], living.shape[0][0][1:]))
    lamp, = plan.floors[0].things
    assert (lamp.kind, lamp.brick, lamp.room_id, lamp.said_by) == ("light", "Luminaire", kitchen.room_id, "place")
    assert "1 room was drawn twice and is shown once." in plan.notes


@pytest.mark.parametrize("text", [b"ISO-10303-21;\nHEADER;\nnonsense", b"ISO-10303-21;"])
def test_a_broken_model_is_refused_with_a_sentence(plans, text):
    with pytest.raises(BadPlan):
        add(plans, text)
    assert plans.all() == [] and [p.name for p in plans.folder.iterdir()] == ["plans.db"]


def test_a_model_without_rooms_says_what_to_do(plans, model):
    import ifcopenshell
    f = ifcopenshell.open(str(model))
    for s in f.by_type("IfcSpace"):
        f.remove(s)
    f.write(str(plans.folder / "upload-x"))
    with pytest.raises(BadPlan, match="turn on rooms"):
        plans.add(plans.folder / "upload-x", "Empty")


def test_a_model_that_takes_too_long_is_stopped(monkeypatch, model):
    monkeypatch.setattr(ifc, "SECONDS", 0.05)
    with pytest.raises(BadPlan, match="too long"):
        ifc.read_ifc(model, WORDS)


def test_other_files_are_refused(plans):
    for data in (b"%PDF-1.7", b"PK\x03\x04zip", b"", b"\x89PNG broken"):
        with pytest.raises(BadPlan):
            add(plans, data)
    assert plans.all() == []


def test_every_class_for_equipment_exists_in_brick():
    assert {b for _, b in ifc.THINGS.values()} | {"Equipment"} <= BRICK


def test_kinds_of_rooms_come_from_whole_words(plans):
    kind = lambda name: ifc.kind_of_room(name, plans.kinds)
    assert kind("Living Room 12") == "living" and kind("Schlafzimmer") == "bedroom" and kind("Kjøkken") == "kitchen"
    assert kind("Room") == kind("A-101") == kind("") == "other"


def test_tapped_rooms_follow_the_walls_and_boxes_are_taken_as_drawn(plans):
    n = add(plans, picture())
    assert plans.one(n)["plan"]["floors"] == [] and plans.one(n)["picture"] == {"wide": 1000, "high": 700}
    rooms = [{"name": "Kitchen", "tap": (300, 350)}, {"name": "Bedroom", "tap": (700, 350)}, {"name": "Balcony", "box": (900, 100, 1000, 600)}]
    plans.draw(n, PictureRooms(line=(100, 100, 900, 100), metres=8, rooms=rooms))
    drawn = {r["name"]: r for r in plans.one(n)["plan"]["floors"][0]["rooms"]}
    assert drawn["Kitchen"]["area_m2"] == pytest.approx(3.84 * 4.84, rel=0.05) and drawn["Bedroom"]["area_m2"] == pytest.approx(3.84 * 4.84, rel=0.05)
    assert drawn["Balcony"]["area_m2"] == pytest.approx(5, abs=0.05) and drawn["Kitchen"]["kind"] == "kitchen"
    assert drawn["Kitchen"]["next_to"] == ["room-2"]


def test_the_kept_picture_holds_nothing_but_the_picture():
    from PIL import Image
    im, out = Image.new("RGB", (2400, 1200), "white"), io.BytesIO()
    exif = im.getexif()
    exif[0x010E] = "secret note"
    im.save(out, "JPEG", exif=exif)
    png, wide, high = sketch.tidy_picture(out.getvalue())
    assert (wide, high) == (1000, 500) and b"secret" not in png and not Image.open(io.BytesIO(png)).getexif()


def test_a_plan_changes_nothing_before_a_person_uses_it(plans, model):
    n = add(plans, model.read_bytes())
    living = next(r["room_id"] for r in plans.one(n)["plan"]["floors"][0]["rooms"] if r["name"].startswith("Living"))
    plans.link(n, [(living, "flat", "living")])
    assert plans.shapes("flat") == {} and plans.used() == []
    plans.use(n, True)
    shape = plans.shapes("flat")["living"]
    assert (shape["x"], shape["y"]) == (0, 0) and {shape["width"], shape["depth"]} == {5.0, 6.0} and len(shape["outline"][0]) == 6
    assert plans.shapes("other flat") == {}                                  # another home learns nothing
    for change in (lambda: plans.link(n, []), lambda: plans.use(n, True)):
        with pytest.raises(InUse):
            change()
    again = Plans(plans.folder, WORDS)                                       # and it is still so after a restart
    assert again.shapes("flat") == plans.shapes("flat")
    plans.use(n, False)
    assert plans.shapes("flat") == {}
    assert plans.remove(n) and plans.all() == [] and not plans.remove(n)


def test_a_room_of_ours_is_drawn_by_one_plan_only(plans):
    draw = PictureRooms(line=(100, 100, 900, 100), metres=8, rooms=[{"name": "Kitchen", "box": (100, 100, 500, 600)}, {"name": "Bedroom", "box": (500, 100, 900, 600)}])
    one, two = add(plans, picture(), "First"), add(plans, picture(), "Second")
    for n in (one, two):
        plans.draw(n, draw)
        plans.link(n, [("room-1", "flat", "kitchen")])
    plans.use(one, True)
    with pytest.raises(InUse, match="First"):
        plans.use(two, True)
    for bad in ([("room-9", "flat", "kitchen")], [("room-1", "flat", "a"), ("room-1", "flat", "b")], [("room-1", "flat", "a"), ("room-2", "flat", "a")]):
        with pytest.raises(BadPlan):
            plans.link(two, bad)
    plans.draw(two, draw.model_copy(update={"rooms": list(reversed(draw.rooms))}))
    assert plans.one(two)["links"] == []                                     # room 1 is another room now


def test_an_empty_plan_cannot_be_used(plans):
    with pytest.raises(BadPlan, match="No room is drawn"):
        plans.use(add(plans, picture()), True)
    with pytest.raises(LookupError):
        plans.use(99, True)


@pytest.fixture
def staff(tmp_path, db, policy, clock, history, plans):
    history.rooms()
    client = TestClient(create_app(Building("Test", [Home("flat", "Flat", None, Service(db, policy, [], clock))], plans=plans), policy, passcode=CODE, clock=clock))
    client.post("/api/session", json={"passcode": CODE})
    return client


def test_from_the_file_to_the_tenants_screen_and_the_building_model(staff, model, plans, db, inv):
    where, before = "/api/building/plans", staff.get("/api/home").json()["rooms"]
    n = staff.post(where, params={"name": "Flat"}, content=model.read_bytes()).json()["id"]
    zone, other = list(inv.zones)[0], list(inv.zones)[1]
    rooms = {r["name"]: r["room_id"] for r in staff.get(f"{where}/{n}").json()["plan"]["floors"][0]["rooms"]}
    link = {"room_id": rooms["Living room, 1"], "home_id": "flat", "zone_id": zone}
    assert staff.put(f"{where}/{n}/links", json={"links": [link | {"zone_id": "attic"}]}).status_code == 422
    assert staff.put(f"{where}/{n}/links", json={"links": [link]}).status_code == 200
    assert staff.get("/api/home").json()["rooms"] == before
    assert staff.put(f"{where}/{n}/use", json={"on": True}).status_code == 200
    assert staff.put(f"{where}/{n}/links", json={"links": []}).status_code == 409

    after = {r["zone_id"]: r for r in staff.get("/api/home").json()["rooms"]}
    assert len(after[zone]["plan"]["outline"][0]) == 6 and "outline" not in (after[other]["plan"] or {})
    for r in before:                                                         # only the drawing changed
        assert {k: v for k, v in r.items() if k != "plan"} == {k: v for k, v in after[r["zone_id"]].items() if k != "plan"}
    assert rooms["Küche, 2"] not in json.dumps(after)

    ttl = staff.get("/api/building/model.ttl").text
    assert ttl.count("a brick:Floor") == 1 and "brick:value 24.0" in ttl and "a brick:Luminaire" in ttl and '"Küche, 2"' in ttl and '"Living room, 1"' not in ttl
    named, used = set(re.findall(r"^:(\S+) a brick:", ttl, re.M)), set(re.findall(r" :(\S+?)(?= [;.])", ttl))
    assert used <= named and len(re.findall(r"^:\S+ a brick:", ttl, re.M)) == len(named)      # nothing points at nothing, nothing is there twice


def test_the_open_demo_changes_nothing(policy, clock, plans, tmp_path, db, history):
    client = TestClient(create_app(Building("Test", [Home("flat", "Flat", None, Service(db, policy, [], clock))], plans=plans), policy, passcode=CODE, clock=clock, demo=True))
    client.post("/api/session", json={"passcode": CODE})
    where = "/api/building/plans"
    assert client.get(where).json()["can_change"] is False
    for method, path in (("POST", "?name=x"), ("PUT", "/1/rooms"), ("PUT", "/1/links"), ("PUT", "/1/use"), ("DELETE", "/1")):
        assert client.request(method, where + path, json={}).status_code == 403
    assert plans.all() == []


def test_a_file_that_is_too_large_leaves_nothing_behind(staff, plans, monkeypatch):
    monkeypatch.setattr("copilot.api.app.MAX_PLAN", 1000)
    assert staff.post("/api/building/plans", params={"name": "x"}, content=b"ISO-10303-21;" + b" " * 2000).status_code == 413
    assert [p.name for p in plans.folder.iterdir()] == ["plans.db"]


def test_without_the_extra_part_the_page_says_so(staff, monkeypatch):
    monkeypatch.setattr("copilot.api.plans.ready", lambda: False)
    monkeypatch.setattr("copilot.api.app.can_read_plans", lambda: False)
    assert staff.get("/api/building/plans").json()["can_read"] is False
    got = staff.post("/api/building/plans", params={"name": "x"}, content=picture())
    assert got.status_code == 422 and "plans" in got.json()["detail"]


def test_names_from_a_file_cannot_break_the_building_model(policy, clock, db, history, plans):
    history.rooms()
    room = PlanRoom(room_id='a"b> c', name='He said "x" ;\n:evil a brick:Fan .', shape=[[[(0, 0), (1, 0), (1, 1)]]], area_m2=0.5)
    plan = BuildingPlan(source="ifc", floors=[PlanFloor(floor_id="f", name="F", rooms=[room], things=[PlanThing(thing_id="t", name="T\n", kind="fan", brick="Fan", room_id=room.room_id)])])
    plans._used = [(1, "P", plan, {})]
    ttl = brick(Building("Test", [Home("flat", "Flat", None, Service(db, policy, [], clock))], plans=plans))
    assert not re.search(r"^:evil", ttl, re.M) and ':plan1.a_b__c a brick:Room' in ttl
