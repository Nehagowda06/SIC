"""The sheets for people who rate answers, and the counting of their points."""

import json

import pytest

from eval import rating

pytest.importorskip("openpyxl")
ANSWERS = [{"id": f"q{n}", "question": f"Question {n}?", "by_model": n != 2, "shown": f"• Line one of {n}.\n• Line two."} for n in range(4)]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(rating, "DIR", tmp_path)
    (tmp_path / "answers.json").write_text(json.dumps({"date": "2027-01-02", "model": "m", "answers": ANSWERS}), encoding="utf-8")
    rating.sheets()
    return tmp_path


def fill(path, points, **change):
    from openpyxl import load_workbook
    book = load_workbook(path)
    for n, p in enumerate(points):
        book["Rate"].cell(rating.FIRST + n, 4).value = p
    for cell, value in change.items():
        book["Rate"][cell] = value
    book.save(path)


def test_points_are_read_and_counted(folder):
    fill(folder / "rating-person-1.xlsx", [2, 2, 1, 0])
    fill(folder / "rating-person-2.xlsx", [2, 1, 1, "2"])        # typed as text in another program
    points = [rating.read(folder / f"rating-person-{n}.xlsx", ANSWERS) for n in (1, 2)]
    assert points == [[2, 2, 1, 0], [2, 1, 1, 2]]
    s = rating.summary(points, ANSWERS)
    assert (s["mean"], s["mean_of_each_person"], s["same_points"], s["answers_by_model"]) == (1.38, [1.25, 1.5], 0.5, 3)


@pytest.mark.parametrize("points, change", [([2, 2, None, 0], {}), ([2, 2, 3, 0], {}), ([2, 2, 1.5, 0], {}), ([2, 2, 1, 0], {"C5": "nicer"})])
def test_a_missing_or_odd_point_or_a_changed_answer_is_refused(folder, points, change):
    fill(folder / "rating-person-1.xlsx", points, **change)
    with pytest.raises(SystemExit):
        rating.read(folder / "rating-person-1.xlsx", ANSWERS)


def test_sheets_with_points_are_never_overwritten(folder):
    with pytest.raises(SystemExit, match="already there"):
        rating.sheets()
