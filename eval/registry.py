"""The KPIs of the smart building phase: reads their numbers from results/, and writes KPIS.md again from saved results.

    python -m eval.registry            writes KPIS.md and the table in the README. Nothing is measured
    python -m eval.registry --check    says whether they fit the saved results

config/kpis.yaml says in which file each number stands. So no result is typed by hand, and a goal counts as met only if the saved number meets it.
"""

from __future__ import annotations

import argparse
import json
import operator
import re
import sys
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

from copilot.contracts import EvalRun, KpiDefinition, KpiValue

ROOT = Path(__file__).resolve().parents[1]
OPS = {">=": operator.ge, "<=": operator.le, "==": operator.eq}


@lru_cache
def saved(file: str) -> dict:
    return json.loads((ROOT / "results" / f"{file}.json").read_text(encoding="utf-8"))


def look_up(data, path: str) -> float:
    """`a/b` a value, `-a/b` with the other sign, `a/*/c` the sum of all that fit (0 if none does), `a/b ÷ c/d` one by the other."""
    if " ÷ " in path:
        over, under = path.split(" ÷ ")
        return look_up(data, over) / look_up(data, under)
    if path.startswith("-"):
        return -look_up(data, path[1:])
    found = [data]
    for part in path.split("/"):
        if "*" in part:
            found = [v for x in found if isinstance(x, dict) for k, v in x.items() if fnmatchcase(k, part)]
        else:
            found = [x[int(part)] if isinstance(x, list) else x[part] for x in found]
    if "*" not in path:
        (only,) = found
        found = only
    else:
        found = sum(found)
    if isinstance(found, bool) or not isinstance(found, (int, float)):
        raise ValueError(f"{path} is not a number")
    return found


def holds(rule: str, values: dict[str, float]) -> bool:
    name, op, limit = re.fullmatch(r"(\w+) (>=|<=|==) (-?[\d.]+)", rule).groups()
    return bool(OPS[op](values[name], float(limit)))


def measured(k: KpiDefinition) -> tuple[KpiValue, str]:
    """(result, what was possible before), both ready to read."""
    if k.result is None:
        return KpiValue(shown=None, why_not=k.why_not), k.before
    values = {name: look_up(saved(k.result.file), path) for name, path in k.result.values.items()}
    met = all(holds(rule, values) for rule in k.result.met) if k.result.met else None
    return KpiValue(shown=k.result.shown.format(**values), met=met, detail=values), k.before.format(**values)


def main() -> int:
    from . import report
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    run = EvalRun.model_validate(saved("kpi"))
    new = report.pages(run, (ROOT / "README.md").read_text(encoding="utf-8"))
    if ap.parse_args().check:
        old = [name for name, text in new.items() if (ROOT / name).read_text(encoding="utf-8") != text]
        print("Out of date: " + ", ".join(old) if old else "Up to date")
        return bool(old)
    for name, text in new.items():
        (ROOT / name).write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
