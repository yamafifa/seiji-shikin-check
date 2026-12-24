"""検算のテスト。会社の名前は作り物。"""

from collections.abc import Mapping

import pytest

from seiji_shikin.check import (
    EXPENSE_FORMULAS,
    SUMMARY_FORMULAS,
    PageCheck,
    Result,
    check_business,
    check_donations,
    check_section,
    check_table,
    open_rows,
)
from seiji_shikin.lines import DITTO, Kind, Line


def row(name: str, amount: int | None) -> Line:
    return Line(Kind.ROW, name, amount, "7-1-1")


def end(kind: Kind, amount: int | None) -> Line:
    return Line(kind, "", amount)


# 自民党本部の令和7年分の総括表（公表されている数字）
SUMMARY = {
    "収入総額": 42_380_450_685,
    "前年からの繰越額": 21_039_576_361,
    "本年の収入額": 21_340_874_324,
}

PAGE = [
    row("A社", 100),
    row("B社", 200),
    row(DITTO, 300),
    end(Kind.SUBTOTAL, 500),
    row("C社", 50),
    end(Kind.PAGE_TOTAL, 650),
]


def results(check: PageCheck) -> list[Result]:
    return [item.result for item in check.checks]


def items(amounts: Mapping[str, int | None]) -> list[Line]:
    return [Line(Kind.ITEM, name, amount) for name, amount in amounts.items()]


def test_carry_over_and_income_make_the_total() -> None:
    check = check_table(items({**SUMMARY}), SUMMARY_FORMULAS[:1])
    assert check.result is Result.MATCH


def test_wrong_item_is_a_mismatch_and_missing_item_is_unknown() -> None:
    wrong = items({**SUMMARY, "本年の収入額": 21_340_874_325})
    assert check_table(wrong, SUMMARY_FORMULAS[:1]).result is Result.MISMATCH
    unread = items({**SUMMARY, "本年の収入額": None})
    assert check_table(unread, SUMMARY_FORMULAS[:1]).result is Result.UNKNOWN
    assert check_table(items(SUMMARY)[:2], SUMMARY_FORMULAS[:1]).result is Result.UNKNOWN


def test_repeated_item_is_unknown() -> None:
    lines = items({**SUMMARY})
    assert check_table([*lines, lines[1]], SUMMARY_FORMULAS[:1]).result is Result.UNKNOWN


def test_items_without_a_formula_are_listed() -> None:
    lines = items({**SUMMARY, "党費・会費": 5})
    assert check_table(lines, SUMMARY_FORMULAS[:1]).unchecked == ("党費・会費",)


def test_empty_table_is_not_a_match() -> None:
    assert check_table([], EXPENSE_FORMULAS).result is Result.UNKNOWN
    assert PageCheck(()).result is Result.UNKNOWN


def test_business_table() -> None:
    lines = items({"新聞": 10, "書籍": 5, "この頁の小計": 15, "合計": 15})
    assert check_business(lines) == PageCheck(check_business(lines).checks, ())
    assert check_business(lines).result is Result.MATCH
    # 合計がほかのページの分も含むときは、このページだけでは確かめられない
    more = [*lines[:-1], Line(Kind.ITEM, "合計", 99)]
    assert check_business(more).unchecked == ("合計",)
    assert check_business(lines[:2]).result is Result.UNKNOWN


def test_donation_page_matches() -> None:
    assert results(check_donations(PAGE)) == [Result.MATCH, Result.MATCH]


@pytest.mark.parametrize("index", range(len(PAGE)))
def test_any_wrong_amount_is_found(index: int) -> None:
    line = PAGE[index]
    changed = [*PAGE]
    changed[index] = Line(line.kind, line.name, (line.amount or 0) + 1, line.date)
    assert check_donations(changed).result is Result.MISMATCH


@pytest.mark.parametrize("index", range(len(PAGE)))
def test_unread_amount_is_never_a_match(index: int) -> None:
    line = PAGE[index]
    changed = [*PAGE]
    changed[index] = Line(line.kind, line.name, None, line.date)
    assert check_donations(changed).result is not Result.MATCH


def test_page_without_a_total_is_unknown() -> None:
    assert check_donations(PAGE[:-1]).result is Result.UNKNOWN
    assert check_donations([]).result is Result.UNKNOWN


