"""人が寄附の名前と金額を確かめた記録と、それを読みに当てた結果。会社の名前は作り物。"""

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

import pytest

from seiji_shikin import donation_reviews, political
from seiji_shikin.check import Result
from seiji_shikin.donation_reviews import (
    COMPANY_RECORDS,
    NOT_ORGANIZATION,
    POLITICAL_RECORDS,
    DonationReviews,
    NameReview,
    PairReview,
    Records,
    SumReview,
    Verdict,
    load_donation_reviews,
    save_names,
    save_pairs,
    save_sums,
)
from seiji_shikin.donations import (
    TOP,
    Look,
    PageRead,
    Place,
    Reads,
    Section,
    Stated,
    View,
    Way,
    gifts_of,
    hide_names,
    pair_basis,
    review_problems,
    view_of,
    with_names,
)
from seiji_shikin.figures import FigureError, State, Status, Value
from seiji_shikin.lines import DITTO, Kind, Line

PDF = "R7/みほん協会/a.pdf"
ONE, TWO = (PDF, 1), (PDF, 2)
KEY = "R7", "みほん協会"
SEEN, FIXED, NOT_YET = Status.CONFIRMED, Status.FIXED, Status.UNCONFIRMED


def row(name: str, amount: int | None, date: str = "7-1-1") -> Line:
    return Line(Kind.ROW, name, amount, date)


def subtotal(amount: int) -> Line:
    return Line(Kind.SUBTOTAL, "", amount)


def pages(*rows: list[Line], other: int = 0) -> Reads:
    """どのページの小計も、全部の合計も合う明細。"""
    reads: Reads = {}
    total = other
    for number, lines in enumerate(rows, start=1):
        size = sum(x.amount or 0 for x in lines if x.kind is Kind.ROW)
        total += size
        lines = [*lines, Line(Kind.PAGE_TOTAL, "", size)]
        if number == len(rows):
            lines += [Line(Kind.OTHER, "", other), Line(Kind.TOTAL, "", total)]
        reads[PDF, number] = PageRead("指紋", Way.SOFT, tuple(lines))
    return hide_names(reads)


def total_of(reads: Reads) -> int:
    return next(x.amount or 0 for r in reads.values() for x in r.lines if x.kind is Kind.TOTAL)


def view(
    reads: Reads,
    names: list[NameReview] | None = None,
    pairs: list[PairReview] | None = None,
    sums: list[SumReview] | None = None,
    *,
    total: int | None = None,
    stated: Value | None = None,
    source: str = "総括表の指紋",
    unknown: int = 0,
    look: Look | None = None,
) -> tuple[View, DonationReviews]:
    whole = total_of(reads) if total is None else total
    reviews = DonationReviews(
        {r.key: r for r in bound(reads, names or [])},
        {r.key: r for r in pairs or []},
        {r.key: r for r in sums or []},
    )
    section = Section(*KEY, tuple(sorted(reads)), unknown)
    now = Stated(whole if stated is None else stated, source)
    return view_of(section, reads, whole, now, reviews, look or Look()), reviews


def bound(reads: Reads, reviews: Iterable[NameReview]) -> list[NameReview]:
    """name で作った記録を、この読みを見て書いたものにする。"""
    section = Section(*KEY, tuple(sorted(reads)))
    gifts, _ = with_names(gifts_of(section, reads), reads, {})
    bases = {g.spot: g.basis for g in gifts if g.written}
    return [replace(r, basis=bases.get(r.key, "ほか")) if r.basis == NOW else r for r in reviews]


NOW = "今の読み"


def name(place: Place, line: int, seen: str, new: str = "", sha256: str = "指紋") -> NameReview:
    return NameReview(*place, line, sha256, NOW, new or seen)


def shown(v: View) -> list[tuple[str | None, int, Status]]:
    return [(c.name, c.size, c.status) for c in v.groups]


# 名前


def test_a_company_is_seen_only_after_every_place_is_seen() -> None:
    top = [row("甲組合", 5), row(DITTO, 1), subtotal(6), row("乙組合", 3)]
    reads = pages(top, [row("甲組合", 2)])
    first, second = name(ONE, 1, "甲組合"), name(TWO, 1, "甲組合")
    for seen, state in (
        ([], NOT_YET),
        ([first], NOT_YET),
        ([second], NOT_YET),
        ([first, second], SEEN),
    ):
        v, reviews = view(reads, seen)
        assert shown(v) == [("甲組合", 8, state), ("乙組合", 3, NOT_YET)]
        assert review_problems([v], reviews) == []


