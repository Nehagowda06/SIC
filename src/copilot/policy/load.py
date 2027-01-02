"""Load and cross-check everything in config/."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import TypeAdapter

from copilot.contracts.camera import CameraRules
from copilot.contracts.sound import SoundRule
from copilot.contracts import (
    Actions, AheadRules, AirUnitRules, BuildingConfig, CausesConfig, DemoConfig, FaultKind, Inventory, KpiRegistry, Lexicon, MessageKind, Profile, Rules, Scenario, WordingRules,
)

from .conditions import limits_valid


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Policy:
    lexicon: Lexicon
    plain_words: dict[str, frozenset[str]]     # the only ordinary words a model may show people, by group
    rules: Rules
    actions: Actions
    default_profile: Profile
    message_kinds: dict[str, MessageKind]      # what a tenant may write to the manager about
    faults: dict[str, FaultKind]               # what can be wrong with the system, for the Engineer pages
    causes: CausesConfig                      # what can be behind a fault, and which findings speak for it
    wording: WordingRules                     # what a model may do with the findings of an investigation
    ahead: AheadRules                         # planning ahead, for simulated equipment only
    air_unit: AirUnitRules                    # when a rule about a central air unit counts

    def quantity_label(self, quantity: str) -> str:
        q = self.lexicon.quantities.get(quantity)
        return q.label if q else quantity

    def subject(self, quantity: str, zone_label: str | None) -> str:
        """How a sentence starts: "Living room humidity", but "Living room CO₂"."""
        name = self.quantity_label(quantity)
        if not zone_label:
            return name
        return f"{zone_label} {name[0].lower() + name[1:] if name[1:2].islower() else name}"


def config_dir(explicit: str | Path | None = None) -> Path:
    for candidate in (explicit, os.environ.get("COPILOT_CONFIG_DIR")):
        if candidate:
            return Path(candidate)
    here = Path.cwd() / "config"
    return here if here.is_dir() else Path(__file__).resolve().parents[3] / "config"


def read_yaml(path: Path):
    try:
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        raise ConfigError(f"missing config file: {path}") from None


def load_policy(directory: str | Path | None = None) -> Policy:
    d = config_dir(directory)
    policy = Policy(
        lexicon=Lexicon.model_validate(read_yaml(d / "lexicon.yaml")),
        plain_words={group: frozenset(words.split()) for group, words in read_yaml(d / "words.yaml").items()},
        rules=Rules.model_validate(read_yaml(d / "rules.yaml")),
        actions=Actions.model_validate(read_yaml(d / "actions.yaml")),
        default_profile=Profile.model_validate(read_yaml(d / "profile.default.yaml")),
        message_kinds=TypeAdapter(dict[str, MessageKind]).validate_python(read_yaml(d / "messages.yaml")),
        faults=TypeAdapter(dict[str, FaultKind]).validate_python(read_yaml(d / "faults.yaml")),
        causes=CausesConfig.model_validate(read_yaml(d / "causes.yaml")),
        wording=WordingRules.model_validate(read_yaml(d / "wording.yaml")),
        ahead=AheadRules.model_validate(read_yaml(d / "ahead.yaml")),
        air_unit=AirUnitRules.model_validate(read_yaml(d / "air_unit.yaml")),
    )
    _check_policy(policy)
    return policy


def _check_policy(p: Policy) -> None:
    limits_valid(p.rules, p.default_profile)
    for kind, plan in p.causes.faults.items():
        if kind not in p.faults:
            raise ConfigError(f"causes.yaml: {kind} is not a fault in faults.yaml")
        if unknown := {s for c in plan.causes.values() for s in c.signs} - set(p.causes.findings):
            raise ConfigError(f"causes.yaml: {kind} uses findings that are not described: {sorted(unknown)}")
    if unknown := {*p.wording.always, *p.wording.instead} - set(p.causes.findings):
        raise ConfigError(f"wording.yaml: these findings do not exist: {sorted(unknown)}")
    quantities, actions = p.lexicon.quantities, p.actions.actions
    if "smell" not in p.message_kinds:
        raise ConfigError("messages.yaml: the kind 'smell' is needed for reports of a gas smell")
    for cid, c in p.rules.conditions.items():
        for a in (*c.actions, *c.avoid):
            if a not in actions:
                raise ConfigError(f"rules.yaml: {cid} uses unknown action {a!r}")
        for b in c.all:
            if b.quantity not in quantities:
                raise ConfigError(f"rules.yaml: {cid} uses unknown quantity {b.quantity!r}")
    for name, x in actions.items():
        if x.must_know and x.must_know not in quantities:
            raise ConfigError(f"actions.yaml: {name} must know unknown quantity {x.must_know!r}")
    for rid, r in p.lexicon.occupant_reports.items():
        for a in r.actions:
            if a not in actions:
                raise ConfigError(f"lexicon.yaml: report {rid} uses unknown action {a!r}")
        for q in (*r.related, *r.unmeasured):
            if q not in quantities:
                raise ConfigError(f"lexicon.yaml: report {rid} uses unknown quantity {q!r}")


def check_inventory(inv: Inventory, lexicon: Lexicon) -> None:
    """Refuse an inventory that would let a sensor claim more than it can measure."""
    for dev in inv.devices:
        model = dev.model.upper()
        for ch in dev.channels:
            for qid in ch.may_claim:
                q = lexicon.quantities.get(qid)
                where = f"{ch.channel_id}: may_claim {qid!r}"
                if q is None:
                    raise ConfigError(f"{where} is not in lexicon.yaml. Add it there first, or use one of: "
                                  f"{', '.join(sorted(lexicon.quantities))}.")
                if q.never or q.derived_from or qid == "set_temperature":     # a wish, not a reading
                    raise ConfigError(f"{where} is not allowed for any sensor.")
                if any(model.startswith(m.upper()) for m in q.forbidden_models):
                    raise ConfigError(f"{where} is not allowed: {dev.model} does not measure it.")
                if q.named_gas and not (ch.selective and ch.calibration != "none"):
                    raise ConfigError(f"{where} needs 'selective: true' and a calibration.")


def load_inventory(path: str | Path, lexicon: Lexicon) -> Inventory:
    inv = Inventory.model_validate(read_yaml(Path(path)))
    check_inventory(inv, lexicon)
    return inv


def load_building(directory: str | Path | None = None) -> BuildingConfig:
    """`COPILOT_HOMES_FILE` picks another list of homes, such as the one for our kit."""
    name = os.environ.get("COPILOT_HOMES_FILE") or "homes.yaml"
    return BuildingConfig.model_validate(read_yaml(config_dir(directory) / name))


def load_scenarios(directory: str | Path | None = None) -> dict[str, Scenario]:
    data = read_yaml(config_dir(directory) / "scenarios.yaml") or {}
    return TypeAdapter(dict[str, Scenario]).validate_python(data)


def load_demo(directory: str | Path | None = None) -> DemoConfig:
    return DemoConfig.model_validate(read_yaml(config_dir(directory) / "demo.yaml"))


def load_cameras(directory: str | Path | None = None) -> CameraRules:
    return CameraRules.model_validate(read_yaml(config_dir(directory) / "cameras.yaml"))


def load_sounds(directory: str | Path | None = None) -> SoundRule:
    return SoundRule.model_validate(read_yaml(config_dir(directory) / "sounds.yaml"))


def load_kpis(directory: str | Path | None = None) -> KpiRegistry:
    data = read_yaml(config_dir(directory) / "kpis.yaml")
    areas, asked = data.pop("areas"), data.pop("asked")
    return KpiRegistry(kpis=data, areas=areas, asked=asked)
