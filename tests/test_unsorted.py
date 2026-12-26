"""区分が「不明」のページを、2つの手がかりで決める。数字と名前は作り物。"""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from seiji_shikin import sorting, unsorted
from seiji_shikin.fetch import FetchError
from seiji_shikin.sorting import Donor, Page, Verdict
from seiji_shikin.unsorted import Clues, apply, load_amounts, load_answers, refusal, waiting

KEY = ("R7", "みほん党本部")
A, B = "R7/みほん党本部/a.pdf", "R7/みほん党本部/b.pdf"


def sheet(number: int, donor: Donor | None, form: int | None = 7, pdf: str = A) -> Page:
    if form != 7:
        return Page(pdf, number, form, Verdict.SKIP if form else Verdict.UNKNOWN, "")
    verdict = {None: Verdict.UNKNOWN, Donor.PERSON: Verdict.SKIP}.get(donor, Verdict.READ)
    return Page(pdf, number, 7, verdict, f"寄附の内訳：{donor}" if donor else "確かめられない")


P, C, G = Donor.PERSON, Donor.COMPANY, Donor.POLITICAL


def listed(*donors: Donor | None) -> list[Page]:
    return [
        sheet(1, None, 3),
        *(sheet(n, d) for n, d in enumerate(donors, start=2)),
        sheet(90, None, 13),
    ]


# 2 個人、3 会社・団体、4 政治団体、5 不明、6 政治団体、7・8 不明、9 政治団体
PAGES = listed(P, C, G, None, G, None, None, G)
CLUES = Clues(
    {A: "a", B: "b"},
    {(A, n): (G, "a") for n in (5, 7, 8)},
    {
        (A, 5): (frozenset({0, 75, 600}), "a"),
        (A, 7): (frozenset({75, 150}), "a"),
        (A, 8): (frozenset({3, 300}), "a"),
    },
    {(A, 4): (1000, "a"), (A, 6): (2000, "a"), (A, 9): (500, "a")},
    {KEY: 4550},
)


def political(pages: list[Page], clues: Clues) -> list[int]:
    return [p.page for p in apply({KEY: pages}, clues)[KEY] if p.reason.endswith("政治団体")]


def test_both_clues_open_the_pages() -> None:
    assert refusal(KEY, PAGES, CLUES) == ""
    after = apply({KEY: PAGES}, CLUES)[KEY]
    assert political(PAGES, CLUES) == [4, 5, 6, 7, 8, 9]
    assert [p for p in after if p.page not in (5, 7, 8)] == [
        p for p in PAGES if p.page not in (5, 7, 8)
    ]
    assert all(p.verdict is Verdict.READ for p in after if p.page in (5, 7, 8))


def answers(**changes: tuple[Donor, str]) -> Clues:
    return replace(
        CLUES, answers={**CLUES.answers, **{(A, int(k[1:])): v for k, v in changes.items()}}
    )


def without(field: str, page: int) -> Clues:
    kept = {k: v for k, v in getattr(CLUES, field).items() if k != (A, page)}
    return replace(CLUES, **{field: kept})


BROKEN: dict[str, Clues] = {
    "2ページだけ見た": without("answers", 8),
    "金額を読んでいない": without("amounts", 7),
    "個人と答えた": answers(p5=(P, "a")),
    "会社・団体と答えた": answers(p5=(C, "a")),
    "見たあとに PDF が替わった": answers(p5=(G, "前")),
    "全部のあとに PDF が替わった": replace(CLUES, digests={A: "新"}),
    "今の PDF が分からない": replace(CLUES, digests={}),
    "総括表と1円違う": replace(CLUES, totals={KEY: 4551}),
    "総括表の額が無い": replace(CLUES, totals={}),
    "小計を読んでいないページ": without("subtotals", 6),
    "小計が読めない": replace(CLUES, subtotals={**CLUES.subtotals, (A, 6): (None, "a")}),
    "小計が古い PDF のもの": replace(CLUES, subtotals={**CLUES.subtotals, (A, 6): (2000, "前")}),
    "数が無い": replace(CLUES, amounts={**CLUES.amounts, (A, 5): (frozenset(), "a")}),
    "数が古い PDF のもの": replace(
        CLUES, amounts={**CLUES.amounts, (A, 5): (frozenset({600}), "前")}
    ),
    # 600+150+300 と 675+75+300
    "合う組が2つ": replace(CLUES, amounts={**CLUES.amounts, (A, 5): (frozenset({600, 675}), "a")}),
    "組が多すぎる": replace(
        CLUES,
        amounts={
            (A, n): (frozenset([*range(1000, 1030), x]), "a")
            for n, x in ((5, 600), (7, 150), (8, 300))
        },
    ),
}