def test_every_written_name_is_a_place_even_in_a_row() -> None:
    """名前を行ごとに書く様式。1行だけ見ても、確認済みにならない。"""
    reads = pages([row("甲組合", 5), row("甲組合", 1)])
    assert shown(view(reads, [name(ONE, 1, "甲組合")])[0]) == [("甲組合", 6, NOT_YET)]
    both = [name(ONE, 1, "甲組合"), name(ONE, 2, "甲組合")]
    assert shown(view(reads, both)[0]) == [("甲組合", 6, SEEN)]


def test_a_fixed_name_moves_its_dittos_and_changes_the_order_but_not_the_sum() -> None:
    ditto = [row("乙組合", 3), row(DITTO, 1), subtotal(4)]
    reads = pages([row("甲組合", 5), *ditto, row("丙組合", 2)])
    before = view(reads)[0]
    v, _ = view(reads, [name(ONE, 2, "乙組合", "丙組合")])
    assert [x[:2] for x in shown(before)] == [("甲組合", 5), ("乙組合", 4), ("丙組合", 2)]
    # 直した所だけを見たので、もとからある丙組合の所はまだ見ていない
    assert shown(v) == [("丙組合", 6, NOT_YET), ("甲組合", 5, NOT_YET)]
    assert sum(c.size for c in v.groups) == sum(c.size for c in before.groups)
    done, _ = view(reads, [name(ONE, 2, "乙組合", "丙組合"), name(ONE, 5, "丙組合")])
    assert shown(done)[0] == ("丙組合", 6, FIXED)


@pytest.mark.parametrize(
    "review",
    [
        name(ONE, 1, "甲組合", sha256="別の指紋"),
        replace(name(ONE, 1, "甲組合"), basis="前の指紋"),  # 見たときの読みが違う
        name(TWO, 1, "甲組合"),
        name(("R7/ほか/a.pdf", 1), 1, "甲組合"),
        name(ONE, 1, "甲組合", NOT_ORGANIZATION),  # 名前を出したまま「見た」にしない
    ],
)
def test_a_record_of_something_else_is_not_used_and_told(review: NameReview) -> None:
    v, reviews = view(pages([row("甲組合", 5), row("乙組合", 1)]), [review])
    assert [x[2] for x in shown(v)] == [NOT_YET, NOT_YET]
    (told,) = review_problems([v], reviews)
    assert "2 行目" in told
    assert "甲" not in told
    assert "ほか" not in told


def test_a_hidden_name_is_shown_only_when_a_person_says_it_is_an_organization() -> None:
    reads = pages([row("見本太郎", 5), row("見本花子", 3)])
    pending = [x.name for x in reads[ONE].lines[:2]]
    assert shown(view(reads)[0]) == [(None, 5, NOT_YET), (None, 3, NOT_YET)]
    v, _ = view(
        reads, [name(ONE, 1, pending[0], "見本商店"), name(ONE, 2, pending[1], NOT_ORGANIZATION)]
    )
    assert shown(v) == [("見本商店", 5, FIXED), (None, 3, SEEN)]


def record_of(reads: Reads, review: NameReview) -> NameReview:
    (record,) = bound(reads, [review])
    return record


def test_a_record_of_another_line_is_not_used() -> None:
    reads = pages([row("甲組合", 5), row("甲組合", 5)])
    record = replace(record_of(reads, name(ONE, 1, "甲組合")), line=2)
    v, reviews = view(reads, [record])
    assert {g.status for g in v.gifts} == {NOT_YET}
    assert len(review_problems([v], reviews)) == 1


def test_a_hidden_record_does_not_move_to_another_person() -> None:
    """上に伏せる行が増えると、番号は次の人にずれる。前の記録は、増えた行に当てない。"""
    for new in ("見本商店", NOT_ORGANIZATION):
        reads = pages([row("甲組合", 5), row("見本太郎", 2)])
        record = record_of(reads, name(ONE, 2, "", new))
        assert shown(view(reads, [record])[0])[1][2] in (SEEN, FIXED)
        for amount in (1, 2):  # 同じ額でも、当てない
            more = pages([row("甲組合", 5), row("見本花子", amount), row("見本太郎", 2)])
            v, reviews = view(more, [record])
            assert {(c.name, c.status) for c in v.groups} == {("甲組合", NOT_YET), (None, NOT_YET)}
            assert len(review_problems([v], reviews)) == 1