@pytest.mark.parametrize("first_name", [DITTO, "B社"])
def test_subtotal_continues_from_the_previous_page(first_name: str) -> None:
    before = [row("A社", 100), row("B社", 200), end(Kind.PAGE_TOTAL, 300)]
    after = [row(first_name, 300), end(Kind.SUBTOTAL, 500), end(Kind.PAGE_TOTAL, 300)]
    assert results(check_donations(after, open_rows(before)))[0] is Result.MATCH
    # 前のページが分からないときは、合わないとも合うとも言わない
    assert results(check_donations(after))[0] is Result.UNKNOWN


def test_later_subtotal_cannot_be_carried_over() -> None:
    lines = [row("A社", 1), row("B社", 2), end(Kind.SUBTOTAL, 9), end(Kind.PAGE_TOTAL, 3)]
    assert results(check_donations(lines))[0] is Result.MISMATCH


def test_unknown_start_stays_unknown_on_the_next_page() -> None:
    middle = [row(DITTO, 5), end(Kind.PAGE_TOTAL, 5)]
    after = [row(DITTO, 1), end(Kind.SUBTOTAL, 99), end(Kind.PAGE_TOTAL, 1)]
    assert open_rows(middle) is None
    assert results(check_donations(after, open_rows(middle)))[0] is Result.UNKNOWN


@pytest.mark.parametrize("carried", [None, []])
def test_subtotal_without_rows_never_matches(carried: list[Line] | None) -> None:
    lines = [end(Kind.SUBTOTAL, 0), row("A社", 1), end(Kind.PAGE_TOTAL, 1)]
    assert check_donations(lines, carried).result is Result.UNKNOWN


def test_unread_name_makes_the_subtotal_unknown() -> None:
    lines = [
        row("A社", 1),
        row("", 2),
        end(Kind.SUBTOTAL, 3),
        row("B社", 4),
        end(Kind.PAGE_TOTAL, 7),
    ]
    assert results(check_donations(lines)) == [Result.UNKNOWN, Result.MATCH]


def test_total_smaller_than_its_parts_is_a_mismatch() -> None:
    business = items({"新聞": 321, "この頁の小計": 321, "合計": 21})
    assert check_business(business).result is Result.MISMATCH
    last = [*PAGE, end(Kind.OTHER, 1000), end(Kind.TOTAL, 1649)]
    assert check_donations(last).result is Result.MISMATCH


def test_closed_group_is_not_carried() -> None:
    assert open_rows([row("A社", 1), end(Kind.SUBTOTAL, 1)]) == []


def test_section_total() -> None:
    last = [*PAGE, end(Kind.OTHER, 1000), end(Kind.TOTAL, 2300)]
    assert check_section([PAGE, last]).result is Result.MATCH
    assert check_section([last]).result is Result.MISMATCH
    assert check_section([PAGE]).result is Result.UNKNOWN
    assert check_section([PAGE[:-1], last]).result is Result.UNKNOWN


def test_unread_amount_without_a_formula_is_not_a_match() -> None:
    """確かめる式が無くても、読めていなければ読み直しの対象にする。"""
    summary = items({**SUMMARY, "党費・会費": None})
    assert check_table(summary, SUMMARY_FORMULAS[:1]).result is Result.UNKNOWN
    business = items({"新聞": 10, "この頁の小計": 10, "合計": None})
    assert check_business(business).result is Result.UNKNOWN
    for other, total in ((None, 660), (10, None)):
        last = [*PAGE, end(Kind.OTHER, other), end(Kind.TOTAL, total)]
        assert check_donations(last).result is Result.UNKNOWN
    assert (
        check_donations([*PAGE, end(Kind.OTHER, 10), end(Kind.TOTAL, 660)]).result is Result.MATCH
    )


def test_page_with_only_the_first_donor_is_unknown_for_the_next() -> None:
    """名前を書き直した続きの行かもしれない。次のページを「合わない」にしない。"""
    middle = [row("A社", 100), row(DITTO, 50), end(Kind.PAGE_TOTAL, 150)]
    after = [row("A社", 30), end(Kind.SUBTOTAL, 280), end(Kind.PAGE_TOTAL, 30)]
    assert open_rows(middle) is None
    assert results(check_donations(after, open_rows(middle)))[0] is Result.UNKNOWN
    assert open_rows(middle, []) == middle[:2]
