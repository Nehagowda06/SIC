"""Answers rated by people: 0, 1 or 2 points each (KPI "contextual relevance").

    python -m eval.rating collect http://127.0.0.1:8000/tenant/flat-101    ask the 20 questions once, in the running app
    python -m eval.rating sheets                                           one Excel file for each person
    python -m eval.rating count                                            read them, and write results/ratings.json

The questions are those of questions.yaml, written before any model answered. Each is asked once and nothing is
picked, so an answer that failed is in the sheet too. Needs openpyxl, which is never installed with the product.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from datetime import date
from pathlib import Path

import yaml

DIR = Path("data/rating")
PEOPLE = 2
FIRST = 5                # the row of the first question
COLUMNS = ("No.", "Question from the person at home", "Answer on the screen", "Your points (0, 1 or 2)", "Why? (optional)")
GUIDE = [
    ("What is this?", "Our app answers questions about a home. Please judge 20 of its answers. It takes about 10 minutes."),
    ("What to do", "Open the sheet \"Rate\". Read each question and its answer. Put 0, 1 or 2 into the yellow cell beside it."),
    ("2 points", "It answers the question. Nothing important is missing, and nothing in it is beside the point."),
    ("1 point", "It answers only a part, or much of it has nothing to do with the question."),
    ("0 points", "It does not answer the question, or it would mislead you."),
    ("If the home cannot know it", "Some things are not measured in this home. Then judge how clearly the answer says so, and if what it adds helps."),
    ("Please do it alone", "Do not talk about the points with the other person before both are done. There are no right or wrong points."),
    ("An example", "Question: \"How cold is the office?\"  Answer: \"The office humidity is 45%.\"  Points: 0. Why: it gives the humidity, not the temperature."),
    ("What the home has", "A living room, a bedroom, a kitchen and a bathroom. Each has a sensor for temperature and humidity. The living room "
                          "also has a gas sensor that notices gas or smoke, but not which gas. Nothing else is measured."),
    ("What the person likes", "22 to 26 °C and 40 to 60 % humidity. There is an air conditioner and a fan in the living room, a heat pump in the bedroom and an exhaust fan in the bathroom."),
    ("When you are done", "Save the file under the same name and send it back."),
]


def ask(base: str, question: str) -> dict:
    def call(path: str, data: dict | None = None):
        r = urllib.request.Request(f"{base.rstrip('/')}/api/home{path}", headers={"content-type": "application/json"},
                                   data=None if data is None else json.dumps(data).encode())
        with urllib.request.urlopen(r, timeout=60) as reply:
            return json.load(reply)

    ask_id = call("/ask", {"question": question})
    ask_id = ask_id["ask_id"] if isinstance(ask_id, dict) else ask_id
    while (answer := call(f"/ask/{ask_id}"))["pending"]:
        time.sleep(0.3)
    return answer


def shown(answer: dict) -> str:
    """What the screen of the home says, as plain lines."""
    lines = [answer["urgent"]] if answer["urgent"] else []
    lines += [n if isinstance(n, str) else n["text"] for n in answer["notices"]]
    for c in answer["claims"]:
        small = [x for x in (c["note"], *c["caveats"]) if x]
        lines.append("• " + c["text"] + (f" ({' '.join(small)})" if small else ""))
    lines += [f"{o['ask']} [button: Yes]" for o in answer["offers"]]
    return "\n".join(lines)


def collect(base: str) -> None:
    with urllib.request.urlopen(f"{base.rstrip('/')}/api/health", timeout=60) as reply:
        model = json.load(reply)["provider"]
    answers = []
    for q in yaml.safe_load(Path("eval/questions.yaml").read_text(encoding="utf-8")):
        a = ask(base, q["ask"])
        answers.append({"id": q["id"], "question": q["ask"], "by_model": not a["standard_answer"], "shown": shown(a), "raw": a})
        print(q["id"], "model" if not a["standard_answer"] else "BUILT-IN", "urgent" if a["urgent"] else "")
        time.sleep(7)            # the free limit of the online model
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "answers.json").write_text(json.dumps({"date": date.today().isoformat(), "model": model, "answers": answers},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")


def sheets() -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation

    answers = json.loads((DIR / "answers.json").read_text(encoding="utf-8"))["answers"]
    font, bold = Font(name="Arial", size=11), Font(name="Arial", size=11, bold=True)
    wrap = Alignment(wrap_text=True, vertical="top")
    line = Border(*[Side(style="thin", color="BFBFBF")] * 4)
    last = FIRST + len(answers) - 1
    for person in range(1, PEOPLE + 1):
        path = DIR / f"rating-person-{person}.xlsx"
        if path.exists():
            raise SystemExit(f"{path} is already there, maybe with points in it. Move it away first.")
        book = Workbook()
        guide = book.active
        guide.title = "Read me first"
        guide.column_dimensions["A"].width, guide.column_dimensions["B"].width = 28, 95
        for n, (name, text) in enumerate(GUIDE, 1):
            guide.cell(n, 1, name).font = bold
            guide.cell(n, 2, text).font = font
            guide.cell(n, 1).alignment = guide.cell(n, 2).alignment = wrap
            guide.row_dimensions[n].height = 17 * (1 + len(text) // 92) + 6
        rate = book.create_sheet("Rate")
        for letter, width in zip("ABCDE", (6, 38, 85, 16, 42)):
            rate.column_dimensions[letter].width = width
        rate["A1"], rate["A2"] = "Rate the answers", "Put 0, 1 or 2 into each yellow cell. 2 = answers it, 1 = partly, 0 = not, or misleading."
        rate["A1"].font, rate["A2"].font = Font(name="Arial", size=14, bold=True), font
        rate["C3"] = f'=IF(COUNT(D{FIRST}:D{last})={len(answers)},"All done. Thank you!",{len(answers)}-COUNT(D{FIRST}:D{last})&" still to do")'
        rate["C3"].font = bold
        for n, name in enumerate(COLUMNS, 1):
            c = rate.cell(FIRST - 1, n, name)
            c.font, c.alignment, c.border, c.fill = bold, wrap, line, PatternFill("solid", fgColor="D9E2EC")
        for n, a in enumerate(answers):
            row = FIRST + n
            for col, value in enumerate((n + 1, a["question"], a["shown"], None, None), 1):
                c = rate.cell(row, col, value)
                c.font, c.alignment, c.border = font, wrap, line
            rate.cell(row, 4).fill = PatternFill("solid", fgColor="FFFF00")
            rate.cell(row, 4).alignment = Alignment(horizontal="center", vertical="center")
            rate.row_dimensions[row].height = max(32, 15.5 * sum(1 + len(s) // 84 for s in a["shown"].split("\n")) + 6)
        allowed = DataValidation(type="list", formula1='"0,1,2"', allow_blank=True, showErrorMessage=True,
                                 errorTitle="Points", error="Please put 0, 1 or 2.")
        rate.add_data_validation(allowed)
        allowed.add(f"D{FIRST}:D{last}")
        rate.freeze_panes = f"A{FIRST}"
        for s in (guide, rate):
            s.page_setup.orientation, s.page_setup.fitToWidth, s.page_setup.fitToHeight = "landscape", 1, 0
            s.sheet_properties.pageSetUpPr.fitToPage = True
        book.save(path)
        print(path)


def read(path: Path, answers: list[dict]) -> list[int]:
    from openpyxl import load_workbook

    rate = load_workbook(path, data_only=True)["Rate"]
    points = []
    for n, a in enumerate(answers):
        row = FIRST + n
        if rate.cell(row, 2).value != a["question"] or rate.cell(row, 3).value != a["shown"]:
            raise SystemExit(f"{path}, row {row}: the question or the answer was changed, so these points cannot be counted")
        value = rate.cell(row, 4).value
        if str(value).strip() not in ("0", "1", "2"):
            raise SystemExit(f"{path}, row {row}: {value!r} is not 0, 1 or 2")
        points.append(int(value))
    return points


def summary(points: list[list[int]], answers: list[dict]) -> dict:
    every = [p for person in points for p in person]
    pairs = list(zip(*points))
    return {"people": len(points), "answers": len(answers), "answers_by_model": sum(a["by_model"] for a in answers),
            "mean": round(sum(every) / len(every), 2), "mean_of_each_person": [round(sum(p) / len(p), 2) for p in points],
            "same_points": round(sum(len(set(p)) == 1 for p in pairs) / len(pairs), 3),
            "share_of_2": round(every.count(2) / len(every), 3), "share_of_0": round(every.count(0) / len(every), 3),
            "goal_mean": 1.5, "lowest": [a["id"] for _, a in sorted(zip(map(sum, pairs), answers), key=lambda x: x[0])[:3]]}


def count() -> None:
    saved = json.loads((DIR / "answers.json").read_text(encoding="utf-8"))
    points = [read(DIR / f"rating-person-{n}.xlsx", saved["answers"]) for n in range(1, PEOPLE + 1)]
    result = {"answers_from": saved["date"], "model": saved["model"], "sensors": "simulated", **summary(points, saved["answers"])}
    Path("results/ratings.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["collect", "sheets", "count"])
    ap.add_argument("address", nargs="?", default="http://127.0.0.1:8000/tenant/flat-101")
    args = ap.parse_args()
    collect(args.address) if args.what == "collect" else sheets() if args.what == "sheets" else count()