def test_a_number_that_changed_elsewhere_keeps_the_record() -> None:
    reads = pages([row("甲組合", 5)], [row("見本太郎", 2)])
    record = record_of(reads, name(TWO, 1, "", "見本商店"))
    moved = pages([row("見本花子", 5)], [row("見本太郎", 2)])
    assert moved[TWO].lines[0].name != reads[TWO].lines[0].name
    v, reviews = view(moved, [record])
    assert ("見本商店", 2, FIXED) in shown(v)
    assert review_problems([v], reviews) == []


@pytest.mark.parametrize(
    "after",
    [
        pages([row("甲組合", 5), row(DITTO, 3), subtotal(8)], [row("丙組合", 1)]),
        pages([row("甲組合", 5), row("乙組合", 3)], [row("丙組合", 2)]),  # ほかのページだけ
        pages([row("甲組合", 5)], [row(DITTO, 1), subtotal(6)]),  # 次のページに続いた
    ],
)
def test_amounts_joined_to_a_name_later_are_not_seen(after: Reads) -> None:
    """見たあとに、下の行が「〃」に変わって額が増えたら、もう一度見る。"""
    base = {
        True: pages([row("甲組合", 5), row("乙組合", 3)], [row("丙組合", 1)]),
        False: pages([row("甲組合", 5)], [row("丙組合", 1)]),
    }[len(after[ONE].lines) > 2]
    record = record_of(base, name(ONE, 1, "甲組合"))
    v, reviews = view(after, [record])
    kept = after[ONE].lines == base[ONE].lines and after[TWO].lines[0].name != DITTO
    assert shown(v)[0][2] is (SEEN if kept else NOT_YET)
    assert len(review_problems([v], reviews)) == (0 if kept else 1)


def test_a_ditto_in_another_pdf_is_seen_again_when_that_pdf_changes() -> None:
    reads = pages([row("甲組合", 5)], [row(DITTO, 1), subtotal(6)])
    record = record_of(reads, name(ONE, 1, "甲組合"))
    v, _ = view(reads, [record])
    assert v.gifts[0].below == (1, 1)
    assert v.gifts[0].status is SEEN
    changed = {**reads, TWO: replace(reads[TWO], sha256="別の指紋")}
    v, reviews = view(changed, [record])
    assert v.gifts[0].status is NOT_YET
    assert len(review_problems([v], reviews)) == 1


# 見る所


def test_who_is_asked_is_the_top_with_ties_and_the_hidden() -> None:
    rows = [row(f"第{i:02}組合会社", 1000 - i) for i in range(TOP - 1)]
    rows += [
        row("境目甲連盟", 500),
        row("境目乙丙連盟", 500),
        row("下の協会", 499),
        row("見本太郎", 1),
    ]
    v, _ = view(pages(rows))
    asked = {c.name for c in v.groups if c.key in v.targets.names}
    assert len(asked) == TOP + 2
    assert {"境目甲連盟", "境目乙丙連盟", None} <= asked
    assert "下の協会" not in asked


def pairs_asked(*tail: Line) -> set[tuple[str, str]]:
    """30番目が 500 の明細に、下の会社を足したときの、聞かれる組。"""
    marks = "あいうえおかきくけこさしすせそたちつてとなにぬねのはひふ"
    rows = [row(f"{x}{x}{x}組合", 1000 - i) for i, x in enumerate(marks)]
    rows += [row("境目連盟", 500)]
    assert len(rows) == TOP - 1
    v, _ = view(pages([*rows, row("三十番目連盟", 500), *tail]))
    return set(v.targets.pairs)


def test_similar_names_are_asked_only_when_joining_changes_the_top() -> None:
    small = [row("甲乙協会", 249), row("甲己協会", 250)]
    assert pairs_asked(*small) == set()
    assert pairs_asked(small[0], row("甲己協会", 251)) == {("甲乙協会", "甲己協会")}
    # 上位の会社に、下の会社の額が足される
    assert pairs_asked(row("境月連盟", 1)) == {("境月連盟", "境目連盟")}


