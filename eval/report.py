"""Writes a saved run into results/: the numbers for the web page, a report, and the table in the README."""

from __future__ import annotations

from pathlib import Path

from copilot.contracts import EvalRun
from copilot.policy import load_kpis

from .registry import measured

MARK = {True: "Met", False: "**Not met**", None: ""}
START, END = "<!-- KPI:START -->", "<!-- KPI:END -->"
GROUPS = {"required": "Asked for in the problem statement", "proposal": "Promised in our proposal", "system": "The whole system",
          "review": "Added in our design review", "added": "Added after research"}


def basis(run: EvalRun) -> str:
    sensors = "real sensors" if run.origin == "live" else "prototype in the On-screen demo mode"
    model = "no language model" if run.provider == "template" else f"real answers of {'our own fine-tuned model' if run.provider == 'own' else run.model}"
    return f"{run.created_utc[:10]}, {sensors}, {model}"


def short(run: EvalRun) -> str:
    """The table in the README: every KPI in one line."""
    kpis, out = load_kpis().kpis, ["| KPI | Measured | Goal met |", "|---|---|---|"]
    for group, title in GROUPS.items():
        out.append(f"| **{title}** | | |")
        for name, k in kpis.items():
            if k.group == group:
                v = run.kpis.get(name)
                out.append(f"| {k.name} | {v.shown if v and v.shown else 'Not measured'} | {({True: '✅', False: '❌', None: 'No goal' if k.target.startswith('Report') else 'Partly'})[v.met if v else None]} |")
    return "\n".join(out)


def smart(registry) -> tuple[list[str], int, int, int]:
    """(the part about the smart building phase, KPIs, goals met, goals that were set and measured)"""
    out, all_met, count = [], [], 0
    for key, area in registry.areas.items():
        some = [(k, *measured(k)) for k in registry.kpis.values() if k.area == key]
        count += len(some)
        met = [v.met for _, v, _ in some if v.met is not None]
        all_met += met
        out += [f"### {area.name}", "", area.basis + (f" **{met.count(True)} of {len(met)} goals met.**" if met else ""), ""]
        if area.try_it:
            out += [f"- **See it yourself:** {area.try_it}", f"- **Measure it again:** `{area.command}`", ""]
        out += ["| KPI | How it is measured | Before | Goal | Result |", "|---|---|---|---|---|"]
        for k, v, before in some:
            result = f"**{v.shown}**" if v.shown else f"Not measured. {v.why_not}"
            text = ". ".join(x for x in (result, k.note, MARK[v.met]) if x)
            out.append(f"| **{k.name}.** {k.question} | {k.how} | {before} | {k.target} | {text} |")
        out.append("")
    return out, count, all_met.count(True), len(all_met)


def wishes(registry, run: EvalRun) -> list[str]:
    """Which KPIs answer each wish of the brief, and what stays open."""
    out = ["| The brief asks for | Our KPIs, with the goal | What they do not cover |", "|---|---|---|"]
    for key, wish in registry.asked.items():
        names = []
        for name, k in registry.kpis.items():
            if key in k.asks:
                v = measured(k)[0] if k.group == "smart" else run.kpis.get(name)
                names.append(f"{k.name} ({ {True: 'met', False: 'not met', None: 'no goal'}[v.met] if v and v.shown else 'not measured'})".replace("( ", "("))
        out.append(f"| {wish.text} | {'<br>'.join(names)} | {wish.gap} |")
    return out


def pages(run: EvalRun, readme: str) -> dict[str, str]:
    """KPIS.md and the README, from a saved run and the other files in results/."""
    registry = load_kpis()
    kpis, out = {n: k for n, k in registry.kpis.items() if k.group != "smart"}, []
    met = [v.met for v in run.kpis.values() if v.met is not None]
    part, count, good, goals = smart(registry)
    for group, title in GROUPS.items():
        out += [f"## {title}", ""]
        for name, k in kpis.items():
            if k.group != group:
                continue
            v = run.kpis.get(name)
            shown = v.shown if v and v.shown else "Not measured"
            out += [f"### {k.name}", "", f"*{k.question}*", "", f"- **Measured:** {shown}", f"- **Goal:** {k.target}{f'. **{MARK[v.met].strip(chr(42))}.**' if v and v.met is not None else ''}",
                    f"- **See it yourself:** {k.try_it}", f"- **How it is measured:** {k.how}"
                    + (f" Source: [{k.source.name}]({k.source.url})." if k.source else ""), ""]
    caveats = "\n".join(f"- {c}" for c in run.caveats)
    guide = (
        f"# Our KPIs: what we measured, and how to explore it\n\n**{len(kpis)} KPIs about the copilot. {met.count(True)} of {len(met)} goals met.** Measured: {basis(run)}, {run.sessions} sessions.\n\n"
        f"**{count} more about the [smart building phase](#the-smart-building-phase). {good} of {goals} goals met.** Each part was measured on other data, and says on which.\n\n"
        "Almost everything under **See it yourself** works in the [online demo](https://avexa-copilot.onrender.com). Three need a laptop, and say so. The smart building phase needs a laptop too.\n\n"
        f"**Before you read the numbers**\n\n{caveats}\n\n" + "\n".join(out)
        + "\n" + (Path(__file__).parent / "models.md").read_text(encoding="utf-8")
        + "\n## The smart building phase\n\nPrototype: these were measured on public data, recordings and virtual homes, and each part says on which. The goals were set before the test, "
        "the test data was opened once, and goals that we missed stay as they are. [UPGRADE.md](UPGRADE.md) has the limits of each part.\n\n" + "\n".join(part)
        + "\n## What the brief of that phase asks for\n\nA KPI can answer more than one wish, so it can stand here more than once.\n\n" + "\n".join(wishes(registry, run)) + "\n"
        + "\n## Measure it again\n\n```powershell\npython -m eval.run --provider own --ours-only --publish\npython -m eval.load 3 10 25\npython -m eval.registry\n```\n\n"
        "This file and the table in the README are written by the first and the last command. Do not edit them by hand. The last one measures nothing: it only reads [results/](results/). "
        "[results/kpi.json](results/kpi.json) has every number behind the first 25, with 95% intervals and the result for each kind of sensor fault.\n")
    if START in readme:
        before, after = readme.split(START)[0], readme.split(END)[1]
        readme = (f"{before}{START}\n**{met.count(True)} of {len(met)} goals met.** Measured: {basis(run)}.\n\n{short(run)}\n\n"
                  f"**{count} more KPIs about the smart building phase, {good} of {goals} goals met:** [KPIS.md](KPIS.md#the-smart-building-phase).\n{END}{after}")
    return {"KPIS.md": guide, "README.md": readme}


def publish(run: EvalRun, folder: str | Path = "results") -> None:
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    (folder / "kpi.json").write_text(run.model_dump_json(indent=1), encoding="utf-8", newline="\n")
    for name, text in pages(run, Path("README.md").read_text(encoding="utf-8")).items():
        Path(name).write_text(text, encoding="utf-8", newline="\n")
