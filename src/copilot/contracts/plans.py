"""A building as a plan shows it: floors, rooms, and the equipment drawn in them. Metres, seen from above, y pointing down the page."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

RoomKind = Literal["living", "bedroom", "kitchen", "office", "bathroom", "other"]
Ring = list[tuple[float, float]]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanRoom(_Strict):
    room_id: str = Field(min_length=1, max_length=80)
    name: str = Field(max_length=120)
    kind: RoomKind = "other"
    shape: list[list[Ring]] = []              # each part: its outline, then its holes. Empty: the plan names the room but does not draw it
    area_m2: float | None = None              # measured on the shape
    stated_m2: float | None = None            # what the plan itself says
    twins: list[str] = []                     # the same room, drawn a second time for the technicians
    next_to: list[str] = []                   # rooms on the other side of a wall


class PlanThing(_Strict):
    thing_id: str = Field(min_length=1, max_length=80)
    name: str = Field(max_length=160)
    kind: str                                 # in plain words: "air outlet"
    brick: str = "Equipment"
    room_id: str | None = None
    said_by: Literal["plan", "place", None] = None      # the plan names the room, or we saw where it stands
    x: float | None = None
    y: float | None = None


class PlanOpening(_Strict):
    kind: Literal["door", "window"]
    line: tuple[float, float, float, float]


class PlanFloor(_Strict):
    floor_id: str = Field(min_length=1, max_length=80)
    name: str = Field(max_length=120)
    rooms: list[PlanRoom] = []
    things: list[PlanThing] = []
    openings: list[PlanOpening] = []


class BuildingPlan(_Strict):
    source: Literal["ifc", "picture"]
    made_with: str | None = None
    floors: list[PlanFloor] = []
    notes: list[str] = []                     # what a person should know before using it


class RoomKinds(_Strict):
    """Words in a room's name that say what kind of room it is."""

    words: dict[RoomKind, list[str]]
    not_inside: list[str] = []


Pixel = Annotated[float, Field(ge=0, le=1000, allow_inf_nan=False)]


class PictureRoom(_Strict):
    """A room that a person showed in a picture, in its pixels: a tap inside it, or a box around it."""

    name: str = Field(min_length=1, max_length=80)
    tap: tuple[Pixel, Pixel] | None = None
    box: tuple[Pixel, Pixel, Pixel, Pixel] | None = None


class PictureRooms(_Strict):
    line: tuple[Pixel, Pixel, Pixel, Pixel]             # a line whose real length the person knows
    metres: float = Field(gt=0.1, le=500)
    rooms: list[PictureRoom] = Field(min_length=1, max_length=100)