# 政治団体の、見る所の決まり

POLITICAL = Look(top=10, short=3)


def test_the_real_rule_of_political_groups_is_the_agreed_one() -> None:
    assert (political.LOOK, TOP) == (POLITICAL, 30)


def test_each_kind_has_its_own_number_of_names() -> None:
    marks = "あいうえおかきくけこさしす"
    rows = [row(f"{x * 4}連盟", 1000 - max(i, 9)) for i, x in enumerate(marks[:11])]
    rows += [row("下の協議会", 1), row("見本太郎", 1)]
    asked = view(pages(rows), look=POLITICAL)[0].targets.names
    assert len(asked) == 10 + 1  # 10番目より下の1つと「下の協議会」は聞かない
    ties = [row(f"{x * 4}連盟", 1000 - min(i, 9)) for i, x in enumerate(marks[:11])]
    assert len(view(pages([*ties, *rows[11:]]), look=POLITICAL)[0].targets.names) == 11 + 1
    assert len(view(pages([*ties, *rows[11:]]))[0].targets.names) == 13  # 会社は30まで


@pytest.mark.parametrize(
    ("one", "other", "asked"),
    [
        ("甲組合", "乙組合", False),
        ("甲組合", "甲乙組合", True),
        ("甲乙組合", "甲丙組合", True),
    ],
)
def test_only_two_short_names_are_not_asked(one: str, other: str, asked: bool) -> None:
    reads = pages([row(one, 5), row(other, 4)])
    pair = tuple(sorted((one, other)))
    v, _ = view(reads, look=POLITICAL)
    assert (v.targets.pairs, v.targets.skipped) == (((pair,), 0) if asked else ((), 1))
    assert [c.similar for c in v.groups] == [[other], [one]]  # 一覧の印は、どちらでも付く
    company = view(reads)[0].targets  # 会社は、今までどおり聞く
    assert (company.pairs, company.skipped) == ((pair,), 0)


def test_a_short_pair_stays_not_asked_after_joining_a_longer_name() -> None:
    first, second, longer = "甲組合", "乙組合", "乙丙組合"
    reads = pages([row(first, 5), row(second, 4), row(longer, 3)])
    basis = pair_basis(view(reads)[0].gifts, reads, (second, longer))
    pair = min(second, longer), max(second, longer)
    for keep in pair:
        joined = PairReview(*KEY, *pair, Verdict.SAME, keep, basis)
        v, _ = view(reads, pairs=[joined], look=POLITICAL)
        assert (keep, 7) in [(c.name, c.size) for c in v.groups]
        assert (v.targets.pairs, v.targets.skipped) == ((), 1)


def test_a_pair_asked_by_a_longer_name_is_not_counted_as_not_asked() -> None:
    """まとめたあとの同じ組が、短い名前からも長い名前からも出るとき。"""
    one, short, longer = "甲組合", "乙組合", "甲乙組合"
    reads = pages([row(one, 5), row(short, 4), row(longer, 3)])
    pair = min(short, longer), max(short, longer)
    basis = pair_basis(view(reads)[0].gifts, reads, pair)
    joined = PairReview(*KEY, *pair, Verdict.SAME, longer, basis)
    v, _ = view(reads, pairs=[joined], look=POLITICAL)
    assert v.targets.pairs == ((min(one, longer), max(one, longer)),)
    assert v.targets.skipped == 0


# 似た名前の組


PAIR = pages([row("甲乙組合", 5), row("丙組合", 4), row("甲己組合", 3)], [row("甲戊組合", 1)])
A, B, C = "甲乙組合", "甲己組合", "甲戊組合"


def pair(reads: Reads, first: str, second: str, keep: str = "") -> PairReview:
    first, second = sorted((first, second))
    verdict = Verdict.SAME if keep else Verdict.DIFFERENT
    basis = pair_basis(view(reads)[0].gifts, reads, (first, second))
    return PairReview(*KEY, first, second, verdict, keep, basis)


