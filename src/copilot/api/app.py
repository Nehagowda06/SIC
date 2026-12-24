"""HTTP routes. See DESIGN.md section 9. `resident` routes need no sign-in, `staff` routes need the passcode."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from copilot.contracts import EvalRun, KpiDefinition, Profile, Scenario
from copilot.llm import LLMProvider
from copilot.llm.http import ProviderError
from copilot.policy import Policy

from .access import COOKIE, Access, NoPasscode, SESSION_S, TooManyTries
from .photos import MAX_BYTES, BadPhoto
from .service import EdgeNotReady, NoModel, Service

WEB = Path(__file__).parent / "web"


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    snapshot_id: int | None = None


class SignIn(BaseModel):
    passcode: str = Field(max_length=200)


class InjectRequest(BaseModel):
    scenario: str


def _found(value):
    if value is None:
        raise HTTPException(404, "Not found.")
    return value


def create_app(db: str, policy: Policy, provider: LLMProvider, scenarios: dict[str, Scenario] | None = None,
               clock=None, passcode: str | None = None, kpis: dict[str, KpiDefinition] | None = None,
               eval_dir: str | Path = "data/eval") -> FastAPI:
    service = Service(db, policy, provider, clock)
    access = Access(passcode)
    scenarios = scenarios or {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        threading.Thread(target=service.watch_events, name="events", daemon=True).start()
        yield
        service.close()

    app = FastAPI(title="Indoor climate and safety copilot", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.service = service

    @app.exception_handler(EdgeNotReady)
    async def not_ready(request: Request, exc: EdgeNotReady):
        return JSONResponse(status_code=503, content={
            "detail": "No sensor data yet. Start the edge process: python -m copilot.edge run --inventory <file>"})

    def staff_only(request: Request) -> None:
        if not access.is_staff(request.cookies.get(COOKIE)):
            raise HTTPException(401, "Sign in to the dashboard first.")

    resident = APIRouter(prefix="/api")
    staff = APIRouter(prefix="/api", dependencies=[Depends(staff_only)])

    async def every_second(read: Callable[[], dict]) -> AsyncIterable[ServerSentEvent]:
        def snapshot() -> dict:
            health = service.health()
            return {"health": health, "state": read() if health["edge"] != "never_started" else None}
        while True:
            yield ServerSentEvent(data=await run_in_threadpool(snapshot), event="state")
            await asyncio.sleep(1)

    # ------------------------------------------------------------ the monitor

    @resident.get("/health")
    def health():
        return service.health()

    @resident.get("/home")
    def home():
        return service.home()

    @resident.get("/home/stream", response_class=EventSourceResponse)
    async def home_stream() -> AsyncIterable[ServerSentEvent]:
        async for event in every_second(service.home):
            yield event

    @resident.get("/home/history")
    def home_history(window_s: int = Query(default=3600, ge=600, le=10800)):
        return service.home_history(window_s, step_s=window_s // 60)

    @resident.get("/home/limits")
    def limits():
        return service.limits()

    @resident.post("/home/ask")
    def home_ask(q: Question):
        return service.resident_answer(_ask(q, "monitor"))

    @resident.get("/home/ask/{ask_id}")
    def home_answer(ask_id: int):
        return _found(service.resident_answer(ask_id))

    @resident.post("/home/alerts/{alert_id}/ack")
    def home_acknowledge(alert_id: int):
        return {"acknowledged": _found(service.acknowledge(alert_id, "resident") or None)}

    @resident.get("/profile")
    def profile():
        return {"profile": service.profile(), "equipment_choices": service.equipment_choices()}

    @resident.put("/profile")
    def save_profile(p: Profile):
        try:
            return {"profile": service.save_profile(p), "equipment_choices": service.equipment_choices()}
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @resident.post("/snapshots")
    async def add_photo(request: Request, agreed: bool = False):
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

    def _ask(q: Question, asked_from: str) -> int:
        try:
            return service.ask(q.question.strip() or q.question, asked_from=asked_from, snapshot_id=q.snapshot_id)
        except ValueError as e:
            raise HTTPException(404, str(e)) from None

    # ------------------------------------------------------------ signing in

    @resident.get("/session")
    def session(request: Request):
        return {"signed_in": access.is_staff(request.cookies.get(COOKIE)), "passcode_set": access.configured}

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
        response.set_cookie(COOKIE, token, max_age=SESSION_S, httponly=True, samesite="strict", path="/api")
        return {"signed_in": True}

    @resident.delete("/session")
    def sign_out(request: Request, response: Response):
        access.sign_out(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/api")
        return {"signed_in": False}

    # ------------------------------------------------------------ the dashboard

    @staff.get("/state")
    def state():
        return service.state()

    @staff.get("/stream", response_class=EventSourceResponse)
    async def stream() -> AsyncIterable[ServerSentEvent]:
        async for event in every_second(service.state):
            yield event

    @staff.get("/overview")
    def overview():
        return service.overview()

    @staff.get("/inventory")
    def inventory():
        return service.inventory()

    @staff.get("/sensors")
    def sensors():
        return service.sensors()

    @staff.get("/series")
    def series(channel_id: str, window_s: int = Query(default=1800, ge=60, le=86400)):
        try:
            return service.series(channel_id, window_s)
        except KeyError:
            raise HTTPException(404, f"There is no channel {channel_id!r}.") from None

    @staff.post("/ask")
    def ask(q: Question):
        return service.answer(_ask(q, "dashboard"))

    @staff.get("/ask/{ask_id}")
    def answer(ask_id: int):
        return _found(service.answer(ask_id))

    @staff.get("/evidence/{response_id}/{handle}")
    def evidence(response_id: int, handle: str):
        return _found(service.evidence(response_id, handle))

    @staff.get("/answers")
    def answer_log():
        return service.answer_log()

    @staff.get("/answers/{response_id}")
    def trace(response_id: int):
        return _found(service.trace(response_id))

    @staff.get("/alerts")
    def alerts():
        return service.alerts()

    @staff.post("/alerts/{alert_id}/ack")
    def acknowledge(alert_id: int):
        return {"acknowledged": _found(service.acknowledge(alert_id, "staff") or None)}

    @staff.get("/kpis")
    def list_kpis():
        """What each KPI means, and the last saved run of eval/. Nothing is worked out here."""
        latest = Path(eval_dir) / "latest.json"
        return {"definitions": kpis or {},
                "run": EvalRun.model_validate_json(latest.read_text(encoding="utf-8")) if latest.exists() else None}

    @staff.post("/compare")
    def compare(q: Question):
        try:
            return service.compare(q.question)
        except NoModel:
            raise HTTPException(409, "No model is connected, so there is nothing to compare. "
                                     "Set COPILOT_PROVIDER in the .env file and restart.") from None
        except ProviderError as e:
            raise HTTPException(502, f"The model gave no answer: {e}.") from None

    @staff.get("/dev/scenarios")
    def list_scenarios():
        return [{"id": k, "label": v.label} for k, v in scenarios.items()]

    @staff.post("/dev/inject")
    def inject(req: InjectRequest):
        if req.scenario not in scenarios:
            raise HTTPException(404, f"There is no scenario {req.scenario!r}.")
        try:
            service.inject(scenarios[req.scenario].injections)
        except PermissionError as e:
            raise HTTPException(403, f"Faults can only be injected into simulated sensors: {e}") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None
        return {"injected": req.scenario}

    app.include_router(resident)
    app.include_router(staff)
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app