@pytest.mark.parametrize("clues", BROKEN.values(), ids=BROKEN)
def test_one_missing_clue_leaves_every_page_unknown(clues: Clues) -> None:
    assert refusal(KEY, PAGES, clues)
    assert apply({KEY: PAGES}, clues) == {KEY: PAGES}


@pytest.mark.parametrize(
    "pages",
    [
        listed(P, None, G, G),  # 個人との境目
        listed(P, C, None, G),  # 会社・団体との境目
        listed(P, G, None),  # 後ろが、寄附の明細ではない
        listed(None, G),
        listed(G, None, P),
        listed(G, None, None, C),
    ],
)
def test_a_page_beside_another_kind_is_never_opened(pages: list[Page]) -> None:
    assert waiting(pages) == []
    everything = Clues(
        {A: "a"},
        {(A, p.page): (G, "a") for p in pages},
        {(A, p.page): (frozenset({0}), "a") for p in pages},
        {(A, p.page): (0, "a") for p in pages},
        {KEY: 0},
    )
    assert apply({KEY: pages}, everything) == {KEY: pages}


def test_a_page_without_a_form_number_between_them_stops_everything() -> None:
    pages = [*PAGES[:-1], sheet(10, None, None), sheet(11, G), PAGES[-1]]
    assert refusal(KEY, pages, replace(CLUES, subtotals={**CLUES.subtotals, (A, 11): (0, "a")}))


def test_a_decided_page_is_not_changed_by_an_answer() -> None:
    clues = answers(p2=(G, "a"), p3=(G, "a"))
    after = {p.page: p.reason for p in apply({KEY: PAGES}, clues)[KEY]}
    assert after[2].endswith("個人") and after[3].endswith("会社・団体")


def test_another_year_is_not_opened() -> None:
    old = {("R6", KEY[1]): PAGES}
    assert apply(old, replace(CLUES, totals={("R6", KEY[1]): 4550})) == old


HEAD = "pdf\tpage\tdonor\tsha256\n"


@pytest.mark.parametrize(
    "text",
    [
        "pdf\tpage\n",
        HEAD + "a.pdf\t1\t見本太郎\tx\n",
        HEAD + "a.pdf\t一\t政治団体\tx\n",
        HEAD + "a.pdf\t1\t政治団体\n",
        HEAD + "\na.pdf\t1\t政治団体\tx\n",
        HEAD + "a.pdf\t1\t政治団体\tx\na.pdf\t1\t個人\tx\n",
    ],
)
def test_a_broken_answer_stops_without_showing_the_text(text: str, tmp_path: Path) -> None:
    path = tmp_path / "seen.tsv"
    path.write_text(text, "utf-8")
    with pytest.raises(FetchError) as caught:
        load_answers(path)
    assert "見本太郎" not in str(caught.value)


def test_amounts_are_saved_and_loaded(tmp_path: Path) -> None:
    path = tmp_path / "amounts.tsv"
    unsorted.save_amounts(path, CLUES.amounts)
    assert load_amounts(path) == CLUES.amounts
    assert load_amounts(tmp_path / "none.tsv") == {}


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[str], None]:
    """本物の入口（load_all）を通す。答えのファイルだけを、作り物に替える。"""
    path: Path = tmp_path / "seen.tsv"
    monkeypatch.setattr(sorting, "load_sorted", lambda: {KEY: PAGES})
    monkeypatch.setattr(unsorted, "load_clues", lambda: replace(CLUES, answers=load_answers(path)))
    monkeypatch.setattr(unsorted, "ANSWERS_FILE", path)

    def write(donor: str) -> None:
        rows = "".join(f"{A}\t{n}\t{donor}\ta\n" for n in (5, 7, 8))
        path.write_text(HEAD + rows, "utf-8")

    return write


def test_the_gate_uses_the_answers(asked: Callable[[str], None]) -> None:
    assert sorting.load_all() == {KEY: PAGES}  # 答えがまだ無い
    asked("個人")
    assert sorting.load_all() == {KEY: PAGES}
    asked("政治団体")
    assert sorting.load_all() == apply({KEY: PAGES}, CLUES)


def test_company_pages_do_not_change_by_the_answers() -> None:
    from seiji_shikin.donations import sections_of

    assert sections_of({KEY: PAGES}) == sections_of(apply({KEY: PAGES}, CLUES))