def test_a_number_that_changed_elsewhere_keeps_the_pair() -> None:
    def made(first: str) -> Reads:
        return pages([row(first, 5), row("見本商店", 3)], [row("見本太郎", 2)])

    old, new = made("甲組合"), made("見本花子")
    fixed = [record_of(old, name(TWO, 1, "", "見本商占"))]
    gifts = view(old, fixed)[0].gifts
    basis = pair_basis(gifts, old, ("見本商占", "見本商店"))
    assert old[TWO].lines[0].name != new[TWO].lines[0].name
    assert pair_basis(view(new, fixed)[0].gifts, new, ("見本商占", "見本商店")) == basis


def test_the_same_company_becomes_one_row_and_the_sum_stays() -> None:
    v, reviews = view(PAIR, pairs=[pair(PAIR, A, B, B)])
    assert shown(v)[0] == (B, 8, NOT_YET)
    assert v.groups[0].names == [A]
    assert v.groups[0].similar == [C]
    assert sum(c.size for c in v.groups) == 13
    assert v.targets.pairs == (tuple(sorted((B, C))),)  # もう1つとは、残した名前だけで聞く
    assert review_problems([v], reviews) == []


def test_a_different_company_is_no_longer_a_candidate() -> None:
    v, reviews = view(PAIR, pairs=[pair(PAIR, A, B)])
    assert [c.similar for c in v.groups if c.name in (A, B)] == [[C], [C]]
    assert (A, B) not in v.targets.pairs
    assert (B, A) not in v.targets.pairs
    assert review_problems([v], reviews) == []


def test_three_names_become_one_only_with_one_name_to_keep() -> None:
    v, _ = view(PAIR, pairs=[pair(PAIR, A, B, A), pair(PAIR, B, C, B)])
    assert shown(v)[0] == (A, 9, NOT_YET)
    for bad in (
        [pair(PAIR, A, B, A), pair(PAIR, B, C, C)],  # 残す名前が2つ
        [pair(PAIR, A, B, A), pair(PAIR, B, C, B), pair(PAIR, A, C)],  # 別の会社とも言っている
        [pair(PAIR, A, B, A), pair(PAIR, B, C, B), pair(PAIR, A, C, C)],  # 輪になる
    ):
        v, reviews = view(PAIR, pairs=bad)
        assert [c.names for c in v.groups] == [[], [], [], []]
        told = review_problems([v], reviews)
        assert told
        assert all("食い違う" in x for x in told)


@pytest.mark.parametrize(
    "change",
    [
        lambda reads: reads | {TWO: replace(reads[TWO], sha256="別の指紋")},
        lambda reads: (
            reads | {TWO: replace(reads[TWO], lines=(row(A, 1), *reads[TWO].lines[1:]))}
        ),  # 所が増えた
    ],
)
def test_a_pair_is_asked_again_when_a_place_changes(change: Callable[[Reads], Reads]) -> None:
    reads = pages([row(A, 5), row("丙組合", 4)], [row(B, 3)])
    record = pair(reads, A, B, A)
    assert len(view(reads, pairs=[record])[0].groups) == 2
    moved = change(PAIR if TWO not in reads else reads)
    v, reviews = view(moved, pairs=[record])
    assert all(c.names == [] for c in v.groups)
    (told,) = review_problems([v], reviews)
    assert "未確認に戻した" in told
    assert "甲" not in told


def test_fixing_a_name_makes_the_pair_be_asked_again() -> None:
    record = pair(PAIR, A, B, A)
    v, reviews = view(PAIR, [name(ONE, 3, B, "丁組合")], [record])
    assert v.groups[0].names == []
    assert len(review_problems([v], reviews)) == 1


# 金額


GOOD = pages([row("甲組合", 5), row("乙組合", 3)], [row("丙組合", 2)], other=4)


def agreed(reads: Reads, total: int | None = None) -> SumReview:
    whole = total_of(reads) if total is None else total
    return SumReview(*KEY, whole, view(reads, total=total)[0].basis)


def test_amounts_are_agreed_at_once_and_names_do_not_change() -> None:
    v, reviews = view(GOOD, sums=[agreed(GOOD)])
    assert v.summed
    assert v.refused == ()
    assert {c.status for c in v.groups} == {NOT_YET}
    assert review_problems([v], reviews) == []
    assert not view(GOOD)[0].summed
    # 名前を直しても、金額の印は変わらない
    assert view(GOOD, [name(ONE, 1, "甲組合", "丁組合")], sums=[agreed(GOOD)])[0].summed


