"""区分が「不明」のページを、2つの手がかりで決める。数字と名前は作り物。"""

import hashlib
import json
import runpy
import warnings
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from seiji_shikin import donors, sorting, unsorted
from seiji_shikin.donations import PageRead, Way, save_reads
from seiji_shikin.fetch import FetchError
from seiji_shikin.lines import Kind, Line
from seiji_shikin.sorting import Donor, Page, Verdict
from seiji_shikin.unsorted import (
    READS_FILE,
    Clues,
    apply,
    load_amounts,
    load_answers,
    refusal,
    waiting,
)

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


def test_a_page_without_a_form_number_is_not_opened_by_any_clue() -> None:
    """様式の番号が読めないページは、答えと金額がそろっていても、寄附の明細とは言えない。"""
    pages = listed(G, None, G)
    pages[2] = sheet(3, None, None)
    clues = Clues(
        {A: "a"},
        {(A, 3): (G, "a")},
        {(A, 3): (frozenset({5}), "a")},
        {(A, 2): (1, "a"), (A, 4): (2, "a")},
        {KEY: 8},
    )
    assert waiting(pages) == []
    assert refusal(KEY, pages, clues)
    assert apply({KEY: pages}, clues) == {KEY: pages}
    # 番号が読めていれば、同じ手がかりで開く
    assert political(listed(G, None, G), clues) == [2, 3, 4]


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


# ---- 命令。元のファイルを置いて、本物の経路を通す


def total_line(kind: Kind, amount: int | None) -> Line:
    return Line(kind, "", amount)


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ([total_line(Kind.PAGE_TOTAL, 7)], 7),
        ([total_line(Kind.PAGE_TOTAL, 7), total_line(Kind.OTHER, 2)], 9),
        ([], None),
        ([total_line(Kind.TOTAL, 7)], None),
        ([total_line(Kind.PAGE_TOTAL, None)], None),
        ([total_line(Kind.PAGE_TOTAL, 7), total_line(Kind.PAGE_TOTAL, 7)], None),
        ([total_line(Kind.PAGE_TOTAL, 7), total_line(Kind.OTHER, None)], None),
        ([total_line(Kind.PAGE_TOTAL, 7), *[total_line(Kind.OTHER, 1)] * 2], None),
    ],
)
def test_the_total_of_a_page_is_used_only_when_it_is_sure(
    tmp_path: Path, lines: list[Line], expected: int | None
) -> None:
    path = tmp_path / "reads.tsv"
    row = Line(Kind.ROW, "みほん連盟", 7, "7-1-1")
    save_reads(path, {(A, 4): PageRead("a", Way.SOFT, (row, *lines))})
    assert unsorted._subtotals(path) == {(A, 4): (expected, "a")}


def place_files(whole: int) -> str:
    """PDF・台帳・総括表・政治団体の読み。4と6が政治団体、5が不明。"""
    pdf = sorting.PDFS / A
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"first")
    sha256 = hashlib.sha256(b"first").hexdigest()
    READS_FILE.parent.mkdir(parents=True, exist_ok=True)
    record = {"url": "", "contents": "", "fetched_on": "", "sha256": sha256, "size": 5, "pages": 9}
    Path("data/manifest.json").write_text(json.dumps({A: record}), "utf-8")
    head = "年\t団体\t個人\t会社・団体\t政治団体\t小計\n"
    Path("data/donor_totals.tsv").write_text(
        f"{head}{KEY[0]}\t{KEY[1]}\t1\t9999\t{whole}\t{whole + 10000}\n", "utf-8"
    )
    save_reads(
        READS_FILE,
        {
            (A, n): PageRead(sha256, Way.SOFT, (total_line(Kind.PAGE_TOTAL, amount),))
            for n, amount in ((4, 100), (6, 20))
        },
    )
    return sha256


