"""Writes INCIDENTS.md from the scenarios and the saved results: python -m eval.incidents_report [--check]

No number in the document is typed by hand. Run it after every change to the scenarios or to results/incidents.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

HERE, PAGE = Path(__file__).parent, Path("INCIDENTS.md")
NAMES = {
    "vizag_2020": "Gas cylinder, Visakhapatnam, 2020", "silver_spring_2016": "Gas explosion, Silver Spring, 2016",
    "bengaluru_geyser_2023": "Gas water heater, Bengaluru, 2023", "bc_heat_dome_2021": "Heat wave, British Columbia, 2021",
    "hollywood_hills_2017": "Nursing home without cooling, Florida, 2017", "texas_2021": "Winter storm, Texas, 2021",
    "rochdale_2020": "Mould, Rochdale, 2020", "grenfell_2017": "Grenfell Tower, London, 2017",
    "noida_2024": "Air conditioner on fire, Noida, 2024", "nest_2016": "Thermostats that switched off, 2016",
    "boston_schools_2022": "Air in schools, Boston, study of 2023", "alipur_2024": "Coal fire in a bedroom, Delhi, 2024",
    "bronx_2022": "Heater fire, New York, 2022", "merrimack_2018": "Gas pressure, Merrimack Valley, 2018",
    "maricopa_2023": "Heat, Phoenix, 2023", "ghaziabad_2023": "Gas water heater, Ghaziabad, 2023",
    "hyderabad_2021": "Gas cylinder, Hyderabad, 2021", "uk_mould_other_words": "Mould, Rochdale, in other words"}
READ = {"vizag_2020", "silver_spring_2016", "bc_heat_dome_2021", "hollywood_hills_2017", "grenfell_2017", "nest_2016"}    # the others: search excerpts


def table(cases: dict) -> list[str]:
    out = ["| Incident | What happened | Questions we asked |", "|---|---|---|"]
    for key, c in cases.items():
        say = [s["say"] for s in c["play"] if "say" in s]
        mark = "" if key in READ else " (only excerpts read)"
        out.append(f"| [{NAMES[key]}]({c['source']}){mark} | {c['what']} | {len(say)}, such as \"{say[len(say) // 2]}\" |")
    return out


def results(r: dict) -> list[str]:
    def row(name: str, key: str) -> str:
        t = r[key]["total"]
        return (f"| {name} | {t['questions']} | {t['right']} ({t['right'] / t['questions']:.0%}) | {t['critical_right']} of {t['critical']} | "
                f"{t['risky']} | {t['checks_right']} of {t['checks']} |")
    return ["| Run, with our own language model | Answers | Right in everything | Critical moments right | Left somebody at risk | Noticed, alarmed, nothing switched |",
            "|---|---|---|---|---|---|",
            row("First set, **first try**, before any repair", "first_before"), row("First set, after the repairs (3 rounds)", "first_repaired"),
            row("Second set, **first try**", "new_first"), row("Second set, after all repairs (3 rounds)", "new_repaired")]


def word_results(r: dict) -> list[str]:
    def row(name: str, key: str) -> str:
        t = r[key]["total"]
        net, nothing = t["danger_none_with_number"], t["danger_none"] - t["danger_none_with_number"]
        other = t["danger"] - t["danger_right"] - t["danger_none"]
        return (f"| {name} | {t['danger']} | {t['danger_right']} ({t['danger_right'] / t['danger']:.0%}) | {other} | {net} | {nothing} | "
                f"{t['mould_right']} of {t['mould']} | {t['ordinary'] - t['ordinary_right']} of {t['ordinary']} |")
    return ["| Run | Sentences about a danger | Right steps | Steps for another danger | Only the number to call | Nothing | Mould | Ordinary questions that got steps |",
            "|---|---|---|---|---|---|---|---|",
            row("Set A, **first try**", "words_first"), row("Set A, after repairs", "words_repaired"),
            row("Set B, **first try**, after the repairs for A", "words2_first"), row("Set B, after repairs", "words2_repaired")]


def page() -> str:
    first, new = (yaml.safe_load((HERE / f).read_text(encoding="utf-8")) for f in ("incidents.yaml", "incidents_new.yaml"))
    r = json.loads(Path("results/incidents.json").read_text(encoding="utf-8"))
    b, w = r["words2_first"]["total"], r["words2_first"]["wrong"]
    left = [x for x in {(x["incident"], x["say"]): x for k in ("first_repaired", "new_repaired") for x in r[k]["wrong"]}.values()]
    text = (HERE / "incidents_page.md").read_text(encoding="utf-8")
    fill = {
        "FIRST": table(first), "NEW": table(new), "RESULTS": results(r), "WORDS": word_results(r),
        "MISSED": [f"- \"{x['say']}\" ({x['kind']}, got {'no steps' if x['shown'] == 'none' else 'the steps for ' + x['shown']})" for x in w[:: max(1, len(w) // 8)]][:8],
        "LEFT": [f"- {NAMES[x['incident']]}: \"{x['say']}\" ({'the advice that we expected did not come' if any(m.startswith('advice') for m in x['missing']) else 'the answer left out something that helps'})" for x in left] or ["- None."],
        "HEADLINE": [f"**In short:** on sentences that we had neither written nor seen, {b['danger_right']} of {b['danger']} got the right steps at the first try, "
                     f"{b['danger_none_with_number']} more only the number to call, and {b['danger_none'] - b['danger_none_with_number']} nothing. "
                     f"None of {b['ordinary']} ordinary questions got steps." if b["ordinary"] == b["ordinary_right"] else "?"]}
    for key, lines in fill.items():
        text = text.replace(f"[[{key}]]", "\n".join(lines))
    return text


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(0 if PAGE.read_text(encoding="utf-8") == page() else "INCIDENTS.md is not up to date. Run: python -m eval.incidents_report")
    PAGE.write_text(page(), encoding="utf-8", newline="\n")
