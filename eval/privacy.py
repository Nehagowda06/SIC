"""Tries to see or change what should stay closed, through the real web server. Every try must fail."""

from __future__ import annotations

import io
import re
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from copilot.api import photos
from copilot.api.app import create_app, create_building
from copilot.contracts import BuildingConfig
from copilot.edge.collector import Delivery, Edge
from copilot.edge.outputs import Outputs
from copilot.policy import Policy, config_dir, load_building, load_inventory, load_scenarios
from copilot.store import home_db

from .world import StepClock

CODE, SECRET = "a-passcode-for-this-test", "zebra"
OPEN = ("/api/session", "/api/pair", "/api/live/")        # signing in, connecting a screen, and a Pi with its own token


def routes(app) -> list[tuple[str, str]]:
    """Every address the server has, so a new one is tried without anyone remembering to add it."""
    paths = app.openapi()["paths"]
    return [(m.upper(), re.sub(r"\{[^}]+\}", "1", p)) for p, methods in paths.items() for m in methods if p.startswith("/api/")]


def tries(policy: Policy, folder: Path) -> dict:
    clock, data = StepClock(), folder / "privacy"
    data.mkdir()
    homes = dict(list(load_building(config_dir()).homes.items())[:2])
    for home_id, h in homes.items():
        inv = load_inventory(config_dir() / h.inventory, policy.lexicon)
        edge = Edge(inv, policy, home_db(home_id, data), clock=clock, outputs=Outputs([]))
        for _ in range(12):
            clock.now_s += 1
            for d in inv.devices:
                edge.handle(Delivery(d.device_id, clock.mono_ns(), edge._drivers[d.device_id].read()))
            edge.tick()
        edge.store.close()
    building = create_building(BuildingConfig(name="Test", homes=homes), policy, [], data, clock)
    app = create_app(building, policy, [], load_scenarios(config_dir()), clock, CODE)
    results: list[tuple[str, bool]] = []
    check = lambda what, ok: results.append((what, bool(ok)))  # noqa: E731
    a, b = homes
    try:
        stranger = TestClient(app)
        for method, path in routes(app):
            if not path.startswith(OPEN):
                check(f"A stranger: {method} {path}", stranger.request(method, path, json={}).status_code in (401, 403))
        check("A stranger sends readings as a Pi", stranger.post(f"/api/live/{a}", json=[]).status_code in (401, 403, 404))
        check("A guessed passcode", stranger.post("/api/session", json={"passcode": "guess"}).status_code == 401)

        staff = TestClient(app)
        staff.post("/api/session", json={"passcode": CODE})

        def screen(home: str) -> tuple[TestClient, str]:
            code = staff.post(f"/api/pairing?home={home}").json()["code"]
            c = TestClient(app)
            assert c.post("/api/pair", json={"code": code, "label": "Hall"}).status_code == 200
            return c, code

        (tenant, code), (other, _) = screen(a), screen(b)
        check("A code used twice", TestClient(app).post("/api/pair", json={"code": code}).status_code == 401)
        rooms = lambda c, home: [r["label"] for r in c.get(f"/api/home?home={home}").json()["rooms"]]  # noqa: E731
        check("A screen asks for another home", rooms(tenant, b) == rooms(tenant, a) != rooms(other, b))
        for method, path in routes(app):
            if path.startswith(("/api/building", "/api/overview", "/api/state", "/api/answers", "/api/sensors", "/api/alerts", "/api/kpis", "/api/pairing", "/api/new-tenant")):
                check(f"A tenant's screen: {method} {path}", tenant.request(method, path, json={}).status_code in (401, 403))

        asked = tenant.post("/api/home/ask", json={"question": f"How warm is it near the {SECRET}?"}).json()["ask_id"]
        for path in ("answers", "answers/1", "overview", "alerts", "state", f"ask/{asked}"):
            check(f"Staff look for a tenant's question: {path}", SECRET not in staff.get(f"/api/{path}?home={a}").text)
        check("Staff look for a tenant's question: every home", SECRET not in staff.get("/api/building").text + staff.get("/api/building/messages").text)
        check("Another tenant opens the question", SECRET not in other.get(f"/api/home/ask/{asked}").text)
        before = len(staff.get("/api/building/messages").json())
        tenant.post("/api/home/ask", json={"question": "My grandma feels dizzy"})
        check("Staff learn that someone feels ill", len(staff.get("/api/building/messages").json()) == before)
        own = staff.post(f"/api/ask?home={a}", json={"question": f"How is the {SECRET}?"}).json()["ask_id"]
        check("A tenant opens a question from staff", SECRET not in tenant.get(f"/api/home/ask/{own}").text)

        tenant.post("/api/home/messages", json={"kind": "other", "text": "Please call"})
        message = staff.get("/api/building/messages").json()[0]["id"]
        staff.post(f"/api/messages/{message}/reply?home={a}", json={"text": f"Note about {SECRET}", "private": True})
        check("A tenant reads a note between staff", SECRET not in tenant.get("/api/home/messages").text)

        staff.post(f"/api/new-tenant?home={a}", json={"confirm": homes[a].label})
        check("The old tenant's screen after moving out", tenant.get("/api/home").status_code == 401)
        fresh, _ = screen(a)
        check("A new tenant opens an old question", SECRET not in fresh.get(f"/api/home/ask/{asked}").text)
        check("A new tenant reads old messages", "Please call" not in fresh.get("/api/home/messages").text)
        monitor = next(m["id"] for h in staff.get("/api/building/monitors").json()["homes"] if h["home"] == homes[b].label for m in h["monitors"])
        staff.delete(f"/api/monitors/{monitor}?home={b}")
        check("A removed screen", other.get("/api/home").status_code == 401)

        picture = Image.new("RGB", (400, 300), "gray")
        exif = picture.getexif()
        exif[0x010E] = SECRET
        raw = io.BytesIO()
        picture.save(raw, "JPEG", exif=exif)
        check("Hidden details in a photo", SECRET.encode() in raw.getvalue() and SECRET.encode() not in photos.clean(raw.getvalue()))
    finally:
        for home in building.homes.values():
            getattr(home, "close", lambda: None)()
    leaks = [what for what, ok in results if not ok]
    return {"tries": len(results), "leaks": len(leaks), "which": leaks}