def test_the_commands_from_the_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    pages = [*listed(P, C, G, None, G)]
    asked_for: list[list[tuple[Path, int]]] = []

    def amounts(places: list[tuple[Path, int]]) -> list[set[int]]:
        asked_for.append(places)
        return [{0, 3, 50} for _ in places]

    def run(command: str) -> int:
        monkeypatch.setattr("sys.argv", ["unsorted", command])
        return unsorted.main()

    monkeypatch.setattr(sorting, "load_sorted", lambda: {KEY: pages})
    monkeypatch.setattr(donors, "read_totals", amounts)
    sha256 = place_files(170)

    # 答えが「政治団体」で、今の PDF を見たものでなければ、金額も読まない
    assert run("read") == 1
    assert f"{A}\t5\t？\t{sha256}" in capsys.readouterr().out
    for donor, seen in (("個人", sha256), ("会社・団体", sha256), ("政治団体", "0" * 64)):
        unsorted.ANSWERS_FILE.write_text(f"{HEAD}{A}\t5\t{donor}\t{seen}\n", "utf-8")
        assert run("read") == 1 and asked_for == []
    unsorted.ANSWERS_FILE.write_text(f"{HEAD}{A}\t5\t政治団体\t{sha256}\n", "utf-8")
    assert run("check") == 1 and sorting.load_all() == {KEY: pages}
    assert run("read") == 0
    assert asked_for == [[(sorting.PDFS / A, 5)]]
    assert load_amounts(unsorted.AMOUNTS_FILE) == {(A, 5): (frozenset({0, 3, 50}), sha256)}
    capsys.readouterr()
    assert run("check") == 0
    assert "政治団体と決まった" in capsys.readouterr().out
    assert [p.page for p in sorting.load_all()[KEY] if p.reason.endswith("政治団体")] == [4, 5, 6]

    # 前に読んだ数字は残す。政治団体でないと答えたページの分は落とす
    old = (frozenset({1}), sha256)
    unsorted.save_amounts(unsorted.AMOUNTS_FILE, {(A, 8): old, (A, 9): old})
    right = unsorted.ANSWERS_FILE.read_text("utf-8")
    unsorted.ANSWERS_FILE.write_text(f"{right}{A}\t9\t個人\t{sha256}\n", "utf-8")
    assert run("read") == 1
    assert set(load_amounts(unsorted.AMOUNTS_FILE)) == {(A, 5), (A, 8)}
    unsorted.ANSWERS_FILE.write_text(right, "utf-8")

    # 総括表の政治団体の額と合わない
    place_files(171)
    assert run("check") == 1 and sorting.load_all() == {KEY: pages}

    # PDF が手元で替われば、読まずに止まる。台帳も替われば、前の答えと金額は使わない
    place_files(170)
    (sorting.PDFS / A).write_bytes(b"second")
    assert run("read") == 1 and len(asked_for) == 2
    manifest = Path("data/manifest.json")
    new = hashlib.sha256(b"second").hexdigest()
    manifest.write_text(manifest.read_text("utf-8").replace(sha256, new), "utf-8")
    assert run("check") == 1 and sorting.load_all() == {KEY: pages}


@pytest.mark.parametrize(
    ("pdf", "page", "sha256"),
    [
        ("見本次郎", "5", "0" * 64),
        (A, "0", "0" * 64),
        (A, "5", "見本次郎"),
        (A, "5", ""),
    ],
)
def test_a_note_in_the_answers_stops_and_is_not_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pdf: str, page: str, sha256: str
) -> None:
    monkeypatch.chdir(tmp_path)
    place_files(170)
    unsorted.ANSWERS_FILE.write_text(f"{HEAD}{pdf}\t{page}\t個人\t{sha256}\n", "utf-8")
    with pytest.raises(FetchError, match="2 行目") as error:
        unsorted.load_clues()
    assert "見本次郎" not in str(error.value)


def test_the_answers_in_git_are_well_formed() -> None:
    unsorted.load_clues()


def test_a_broken_file_is_told_as_one_kind_of_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ページを開く入口が、約束の形で断れるように。"""
    monkeypatch.chdir(tmp_path)
    sha256 = place_files(170)
    unsorted.ANSWERS_FILE.write_bytes(f"{HEAD}{A}\t5\t政治団体\t{sha256}\n".encode("cp932"))
    with pytest.raises(FetchError, match="文字コード"):
        unsorted.load_clues()
    unsorted.ANSWERS_FILE.write_text(f"{HEAD}{A}\t5\t政治団体\t{sha256}\n", "utf-8")
    for broken in (b"broken\n", READS_FILE.read_bytes() + "見本".encode("cp932")):
        READS_FILE.write_bytes(broken)
        with pytest.raises(FetchError):
            unsorted.load_clues()


def test_an_old_answer_is_told_and_stops_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """集め直しで PDF が替わるか無くなっても、会社・団体の命令まで止めない。"""
    monkeypatch.chdir(tmp_path)
    sha256 = place_files(170)
    pages = listed(P, C, G, None, G)
    monkeypatch.setattr(sorting, "load_sorted", lambda: {KEY: pages})
    monkeypatch.setattr("sys.argv", ["unsorted", "check"])
    gone = A.replace("a.pdf", "gone.pdf")
    rows = f"{A}\t5\t政治団体\t{'0' * 64}\n{gone}\t99\t政治団体\t{sha256}\n"
    rows += f"{A}\t55\t政治団体\t{sha256}\n"  # ページの打ち間違い
    unsorted.ANSWERS_FILE.write_text(HEAD + rows, "utf-8")
    assert sorting.load_all() == {KEY: pages}
    assert unsorted.main() == 1
    told = capsys.readouterr().out
    assert "の 2 行目は" in told and "の 3 行目は" in told and "の 4 行目は" in told
    assert f"{A}\t5\t？\t{sha256}" in told


def test_check_tells_every_unknown_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """前後が政治団体でない「不明」は、答えても決まらない。だまって成功にしない。"""
    monkeypatch.chdir(tmp_path)
    place_files(170)
    monkeypatch.setattr(sorting, "load_sorted", lambda: {KEY: listed(P, C, None, G)})
    monkeypatch.setattr("sys.argv", ["unsorted", "check"])
    assert unsorted.main() == 1
    told = capsys.readouterr().out
    assert f"{A} の 4 ページ" in told and "に書く行" not in told


def test_the_sorting_command_uses_one_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """直に動かしても、答えで決まったページが「不明」のまま出ない。"""
    monkeypatch.setattr(sorting, "main", lambda: 7)
    with warnings.catch_warnings(), pytest.raises(SystemExit) as stopped:
        warnings.simplefilter("ignore", RuntimeWarning)
        runpy.run_module("seiji_shikin.sorting", run_name="__main__")
    assert stopped.value.code == 7
