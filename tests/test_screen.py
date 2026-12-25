"""画面が読むデータ。団体の名前と数字は作り物。最後の2つだけ、本物のデータを見る。"""

from dataclasses import replace
from typing import Any

import pytest

from seiji_shikin import screen
from seiji_shikin.figures import (
    BUSINESS_TOTAL,
    ITEMS,
    Checked,
    Figure,
    FigureError,
    Method,
    State,
    Status,
    Value,
    load_figures,
)
from seiji_shikin.reading import Form
from seiji_shikin.screen import NOTHING_BEFORE, SCREEN_FILE, make_screen

PARTIES = {"みほん党": ("みほん党", "政党本部")}
IN = (900, 300, 600, 500, 400, 50, 10, 0, 20, 30, 60, 0, 5, 65)
SALES = (75,)
OUT = (100, 10, 20, 30, 160, 40, 50, 100, 60, 25, 10, 5, 30, 110, 10, 340, 500)


def figures(year: str = "R7", /, **values: Value) -> list[Figure]:
    """values で、その項目の値だけを変える。"""
    pdf = f"{year}/みほん党/報告書.pdf"
    return [
        Figure(
            year,
            "みほん党",
            form,
            item,
            values.get(item, value),
            pdf,
            {Form.SUMMARY: 2, Form.BUSINESS: 3, Form.EXPENSE: 9}[form],
            Method.TALK,
            Status.UNCONFIRMED,
            Checked.MATCH,
            "a1",
        )
        for form, numbers in ((Form.SUMMARY, IN), (Form.EXPENSE, OUT), (Form.BUSINESS, SALES))
        for item, value in zip(ITEMS[form], numbers, strict=True)
    ]


def make(*groups: list[Figure]) -> Any:
    every = [f for group in groups for f in group]
    urls = {f.pdf: f"https://www.soumu.go.jp/{f.year}.pdf" for f in every}
    return make_screen(every, urls, PARTIES)


def results(row: Any) -> dict[str, str]:
    return {check["name"]: check["result"] for check in row["checks"]}


def test_uses_do_not_count_subtotals_and_their_parts_twice() -> None:
    row = make(figures())["groups"][0]
    assert sum(u["value"] for u in row["uses"]) == row["expense"]["value"] == 500
    assert [u["name"] for u in row["uses"]] == make(figures())["uses"]
    assert len(row["uses"]) == 7


def test_every_number_has_its_source_state_and_result() -> None:
    row = make(figures())["groups"][0]
    for number in (row["income"], row["expense"], row["carried"], row["next"], row["usesTotal"]):
        assert number["source"].startswith("https://www.soumu.go.jp/R7.pdf#page=")
        assert (number["status"], number["checked"]) == ("未確認", "合う")
    assert row["income"]["source"].endswith("#page=2")
    assert {u["source"][-1] for u in row["uses"]} == {"9"}
    assert row["income"]["value"] == 600  # 前の年からの繰越しは入れない


