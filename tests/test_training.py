"""The training data: it must be what the running system sees, and never what the evaluation asks."""

import ast
import json

import pytest

from conftest import ROOT
from copilot.contracts import EvidencePack, Inventory
from copilot.gate import gate
from copilot.llm.prompt import build_request, response_schema
from training import build, check
from training.homes import Public, read_comfort, read_rooms


@pytest.fixture(scope="module")
def made(policy):
    return build.build(13, policy, Public(), ["is the {room} ok for my plants"], per_home=10, seed=3, log=lambda *_: None)


def rows(made):
    return [r for part in made[0].values() for r in part]


def test_nothing_from_the_evaluation_is_trained_on(made):
    held = [build._words(q) for q in build.held_out()]
    assert held and rows(made)
    for r in rows(made):
        if r["kind"] not in ("follow-up", "noticed"):
            assert not build.too_close(json.loads(r["prompt"])["question"], held)


def test_test_homes_are_never_trained_on(made):
    home = {part: {r["id"].split("-")[0] for r in made[0][part]} for part in made[0]}
    assert home["test"] and not home["test"] & (home["train"] | home["val"])


def test_the_prompt_is_the_one_used_in_the_running_system(made, policy):
    packs = {p["id"]: p for p in made[1]}
    for r in made[0]["test"]:
        request = build_request(EvidencePack.model_validate(packs[r["id"]]["pack"]), policy, trained=True)
        assert (request.system, request.prompt) == (r["system"], r["prompt"])


def test_every_answer_passes_the_gate_and_keeps_the_order_of_the_schema(made, policy):
    shapes = [(s["properties"]["type"]["enum"][0], list(s["properties"]))
              for s in response_schema(None, None)["properties"]["claims"]["items"]["anyOf"]]
    packs = {p["id"]: p for p in made[1]}
    for r in rows(made):
        for c in json.loads(r["answer"])["claims"]:
            assert (c["type"], list(c)) in shapes
    for r in made[0]["test"]:
        p = packs[r["id"]]
        result = gate(r["answer"], EvidencePack.model_validate(p["pack"]), Inventory.model_validate(p["inventory"]), policy)
        assert result.schema_ok and not [d for d in result.decisions if d.status == "reject" or d.added_by_gate]


def test_the_checker_can_tell_good_from_bad(made, policy):
    tests, packs = made[0]["test"], made[1]
    good = check.score(tests, packs, {r["id"]: r["answer"] for r in tests}, policy)
    bad = check.score(tests, packs, {r["id"]: '{"claims":[]}' for r in tests}, policy)
    assert good["wanted_facts_found"] == good["claims_the_gate_shows"] == 1
    assert bad["wanted_facts_found"] == 0 and check.score(tests, packs, {r["id"]: "no" for r in tests}, policy)["right_format"] == 0


def test_public_files_are_read_and_wrong_ones_refused(tmp_path):
    f = tmp_path / "rooms.csv"
    head = ",".join(f"T{n},RH_{n}" for n in range(1, 10))
    f.write_text("\n".join([head, *(",".join(["20.5,45"] * 9) for _ in range(7))]), encoding="utf-8")
    assert read_rooms(f)[0] == (20.5, 45, 20.5, 45)
    c = tmp_path / "comfort.csv"
    c.write_text("ta,rh,thermal_sensation\n30,60,3\n,60,1\n", encoding="utf-8")
    assert read_comfort(c) == [(30, 60, 3)]
    for reader in (read_rooms, read_comfort):
        c.write_text("a,b\n1,2\n", encoding="utf-8")
        with pytest.raises(ValueError):
            reader(c)


def test_the_notebook_is_whole():
    """It needs a GPU, so all we can check here is that the cells are valid Python and match the data."""
    nb = json.loads((ROOT / "training/finetune.ipynb").read_text(encoding="utf-8"))
    cells = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]
    for text in cells[1:]:                       # the first one is shell commands
        ast.parse(text)
    assert "enable_thinking=False" in "".join(cells) and 'read("train")' in "".join(cells)
