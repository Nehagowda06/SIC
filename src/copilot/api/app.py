"""HTTP routes. See DESIGN.md section 9.

`resident` routes serve one home to the screen that belongs to it. `staff` routes need the
passcode, and take `?home=` to say which home they are about.
"""

# No `from __future__ import annotations` here: FastAPI must be able to see `Own` and `Chosen`,
# which are made inside create_app.

import asyncio
import json
import secrets
import threading
from collections.abc import AsyncIterable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from copilot.contracts import (
    BuildingConfig, DemoConfig, MessageState, Mode, Profile, RemoteReading, Scenario,
)
from copilot.contracts.plans import PictureRooms
from copilot.llm import LLMProvider
from copilot.llm.http import ProviderError
from copilot.policy import Policy
from copilot.store import home_db

from .access import COOKIE, MONITOR_COOKIE, MONITOR_S, SESSION_S, Access, NoPasscode, TooManyTries
from .archive import Archive, Unavailable
from . import air_units, engineer, meters
from .building import Board, Building, Home, RealAlert
from .demo import TenantAddresses
from .cameras import Cameras, cameras_of, notice, page as camera_page
from . import sounds as sound_pages
from .sounds import Sounds, microphones_of
from .library import ManualInfo, Library
from .plans import MAX_BYTES as MAX_PLAN, BadPlan, InUse, Plans, ready as can_read_plans
from .voice import LONGEST_S, BadSound, Busy, Ears
from .voice import MAX_BYTES as MAX_SOUND
from .pdf_text import BadPdf
from .pdf_text import MAX_BYTES as MAX_PDF
from .photos import MAX_BYTES, BadPhoto
from .service import HOUR_S, WEEK_S, EdgeNotReady, NoModel, NotNow, Service, TooManyMessages
from .twin import brick
from .work import Caretaker, Refused

