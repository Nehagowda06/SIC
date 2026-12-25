"""Writes the answer we want for one evidence pack.

The facts come from the pack. We wrote the wording, the possible causes and the order of advice.
Every sentence must pass the gate as written, or another wording is tried. So the model learns
what our gate accepts. It does not learn anything about buildings that we did not write here.
"""

from __future__ import annotations

import random

from copilot.contracts import Claim, CopilotResponse, EvidenceItem, EvidencePack, Quality
from copilot.evidence.router import Route
from copilot.gate import gate
from copilot.gate.render import format_value
from copilot.policy import Policy

from .homes import Home

NAME = {"air_temperature": "temperature", "relative_humidity": "humidity", "heat_index": "heat index", "dew_point": "dew point"}
MAX_CLAIMS = 14


def write(pack: EvidencePack, route: Route, home: Home, policy: Policy, rng: random.Random) -> CopilotResponse | None:
    """None when no good answer can be written, so the example is left out."""
    w = _Writer(pack, route, home, policy, rng)
    claims = [*w.unknown(), *w.facts(), *w.cause(), *w.advice()]
    return CopilotResponse(claims=claims) if claims and None not in claims and len(claims) <= MAX_CLAIMS else None


class _Writer:
    def __init__(self, pack, route, home, policy, rng):
        self.pack, self.route, self.home, self.policy, self.rng = pack, route, home, policy, rng
        self.quiet = pack.gas_alert_active or pack.smell_reported
        self.usable = [i for i in pack.items if i.quality != Quality.INVALID and not i.stale]
        self.by = {(i.zone_id, i.quantity, i.metric): i for i in self.usable if i.kind in ("measured", "derived")}

    def _say(self, texts: list[str], **claim) -> Claim | None:
        """The first wording that the gate shows exactly as written."""
        for text in self.rng.sample(texts, len(texts)):
            c = Claim(text=text[0].upper() + text[1:], **claim)
            d = gate(CopilotResponse(claims=[c]), self.pack, self.home.inv, self.policy).decisions[0]
            if d.status == "accept":
                return c
        return None

    def unknown(self):
        for i in self.usable:
            if i.kind == "unavailable":          # always shown in our fixed words, so the model may be brief
                yield Claim(type="unavailable", text=f"{i.label} is not known.", evidence=[i.handle], quantity=i.quantity)

    def facts(self):
        for i in self.usable:
            where = i.zone_label
            if i.kind == "setting":
                texts = [f"{where} is set to {self._v(i)}.", f"The {where} is set to {self._v(i)}."]
                if i.state_label:
                    doing = i.state_label[0].lower() + i.state_label[1:-1]
                    texts = [f"{t[:-1]}, and {doing}." for t in texts]
                yield self._say(texts, type="measurement", evidence=[i.handle], quantity=i.quantity, value=i.shown, unit=i.unit)
            elif i.kind == "measured":
                yield self._say(self._reading(i), type="measurement", evidence=[i.handle], quantity=i.quantity, value=i.shown, unit=i.unit)
            elif i.kind == "derived" and i.metric == "trend":
                if i.direction != "no_clear_trend" or self.route.wants_trend:      # nobody asked, so a flat line is not news
                    yield self._say(self._trend(i), type="trend", evidence=[i.handle], quantity=i.quantity, value=i.shown,
                                    unit=i.unit, window_s=i.window_s, direction=i.direction)
            elif i.kind == "derived":
                yield self._say(self._derived(i), type="derived", evidence=[i.handle], quantity=i.quantity, value=i.shown,
                                unit=i.unit, window_s=i.window_s)

    def _v(self, i: EvidenceItem, value: float | None = None) -> str:
        return format_value(i.shown if value is None else value, i.unit, i.decimals, self.policy)

    def _reading(self, i: EvidenceItem) -> list[str]:
        z, v = i.zone_label, self._v(i)
        subject = self.policy.subject(i.quantity, z)
        texts = [f"{subject} is {v}."]
        if i.quantity == "air_temperature":
            texts += [f"It is {v} in the {z}.", f"The {z} is at {v}.", f"The temperature in the {z} is {v}."]
        elif i.quantity == "relative_humidity":
            texts += [f"The humidity in the {z} is {v}.", f"The {z} has {v} humidity.", f"Humidity in the {z} is at {v}."]
        return texts

    def _trend(self, i: EvidenceItem) -> list[str]:
        z, name, m = i.zone_label, NAME.get(i.quantity, i.quantity), round(i.window_s / 60)
        subject, by = self.policy.subject(i.quantity, z), self._v(i, abs(i.shown))
        if i.direction == "no_clear_trend":
            return [f"{subject} shows no clear trend over the last {m} min.", f"The {name} in the {z} shows no clear trend in the last {m} minutes."]
        verb = "rose" if i.direction == "rising" else "fell"
        return [f"{subject} {verb} by about {by} over the last {m} min.", f"The {name} in the {z} {verb} by {by} in the last {m} minutes.",
                f"In the last {m} minutes the {name} in the {z} {verb} by about {by}."]

    def _derived(self, i: EvidenceItem) -> list[str]:
        z, v, name = i.zone_label, self._v(i), NAME.get(i.quantity, i.quantity)
        subject = self.policy.subject(i.quantity, z)
        if i.metric not in ("mean", "min", "max"):
            return [f"{subject} is {v}.", f"The {name} in the {z} is {v}."]
        m = round(i.window_s / 60)
        how = {"mean": "average", "max": "highest", "min": "lowest"}[i.metric]
        old = {"mean": "averaged", "max": "was at its highest at", "min": "was at its lowest at"}[i.metric]
        return [f"The {how} {name} in the {z} was {v} over the last {m} min.", f"{subject} {old} {v} over the last {m} min."]

    # ------------------------------------------------------------- possible causes

    def cause(self):
        """At most one, and only when something changed, is out of range, or is felt. It rests on the time of day,
        the kind of room and what the equipment does. It never says that a window is open: nothing here knows that."""
        if self.quiet or not (self.route.wants_trend or self.route.wants_advice):
            return
        moving = [i for i in self.usable if i.metric == "trend" and i.direction in ("rising", "falling") and i.quantity in NAME]
        moving.sort(key=lambda i: -abs(i.value) / (1 if i.quantity == "air_temperature" else 5))
        for i in moving:
            texts = self._why(i)
            if texts:
                claim = self._say(texts, type="hypothesis", evidence=[i.handle], quantity=i.quantity)
                if claim:
                    yield claim
                    return

    def _why(self, i: EvidenceItem) -> list[str]:
        part, kind, up = self.pack.part_of_day, self.home.kind(i.zone_id), i.direction == "rising"
        name, z = NAME[i.quantity], i.zone_label
        doing = next((x.state_label or "" for x in self.pack.items if x.kind == "setting" and x.zone_id == i.zone_id), "")
        if i.quantity == "air_temperature":
            if up:
                reasons = (["the heating is running"] if "heating" in doing else ["cooking warms the room"] if kind == "kitchen"
                           else ["the sun is warming the room", "sunlight is coming in"] if part in ("morning", "afternoon")
                           else ["people and appliances give off heat"])
            else:
                reasons = (["the cooling is running"] if "cooling" in doing
                           else ["it is colder outside at night", "the walls lose heat at night"] if part == "night"
                           else ["the sun is lower in the evening"] if part == "evening" else ["cooler air is coming in"])
        elif up:
            reasons = {"kitchen": ["cooking adds moisture to the air", "a kettle or cooking adds steam"],
                       "bathroom": ["a shower adds moisture to the air", "washing adds moisture to the air"],
                       "bedroom": ["people add moisture to the air during the night"] if part == "night" else ["people add moisture to the air"],
                       }.get(kind, ["people add moisture to the air", "drying clothes add moisture to the air"])
        else:
            reasons = ["the cooling is drying the air"] if "cooling" in doing else ["drier air is coming in"]
        moves = "rising" if up else "falling"
        return [t for r in reasons for t in (f"The {name} in the {z} may be {moves} because {r}.", f"{z} {name} may be {moves} because {r}.")]

    # --------------------------------------------------------------------- advice

    def advice(self):
        if self.quiet or not self.pack.allowed_actions:
            return
        part, order = self.pack.part_of_day, list(self.pack.allowed_actions)
        if part in ("night", "evening"):         # no sun to shade from, and cooler air outside is likely
            order = [a for a in order if a != "shade_windows"] or order
            order.sort(key=lambda a: a != "open_window")
        elif part == "afternoon":
            order.sort(key=lambda a: a != "shade_windows")
        if "too_cold" in self.pack.active_conditions:
            order.sort(key=lambda a: a == "open_window")
        because = {b.quantity for c in self.pack.active_conditions for b in self.policy.rules.conditions[c].all}
        cited = [i.handle for i in self.usable if i.kind == "occupant_report" or (
            i.kind in ("measured", "derived") and i.metric != "trend" and i.quantity in because)][:4]
        if not cited:
            return
        for a in order[:2]:
            yield self._say(WAYS.get(a, []) + [self.policy.actions.actions[a].text], type="recommendation", evidence=cited, action_id=a)


WAYS = {
    "open_window": ["Open a window for a while.", "Try to open a window for a short time."],
    "use_fan": ["Turn on the fan for a while.", "Try the fan."],
    "use_exhaust_fan": ["Run the exhaust fan for a while."],
    "ac_cooling": ["Switch the AC to cooling.", "Try the AC on cooling."],
    "ac_dry": ["Switch the AC to dry mode.", "Try the AC in dry mode."],
    "use_dehumidifier": ["Run the dehumidifier for a while."],
    "use_humidifier": ["Run the humidifier for a while."],
    "use_heater": ["Turn on the heating for a while.", "Turn up the heating a little."],
    "shade_windows": ["Close the curtains or blinds to keep the sun out."],
    "reduce_moisture": ["Cut down on drying clothes indoors."],
}
