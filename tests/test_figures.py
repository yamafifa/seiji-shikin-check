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
from seiji_shikin.grants import Reader, load_reads
from seiji_shikin.reading import Form
from seiji_shikin.readings import make_figures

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


# ここから下は、本物の数字。人が直した値を当てる前の、読みだけから作る（政党交付金も）。
# 報告書の数字がもともと合っていなくて、人がそのとおりに直しても落ちず、
# 読みの食い違いは今までどおり見つかるように


@pytest.fixture(scope="module")
def plain() -> list[Figure]:
    return make_figures([], [r for r in load_reads() if r.reader is not Reader.PERSON])[0]


@pytest.fixture(scope="module")
def real(plain: list[Figure]) -> dict[tuple[str, str, Form, str], Value]:
    return {f.key: f.value for f in plain}


def test_the_saved_numbers_are_the_readings_and_what_a_person_saw(plain: list[Figure]) -> None:
    """保存してある data/figures.tsv は、今の読みと見直しの記録から作ったものと同じ。"""
    saved = load_figures()
    assert saved == make_figures()[0]
    # 借りた数字は、総括表の直しにつられて変わる
    different = [
        (f.key, f.status)
        for f, before in zip(saved, plain, strict=True)
        if f.value != before.value
        and not (f.borrowed or before.borrowed)
        # ソフトの読みでは決まらず、人が合計を入れた政党交付金
        and before.value is not State.TO_CHECK
    ]
    assert {status for _, status in different} <= {Status.FIXED}


def test_every_group_and_year_has_every_item(real: dict[tuple[str, str, Form, str], Value]) -> None:
    groups = {(year, org) for year, org, _, _ in real}
    items = [(form, item) for form, names in ITEMS.items() for item in names]
    assert len(groups) == 43
    assert set(real) == {(*group, *item) for group in groups for item in items}


def test_no_figure_breaks_a_formula(plain: list[Figure]) -> None:
    assert [f.key for f in plain if f.checked is Checked.MISMATCH] == []


def test_grants_the_software_cannot_settle_are_the_ones_we_know(plain: list[Figure]) -> None:
    """人が触っていない政党交付金の読みが変わって、公表額と合わなくなれば、ここで見つかる。"""
    assert {(f.year, f.org) for f in plain if f.value is State.TO_CHECK} == {
        *(("R5", "社会民主党"), ("R5", "立憲民主党"), ("R6", "日本保守党")),
        *(("R6", "社会民主党"), ("R6", "立憲民主党"), ("R7", "日本維新の会")),
    }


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
    # 人が確認の画面で額を直したあとは、直した額に合わせてもよい（docs/donations-rules.md）
    fixed = {f.key: f.value for f in load_figures() if f.status is Status.FIXED}
    with Path("data/donor_totals.tsv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    assert len(rows) == 15
    for row in rows:
        for column, item in names.items():
            key = row["年"], row["団体"], Form.SUMMARY, item
            assert int(row[column]) in {real[key], fixed.get(key)}, (row["団体"], item)


@pytest.mark.parametrize("name", ["value", "previous", "method", "status", "checked"])
@pytest.mark.parametrize("bad", ["", "みほん太郎"])
def test_free_words_and_empty_states_are_refused(name: str, bad: str) -> None:
    good = load_figures()[0]
    change: dict[str, Any] = {name: (bad,) if name == "previous" else bad}
    with pytest.raises(FigureError):
        replace(good, **change)
