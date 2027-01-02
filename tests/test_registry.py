"""The KPI registry: every number comes from a saved result, and no goal is called met unless that number meets it."""

import json
from pathlib import Path

import pytest

from copilot.contracts import EvalRun, KpiDefinition
from copilot.policy import load_kpis
from eval import report
from eval.registry import ROOT, holds, look_up, measured, saved

REGISTRY = load_kpis()
SMART = {n: k for n, k in REGISTRY.kpis.items() if k.group == "smart"}
MAY_BE_MISSING = {"devices/*/*: WRONG", "devices/*/good network: no *"}         # eval/network.py writes a key only when it happened


@pytest.mark.parametrize("name", [n for n, k in SMART.items() if k.result])
def test_each_result_exists_and_is_used(name):
    k = SMART[name]
    used = k.result.shown + k.before + " ".join(f"{{{r.split()[0]}" for r in k.result.met)
    for short, path in k.result.values.items():
        look_up(saved(k.result.file), path)
        assert f"{{{short}" in used, f"{short} is read and never shown"
        if "*" in path and path not in MAY_BE_MISSING:
            assert look_up(saved(k.result.file), path) > 0 or path.endswith("do_not_read")
    value, before = measured(k)
    assert value.shown and before and (value.met is None) == (not k.result.met)
    assert ("No goal" in k.target) == (not k.result.met)


def test_a_wrong_value_in_the_network_test_would_be_seen(monkeypatch):
    """Nothing wrong happened, so the file has no such entry. Written in small letters, the KPI would have said 0 for ever."""
    assert 'kind = "WRONG"' in (ROOT / "eval/network.py").read_text(encoding="utf-8")
    bad = json.loads(json.dumps(saved("network")))
    bad["devices"]["modbus"] |= {"lost: WRONG": 2, "good network: no value": 1}
    monkeypatch.setattr("eval.registry.saved", lambda file: bad)
    for name, shown in (("network_wrong", "2 of"), ("network_complete", "1 lost")):
        value, _ = measured(SMART[name])
        assert value.met is False and shown in value.shown


def test_the_goals_agree_with_what_the_tests_themselves_said():
    met = {n: measured(k)[0].met for n, k in SMART.items()}
    camera, sound, ahead = saved("camera")["met"], saved("sound")["met"], list(saved("ahead")["goals"].values())
    assert [met[n] for n in ("camera_change", "camera_false", "camera_blind", "camera_people", "camera_names")] == [
        camera[n] for n in ("change_found", "false_change", "camera_harm_found", "kept_with_person", "name_right")]
    assert [met[n] for n in ("sound_broken", "sound_false", "sound_voices", "sound_neighbour", "sound_time")] == list(sound.values())
    assert [met[n] for n in ("ahead_cost_usual", "ahead_cost_auto", "ahead_comfort", "ahead_peak", "ahead_allowed", "ahead_time")] == ahead
    assert not any(met[n] for n in ("air_simulated", "air_real", "wear_false", "words_forged", "words_kept", "manual_first", "plan_pictures", "needless_orders"))


def test_the_limits_are_those_the_tests_were_run_with():
    limit = lambda name, i=0: float(SMART[name].result.met[i].split()[-1])                        # noqa: E731
    g = {f: saved(f)["goals"] for f in ("voice", "manuals", "plans", "words", "sound", "camera")}
    assert (limit("voice_near"), limit("voice_own"), limit("voice_false_emergency")) == (
        g["voice"]["wrong_words_near"], g["voice"]["own_questions_as_if_typed_quiet"], g["voice"]["wrongly_taken_for_an_emergency"])
    assert (limit("manual_first"), limit("manual_three"), limit("manual_refuses"), limit("manual_refuses", 1)) == (
        g["manuals"]["first_page"], g["manuals"]["three_pages"], g["manuals"]["other_manual_refused"], g["manuals"]["own_answered"])
    assert (limit("plan_rooms"), limit("plan_equipment"), limit("plan_pictures")) == tuple(g["plans"].values())
    assert (limit("words_kept"), limit("words_strongest"), limit("words_format"), limit("words_time")) == (
        g["words"]["by_model"], g["words"]["strongest_said"], g["words"]["first_try"], g["words"]["median_s"])
    assert limit("sound_false") == g["sound"]["false_change"] and limit("camera_names") == g["camera"]["name_right"]


def test_the_pages_fit_the_saved_results():
    run = EvalRun.model_validate(saved("kpi"))
    for name, text in report.pages(run, (ROOT / "README.md").read_text(encoding="utf-8")).items():
        assert (ROOT / name).read_text(encoding="utf-8") == text, f"{name} is out of date: python -m eval.registry"


def test_the_counts_in_the_plan_are_right():
    _, count, good, goals = report.smart(REGISTRY)
    text = (ROOT / "UPGRADE.md").read_text(encoding="utf-8")
    assert f"{count} KPIs in {len(REGISTRY.areas)} parts" in text and f"**{good} of these goals are met.**".replace("**", "", 1) in text
    assert f"{goals} had a goal and a result" in text and f"**Not met, {goals - good} goals:**" in text
    assert f"{sum(k.result is None for k in SMART.values())} have no result at all" in text


def test_every_wish_of_the_brief_is_answered_or_named_as_a_gap():
    assert len(REGISTRY.asked) == 16
    for key in REGISTRY.asked:
        assert any(key in k.asks for k in REGISTRY.kpis.values()), key


def test_looking_up_and_judging():
    data = {"a": {"x": 2, "y": 4}, "b": {"x": 3}}
    assert look_up(data, "*/x") == 5 and look_up(data, "-a/y") == -4 and look_up(data, "a/x ÷ a/y") == 0.5 and look_up({"l": [5, 6]}, "l/1") == 6
    with pytest.raises(KeyError):
        look_up(data, "a/z")
    with pytest.raises(ValueError):
        look_up({"a": "text"}, "a")
    assert holds("a >= 0.9", {"a": 0.9}) and not holds("a == 0", {"a": 1}) and holds("a <= -0.1", {"a": -0.2})


def test_a_kpi_needs_a_result_or_a_reason():
    good = {"name": "x", "group": "smart", "question": "x?", "how": "x", "target": "1", "area": "open", "before": "None", "asks": ["uptime"]}
    assert KpiDefinition(**good, why_not="No building")
    with pytest.raises(ValueError, match="why there is none"):
        KpiDefinition(**good)
    with pytest.raises(ValueError, match="try_it"):
        KpiDefinition(name="x", group="added", question="x?", how="x", target="1")


def test_no_result_file_is_left_out():
    files = {k.result.file for k in SMART.values() if k.result} | {"kpi", "load"}
    assert files == {p.stem for p in Path(ROOT / "results").glob("*.json")}
    assert all(json.loads(p.read_text(encoding="utf-8")) for p in Path(ROOT / "results").glob("*.json"))
