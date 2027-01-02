"""What the copilot offers to set or switch, and waits for a yes (DESIGN.md, rule 12).

A model may recommend cooling. It never writes the number: that comes from the range the person saved,
or from the person's own order. The same answer always gives the same offers, so a yes means exactly
what was on the screen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from copilot.contracts import ControlConfig, EvidencePack, Inventory, Profile, SwitchConfig
from copilot.policy import Policy
from copilot.policy.needs import SWITCH_HELPS, liked
from copilot.policy.text import has_any, has_term, normalise, without

MOST = 3                         # more than this is a list, not a suggestion
SWITCHED_BY = {"use_fan": "fan", "use_exhaust_fan": "exhaust_fan", "use_fresh_air": "fresh_air_fan", "use_dehumidifier": "dehumidifier",
               "use_humidifier": "humidifier"}
# Which reading makes a room the one that needs it: (quantity, side of the preferred range)
NEEDED_WHEN = {"ac_cooling": ("air_temperature", "above"), "use_heater": ("air_temperature", "below"),
               **{action: SWITCH_HELPS[kind] for action, kind in SWITCHED_BY.items()}}
_NUMBER = re.compile(r"(?<![\w.])(\d{1,2}(?:[.,]\d)?)(?![\d.,]*\d)")
_BY = re.compile(r"\bby\s+(\d(?:[.,]\d)?)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Proposal:
    key: str
    ask: str                     # the question a person answers with yes or no
    why: str
    done: str
    zone_id: str | None = None   # a temperature...
    target_c: float | None = None
    switch_id: str | None = None # ...or a switch
    on: bool = False
    did: str = ""               # what is said when Auto did it without asking
    ordered: bool = False        # in the person's own words, such as "set the bedroom to 22"
    ask_first: bool = False      # a person decides this one, also with Auto on
    needed: bool = False         # a reading there is outside the saved range


def _degrees(v: float) -> str:
    return f"{v:g}°"


def proposals(pack: EvidencePack, inventory: Inventory, profile: Profile, policy: Policy,
              setpoints: dict[str, float | None], actions: list[str]) -> list[Proposal]:
    """`actions` are the ones to offer, out of those the rules allow for this question."""
    if pack.fixed_steps or pack.gas_alert_active:
        return []
    maker = _Maker(pack, inventory, profile, policy, setpoints)
    if "command" in pack.must_abstain_on:
        found = [replace(p, ordered=True) for p in maker.ordered()]
    else:
        found = [p for a in actions if a in pack.allowed_actions for p in maker.advised(a)]
    return list({p.key: p for p in found}.values())[:MOST]


def covered(p: Proposal, profile: Profile, auto_has_it: bool) -> bool:
    """Does the standing yes of Auto hold for this? Only for the range the person saved, and for things that help to stay in it.

    Beyond that range, and to switch something off, a person is still asked.
    """
    if p.ask_first:
        return False
    if p.switch_id:
        return p.on
    return p.target_c is not None and profile.temp_min_c <= p.target_c <= profile.temp_max_c or p.needed and auto_has_it


class _Maker:
    def __init__(self, pack, inventory, profile, policy, setpoints):
        self.pack, self.inv, self.profile, self.policy, self.setpoints = pack, inventory, profile, policy, setpoints
        self.text = normalise(pack.question)
        for zone in inventory.zones.values():       # "Room 2" is a name, not a temperature
            self.text = without(self.text, zone.label)
        self.middle = (profile.temp_min_c + profile.temp_max_c) / 2
        self.zones = [z for z in pack.about_zones if z in inventory.zones]

    def _the(self, zone_id: str) -> str:
        return f"the {self.inv.zones[zone_id].label.lower()}"

    def _now(self, zone_id: str, quantity: str) -> float | None:
        """A reading we are not sure about calls for nothing."""
        return next((i.value for i in self.pack.items if i.certainty != "unsure"
                     and i.kind == "measured" and i.zone_id == zone_id and i.quantity == quantity), None)

    # ------------------------------------------------------------ one offer

    def _temperature(self, c: ControlConfig, wanted: float, why: str) -> Proposal:
        t = min(c.max_c, max(c.min_c, wanted))
        t = round(round((t - c.min_c) / c.step_c) * c.step_c + c.min_c, 2)
        if t != wanted and wanted < c.min_c:
            why = f"{_degrees(t)} is the lowest that can be set here."
        elif t != wanted and wanted > c.max_c:
            why = f"{_degrees(t)} is the highest that can be set here."
        the = self._the(c.zone_id)
        return Proposal(f"climate:{c.zone_id}:{t:g}", f"Shall I set {the} to {_degrees(t)}?", why,
                        f"Done. You said yes, so {the} is set to {_degrees(t)}.", zone_id=c.zone_id, target_c=t,
                        did=f"Auto is on, so I set {the} to {_degrees(t)} without asking.")

    def _off(self, c: ControlConfig) -> Proposal:
        where = f"the {c.label} in {self._the(c.zone_id)}"
        return Proposal(f"climate:{c.zone_id}:off", f"Shall I switch off {where}?", "You asked for this.",
                        f"Done. You said yes, so I asked {where} to switch off.", zone_id=c.zone_id)

    def _switch(self, w: SwitchConfig, on: bool, why: str) -> Proposal:
        where, word = f"the {w.label} in {self._the(w.zone_id)}", "on" if on else "off"
        return Proposal(f"switch:{w.switch_id}:{word}", f"Shall I switch {word} {where}?", why,
                        f"Done. You said yes, so I asked {where} to switch {word}.", zone_id=w.zone_id, switch_id=w.switch_id, on=on,
                        did=f"Auto is on, so I asked {where} to switch {word}, without asking you first.")

    # ------------------------------------------------- from a recommendation

    def _rooms_for(self, action: str, possible: list[str]) -> tuple[list[str], bool]:
        """The rooms that need it, and if a reading says so. How a person feels counts everywhere they can mean."""
        quantity, side = NEEDED_WHEN[action]
        low, high = liked(quantity, self.profile)
        values = {z: self._now(z, quantity) for z in possible}
        need = [z for z, v in values.items() if v is not None and (v > high if side == "above" else v < low)]
        felt = any(i.kind == "occupant_report" for i in self.pack.items)
        return need or (possible if felt else []), bool(need)

    def advised(self, action: str) -> list[Proposal]:
        if action in SWITCHED_BY:
            there = {w.zone_id: w for w in self.inv.switches if w.kind == SWITCHED_BY[action] and w.zone_id in self.zones}
            rooms, needed = self._rooms_for(action, list(there))
            return [replace(self._switch(there[z], True, "It is one of the things you could try."), needed=needed) for z in rooms]
        way = {"ac_cooling": "cool", "use_heater": "heat"}.get(action)
        there = {c.zone_id: c for c in self.inv.controls if way in c.can and c.zone_id in self.zones}
        if way is None or not there:
            return []
        sign, out = -1 if way == "cool" else 1, []
        rooms, needed = self._rooms_for(action, list(there))
        for z in rooms:
            goal, why = self.middle, (f"That is the middle of the range you like, {_degrees(self.profile.temp_min_c)} "
                                      f"to {_degrees(self.profile.temp_max_c)}.")
            now, already = self._now(z, "air_temperature"), self.setpoints.get(z)
            for limit, reason in ((now, "That is one degree {} than it is there now."),
                                  (already, "That is one degree {} than it is set to now.")):
                if limit is not None and (goal - limit) * sign < 1:      # it must really change something
                    goal, why = limit + sign, reason.format("cooler" if sign < 0 else "warmer")
            p = replace(self._temperature(there[z], goal, why), needed=needed)
            if p.target_c != already:
                out.append(p)
        return out

    # ------------------------------------------------------- from an order

    def ordered(self) -> list[Proposal]:
        """ "Set the bedroom to 22", "turn on the fan". Said by the person, but still asked back once."""
        orders = self.policy.lexicon.order_terms
        off = has_any(self.text, orders.get("off", []))
        kinds = [k for a, k in SWITCHED_BY.items() if has_any(self.text, self.policy.actions.actions[a].terms)]
        if has_term(self.text, "exhaust"):
            kinds = ["exhaust_fan"]
        elif has_term(self.text, "fresh air"):
            kinds = ["fresh_air_fan"]
        here = [w for w in self.inv.switches if w.zone_id in self.zones and w.kind in kinds]
        if "fan" in kinds and any(w.kind == "fan" for w in here):       # a plain "fan" means the plain one
            here = [w for w in here if w.kind not in ("exhaust_fan", "fresh_air_fan")]
        if kinds:
            return [self._switch(w, not off, "You asked for this.") for w in here]
        by, number = _BY.search(self.text), _NUMBER.search(self.text)
        read = lambda m: float(m.group(1).replace(",", "."))  # noqa: E731
        if "relative_humidity" in self.pack.about or number and not by and not 10 <= read(number) <= 45:
            return []                    # a humidity, a time or something else that is not a room temperature
        controls = [c for c in self.inv.controls if c.zone_id in self.zones]
        if off:
            return [self._off(c) for c in controls]
        cooler, warmer = (has_any(self.text, orders.get(k, [])) for k in ("cooler", "warmer"))
        out = []
        for c in controls:
            if by or (number is None and cooler != warmer):
                base = self.setpoints.get(c.zone_id) or self._now(c.zone_id, "air_temperature") or self.middle
                step = (read(by) if by else 1.0) * (-1 if cooler else 1)
                out.append(self._temperature(c, base + step, "You asked for this."))
            elif number:
                out.append(self._temperature(c, read(number), "You asked for this."))
            elif has_any(self.text, orders.get("control", [])):
                out.append(self._temperature(c, self.middle, "You gave no number, so this is the middle of the range you like."))
        return out