def lines(reads: Reads, place: Place, change: Callable[[list[Line]], list[Line]]) -> Reads:
    return reads | {place: replace(reads[place], lines=tuple(change([*reads[place].lines])))}


# 1つの欠けが、ほかの条件にも当たることがある。わけが全部出ることを見て、条件を1つずつ試す
BROKEN: dict[str, tuple[Reads, dict[str, int], set[str]]] = {
    "総括表と1円違う": (GOOD, {"total": 15}, {"総括表が"}),
    "金額が読めない": (
        lines(GOOD, ONE, lambda x: [replace(x[0], amount=None), *x[1:]]),
        {},
        {"読めない", "総括表が"},
    ),
    "名前が読めない": (
        lines(GOOD, ONE, lambda x: [replace(x[0], name=""), *x[1:]]),
        {},
        {"読めない"},
    ),
    "だれの続きか決まらない": (pages([row("甲組合", 5), row(DITTO, 1)]), {}, {"読めない"}),
    "日付が読めない": (
        lines(GOOD, ONE, lambda x: [replace(x[0], date=""), *x[1:]]),
        {},
        {"読めない"},
    ),
    "読めていないページ": (
        GOOD | {ONE: PageRead("指紋", Way.SOFT, (), "止まった")},
        {},
        {"読めていない", "総括表が"},
    ),
    "種類の分からないページ": (GOOD, {"unknown": 1}, {"種類の", "総括表が"}),
    "確認の画面で総括表の額を直した": (GOOD, {"stated": 13}, {"確認の画面"}),
}


@pytest.mark.parametrize("why", BROKEN)
def test_amounts_are_not_agreed_when_any_condition_is_missing(why: str) -> None:
    reads, more, told = BROKEN[why]
    total, stated = more.get("total"), more.get("stated")
    unknown = more.get("unknown", 0)
    plain, _ = view(reads, total=total, stated=stated, unknown=unknown)
    assert len(plain.refused) == len(told)
    assert all(any(x in y for y in plain.refused) for x in told)
    # 条件がそろわないまま書かれた記録でも、使わずに知らせる
    record = SumReview(*KEY, plain.total, plain.basis)
    v, reviews = view(reads, sums=[record], total=total, stated=stated, unknown=unknown)
    assert not v.summed
    assert len(review_problems([v], reviews)) == 1


def test_amounts_go_back_when_the_summary_is_another_pdf() -> None:
    v, reviews = view(GOOD, sums=[agreed(GOOD)], source="別の指紋")
    assert v.refused == ()
    assert not v.summed
    assert len(review_problems([v], reviews)) == 1


def test_a_group_without_a_summary_is_not_agreed() -> None:
    whole = total_of(GOOD)
    section = Section(*KEY, tuple(sorted(GOOD)))
    v = view_of(section, GOOD, whole, None, DonationReviews())
    assert v.checked.result is Result.MATCH
    assert v.refused
    record = SumReview(*KEY, whole, v.basis)
    reviews = DonationReviews(sums={record.key: record})
    assert not view_of(section, GOOD, whole, None, reviews).summed


def test_marks_go_back_when_only_a_date_changes() -> None:
    changed = pages([row("甲組合", 5), row("乙組合", 3, "7-1-2")], [row("丙組合", 2)], other=4)
    record = record_of(GOOD, name(ONE, 1, "甲組合"))
    v, reviews = view(changed, [record], sums=[agreed(GOOD)])
    assert not v.summed
    assert {g.status for g in v.gifts} == {NOT_YET}
    assert len(review_problems([v], reviews)) == 2


def test_a_summary_pdf_that_moved_is_not_agreed() -> None:
    whole = total_of(GOOD)
    record = agreed(GOOD)
    reviews = DonationReviews(sums={record.key: record})
    now = Stated(whole, "総括表の指紋", moved=True)
    v = view_of(Section(*KEY, tuple(sorted(GOOD))), GOOD, whole, now, reviews)
    assert v.basis == record.basis
    assert v.refused
    assert not v.summed


def test_a_total_nobody_can_read_is_not_agreed() -> None:
    v, _ = view(GOOD, sums=[agreed(GOOD)], stated=State.UNREADABLE)
    assert not v.summed