BEAT_S = 10
WEB = Path(__file__).parent / "web"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class Pages(StaticFiles):
    """The browser asks each time if a page has changed, so an update never mixes old files with new ones."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    snapshot_id: int | None = None
    after: int | None = None             # the question whose answer is on the screen


class SignIn(BaseModel):
    passcode: str = Field(max_length=200)


class Pairing(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")
    label: str = Field(default="Monitor", max_length=40)


class SetTemperature(BaseModel):
    target_c: float | None               # None switches it off


class SetSwitch(BaseModel):
    on: bool


class Yes(BaseModel):
    key: str = Field(max_length=120)     # one of the `offers` in the answer on the screen


class NewMessage(BaseModel):
    kind: str
    zone_id: str | None = None
    text: str = Field(default="", max_length=500)


class Reply(BaseModel):
    text: Text
    private: bool = False


class StateChange(BaseModel):
    state: MessageState


class Notice(BaseModel):
    text: Text
    homes: list[str] = Field(min_length=1)


class ServiceNote(BaseModel):
    text: Text
    channel_id: str | None = None


class Declined(BaseModel):
    note: str = Field(default="", max_length=500)


class Done(BaseModel):
    cause: str | None = None             # one of the causes in config/causes.yaml, or None: not found
    note: str = Field(default="", max_length=500)


class NewTenant(BaseModel):
    confirm: str                         # the home's label, typed by a person


class ModeChange(BaseModel):
    mode: Mode
    homes: list[str] = Field(min_length=1)


class PlanLink(BaseModel):
    room_id: str = Field(max_length=80)
    home_id: str = Field(max_length=80)
    zone_id: str = Field(max_length=80)


class PlanLinks(BaseModel):
    links: list[PlanLink] = Field(max_length=500)


class PlanUse(BaseModel):
    on: bool


class DemoChange(BaseModel):
    air_temperature: float | None = None
    relative_humidity: float | None = None
    event: str | None = None
    reset: bool = False                  # every room goes back to its own values, and faults stop


def _found(value):
    if value is None or value is False:
        raise HTTPException(404, "Not found.")
    return value


def create_building(config: BuildingConfig, policy: Policy, providers: list[LLMProvider],
                    data_dir: str | None = None, clock=None, boards: bool = False, archive: Archive | None = None, library: Library | None = None,
                    ears: Ears | None = None, plans: Plans | None = None, cameras: Cameras | None = None,
                    sounds: Sounds | None = None) -> Building:
    """`boards` adds the virtual boards of each home. `archive` keeps the history of the rooms elsewhere."""
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm")
    side = lambda name: Service(home_db(name, data_dir), policy, providers, clock, pool, name, archive)  # noqa: E731
    return Building(config.name, [
        Home(home_id, h.label, h.floor, side(home_id), side(f"{home_id}.live") if h.live else None,
             {k: Board(side(f"{home_id}.{k}"), b.link) for k, b in h.boards.items()} if boards else {}, fed=h.live_from == "pi")
        for home_id, h in config.homes.items()], pool=pool, archive=archive, library=library, ears=ears, plans=plans, cameras=cameras, sounds=sounds)


def create_app(where: str | Building, policy: Policy, provider: LLMProvider | list[LLMProvider] = (),
               scenarios: dict[str, Scenario] | None = None, clock=None, passcode: str | None = None,
               demo: bool = False, controls: DemoConfig | None = None, relay_token: str | None = None,
               boards=None, library: Library | None = None, ears: Ears | None = None, plans: Plans | None = None,
               cameras: Cameras | None = None, sounds: Sounds | None = None) -> FastAPI:
    """`where` is a building, or the database file of a single home. `demo` opens every home to everyone (demo.py)."""
    building = where if isinstance(where, Building) else Building(
        "Home", [Home("home", "My home", None, Service(where, policy, provider or [], clock))], library=library, ears=ears, plans=plans, cameras=cameras, sounds=sounds)
    access = Access(passcode)
    scenarios = scenarios or {}
    tick_s = 2 if demo else 1            # the online demo runs on a tenth of a processor

    async def pause(mark) -> None:
        """Until the next update is due, or an alert changes. An alert never waits for its turn."""
        before = await run_in_threadpool(mark)
        for _ in range(5):
            await asyncio.sleep(tick_s / 5)
            if await run_in_threadpool(mark) != before:
                return

    caretaker = Caretaker(building)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for h in building.homes.values():
            for side in h.sides:
                threading.Thread(target=side.watch_events, name=f"events-{h.home_id}", daemon=True).start()
        if boards:
            boards.start()
        if building.archive:
            building.archive.start(building.sides)
        if building.library:                 # reading a long document takes a while, and nothing waits for it
            threading.Thread(target=building.library.load_shipped, name="library", daemon=True).start()
        if building.ears:                    # so the first question does not wait for the model
            threading.Thread(target=building.ears.load, name="ears", daemon=True).start()
        caretaker.start()
        yield
        caretaker.stop()
        if building.archive:
            building.archive.stop()
        if boards:
            boards.stop()
        building.close()

    app = FastAPI(title="Indoor climate and safety copilot", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.building, app.state.caretaker = building, caretaker
    if building.only_home:
        app.state.service = building.only_home.base

    @app.exception_handler(EdgeNotReady)
    async def not_ready(request: Request, exc: EdgeNotReady):
        return JSONResponse(status_code=503, content={
            "detail": "No sensor data yet. Start the edge process: python -m copilot.edge run --inventory <file>"})

    def staff_only(request: Request) -> None:
        if not access.is_staff(request.cookies.get(COOKIE)):
            raise HTTPException(401, "Sign in to the dashboard first.")

    app.add_middleware(TenantAddresses, homes=building.homes, demo=demo)

    def screen_home(request: Request) -> Home | None:
        """The home this screen was connected to, or the one in its address when that is allowed (demo.py)."""
        if home_id := getattr(request.state, "address_home", None):
            home = building.homes[home_id]
            staff_on_demo = home.mode != "live" and access.is_staff(request.cookies.get(COOKIE))
            return home if demo or staff_on_demo else None
        return building.home_of(request.cookies.get(MONITOR_COOKIE))

    def own_home(request: Request) -> Service:
        home = screen_home(request)
        if home is None:
            raise HTTPException(401, "Connect this screen to a home first.")
        return home.service

    def the_home(home: str | None = None) -> Home:
        if home is None and building.only_home:
            return building.only_home
        if home not in building.homes:
            raise HTTPException(404, "There is no such home.")
        return building.homes[home]

    def chosen_home(home: Annotated[Home, Depends(the_home)]) -> Service:
        return home.service

    def known(home_ids: list[str]) -> None:
        if unknown := set(home_ids) - set(building.homes):
            raise HTTPException(404, f"There is no home {sorted(unknown)[0]!r}.")

    Own = Annotated[Service, Depends(own_home)]
    Chosen = Annotated[Service, Depends(chosen_home)]
    resident = APIRouter(prefix="/api")
    staff = APIRouter(prefix="/api", dependencies=[Depends(staff_only)])

    def snapshot(home: Home, read: Callable[[Service], dict]) -> dict:
        service = home.service               # asked each time, because the manager can change Demo and Live
        health = service.health() | {"mode": home.mode, "modes": home.modes}
        return {"health": health, "state": read(service) if health["edge"] != "never_started" else None}

    def with_demo(home: Home) -> dict:
        data = snapshot(home, Service.home)
        if data["state"] and controls and data["health"]["mode"] == "demo" and home.base.can_be_tried():
            data["state"]["demo"] = home.base.held(controls.hold_s)
        return data

    def change(home: Home, c: DemoChange) -> None:
        """Somebody tries something in a simulated home. Real sensors cannot be reached from here."""
        if home.mode != "demo" or controls is None:
            raise HTTPException(409, f"{home.label} is not on the on-screen demo, so its values come from its sensors.")
        service = home.base
        if not service.can_be_tried():
            raise HTTPException(409, "The values of this home come from devices, so they cannot be changed here.")
        try:
            if c.reset:
                service.hold("all", None, controls.hold_s)
            for quantity in ("air_temperature", "relative_humidity"):
                if (value := getattr(c, quantity)) is not None:
                    limits = getattr(controls, quantity)
                    service.hold(quantity, min(limits.max, max(limits.min, value)), controls.hold_s)
            if c.event:
                if c.event not in controls.events:
                    raise HTTPException(404, f"There is no event {c.event!r}.")
                service.inject(scenarios[controls.events[c.event]].injections)
        except PermissionError as e:
            raise HTTPException(409, str(e)) from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    def _ask(service: Service, q: Question, asked_from: str) -> int:
        try:
            return service.ask(q.question.strip() or q.question, asked_from=asked_from, snapshot_id=q.snapshot_id,
                               after=q.after)
        except ValueError as e:
            raise HTTPException(404, str(e)) from None

    # ------------------------------------------------------------ the monitor

    @resident.get("/health")
    def health(service: Own):
        return service.health()

    @resident.get("/home")
    def home(service: Own):
        return service.home()

    @resident.get("/home/stream", response_class=EventSourceResponse)
    async def home_stream(request: Request, own: Own, calm: bool = False) -> AsyncIterable[ServerSentEvent]:
        """`calm` is for the black screen: it speaks only when something on it would change, so the device can rest."""
        last, quiet_s = None, 0
        while home := await run_in_threadpool(screen_home, request):       # stops when the screen is removed
            data = await run_in_threadpool(with_demo, home)
            if not calm or (now := json.dumps(_calm_view(data), sort_keys=True)) != last:
                last, quiet_s = now if calm else None, 0
                yield ServerSentEvent(data=data, event="state")
            elif quiet_s >= BEAT_S:              # proof that the link is alive
                quiet_s = 0
                yield ServerSentEvent(data={}, event="beat")
            quiet_s += tick_s
            await pause(home.service.alert_mark)

    @resident.get("/home/demo")
    def demo_limits(service: Own):
        return controls

    @resident.post("/home/demo")
    def own_demo(request: Request, service: Own, c: DemoChange):
        change(screen_home(request), c)
        return {"done": True}

    @resident.get("/home/history")
    def home_history(service: Own, window_s: int = Query(default=HOUR_S, ge=600, le=WEEK_S)):
        return service.home_history(window_s, step_s=window_s // 60)

    @resident.get("/home/electricity")
    def own_electricity(service: Own):
        """While gas is suspected nobody gets a hint to look for something to switch off (rule 9)."""
        found, hold = meters.overview(service, staff=False), service.switching_held()
        return {"meters": [m | {"extra": None} if hold else m for m in found]}

    @resident.get("/home/ahead")
    def planned(service: Own):
        """What Auto plans for the next day in this home. Only simulated equipment plans ahead."""
        return service.day_plans()

    @resident.get("/home/limits")
    def limits(service: Own):
        return service.limits()

    @resident.get("/home/cameras")
    def cameras_here(service: Own):
        """Everybody who lives here may know which cameras there are, and if they are on. No picture is in it."""
        return notice(building, building.cameras)

    @resident.get("/home/microphones")
    def microphones_here(service: Own):
        """The same for the microphones beside machines. Nothing that they heard is in it."""
        return sound_pages.notice(building, building.sounds)

    @resident.post("/home/ask")
    def home_ask(service: Own, q: Question):
        return service.resident_answer(_ask(service, q, "monitor"))

    async def listen(service: Service, request: Request) -> dict:
        if service.ears is None:
            raise HTTPException(409, "This system cannot listen. Please type your question.")
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_SOUND:
                raise HTTPException(413, f"Please ask in less than {LONGEST_S} seconds.")
        try:
            return await run_in_threadpool(service.listen, bytes(data))
        except BadSound as e:
            raise HTTPException(415, str(e)) from None
        except Busy as e:
            raise HTTPException(503, str(e)) from None

    @resident.post("/home/voice")
    async def home_voice(service: Own, request: Request):
        """The body is the recording. Back comes its text, which the screen then asks like a typed question."""
        return await listen(service, request)

    @staff.post("/voice")
    async def staff_voice(service: Chosen, request: Request):
        return await listen(service, request)

    @resident.get("/home/ask/{ask_id}")
    def home_answer(service: Own, ask_id: int):
        return _found(service.resident_answer(ask_id))

    @resident.post("/home/alerts/{alert_id}/ack")
    def home_acknowledge(service: Own, alert_id: int):
        return {"acknowledged": _found(service.acknowledge(alert_id, "resident"))}

    @resident.put("/home/climate/{zone_id}")
    def set_temperature(service: Own, zone_id: str, body: SetTemperature):
        try:
            return service.set_climate(zone_id, body.target_c)
        except LookupError as e:
            raise HTTPException(409, str(e)) from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @resident.put("/home/switch/{switch_id}")
    def set_switch(service: Own, switch_id: str, body: SetSwitch):
        try:
            return service.set_switch(switch_id, body.on)
        except LookupError as e:
            raise HTTPException(404, str(e)) from None

    @resident.post("/home/ask/{ask_id}/allow")
    def allow(service: Own, ask_id: int, yes: Yes):
        try:
            return {"done": service.allow(ask_id, yes.key)}
        except LookupError as e:
            raise HTTPException(404, str(e)) from None
        except NotNow as e:
            raise HTTPException(409, str(e)) from None

    @resident.get("/home/messages")
    def own_messages(service: Own):
        return service.resident_messages()

    @resident.post("/home/messages")
    def send_message(service: Own, m: NewMessage):
        try:
            return {"message_id": service.send_message(m.kind, m.text, m.zone_id)}
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        except TooManyMessages:
            raise HTTPException(429, "You have sent several messages. The manager has them. Wait a few minutes.") from None

    @resident.post("/home/messages/read")
    def read_messages(service: Own):
        service.mark_read()
        return {"read": True}

    @resident.post("/home/messages/{message_id}/reply")
    def own_reply(service: Own, message_id: int, r: Reply):
        return {"sent": _found(service.reply(message_id, "resident", r.text))}

    @resident.get("/profile")
    def profile(service: Own):
        return {"profile": service.profile(), "equipment_choices": service.equipment_choices(), "auto": service.auto()}

    @resident.put("/home/auto")
    def set_auto(service: Own, body: SetSwitch):
        return {"auto": service.set_auto(body.on)}

    @resident.put("/profile")
    def save_profile(service: Own, p: Profile):
        try:
            return {"profile": service.save_profile(p), "equipment_choices": service.equipment_choices()}
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @resident.post("/snapshots")
    async def add_photo(service: Own, request: Request, agreed: bool = False):
        """The body is the photo itself. `agreed` is the person's yes to sending it to a hosted model."""
        if service.photo_mode == "off":
            raise HTTPException(409, "No model that can look at photos is connected.")
        if service.photo_mode == "ask_first" and not agreed:
            raise HTTPException(409, "This photo would be sent to an online service. Agree to that first.")
        data = b""
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_BYTES:
                raise HTTPException(413, "The photo is larger than 8 MB.")
        try:
            return {"snapshot_id": await run_in_threadpool(service.add_photo, data)}
        except BadPhoto as e:
            raise HTTPException(415, str(e)) from None

    # ------------------------------------------------------------ signing in

    @resident.get("/session")
    def session(request: Request):
        own = screen_home(request)
        return {"signed_in": access.is_staff(request.cookies.get(COOKIE)), "passcode_set": access.configured,
                "home": own.label if own else None, "demo_passcode": passcode if demo else None}

    @resident.post("/session")
    def sign_in(body: SignIn, response: Response):
        try:
            token = access.sign_in(body.passcode)
        except NoPasscode:
            raise HTTPException(409, "No passcode is set. Put COPILOT_PASSCODE in the .env file and restart.") from None
        except TooManyTries:
            raise HTTPException(429, "Too many wrong tries. Wait a minute, then try again.") from None
        if token is None:
            raise HTTPException(401, "That passcode is not right.")
        response.set_cookie(COOKIE, token, max_age=SESSION_S, httponly=True, samesite="strict", path="/")
        return {"signed_in": True}

    @resident.delete("/session")
    def sign_out(request: Request, response: Response):
        access.sign_out(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"signed_in": False}

    @resident.post("/pair")
    def pair(body: Pairing, response: Response):
        """Connects this screen to one home, with a code the manager made."""
        if building.only_home:
            raise HTTPException(409, "There is only one home here, so there is nothing to connect.")
        try:
            paired = building.pair(body.code, body.label)
        except TooManyTries:
            raise HTTPException(429, "Too many wrong tries. Wait a minute, then try again.") from None
        if paired is None:
            raise HTTPException(401, "That code is not right, or it is too old. Ask the manager for a new one.")
        home, cookie = paired
        response.set_cookie(MONITOR_COOKIE, cookie, max_age=MONITOR_S, httponly=True, samesite="strict", path="/api")
        return {"home": home.label}

    # -------------------------------------------------------- the whole building

    @staff.get("/building")
    def whole_building():
        return building.summary()

    @staff.get("/building/messages")
    def all_messages():
        return building.messages()

    @staff.get("/building/readings")
    def all_readings():
        return building.each("rooms", engineer.live)

    @staff.get("/building/sensors")
    def all_sensors():
        return building.each("sensors", engineer.points)

    @staff.get("/building/faults")
    def all_faults():
        return [{"home_id": h.home_id, "home": h.label, "mode": h.mode, "board": h.boards[h.mode].link if h.mode in h.boards else None,
                 "faults": engineer.faults(h)} for h in building.homes.values()]

    @staff.get("/building/equipment")
    def all_equipment():
        return building.each("equipment", engineer.equipment)

    @staff.get("/building/air-units")
    def all_air_units():
        return building.each("units", air_units.overview)

    @staff.get("/building/electricity")
    def all_meters():
        return building.each("meters", lambda service: meters.overview(service, staff=True))

    @staff.get("/building/system")
    def whole_system():
        return engineer.system(building, boards, demo)

    @staff.get("/building/work")
    def all_work():
        return caretaker.page()

    # What the documents say. They belong to the building, not to one home.

    def shelf() -> Library:
        if building.library is None:
            raise HTTPException(404, "No documents are kept here.")
        return building.library

    def may_change() -> None:
        """The passcode of the open demo is on its sign-in page, so there anybody could put words into the answers."""
        if demo:
            raise HTTPException(403, "In the open demo nobody can change documents, plans, cameras or microphones.")

    Shelf = Annotated[Library, Depends(shelf)]

    @staff.get("/building/manuals")
    def all_manuals(library: Shelf):
        return {"manuals": library.all(), "can_change": not demo, "homes": {h.home_id: h.label for h in building.homes.values()},
                "about": sorted({name for h in building.homes.values() for name in engineer.names(h.service)})}

    @staff.post("/building/manuals", dependencies=[Depends(may_change)])
    async def add_manual(library: Shelf, request: Request, title: Annotated[str, Query(min_length=1, max_length=120)], tenants: bool = False,
                         about: Annotated[list[str], Query(max_length=12)] = [], home_id: str | None = None):
        """The body is the PDF itself."""
        if home_id is not None:
            known([home_id])
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_PDF:
                raise HTTPException(413, f"The file is larger than {MAX_PDF // 1024 // 1024} MB.")
        if not data.startswith(b"%PDF"):
            raise HTTPException(415, "This file is not a PDF.")
        try:
            info = ManualInfo(title=title.strip() or "Document", about=about, tenants=tenants, home_id=home_id)
            return {"id": await run_in_threadpool(library.add, bytes(data), info)}
        except BadPdf as e:
            raise HTTPException(422, str(e)) from None

    @staff.post("/building/manuals/search")
    def search_manuals(library: Shelf, q: Question):
        found = library.search(q.question, None, staff=True)
        return {"found": None if found is None else {"manual_id": found.manual_id, "title": found.title, "page": found.page, "more": found.more,
                                                     "heading": found.heading, "text": found.text, "good": found.good}}

    @staff.get("/building/manuals/{manual_id}/file")
    def manual_file(library: Shelf, manual_id: int):
        return FileResponse(_found(library.file(manual_id)), media_type="application/pdf", content_disposition_type="inline",
                            headers={"X-Content-Type-Options": "nosniff"})

    @staff.delete("/building/manuals/{manual_id}", dependencies=[Depends(may_change)])
    def remove_manual(library: Shelf, manual_id: int):
        return {"removed": _found(library.remove(manual_id))}

    def drawer() -> Plans:
        if building.plans is None:
            raise HTTPException(404, "This app keeps no plans.")
        return building.plans

    Drawer = Annotated[Plans, Depends(drawer)]

    def on_plan(change, *more):
        try:
            return change(*more)
        except LookupError:
            raise HTTPException(404, "Not found.") from None
        except InUse as e:
            raise HTTPException(409, str(e)) from None
        except BadPlan as e:
            raise HTTPException(422, str(e)) from None

    def our_rooms() -> dict[str, dict]:
        """The rooms of every home, on any of its sides."""
        out = {}
        for h in building.homes.values():
            zones = {}
            for side in h.sides:
                try:
                    with side.open() as s:
                        zones |= {z: cfg.label for z, cfg in side.edge(s).inventory.zones.items() if z not in zones}
                except EdgeNotReady:
                    continue
            out[h.home_id] = {"label": h.label, "zones": zones}
        return out

    @staff.get("/building/plans")
    def all_plans(plans: Drawer):
        return {"plans": plans.all(), "can_change": not demo, "can_read": can_read_plans(), "homes": our_rooms()}

    @staff.post("/building/plans", dependencies=[Depends(may_change)])
    async def add_plan(plans: Drawer, request: Request, name: Annotated[str, Query(min_length=1, max_length=120)]):
        """The body is the file itself: a building model, or a picture of a floor plan."""
        path, size = plans.folder / f"upload-{secrets.token_hex(8)}", 0
        try:
            with path.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_PLAN:
                        raise HTTPException(413, f"The file is larger than {MAX_PLAN // 1024 // 1024} MB.")
                    f.write(chunk)
            return {"id": await run_in_threadpool(on_plan, plans.add, path, name.strip() or "Plan")}
        finally:
            path.unlink(missing_ok=True)

    @staff.get("/building/plans/{plan_id}")
    def one_plan(plans: Drawer, plan_id: int):
        return _found(plans.one(plan_id))

    @staff.get("/building/plans/{plan_id}/picture")
    def plan_picture(plans: Drawer, plan_id: int):
        return FileResponse(_found(plans.picture(plan_id)), media_type="image/png", headers={"X-Content-Type-Options": "nosniff"})

    @staff.put("/building/plans/{plan_id}/rooms", dependencies=[Depends(may_change)])
    def draw_rooms(plans: Drawer, plan_id: int, asked: PictureRooms):
        on_plan(plans.draw, plan_id, asked)
        return plans.one(plan_id)

    @staff.put("/building/plans/{plan_id}/links", dependencies=[Depends(may_change)])
    def link_rooms(plans: Drawer, plan_id: int, new: PlanLinks):
        ours = our_rooms()
        if any(x.zone_id not in ours.get(x.home_id, {"zones": {}})["zones"] for x in new.links):
            raise HTTPException(422, "One of these rooms is not in any home.")
        on_plan(plans.link, plan_id, [(x.room_id, x.home_id, x.zone_id) for x in new.links])
        return {"links": len(new.links)}

    @staff.put("/building/plans/{plan_id}/use", dependencies=[Depends(may_change)])
    def use_plan(plans: Drawer, plan_id: int, new: PlanUse):
        on_plan(plans.use, plan_id, new.on)
        return {"used": new.on}

    @staff.delete("/building/plans/{plan_id}", dependencies=[Depends(may_change)])
    def remove_plan(plans: Drawer, plan_id: int):
        return {"removed": _found(plans.remove(plan_id))}

    # Cameras in shared places. Pictures are for staff only, and only those without people exist.

    def watchers() -> Cameras:
        if building.cameras is None:
            raise HTTPException(404, "This app has no cameras.")
        return building.cameras

    Watchers = Annotated[Cameras, Depends(watchers)]

    def one_camera(home_id: str, camera_id: str):
        known([home_id])
        return _found(next((c for c in cameras_of(building.homes[home_id].service) if c.camera_id == camera_id), None))

    @staff.get("/building/cameras")
    def all_cameras(cameras: Watchers):
        return camera_page(building, cameras) | {"can_change": not demo}

    @staff.put("/building/cameras/{home_id}/{camera_id}", dependencies=[Depends(may_change)])
    def turn_camera(cameras: Watchers, home_id: str, camera_id: str, new: PlanUse):
        try:
            cameras.turn(home_id, one_camera(home_id, camera_id), new.on)
        except NotNow as e:
            raise HTTPException(409, str(e)) from None
        return {"on": new.on}

    @staff.post("/building/cameras/{home_id}/{camera_id}/{what}", dependencies=[Depends(may_change)])
    def tell_camera(cameras: Watchers, home_id: str, camera_id: str, what: Literal["normal", "again"]):
        one_camera(home_id, camera_id)
        watch = cameras.watches.get((home_id, camera_id))
        if watch is None:
            raise HTTPException(409, "This camera is off.")
        try:
            watch.normal_now() if what == "normal" else watch.start_again()
        except NotNow as e:
            raise HTTPException(409, str(e)) from None
        return {"done": True}

    @staff.get("/building/cameras/{home_id}/{camera_id}/{which}.jpg")
    def camera_picture(cameras: Watchers, home_id: str, camera_id: str, which: Literal["view", "before", "after"], change: int | None = None):
        one_camera(home_id, camera_id)
        return FileResponse(_found(cameras.picture(home_id, camera_id, which, change)), media_type="image/jpeg",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    # Microphones beside machines. There is no address for a sound, because none is ever stored.

    def listeners() -> Sounds:
        if building.sounds is None:
            raise HTTPException(404, "This app has no microphones.")
        return building.sounds

    Listeners = Annotated[Sounds, Depends(listeners)]

    def one_microphone(home_id: str, microphone_id: str):
        known([home_id])
        return _found(next((m for m in microphones_of(building.homes[home_id].service) if m.microphone_id == microphone_id), None))

    @staff.get("/building/microphones")
    def all_microphones(sounds: Listeners):
        return sound_pages.page(building, sounds) | {"can_change": not demo}

    @staff.put("/building/microphones/{home_id}/{microphone_id}", dependencies=[Depends(may_change)])
    def turn_microphone(sounds: Listeners, home_id: str, microphone_id: str, new: PlanUse):
        try:
            sounds.turn(home_id, one_microphone(home_id, microphone_id), new.on)
        except NotNow as e:
            raise HTTPException(409, str(e)) from None
        return {"on": new.on}

    @staff.post("/building/microphones/{home_id}/{microphone_id}/{what}", dependencies=[Depends(may_change)])
    def tell_microphone(sounds: Listeners, home_id: str, microphone_id: str, what: Literal["normal", "again"]):
        one_microphone(home_id, microphone_id)
        listener = sounds.listeners.get((home_id, microphone_id))
        if listener is None:
            raise HTTPException(409, "This microphone is off.")
        try:
            listener.normal_now() if what == "normal" else listener.start_again()
        except NotNow as e:
            raise HTTPException(409, str(e)) from None
        return {"done": True}

    @staff.get("/building/model.ttl")
    def building_model():
        return Response(brick(building), media_type="text/turtle",
                        headers={"Content-Disposition": 'attachment; filename="building.ttl"'})

    def decide(change, home: Home, order_id: int, *more) -> dict:
        try:
            change(home, order_id, *more)
        except LookupError:
            raise HTTPException(404, "Not found.") from None
        except Refused as e:
            raise HTTPException(409, str(e)) from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return {"saved": True}

    @staff.post("/work/{order_id}/approve")
    def approve_work(home: Annotated[Home, Depends(the_home)], order_id: int):
        return decide(caretaker.approve, home, order_id)

    @staff.post("/work/{order_id}/decline")
    def decline_work(home: Annotated[Home, Depends(the_home)], order_id: int, body: Declined):
        return decide(caretaker.decline, home, order_id, body.note.strip())

    @staff.post("/work/{order_id}/done")
    def work_done(home: Annotated[Home, Depends(the_home)], order_id: int, body: Done):
        return decide(caretaker.done, home, order_id, body.cause, body.note.strip())

    @staff.get("/building/monitors")
    def all_monitors():
        return {"needs_pairing": building.only_home is None, "homes": building.monitors()}

    @staff.post("/building/notices")
    def notify(n: Notice):
        known(n.homes)
        return {"sent_to": building.notify(n.text, list(dict.fromkeys(n.homes)))}

    @staff.put("/building/mode")
    def choose_mode(body: ModeChange):
        known(body.homes)
        try:
            building.choose_mode(body.mode, body.homes)
        except (RealAlert, ValueError) as e:
            raise HTTPException(409, str(e)) from None
        return {"mode": body.mode}

    @staff.post("/pairing")
    def pairing_code(service: Chosen, home: str | None = None):
        if building.only_home:
            raise HTTPException(409, "There is only one home here, so its screens need no code.")
        return building.pairing_code(home)

    @staff.delete("/monitors/{monitor_id}")
    def remove_monitor(home: Annotated[Home, Depends(the_home)], monitor_id: int):
        with home.base.open() as s:
            return {"removed": _found(s.remove_monitor(monitor_id))}

    @staff.post("/new-tenant")
    def new_tenant(home: Annotated[Home, Depends(the_home)], body: NewTenant):
        if body.confirm != home.label:
            raise HTTPException(422, f"Type {home.label} to confirm.")
        for side in home.sides:
            side.new_tenant()
        if building.archive:
            try:
                building.archive.forget(home.home_id)
            except Unavailable:
                raise HTTPException(503, "The stored history of this home could not be deleted. Please try again.") from None
        return {"done": True}

    @staff.post("/messages/{message_id}/state")
    def message_state(service: Chosen, message_id: int, body: StateChange):
        return {"changed": _found(service.set_message_state(message_id, body.state))}

    @staff.post("/messages/{message_id}/reply")
    def staff_reply(service: Chosen, message_id: int, r: Reply):
        return {"sent": _found(service.reply(message_id, "staff", r.text, r.private))}

    @staff.get("/service")
    def service_log(service: Chosen):
        return service.service_log()

    @staff.post("/service")
    def add_service(service: Chosen, note: ServiceNote):
        try:
            service.add_service(note.text, note.channel_id)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return {"saved": True}

    # ------------------------------------------------- one home on the dashboard

    @staff.get("/state")
    def state(service: Chosen):
        return service.state()

    @staff.get("/stream", response_class=EventSourceResponse)
    async def stream(home: Annotated[Home, Depends(the_home)]) -> AsyncIterable[ServerSentEvent]:
        """The chosen home in full, and every home in brief, so an alert anywhere shows on any page."""
        while True:
            data = await run_in_threadpool(lambda: snapshot(home, Service.state) | {"building": building.summary()})
            yield ServerSentEvent(data=data, event="state")
            await pause(building.look)

    @staff.get("/overview")
    def overview(service: Chosen):
        return service.overview()

    @staff.get("/inventory")
    def inventory(service: Chosen):
        return service.inventory()

    @staff.get("/sensors")
    def sensors(service: Chosen):
        return service.sensors()

    @staff.get("/series")
    def series(service: Chosen, channel_id: str, window_s: int = Query(default=1800, ge=60, le=86400)):
        try:
            return service.series(channel_id, window_s)
        except KeyError:
            raise HTTPException(404, f"There is no channel {channel_id!r}.") from None

    @staff.post("/ask")
    def ask(service: Chosen, q: Question):
        return service.answer(_ask(service, q, "dashboard"))

    @staff.get("/ask/{ask_id}")
    def answer(service: Chosen, ask_id: int):
        return _found(service.answer(ask_id))

    @staff.get("/evidence/{response_id}/{handle}")
    def evidence(service: Chosen, response_id: int, handle: str):
        return _found(service.evidence(response_id, handle))

    @staff.get("/answers")
    def answer_log(service: Chosen):
        return service.answer_log()

    @staff.get("/answers/{response_id}")
    def trace(service: Chosen, response_id: int):
        return _found(service.trace(response_id))

    @staff.get("/alerts")
    def alerts(service: Chosen):
        return service.alerts()

    @staff.post("/alerts/{alert_id}/ack")
    def acknowledge(service: Chosen, alert_id: int):
        return {"acknowledged": _found(service.acknowledge(alert_id, "staff"))}

    @staff.get("/ai")
    def ai(service: Chosen):
        return engineer.ai(service)

    @staff.post("/compare")
    def compare(service: Chosen, q: Question):
        try:
            return service.compare(q.question)
        except NoModel:
            raise HTTPException(409, "No model is connected, so there is nothing to compare. "
                                     "Set COPILOT_PROVIDER in the .env file and restart.") from None
        except ProviderError as e:
            raise HTTPException(502, f"The model gave no answer: {e}.") from None

    # ------------------------------------------------- from a Raspberry Pi elsewhere

    @app.post("/api/live/{home_id}")
    def receive(home_id: str, readings: Annotated[list[RemoteReading], Field(max_length=100)], request: Request):
        given = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not relay_token or not secrets.compare_digest(given.encode(), relay_token.encode()):
            raise HTTPException(401, "Wrong or missing token.")
        home = building.homes.get(home_id)
        if home is None or home.live is None or not home.fed:
            raise HTTPException(404, "This home takes no readings from a Raspberry Pi.")
        return {"received": home.live.receive(readings)}

    app.include_router(resident)
    app.include_router(staff)
    app.mount("/", Pages(directory=WEB, html=True), name="web")
    return app


def _calm_view(data: dict) -> dict:
    """What the black screen shows, rounded as it shows it."""
    state = data["state"] or {}
    return {
        "health": {k: data["health"].get(k) for k in ("edge", "gas_monitoring")},
        "alerts": state.get("alerts"), "unread": state.get("unread"), "origin": state.get("origin"),
        "rooms": [[r["summary"], r["conditions"], r["gas"], r["climate"], r["switches"],
                   [None if x["value"] is None else round(x["value"]) for x in r["readings"]]]
                  for r in state.get("rooms", [])]}