@pytest.mark.parametrize("missing", ["人件費", "合計"])
def test_an_item_without_a_place_in_the_table_stops(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    less = {item: name for item, name in screen.USES.items() if item != missing}
    monkeypatch.setattr(screen, "USES", less)
    with pytest.raises(FigureError, match=missing):
        make(figures())


def test_a_missing_number_party_or_url_stops() -> None:
    with pytest.raises(FigureError, match="足りない"):
        make(figures()[1:])
    with pytest.raises(FigureError, match="どの党"):
        make_screen(figures(), {"R7/みほん党/報告書.pdf": "u"}, {})
    with pytest.raises(FigureError, match="URL"):
        make_screen(figures(), {}, PARTIES)


@pytest.mark.parametrize("state", [*State])
def test_a_state_is_never_turned_into_zero(state: State) -> None:
    row = make(figures(支出総額=state))["groups"][0]
    assert (row["expense"]["value"], row["expense"]["state"]) == (None, state)
    assert results(row)["2つの表の支出の額"] == "計算できない"


def test_uses_that_do_not_add_up_are_a_mismatch() -> None:
    row = make(figures(組織活動費=41))["groups"][0]
    assert results(row)["使い道の合計と支出総額"] == "合わない"
    check = next(c for c in row["checks"] if c["result"] == "合わない")
    assert {n["item"] for n in check["numbers"]} >= {"支出総額", "組織活動費"}


def test_a_blank_use_counts_as_nothing_but_an_unknown_one_cannot_be_added() -> None:
    blank = make(figures(その他の経費=State.BLANK, 支出総額=490))["groups"][0]
    assert results(blank)["使い道の合計と支出総額"] == "合う"
    unknown = make(figures(その他の経費=State.STATED_UNKNOWN))["groups"][0]
    assert results(unknown)["使い道の合計と支出総額"] == "計算できない"


def test_money_carried_over_is_compared_with_the_year_before() -> None:
    def carried(*groups: list[Figure]) -> str:
        return results(make(*groups)["groups"][0])["前の年からの繰越し"]

    assert carried(figures()) == NOTHING_BEFORE
    assert carried(figures(), figures("R6", 翌年への繰越額=300)) == "合う"
    assert carried(figures(), figures("R6", 翌年への繰越額=301)) == "合わない"
    assert carried(figures(), figures("R6", 翌年への繰越額=State.UNREADABLE)) == "計算できない"
    assert carried(figures(), figures("R5", 翌年への繰越額=300)) == NOTHING_BEFORE


@pytest.mark.parametrize("bad", [Checked.MISMATCH, Checked.UNKNOWN])
def test_one_bad_number_on_a_page_is_shown(bad: Checked) -> None:
    group = figures()
    group[5] = replace(group[5], checked=bad)
    check = make(group)["groups"][0]["checks"][0]
    assert check["result"] == str(bad)
    assert [n["item"] for n in check["numbers"]] == [group[5].item]


def test_years_are_newest_first() -> None:
    assert make(figures("R5"), figures("R7"), figures("R6"))["years"] == ["R7", "R6", "R5"]


def test_the_saved_file_is_made_from_the_saved_figures() -> None:
    assert SCREEN_FILE.read_bytes() == screen.screen_bytes(screen.make_from_files())


def test_the_real_file_has_every_group_and_no_words_of_blame() -> None:
    text = SCREEN_FILE.read_text(encoding="utf-8")
    made: Any = screen.make_from_files()
    groups = {(f.year, f.org) for f in load_figures()}
    assert {(g["year"], g["org"]) for g in made["groups"]} == groups
    for word in ("違" + "反", "不" + "正", "local/"):
        assert word not in text


def test_numbers_of_a_replaced_pdf_are_not_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    old, *rest = load_figures()
    monkeypatch.setattr(screen, "load_figures", lambda: [replace(old, sha256="0" * 64), *rest])
    with pytest.raises(FigureError, match="PDF が替わっている"):
        screen.make_from_files()


def test_a_missing_table_is_not_called_a_match() -> None:
    group = [
        replace(f, value=0, method=Method.ZERO_TOTAL, checked=Checked.NO_FORMULA)
        if f.form is Form.EXPENSE
        else f
        for f in figures(支出総額=0)
    ]
    found = results(make(group)["groups"][0])
    names = ("支出の表の中の足し算", "使い道の合計と支出総額", "2つの表の支出の額")
    assert {found[name] for name in names} == {screen.NO_TABLE}
    assert found["総括表の中の足し算"] == "合う"
    assert found["事業収入の表の中の足し算"] == "合う"  # ほかの行は変えない


# 収入の内訳。本年の収入 600 ＝ 10＋20＋30＋50＋75＋残り 415


def test_the_rest_of_the_income_is_what_the_known_parts_leave() -> None:
    made = make(figures())
    row = made["groups"][0]
    assert [s["value"] for s in row["sources"]] == [10, 20, 30, 50, 75]
    assert row["rest"]["value"] == 415
    assert [*(s["name"] for s in row["sources"]), row["rest"]["name"]] == made["sources"]
    assert [s["page"] for s in row["sources"]] == [2, 2, 2, 2, 3]


def test_the_subtraction_shows_every_number_it_used() -> None:
    rest = make(figures())["groups"][0]["rest"]
    assert (rest["method"], rest["checked"]) == ("引き算", "確かめていない（引き算）")
    assert [n["value"] for n in rest["from"]] == [600, 10, 20, 30, 50, 75]
    assert all("#page=" in n["source"] and n["item"] for n in rest["from"])


def test_the_rest_is_as_weak_as_its_weakest_number() -> None:
    confirmed = [replace(f, status=Status.CONFIRMED) for f in figures()]
    assert make(confirmed)["groups"][0]["rest"]["status"] == "確認済み"
    for item in ("本年の収入額", "党費・会費", BUSINESS_TOTAL):
        weak = [replace(f, status=Status.UNCONFIRMED) if f.item == item else f for f in confirmed]
        assert make(weak)["groups"][0]["rest"]["status"] == "未確認"


@pytest.mark.parametrize("item", ["本年の収入額", "個人からの寄附", BUSINESS_TOTAL])
@pytest.mark.parametrize("state", [State.STATED_UNKNOWN, State.UNREADABLE, State.NO_PAGE])
def test_one_unknown_number_leaves_no_rest(item: str, state: State) -> None:
    row = make(figures(**{item: state}))["groups"][0]
    assert (row["rest"]["value"], row["rest"]["state"]) == (None, "計算できない")
    assert results(row)["収入の内訳と本年の収入額"] == "計算できない"


def test_a_blank_part_of_the_income_counts_as_nothing() -> None:
    row = make(figures(**{"党費・会費": State.BLANK}))["groups"][0]
    assert row["rest"]["value"] == 465
    assert (row["sources"][3]["value"], row["sources"][3]["state"]) == (None, "空欄")
    # 事業収入は、表があるのに合計が空欄なら、0円とは言えない
    for item in ("本年の収入額", BUSINESS_TOTAL):
        unknown = make(figures(**{item: State.BLANK}))["groups"][0]
        assert (unknown["rest"]["value"], unknown["rest"]["state"]) == (None, "計算できない")


def test_parts_larger_than_the_income_are_told_and_not_shown_as_a_number() -> None:
    row = make(figures(**{BUSINESS_TOTAL: 491}))["groups"][0]
    assert (row["rest"]["value"], row["rest"]["state"]) == (None, "数字の食い違い")
    assert results(row)["収入の内訳と本年の収入額"] == "合わない"
    check = next(c for c in row["checks"] if c["result"] == "合わない")
    assert [n["value"] for n in check["numbers"]] == [600, 10, 20, 30, 50, 491]
    assert make(figures(**{BUSINESS_TOTAL: 490}))["groups"][0]["rest"]["value"] == 0


def test_a_subtraction_is_never_called_a_match() -> None:
    assert results(make(figures())["groups"][0])["収入の内訳と本年の収入額"] == screen.NOT_CHECKED


def test_the_business_table_has_its_own_check() -> None:
    def business(**change: Any) -> tuple[str, str]:
        group = figures()
        group[-1] = replace(group[-1], **change)
        row = make(group)["groups"][0]
        return results(row)["事業収入の表の中の足し算"], row["sources"][4]["method"]

    assert business() == ("合う", "会話で2回")
    assert business(checked=Checked.MISMATCH)[0] == "合わない"
    no_page = "事業収入のページが無い"
    nothing = business(value=0, method=Method.NO_BUSINESS, checked=Checked.NO_FORMULA)
    assert nothing == (no_page, no_page)
    unsure = "事業収入のページがあるか分からない"
    assert business(value=State.UNSURE, method=Method.UNSURE_BUSINESS, checked=Checked.UNKNOWN) == (
        "計算できない",
        unsure,
    )