@pytest.mark.parametrize(
    "changed",
    [
        GOOD | {TWO: replace(GOOD[TWO], sha256="別の指紋")},
        pages([row("甲組合", 4), row("乙組合", 4)], [row("丙組合", 2)], other=4),
        pages([row("甲組合", 5), row("乙組合", 3)], [row("丙組合", 3)], other=4),
        pages([row("甲組合", 5), row("乙粗組合", 3)], [row("丙組合", 2)], other=4),
    ],
    ids=["PDF", "同じ合計の別の金額", "総括表の額", "読みの名前"],
)
def test_amounts_go_back_when_the_grounds_change(changed: Reads) -> None:
    v, reviews = view(changed, sums=[agreed(GOOD)])
    assert v.checked.result is Result.MATCH
    assert v.refused == ()
    assert not v.summed
    (told,) = review_problems([v], reviews)
    assert "金額を未確認に戻した" in told


def test_a_group_without_pages_has_nothing_to_agree() -> None:
    v = view_of(Section(*KEY, ()), {}, 0, Stated(0, ""), DonationReviews())
    assert v.refused
    assert v.checked.result is Result.MATCH


# ファイル


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_saving_and_loading_gives_the_same(folder: Path) -> None:
    assert load_donation_reviews() == DonationReviews()
    names = [name(TWO, 1, '甲"組合'), name(ONE, 3, "（確かめ中1）", NOT_ORGANIZATION)]
    pairs = [pair(PAIR, A, B, A), pair(PAIR, B, C)]
    save_names(names)
    save_pairs(pairs)
    save_sums([agreed(GOOD)])
    found = load_donation_reviews()
    assert list(found.names.values()) == names[::-1]
    assert {*found.pairs.values()} == {*pairs}
    assert list(found.sums.values()) == [agreed(GOOD)]


@pytest.mark.parametrize(
    "bad",
    [
        "見本太郎",
        f"{PDF}\t1\t0\t指紋\t甲組合\t見本太郎",
        f"{PDF}\t1\t1\t指紋\t\t見本太郎",
        f"{PDF}\t1\t1\t指紋\t見本太郎\t",
        f"{PDF}\t1\t1\t\t見本太郎\t見本太郎",
        f"{PDF}\t1\t01\t指紋\t見本太郎\t見本太郎",
        f"{PDF}\t1\t1\t指紋\t指紋\t見本 太郎",
        f"{PDF}\t1\t1\t指紋\t見本太郎\t見本太郎\t",
        f"{PDF}\t1\t2\t指紋\t見本太郎\t見本太郎",  # 上の行と同じ所
    ],
)
def test_a_broken_file_stops_without_showing_the_text(folder: Path, bad: str) -> None:
    save_names([name(ONE, 2, "甲組合")])
    stops(donation_reviews.NAMES_FILE, bad)


def stops(path: Path, bad: str) -> None:
    path.write_text(path.read_text("utf-8") + bad + "\n\n", "utf-8")
    with pytest.raises(FigureError) as error:
        load_donation_reviews()
    assert "3 行目" in str(error.value)
    assert "太郎" not in str(error.value)


@pytest.mark.parametrize(
    "bad",
    [
        "R7\t見本太郎",
        "R7\tみほん党\t甲\t乙\t別の会社\t\t見本太郎",
        "R7\tみほん党\t甲\t乙\t見本太郎\t\t指紋",
        "R7\tみほん党\t甲\t乙\t同じ会社\t見本太郎\t指紋",
    ],
)
def test_a_broken_pair_stops_too(folder: Path, bad: str) -> None:
    save_pairs([pair(PAIR, A, B)])
    stops(donation_reviews.PAIRS_FILE, bad)


@pytest.mark.parametrize(
    "bad", ["R7\t見本太郎", "R7\tみほん党\t見本太郎\t指紋", "R7\tみほん党\t-1\t見本太郎"]
)
def test_a_broken_sum_stops_too(folder: Path, bad: str) -> None:
    save_sums([agreed(GOOD)])
    stops(donation_reviews.SUMS_FILE, bad)


