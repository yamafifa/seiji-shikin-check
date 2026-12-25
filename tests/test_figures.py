"""数字1つの形（figures）と、出来た data/figures.tsv の中身。団体の名前は作り物。"""

import csv
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from seiji_shikin.figures import (
    ITEMS,
    Checked,
    Figure,
    FigureError,
    Method,
    State,
    Status,
    Value,
    load_figures,
    parse_value,
    save_figures,
)
from seiji_shikin.reading import Form

PDF = "R7/みほん党/報告書.pdf"
GOOD = Figure(
    "R7",
    "みほん党",
    Form.SUMMARY,
    "収入総額",
    100,
    PDF,
    2,
    Method.TALK,
    Status.UNCONFIRMED,
    Checked.MATCH,
    "a1",
)


def test_figures_come_back_as_saved(tmp_path: Path) -> None:
    figures = [
        GOOD,
        replace(GOOD, item="支出総額", value=0),
        replace(GOOD, item="寄附小計", more=(3, 5)),
        replace(GOOD, item="党費・会費", value=State.BLANK, previous=(5, State.STATED_UNKNOWN)),
        replace(GOOD, item="あっせん", value=State.UNREADABLE),
        replace(GOOD, form=Form.EXPENSE, item="合計", value=State.NO_PAGE),
    ]
    save_figures(figures, tmp_path / "f.tsv")
    assert load_figures(tmp_path / "f.tsv") == figures


def test_zero_and_the_reasons_for_no_number_are_all_different() -> None:
    texts = ["0", *State]
    assert len({parse_value(t) for t in texts}) == 7
    assert parse_value("0") == 0


@pytest.mark.parametrize("text", ["", "-1", "1,000", "007", "１２", "1.5", "山田", "0円"])
def test_only_numbers_and_fixed_words_are_values(text: str) -> None:
    with pytest.raises(ValueError):
        parse_value(text)


@pytest.mark.parametrize(
    "change",
    [
        {"item": "員数"},
        {"item": "山田太郎"},
        {"form": Form.EXPENSE},  # 様式に無い項目
        {"pdf": ""},
        {"pdf": "R6/みほん党/報告書.pdf"},
        {"pdf": "R7/ほかの党/報告書.pdf"},
        {"page": 0},
        {"more": (3, 0)},
        {"value": -1},
        {"previous": (-1,)},
    ],
)
def test_a_figure_without_a_source_or_a_known_item_cannot_be_made(
    change: dict[str, object],
) -> None:
    with pytest.raises(FigureError):
        replace(GOOD, **change)  # type: ignore[arg-type]


def test_the_same_item_twice_is_not_saved(tmp_path: Path) -> None:
    path = tmp_path / "f.tsv"
    with pytest.raises(FigureError, match="どちらか決まらない"):
        save_figures([GOOD, replace(GOOD, value=200, page=3)], path)
    assert not path.exists()


@pytest.mark.parametrize("column", ["pdf", "page", "method", "status", "checked", "value"])
def test_an_empty_cell_is_not_loaded(tmp_path: Path, column: str) -> None:
    path = tmp_path / "f.tsv"
    save_figures([GOOD], path)
    rows = list(csv.DictReader(path.open(encoding="utf-8"), delimiter="\t"))
    rows[0][column] = ""
    lines = ["\t".join(rows[0]), "\t".join(rows[0].values())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(FigureError):
        load_figures(path)


def test_a_row_with_too_many_cells_or_an_extra_column_is_not_loaded(tmp_path: Path) -> None:
    path = tmp_path / "f.tsv"
    save_figures([GOOD], path)
    good = path.read_text(encoding="utf-8")
    path.write_text(good.rstrip("\n") + "\tおまけ\n", encoding="utf-8")
    with pytest.raises(FigureError):
        load_figures(path)
    path.write_text(good.replace("previous", "memo"), encoding="utf-8")
    with pytest.raises(FigureError):
        load_figures(path)


# ここから下は、本物の data/figures.tsv


@pytest.fixture(scope="module")
def real() -> dict[tuple[str, str, Form, str], Value]:
    return {f.key: f.value for f in load_figures()}


def test_every_group_and_year_has_every_item(real: dict[tuple[str, str, Form, str], Value]) -> None:
    groups = {(year, org) for year, org, _, _ in real}
    items = [(form, item) for form, names in ITEMS.items() for item in names]
    assert len(groups) == 43
    assert set(real) == {(*group, *item) for group in groups for item in items}


def test_no_figure_breaks_a_formula() -> None:
    assert [f.key for f in load_figures() if f.checked is Checked.MISMATCH] == []


def test_expenses_are_the_same_on_both_forms(
    real: dict[tuple[str, str, Form, str], Value],
) -> None:
    compared = 0
    for (year, org, form, item), value in real.items():
        if (form, item) == (Form.SUMMARY, "支出総額"):
            assert real[year, org, Form.EXPENSE, "合計"] == value, (year, org)
            compared += type(value) is int  # 「不明」どうしは、比べたことにしない
    assert compared == 41


def test_money_carried_over_is_the_same_in_the_next_year(
    real: dict[tuple[str, str, Form, str], Value],
) -> None:
    compared = 0
    for (year, org, form, item), value in real.items():
        before = f"R{int(year[1:]) - 1}", org, Form.SUMMARY, "翌年への繰越額"
        if item == "前年からの繰越額" and before in real:
            assert real[before] == value, (year, org, form)
            compared += type(value) is int
    assert compared == 26


def test_donations_are_the_same_as_the_ones_read_for_the_donors(
    real: dict[tuple[str, str, Form, str], Value],
) -> None:
    names = {
        "個人": "個人からの寄附",
        "会社・団体": "法人その他の団体からの寄附",
        "政治団体": "政治団体からの寄附",
        "小計": "寄附小計",
    }
    with Path("data/donor_totals.tsv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    assert len(rows) == 15
    for row in rows:
        for column, item in names.items():
            value = real[row["年"], row["団体"], Form.SUMMARY, item]
            assert value == int(row[column]), (row["団体"], item)


@pytest.mark.parametrize("name", ["value", "previous", "method", "status", "checked"])
@pytest.mark.parametrize("bad", ["", "みほん太郎"])
def test_free_words_and_empty_states_are_refused(name: str, bad: str) -> None:
    good = load_figures()[0]
    change: dict[str, Any] = {name: (bad,) if name == "previous" else bad}
    with pytest.raises(FigureError):
        replace(good, **change)
