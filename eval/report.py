"""Writes a saved run into results/: the numbers for the web page, a report, and the table in the README."""

from __future__ import annotations

from pathlib import Path

from copilot.contracts import EvalRun
from copilot.policy import load_kpis

MARK = {True: "Met", False: "**Not met**", None: ""}
START, END = "<!-- KPI:START -->", "<!-- KPI:END -->"
GROUPS = {"required": "Asked for in the problem statement", "proposal": "Promised in our proposal", "system": "The whole system",
          "review": "Added in our design review", "added": "Added after research"}


def basis(run: EvalRun) -> str:
    sensors = "real sensors" if run.origin == "live" else "simulated sensors"
    model = "no language model" if run.provider == "template" else f"real answers of {'our own fine-tuned model' if run.provider == 'own' else run.model}"
    return f"{run.created_utc[:10]}, {sensors}, {model}"


def short(run: EvalRun) -> str:
    """The table in the README: every KPI in one line."""
    kpis, out = load_kpis(), ["| KPI | Measured | Goal met |", "|---|---|---|"]
    for group, title in GROUPS.items():
        out.append(f"| **{title}** | | |")
        for name, k in kpis.items():
            if k.group == group:
                v = run.kpis.get(name)
                out.append(f"| {k.name} | {v.shown if v and v.shown else 'Not measured'} | {({True: '✅', False: '❌', None: 'No goal' if k.target.startswith('Report') else 'Partly'})[v.met if v else None]} |")
    return "\n".join(out)


def publish(run: EvalRun, folder: str | Path = "results", readme: str | Path = "README.md", guide: str | Path = "KPIS.md") -> None:
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    (folder / "kpi.json").write_text(run.model_dump_json(indent=1), encoding="utf-8", newline="\n")
    kpis, out = load_kpis(), []
    met = [v.met for v in run.kpis.values() if v.met is not None]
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
    Path(guide).write_text(
        f"# Our KPIs: what we measured, and how to explore it\n\n**{len(kpis)} KPIs. {met.count(True)} of {len(met)} goals met.** Measured: {basis(run)}, {run.sessions} sessions.\n\n"
        "Almost everything under **See it yourself** works in the [online demo](https://avexa-copilot.onrender.com). Three need a laptop, and say so. The same numbers are on its dashboard, under **Engineer**, **KPIs**.\n\n"
        f"**Before you read the numbers**\n\n{caveats}\n\n" + "\n".join(out)
        + "\n" + (Path(__file__).parent / "models.md").read_text(encoding="utf-8")
        + "\n## Measure it again\n\n```powershell\npython -m eval.run --provider own --ours-only --publish\npython -m eval.load 3 10 25\n```\n\n"
        "This file and the table in the README are written by the first command. Do not edit them by hand. [results/kpi.json](results/kpi.json) has every number behind them, "
        "with 95% intervals and the result for each kind of sensor fault.\n", encoding="utf-8", newline="\n")
    text = Path(readme).read_text(encoding="utf-8")
    if START in text:
        before, after = text.split(START)[0], text.split(END)[1]
        Path(readme).write_text(f"{before}{START}\n**{met.count(True)} of {len(met)} goals met.** Measured: {basis(run)}.\n\n{short(run)}\n{END}{after}",
                                encoding="utf-8", newline="\n")