@pytest.mark.parametrize("path", ["NAMES_FILE", "PAIRS_FILE", "SUMS_FILE"])
def test_other_columns_stop(folder: Path, path: str) -> None:
    file: Path = getattr(donation_reviews, path)
    file.parent.mkdir(parents=True)
    file.write_text("見本太郎\n", "utf-8")
    with pytest.raises(FigureError, match="列が違う") as error:
        load_donation_reviews()
    assert "太郎" not in str(error.value)


@pytest.mark.parametrize(
    ("first", "second", "verdict", "keep"),
    [
        (B, A, Verdict.DIFFERENT, ""),
        (A, A, Verdict.DIFFERENT, ""),
        (A, B, Verdict.DIFFERENT, A),
        (A, B, Verdict.SAME, ""),
        (A, B, Verdict.SAME, C),
    ],
)
def test_a_pair_that_says_nothing_cannot_be_made(
    first: str, second: str, verdict: Verdict, keep: str
) -> None:
    if (first, second) == (B, A):
        first, second = max(A, B), min(A, B)
    elif first != second:
        first, second = min(A, B), max(A, B)
    with pytest.raises(ValueError):
        PairReview(*KEY, first, second, verdict, keep, "")


# 会社・団体と、政治団体の記録


BOTH = COMPANY_RECORDS, POLITICAL_RECORDS


def save_all(records: Records) -> None:
    save_names([name(ONE, 1, "甲組合")], records)
    save_pairs([pair(PAIR, A, B, A), pair(PAIR, B, C)], records)
    save_sums([agreed(GOOD)], records)


def files() -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in Path("data/readings").iterdir()}


@pytest.mark.parametrize(("mine", "theirs"), [BOTH, BOTH[::-1]])
def test_each_kind_writes_only_its_own_files(folder: Path, mine: Records, theirs: Records) -> None:
    save_all(mine)
    before = files()
    assert set(before) == {p.name for p in (mine.names, mine.pairs, mine.sums)}
    assert load_donation_reviews(theirs) == DonationReviews()
    save_all(theirs)
    assert len(files()) == 6
    assert {k: v for k, v in files().items() if k in before} == before
    assert load_donation_reviews(mine) == load_donation_reviews(theirs)  # 言葉だけが違う
    words = theirs.pairs.read_text("utf-8")
    assert theirs.same in words and mine.same not in words


@pytest.mark.parametrize(("mine", "theirs"), [BOTH, BOTH[::-1]])
def test_pairs_in_the_place_of_the_other_kind_stop(
    folder: Path, mine: Records, theirs: Records
) -> None:
    save_pairs([pair(PAIR, A, B, A)], mine)
    mine.pairs.rename(theirs.pairs)
    with pytest.raises(FigureError, match="決めていない言葉") as error:
        load_donation_reviews(theirs)
    assert theirs.pairs.name in str(error.value)
    assert "甲" not in str(error.value)


@pytest.mark.parametrize("which", ["names", "pairs", "sums"])
def test_a_broken_political_file_stops_without_showing_the_text(folder: Path, which: str) -> None:
    save_all(POLITICAL_RECORDS)
    path: Path = getattr(POLITICAL_RECORDS, which)
    good = path.read_text("utf-8")
    head, first, *_ = good.splitlines()
    for bad in (
        good.replace(head, "見本太郎"),  # 列が違う
        f"{head}\n{first.rsplit(chr(9), 1)[0]}\n",  # 欄が欠ける
        f"{head}\n{first}\n{first}\n",  # 同じ記録が2つ
        f"{head}\n{first}\t見本太郎\n",
    ):
        path.write_text(bad, "utf-8")
        with pytest.raises(FigureError) as error:
            load_donation_reviews(POLITICAL_RECORDS)
        assert path.name in str(error.value)
        assert "太郎" not in str(error.value) and "甲" not in str(error.value)
        assert load_donation_reviews() == DonationReviews()  # 会社の側は、止まらない


def test_what_is_not_used_is_told_with_the_file_of_its_kind() -> None:
    record = name(ONE, 1, "甲組合", sha256="別の指紋")
    v, reviews = view(PAIR, [record], [replace(pair(PAIR, A, B, A), basis="前")], [agreed(GOOD)])
    for records in BOTH:
        told = review_problems([v], reviews, records)
        assert len(told) == 3
        for text, path in zip(told, (records.names, records.pairs, records.sums), strict=True):
            assert str(path) in text
