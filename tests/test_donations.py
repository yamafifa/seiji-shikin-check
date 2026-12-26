"""会社・団体の寄附の読み。会社の名前は作り物。最後の2つだけ、本物のファイルを見る。"""

import argparse
import io
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from seiji_shikin import donations
from seiji_shikin.check import Result, check_donations
from seiji_shikin.collect import FUND, HEADQUARTERS, REPORT, File, Listing, Sources, Year
from seiji_shikin.donation_reviews import DonationReviews, load_donation_reviews
from seiji_shikin.donations import (
    DONATIONS_FILE,
    SCREEN_FILE,
    STOPPED,
    PageRead,
    Place,
    Reads,
    Section,
    Stated,
    View,
    Way,
    add_talk,
    agree,
    check,
    companies,
    donation_bytes,
    gifts_of,
    hide_names,
    is_organization,
    is_pending,
    load_reads,
    make_from_files,
    make_screen,
    plain,
    print_check,
    read_soft,
    save_reads,
    sections_of,
    settle,
    similar_names,
    view_of,
)
from seiji_shikin.fetch import FetchError, one_writer
from seiji_shikin.figures import FigureError
from seiji_shikin.lines import DITTO, Kind, Line
from seiji_shikin.pages import LayoutError
from seiji_shikin.sorting import PDFS, NotConfirmedError, Page, Verdict

A, B, C = "R7/みほん協会/a.pdf", "R7/みほん協会/b.pdf", "R7/みほん協会/c.pdf"
DIGESTS = {A: "指紋a", B: "指紋b", C: "指紋c"}
PLACES: tuple[Place, ...] = ((A, 8), (A, 9), (B, 1), (B, 2))
SECTION = Section("R7", "みほん協会", PLACES)
TOTAL = 3700


def row(name: str, amount: int | None, date: str = "7-1-1") -> Line:
    return Line(Kind.ROW, name, amount, date)


def end(kind: Kind, amount: int | None) -> Line:
    return Line(kind, "", amount)


def page(pdf: str, *lines: Line, way: Way = Way.SOFT) -> PageRead:
    return PageRead(DIGESTS[pdf], way, lines)


def good() -> Reads:
    """PDF をまたいで、ページの終わりから次のページの頭へ「〃」が続く、4ページの明細。"""
    return {
        (A, 8): page(
            A,
            row("甲株式会社", 100),
            row(DITTO, 200),
            end(Kind.SUBTOTAL, 300),
            row("乙(株)", 400),
            end(Kind.PAGE_TOTAL, 700),
        ),
        (A, 9): page(A, row("丙組合", 500), row(DITTO, 100), end(Kind.PAGE_TOTAL, 600)),
        (B, 1): page(
            B,
            row(DITTO, 50),
            end(Kind.SUBTOTAL, 650),
            row("丁連盟", 250),
            end(Kind.PAGE_TOTAL, 300),
        ),
        (B, 2): page(
            B,
            row("乙株式会社", 1000),
            end(Kind.PAGE_TOTAL, 1000),
            end(Kind.OTHER, 1100),
            end(Kind.TOTAL, 3700),
        ),
    }


def change(reads: Reads, place: Place, lines: Callable[[list[Line]], list[Line]]) -> Reads:
    return reads | {place: replace(reads[place], lines=tuple(lines(list(reads[place].lines))))}


# ---- 55：ファイルの形


def saved(reads: Reads, path: Path) -> Reads:
    save_reads(path, reads)
    return load_reads(path)


def test_saving_and_loading_gives_the_same(tmp_path: Path) -> None:
    reads = good() | {(C, 1): PageRead(DIGESTS[C], Way.SOFT, (), STOPPED)}
    path = tmp_path / "a.tsv"
    assert saved(reads, path) == reads
    before = path.read_bytes()
    save_reads(path, load_reads(path))
    assert path.read_bytes() == before


def test_there_is_no_place_for_a_person_or_an_address(tmp_path: Path) -> None:
    path = tmp_path / "a.tsv"
    save_reads(path, good())
    head = path.read_text("utf-8").splitlines()[0].split("\t")
    assert head == HEAD.split("\t")


def test_unreadable_is_not_zero_and_not_the_same_mark(tmp_path: Path) -> None:
    lines = (row("甲組合", 0), row(DITTO, None), row("", 5, ""), end(Kind.PAGE_TOTAL, None))
    reads = {(A, 8): PageRead("x", Way.TALK, lines)}
    assert saved(reads, tmp_path / "a.tsv") == reads


@pytest.mark.parametrize("name", ['"甲"組合', '"甲組合', "甲\t組合", "甲'組合,\\", "=甲組合"])
def test_a_strange_name_neither_loses_nor_joins_rows(name: str, tmp_path: Path) -> None:
    reads = {(A, 8): page(A, row(name, 1), row("乙組合", 2), end(Kind.PAGE_TOTAL, 3))}
    assert saved(reads, tmp_path / "a.tsv") == reads


def test_a_name_over_two_lines_is_not_written(tmp_path: Path) -> None:
    for name in ("見本\n太郎", "見本太郎\r"):
        with pytest.raises(FigureError) as error:
            save_reads(tmp_path / "a.tsv", {(A, 8): page(A, row(name, 1))})
        assert "見本" not in str(error.value)
    assert not (tmp_path / "a.tsv").exists()


HEAD = "pdf\tpage\tline\tkind\tname\tamount\tdate\tmethod\tstopped\tsha256"
GOOD = "a.pdf\t1\t1\trow\t甲組合\t5\t7-1-1\tソフト\t\tx"
SECOND = GOOD.replace("\t1\trow", "\t2\trow")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (f"{HEAD}\t代表者\n{GOOD}\t見本太郎\n", "列が違う"),
        (f"{HEAD}\n{GOOD}\t見本太郎\n", "2 行目の欄の数"),
        (f"{HEAD}\n{GOOD}\n{GOOD}\n", "3 行目"),
        (
            f"{HEAD}\n{SECOND}\n",
            "2 行目",
        ),
        (f"{HEAD}\n{GOOD}\n\n{GOOD}\n", "3 行目が空"),
        (f"{HEAD}\n{GOOD.replace('甲組合', '')}\n", "2 行目"),
        (f"{HEAD}\n{GOOD.replace('row', 'item')}\n", "2 行目"),
        (f"{HEAD}\n{GOOD.replace('row', 'subtotal')}\n", "2 行目"),
        (f"{HEAD}\n{GOOD.replace('7-1-1', '見本太郎')}\n", "2 行目"),
        (f"{HEAD}\n{GOOD.replace('7-1-1', '')}\n", "2 行目"),
        (f"{HEAD}\n{GOOD.replace(chr(9) + '5', chr(9) + '見本太郎')}\n", "2 行目"),
        (f"{HEAD}\n{GOOD.replace(chr(9) + '5', chr(9) + '-5')}\n", "2 行目"),
        (f"{HEAD}\n{GOOD.replace(chr(9) + '5', chr(9))}\n", "2 行目"),
        (f"{HEAD}\n{GOOD.replace('ソフト', '見本太郎')}\n", "2 行目"),
        (f"{HEAD}\na.pdf\t1\t0\t\t\t\t\tソフト\t見本太郎\tx\n", "2 行目"),
        (f"{HEAD}\na.pdf\t1\t0\t\t見本太郎\t\t\tソフト\t{STOPPED}\tx\n", "2 行目"),
        (f"{HEAD}\n{GOOD}\na.pdf\t1\t0\t\t\t\t\tソフト\t{STOPPED}\tx\n", "3 行目"),
        (f"{HEAD}\n" + f"a.pdf\t1\t0\t\t\t\t\tソフト\t{STOPPED}\tx\n" * 2, "3 行目"),
        (
            f"{HEAD}\n{GOOD}\n{SECOND[:-1]}y\n",
            "3 行目",
        ),
    ],
)
def test_a_broken_file_stops_without_showing_the_text(
    text: str, message: str, tmp_path: Path
) -> None:
    path = tmp_path / "a.tsv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(FigureError, match=message) as error:
        load_reads(path)
    assert "見本" not in str(error.value)
    assert "甲" not in str(error.value)


# ---- 56：読むページと検算


def sheet(number: int, form: int | None, donor: str = "") -> Page:
    if form is None or donor == "不明":
        return Page(A, number, form, Verdict.UNKNOWN, "")
    verdict = Verdict.READ if donor in ("会社・団体", "政治団体") else Verdict.SKIP
    return Page(A, number, form, verdict, f"寄附の内訳：{donor}")


def test_only_company_pages_of_the_year_are_read() -> None:
    company = "会社・団体"
    donors = ["個人", "個人", company, company, "政治団体"]
    pages = [sheet(n, 7, d) for n, d in enumerate(donors, 1)] + [sheet(6, 13)]
    found = sections_of({("R7", "甲"): pages, ("R6", "甲"): pages, ("R7", "乙"): []})
    assert found == [Section("R7", "甲", ((A, 3), (A, 4))), Section("R7", "乙", ())]


@pytest.mark.parametrize(
    ("pages", "unknown"),
    [
        # 個人と会社の間、会社の途中、会社の後ろの分からないページは、会社かもしれない
        ([(7, "個人"), (7, "不明"), (7, "会社・団体"), (7, "政治団体")], 1),
        ([(7, "会社・団体"), (7, "不明"), (7, "会社・団体")], 1),
        ([(7, "会社・団体"), (7, "不明"), (7, "政治団体")], 1),
        ([(6, ""), (None, ""), (7, "会社・団体")], 1),
        ([(7, "会社・団体"), (None, ""), (10, "")], 1),
        ([(7, "不明")], 1),
        # 並びの決まりから、会社ではないと分かる
        ([(7, "会社・団体"), (7, "政治団体"), (7, "不明"), (7, "政治団体")], 0),
        ([(7, "不明"), (7, "個人"), (7, "会社・団体")], 0),
        ([(7, "会社・団体"), (13, ""), (None, ""), (15, "")], 0),
        ([(2, ""), (None, ""), (3, ""), (7, "会社・団体")], 0),
    ],
)
def test_pages_that_may_be_a_company_are_counted(
    pages: list[tuple[int | None, str]], unknown: int
) -> None:
    listed = [sheet(n, form, donor) for n, (form, donor) in enumerate(pages, 1)]
    section = sections_of({("R7", "甲"): listed})[0]
    assert section.unknown == unknown
    assert bool(section.gaps) == (pages[1:2] == [(7, "不明")] and pages[0][1] == pages[-1][1])


def test_ditto_continues_over_the_next_pdf() -> None:
    checked = check(SECTION, good(), TOTAL)
    assert checked.result is Result.MATCH
    assert [p.result for p in checked.pages.values() if p] == [Result.MATCH] * 4


def lost_row(reads: Reads) -> Reads:
    return change(reads, (A, 8), lambda lines: lines[1:])


def lost_page_total(reads: Reads) -> Reads:
    return change(reads, (A, 9), lambda lines: lines[:-1])


def lost_digit(reads: Reads) -> Reads:
    """いちばん左のけたの列が、行からも小計からも消えた（1000 と 3700 の千の位）。"""

    def cut(lines: list[Line]) -> list[Line]:
        return [replace(x, amount=x.amount and x.amount % 1000) for x in lines]

    return change(reads, (B, 2), cut)


def lost_digit_everywhere(reads: Reads) -> Reads:
    """式は全部成り立ったまま、どの金額も10分の1。総括表と比べて分かる。"""
    for place in PLACES:
        reads = change(
            reads, place, lambda lines: [replace(x, amount=(x.amount or 0) // 10) for x in lines]
        )
    return reads


def lost_second_pdf(reads: Reads) -> Reads:
    return {place: read for place, read in reads.items() if place[0] == A}


def lost_one_page(reads: Reads) -> Reads:
    return {place: read for place, read in reads.items() if place != (A, 9)}


def stopped_page(reads: Reads) -> Reads:
    return reads | {(B, 1): PageRead(DIGESTS[B], Way.SOFT, (), STOPPED)}


def unread_other(reads: Reads) -> Reads:
    return change(
        reads, (B, 2), lambda lines: [lines[0], lines[1], end(Kind.OTHER, None), lines[3]]
    )


def wrong_other(reads: Reads) -> Reads:
    """ページごとの式も、合計と総括表も合ったまま、「その他の寄附」だけが違う。"""
    return change(
        reads, (B, 2), lambda lines: [lines[0], lines[1], end(Kind.OTHER, 1000), lines[3]]
    )


def lost_total(reads: Reads) -> Reads:
    return change(reads, (B, 2), lambda lines: lines[:-1])


@pytest.mark.parametrize(
    "broken",
    [
        lost_row,
        lost_page_total,
        lost_digit,
        lost_digit_everywhere,
        lost_second_pdf,
        lost_one_page,
        stopped_page,
        unread_other,
        wrong_other,
        lost_total,
    ],
)
def test_anything_missing_never_adds_up(broken: Callable[[Reads], Reads]) -> None:
    reads = broken(good())
    assert reads != good()
    assert check(SECTION, reads, TOTAL).result is not Result.MATCH


def test_the_pdf_missing_from_the_list_never_adds_up() -> None:
    assert check(replace(SECTION, places=PLACES[:2]), good(), TOTAL).result is not Result.MATCH
    assert check(replace(SECTION, places=PLACES[2:]), good(), TOTAL).result is not Result.MATCH


def test_an_unsorted_page_or_a_different_total_never_adds_up() -> None:
    assert check(replace(SECTION, unknown=1), good(), TOTAL).result is Result.UNKNOWN
    assert check(SECTION, good(), TOTAL + 1).result is Result.MISMATCH


def test_a_mismatch_is_not_hidden_by_an_unread_page() -> None:
    assert check(SECTION, stopped_page(lost_row(good())), TOTAL).result is Result.MISMATCH
    assert check(SECTION, stopped_page(good()), TOTAL).result is Result.UNKNOWN


def test_rows_do_not_continue_over_an_unread_page() -> None:
    reads = lost_one_page(good())
    assert (checked := check(SECTION, reads, TOTAL).pages[B, 1])
    assert checked.result is Result.UNKNOWN  # 「合わない」にはしない
    assert check(replace(SECTION, gaps=frozenset({(B, 1)})), good(), TOTAL).pages[B, 1] == checked


def test_a_page_of_only_a_carried_subtotal() -> None:
    """前のページからの小計だけで、この頁の小計が0のページ。前のページの行と合うときだけ「合う」。"""
    before = [row("甲組合", 1), row(DITTO, 2)]
    only = [end(Kind.SUBTOTAL, 3), end(Kind.PAGE_TOTAL, 0)]
    assert check_donations(only, before).result is Result.MATCH
    assert check_donations(only, None).result is not Result.MATCH
    assert check_donations(only, []).result is not Result.MATCH
    assert check_donations(only, before[:1]).result is Result.MISMATCH
    assert check_donations([only[0], end(Kind.PAGE_TOTAL, 5)], before).result is not Result.MATCH
    assert check_donations([only[0], end(Kind.PAGE_TOTAL, None)], before).result is Result.UNKNOWN
    assert check_donations(only[1:], before).result is Result.UNKNOWN
    assert check_donations([only[0], *only], before).result is Result.UNKNOWN


def test_no_pages_is_fine_only_when_the_total_is_zero() -> None:
    empty = Section("R7", "みほん協会", ())
    assert check(empty, {}, 0).result is Result.MATCH
    assert check(empty, {}, 10).result is Result.UNKNOWN
    assert check(replace(empty, unknown=1), {}, 0).result is Result.UNKNOWN


def test_the_report_shows_numbers_and_pages_but_no_names(
    capsys: pytest.CaptureFixture[str],
) -> None:
    reads = change(
        stopped_page(good()),
        (A, 8),
        lambda lines: [row("見本太郎", None, "6-1-1"), row("", 5, ""), *lines[2:]],
    )
    assert not print_check([SECTION], hide_names(reads), {("R7", "みほん協会"): TOTAL})
    told = capsys.readouterr().out
    assert "読めていない: R7/みほん協会/b.pdf の 1 ページ" in told
    for text in ("4ページ", "金額が読めない 1", "日付が読めない 1", "日付がこの年でない 1"):
        assert text in told
    for text in ("名前が読めない 1", "確かめ中 1", "a.pdf の 8 ページ"):
        assert text in told
    for name in ("見本", "甲", "乙", "丙", "丁"):
        assert name not in told
    assert print_check([SECTION], good(), {("R7", "みほん協会"): TOTAL})
    assert "総括表との差 0 円" in capsys.readouterr().out


# ---- 56：ソフトで読む


@pytest.fixture
def soft(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """読み取りソフトの代わり。渡したページと、渡したときの鍵の空きを覚える。"""
    seen: dict[str, Any] = {"calls": [], "stop_at": None, "gone": set()}
    local = tmp_path / "local"

    def read(pages: dict[str, Any], _: object) -> dict[str, Any]:
        if len(seen["calls"]) == seen["stop_at"]:
            raise KeyboardInterrupt
        with one_writer(local, wait=0):  # 読んでいる間も、ほかの命令は書ける
            pass
        places = [(p.pdf.relative_to(PDFS).as_posix(), p.page) for p in pages.values()]
        seen["calls"].append(places)
        return {
            key: LayoutError("線") if place == (B, 1) else list(good()[place].lines)
            for key, place in zip(pages, places, strict=True)
        }

    def same(path: Path, _: str) -> None:
        if path.relative_to(PDFS).as_posix() in seen["gone"]:
            raise FileNotFoundError

    monkeypatch.setattr(donations, "read_pages", read)
    monkeypatch.setattr(donations, "check_same", same)
    monkeypatch.setattr(donations, "LOCAL", local)
    monkeypatch.setattr(donations, "_CHUNK", 2)
    return seen


def test_every_page_ends_up_read_or_stopped(soft: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "soft.tsv"
    assert read_soft([SECTION], DIGESTS, path) == []
    assert soft["calls"] == [list(PLACES[:2]), list(PLACES[2:])]
    reads = load_reads(path)
    assert set(reads) == set(PLACES)
    assert reads[B, 1] == PageRead(DIGESTS[B], Way.SOFT, (), STOPPED)
    assert reads[A, 8] == good()[A, 8]


def test_it_goes_on_from_where_it_stopped(soft: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "soft.tsv"
    soft["stop_at"] = 1
    with pytest.raises(KeyboardInterrupt):
        read_soft([SECTION], DIGESTS, path)
    assert set(load_reads(path)) == set(PLACES[:2])
    soft["stop_at"] = None
    read_soft([SECTION], DIGESTS, path)
    assert soft["calls"] == [list(PLACES[:2]), list(PLACES[2:])]
    read_soft([SECTION], DIGESTS | {B: "新しい"}, path)  # 替わった PDF だけを読み直す
    assert soft["calls"][2:] == [list(PLACES[2:])]
    assert load_reads(path)[B, 2].sha256 == "新しい"


def test_a_missing_pdf_is_told_and_the_rest_is_read(soft: dict[str, Any], tmp_path: Path) -> None:
    soft["gone"] = {A}
    notes = read_soft([SECTION], DIGESTS, tmp_path / "soft.tsv")
    assert len(notes) == 1
    assert A in notes[0]
    assert set(load_reads(tmp_path / "soft.tsv")) == set(PLACES[2:])


def test_a_page_that_is_not_confirmed_is_refused_before_reading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """個人などのページが一覧にまぎれても、画像を作る所の入口（require_readable）が断る。"""
    monkeypatch.setattr(donations, "check_same", lambda *_: None)
    section = Section("R7", "x", (("R7/みほん/無い.pdf", 1),))
    with pytest.raises(NotConfirmedError):
        read_soft([section], {"R7/みほん/無い.pdf": "x"}, tmp_path / "soft.tsv")
    assert not (tmp_path / "soft.tsv").exists()


# ---- 57：会話の読み


TALK = (
    f"page\t{A}\t8\n"
    "row\t甲(株)\t100\t7-1-1\nrow\t〃\t読めない\t読めない\n"
    "subtotal\t\t300\t\nrow\t（読めない）\t0\t7-2-2\npage_total\t\t700\t\n"
)


def talk(text: str, old: Reads | None = None) -> Reads:
    return add_talk(text.splitlines(keepends=True), [SECTION], DIGESTS, old or {})


def test_a_talk_reading_is_added() -> None:
    lines = talk(TALK)[A, 8].lines
    assert lines == (
        row("甲(株)", 100),
        row(DITTO, None, ""),
        end(Kind.SUBTOTAL, 300),
        row("", 0, "7-2-2"),
        end(Kind.PAGE_TOTAL, 700),
    )


@pytest.mark.parametrize(
    "text",
    [
        TALK + "row\t見本太郎\t1,000\t7-1-1\n",
        TALK + "row\t見本太郎\t1000\n",
        TALK + "見本太郎\n",
        TALK + "page\t見本太郎\t1\n",
        TALK + f"page\t{A}\t1\nrow\t甲\t1\t7-1-1\n",
        TALK + f"page\t{A}\t9\n",
        TALK + TALK,
        "row\t見本太郎\t1\t7-1-1\n",
    ],
)
def test_one_bad_line_adds_nothing_and_shows_no_text(text: str) -> None:
    with pytest.raises(FigureError) as error:
        talk(text)
    assert "見本" not in str(error.value)


def test_a_page_already_read_is_not_overwritten() -> None:
    old = talk(TALK)
    with pytest.raises(FigureError, match="もう読んである"):
        talk(TALK, old)
    changed = {(A, 8): replace(old[A, 8], sha256="前の")}
    assert talk(TALK, changed)[A, 8].sha256 == DIGESTS[A]


def test_only_what_both_readings_say_is_used() -> None:
    first = page(A, row("甲組合", 1, "7-1-1"), row("乙組合", 2, "7-1-2"), row("丙組合", 3, "7-1-3"))
    second = page(
        A, row("甲組含", 1, "7-1-1"), row("乙組合", 9, "7-1-2"), row("丙組合", 3, "7-1-8")
    )
    both = agree(first, second)
    assert both
    assert both.way is Way.TALK
    assert both.lines == (row("", 1), row("乙組合", None, "7-1-2"), row("丙組合", 3, ""))
    assert agree(first, replace(second, lines=second.lines[:2])) is None


def test_the_order_of_the_readings() -> None:
    soft, told = good(), {(A, 8): replace(good()[A, 8], way=Way.TALK)}
    other = {(A, 8): page(A, row("戊組合", 700), end(Kind.PAGE_TOTAL, 700))}

    def used(old: Reads, soft: Reads, first: Reads, second: Reads) -> PageRead | None:
        return settle([SECTION], DIGESTS, old, soft, (first, second))[0].get((A, 8))

    assert used({}, soft, told, told) == told[A, 8]
    assert used({}, soft, told, {}) == soft[A, 8]  # 1回だけでは使わない
    # 手元の読みが無い PC でも、会話の読みがソフトの読みに戻らない
    assert used(told, other, {}, {}) == told[A, 8]
    assert used(soft, other, {}, {}) == other[A, 8]
    assert used(soft, {}, {}, {}) == soft[A, 8]
    result, notes = settle([SECTION], DIGESTS, {}, soft, (told, other))
    assert result[A, 8] == soft[A, 8]
    assert len(notes) == 1


def test_a_page_read_only_once_in_the_conversation_is_told() -> None:
    told = {(A, 8): replace(good()[A, 8], way=Way.TALK)}
    result, notes = settle([SECTION], DIGESTS, {}, {}, (told, {}))
    assert result == {}
    assert len(notes) == 1
    assert "1回しか読んでいない" in notes[0]


def test_old_readings_of_a_replaced_pdf_are_not_used_and_told() -> None:
    result, notes = settle([SECTION], DIGESTS | {B: "新しい"}, good(), good(), ({}, {}))
    assert set(result) == set(PLACES[:2])
    assert len(notes) == 2
    assert all("PDF が替わっている" in note and B in note for note in notes)


# ---- 58：名前


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("甲（株）", "甲株式会社", True),
        ("㈱甲", "株式会社　甲", True),
        ("ＡＢＣ 組合", "ABC組合", True),
        ("(有)甲", "有限会社甲", True),
        ("甲(相)", "甲相互会社", True),
        ("(宗)甲", "宗教法人甲", True),
        ("甲(協)", "甲協同組合", False),
        ("株式会社甲", "甲株式会社", False),
        ("甲株式会社東京支店", "甲株式会社", False),
        ("甲乙株式会社", "甲己株式会社", False),
    ],
)
def test_only_the_decided_short_forms_are_the_same(one: str, other: str, same: bool) -> None:
    assert (plain(one) == plain(other)) is same


@pytest.mark.parametrize(
    "name",
    [
        "見本太郎",
        "佐々木見本",
        "山﨑見本",
        "Ito",
        "見本會",
        "株式会社甲代表取締役見本太郎",
        "",
        "甲會杜",
        # 団体の言葉のあとに、代表者の名前が続くかもしれない
        "見本組合組合長見本太郎",
        "見本銀行見本支店支店長見本太郎",
        "見本商工会議所会頭見本太郎",
        "見本協会専務理事見本太郎",
        "見本株式会社見本太郎",
        "医療法人甲院長見本太郎",
        "一般社団法人見本協会見本太郎",
        "見本太郎会社役員",
        "見本太郎団体職員",
        "甲医療法人見本太郎",
        "株式会社甲工場長見本太郎",
        "株式会社甲部長見本太郎",
        "株式会社甲課長見本太郎",
        "株式会社甲支配人見本太郎",
        "株式会社甲社長見本太郎",
        "見本組合組合長阿部",
        "見本協会阿部",
        "見本株式会社服部",
        # 名前のあとに、また団体の言葉がある
        "協同組合長見本太郎",
        "組合長見本太郎見本組合",
        "支部長見本太郎見本支部",
        "-支部長見本太郎見本支部",
        "見本支店支店長見本太郎見本組合",
        "事務所長見本太郎見本事務所",
        "甲株式会社見本太郎商店",
        "甲協会見本太郎部",
        "副組合長見本太郎見本組合",
        "副支部長見本太郎見本支部",
        "財団長見本太郎見本財団",
        "国立大学法人見本大学学長見本太郎",
        "国立大学法人甲総長見本太郎",
        "特許業務法人甲弁理士見本太郎",
        "社会保険労務士法人甲社会保険労務士見本太郎",
        "税理士法人甲税理士見本太郎",
        "甲協会見本太郎酒店",
        "甲協会見本太郎書店",
        "副本部長見本太郎見本本部",
        "前組合長見本太郎見本組合",
        "元副組合長見本太郎見本組合",
        "第一支部長見本太郎見本支部",
        "第2支部長見本太郎見本支部",
        "前協同組合長見本太郎見本組合",
        "見本組合前支部長見本太郎見本支部",
        "見本市副支部長見本太郎見本支部",
    ],
)
def test_a_name_without_the_words_of_an_organization(name: str) -> None:
    assert not is_organization(name)


@pytest.mark.parametrize(
    "name",
    [
        "㈱甲",
        "甲農業協同組合",
        "一般社団法人甲",
        "甲工業会",
        "甲事務所",
        "甲(相)",
        "甲（協）",
        "-(株)甲",
        "甲協会乙部会",
        "甲株式会社乙営業所",
        "医療法人社団甲会",
        "株式会社長見本組",
        "(株)長見本",
        "見本協会長崎支部",
        "見本組合長野支部",
        "見本組合第一支部",
        "副見本組合",
        "見本前組合",
        "医療法人社団長寿会",
        "一般社団法人長野県見本協会",
        "(一社)長崎県見本会",
        "公益財団法人長野見本財団",
        "協同組合甲",
        "(協)甲",
        "企業組合甲",
        "甲株式会社乙支店",
        "国立大学法人甲",
        "社会保険労務士法人甲",
        "特許業務法人甲",
        "税理士法人甲",
        "社会保険労務士法人甲税理士事務所",
        "一般社団法人甲税理士会",
        "公益社団法人甲公認会計士協会",
        "公益社団法人甲公共嘱託登記司法書士協会",
        "一般社団法人甲弁護士協同組合",
        "国立大学法人甲大学",
        "甲株式会社乙店",
        "甲協会乙事業部",
        "甲組合青年部",
    ],
)
def test_a_name_with_the_words_of_an_organization(name: str) -> None:
    assert is_organization(name)


def test_hidden_names_keep_who_is_the_same() -> None:
    reads = {
        (A, 8): page(A, row("見本太郎", 1), row("見本次郎", 2), row("甲組合", 3), row("", 4)),
        (A, 9): page(A, row("見本次郎", 5), row(DITTO, 6)),
        (B, 1): page(B, row("（確かめ中7）", 7)),
    }
    hidden = hide_names(reads)
    names = [line.name for read in hidden.values() for line in read.lines]
    assert names == [
        "（確かめ中8）",
        "（確かめ中9）",
        "甲組合",
        "",
        "（確かめ中9）",
        DITTO,
        "（確かめ中7）",
    ]
    assert hide_names(hidden) == hidden


def test_hiding_a_name_does_not_change_the_check(tmp_path: Path) -> None:
    """続けて出る別の2人が同じ番号になると、1人の続きと見なされて「合わない」になる。"""
    reads = change(
        good(), (A, 8), lambda lines: [row("見本次郎", 0), row("見本太郎", 100), *lines[1:]]
    )
    result, _ = settle([SECTION], DIGESTS, {}, reads, ({}, {}))
    assert check(SECTION, result, TOTAL).result is Result.MATCH
    assert "見本" not in str(result)
    assert saved(result, tmp_path / "a.tsv") == result


def test_one_letter_apart_is_only_a_candidate() -> None:
    names = ["甲乙組合", "甲己組合", "甲組合", "丙丁戊組合", "甲乙丙組合"]
    assert similar_names(names) == {
        "甲乙組合": ["甲乙丙組合", "甲己組合", "甲組合"],
        "甲己組合": ["甲乙組合", "甲組合"],
        "甲組合": ["甲乙組合", "甲己組合"],
        "甲乙丙組合": ["甲乙組合"],
    }
    # 並べかえと2字違いは、候補にしない
    assert similar_names(["甲乙丙組合", "乙甲丙組合", "己己丙組合"]) == {}


# ---- 58：会社ごとにまとめる


def grouped(reads: Reads, section: Section = SECTION) -> dict[str | None, list[int | None]]:
    return {c.name: [g.amount for g in c.gifts] for c in companies(gifts_of(section, reads))}


def test_rows_are_gathered_by_company_in_order_of_size() -> None:
    found = companies(gifts_of(SECTION, good()))
    assert [(c.name, [g.amount for g in c.gifts]) for c in found] == [
        ("乙株式会社", [400, 1000]),
        ("丙組合", [500, 100, 50]),
        ("甲株式会社", [100, 200]),
        ("丁連盟", [250]),
    ]
    assert [c.apart for c in found] == [True, False, False, False]
    assert {c.name: c.similar for c in found if c.similar} == {
        "甲株式会社": ["乙株式会社"],
        "乙株式会社": ["甲株式会社"],
    }


@pytest.mark.parametrize(
    ("broken", "section"),
    [
        (lost_one_page, SECTION),
        (lambda reads: reads, replace(SECTION, gaps=frozenset({(B, 1)}))),
        (lambda reads: change(reads, (A, 9), lambda x: [row("", 500), *x[1:]]), SECTION),
        # 前のページの行が抜けていれば、続きの「〃」がだれのものか分からない
        (lambda reads: change(reads, (A, 9), lambda x: x[:1] + x[2:]), SECTION),
        (lambda reads: change(reads, (B, 1), lambda x: x[:-1]), SECTION),
    ],
)
def test_ditto_of_an_unknown_name_is_added_to_no_company(
    broken: Callable[[Reads], Reads], section: Section
) -> None:
    reads = broken(good())
    unnamed = [g for g in gifts_of(section, reads) if not g.name]
    assert 50 in [g.amount for g in unnamed]
    assert 50 not in [x for amounts in grouped(reads, section).values() for x in amounts]


def test_ditto_after_a_subtotal_or_a_lost_row_is_unknown() -> None:
    lines = [row("甲組合", 1), end(Kind.SUBTOTAL, 1), row(DITTO, 2), end(Kind.PAGE_TOTAL, 3)]
    one = Section("R7", "みほん協会", ((A, 8),))
    assert grouped({(A, 8): page(A, *lines)}, one) == {"甲組合": [1]}
    lost = [row("甲組合", 1), row(DITTO, 2), end(Kind.PAGE_TOTAL, 9)]
    assert grouped({(A, 8): page(A, *lost)}, one) == {"甲組合": [1]}


def test_a_name_misread_as_ditto_is_added_to_no_company() -> None:
    """続きなら小計がある。無いまま次の名前に替わった・小計と合わない「〃」は、別の会社かもしれない。"""
    one = Section("R7", "みほん協会", ((A, 8),))

    def found(*lines: Line) -> dict[str | None, list[int | None]]:
        total = sum(x.amount or 0 for x in lines if x.kind is Kind.ROW)
        reads = {(A, 8): page(A, *lines, end(Kind.PAGE_TOTAL, total))}
        assert sum(g.amount or 0 for g in gifts_of(one, reads)) == total
        return grouped(reads, one)

    first, ditto = row("甲組合", 100), row(DITTO, 200)
    assert found(first, ditto, row("丙組合", 50)) == {"甲組合": [100], "丙組合": [50]}
    assert found(first, ditto) == {"甲組合": [100]}
    assert found(first, ditto, end(Kind.SUBTOTAL, 100)) == {"甲組合": [100]}
    assert found(first, ditto, end(Kind.SUBTOTAL, None)) == {"甲組合": [100]}
    assert found(first, ditto, end(Kind.SUBTOTAL, 300)) == {"甲組合": [100, 200]}
    # 名前がもう一度書いてあれば、小計が無くてもその会社
    assert found(first, row("甲組合", 5), row("丙組合", 50))["甲組合"] == [100, 5]


@pytest.mark.parametrize(
    ("after", "kept"),
    [
        ([end(Kind.SUBTOTAL, 300), end(Kind.PAGE_TOTAL, 0)], [100, 200]),
        ([end(Kind.SUBTOTAL, 100), end(Kind.PAGE_TOTAL, 0)], [100]),
        ([row("丙組合", 5), end(Kind.PAGE_TOTAL, 9)], [100]),
        (None, [100]),  # 止まったページ
    ],
)
def test_ditto_waiting_for_a_subtotal_over_the_page(
    after: list[Line] | None, kept: list[int | None]
) -> None:
    one = Section("R7", "みほん協会", ((A, 8), (A, 9)))
    first = page(A, row("甲組合", 100), row(DITTO, 200), end(Kind.PAGE_TOTAL, 300))
    stopped = PageRead(DIGESTS[A], Way.SOFT, (), STOPPED)
    reads = {(A, 8): first, (A, 9): stopped if after is None else page(A, *after)}
    assert grouped(reads, one)["甲組合"] == kept
    broken = replace(one, gaps=frozenset({(A, 9)}))
    assert grouped(reads, broken)["甲組合"] == [100]


def test_the_same_company_written_another_way_on_the_next_page_adds_up() -> None:
    reads = change(good(), (A, 9), lambda x: [row("(株)丙", 500), *x[1:]])
    reads = change(reads, (B, 1), lambda x: [row("株式会社　丙", 50), *x[1:]])
    assert check(SECTION, reads, TOTAL).result is Result.MATCH


def test_a_name_written_again_on_the_next_page_continues() -> None:
    reads = change(good(), (B, 1), lambda x: [row("丙組合", 50), *x[1:]])
    found = {c.name: c for c in companies(gifts_of(SECTION, reads))}
    assert [g.amount for g in found["丙組合"].gifts] == [500, 100, 50]
    assert not found["丙組合"].apart


class World:
    """本部と政治資金団体に、同じ会社から寄附がある党。"""

    def __init__(self) -> None:
        self.main = Listing(REPORT, HEADQUARTERS, "みほん党", [File(C, "", "")])
        files = [File(A, "", ""), File(B, "", "")]
        self.fund = Listing(REPORT, FUND, "みほん協会", files)
        self.sources = Sources(
            [Year("R7", "", "", 1, 1, 3, 0)],
            {"みほん党": "みほん党"},
            {"みほん協会": "みほん党"},
            set(),
        )
        self.sections = [Section("R7", "みほん党", ((C, 5),)), SECTION]
        self.reads = good() | {
            (C, 5): page(
                C,
                row("乙株式会社", 60),
                end(Kind.PAGE_TOTAL, 60),
                end(Kind.OTHER, 0),
                end(Kind.TOTAL, 60),
            )
        }
        self.expected = {("R7", "みほん党"): 60, ("R7", "みほん協会"): TOTAL}
        self.reviews = DonationReviews()

    def views(self) -> list[View]:
        return [
            view_of(s, self.reads, total, Stated(total, ""), self.reviews)
            for s in self.sections
            for total in [self.expected[s.year, s.org]]
        ]

    def make(self) -> list[dict[str, Any]]:
        years = {"R7": [self.main, self.fund]}
        made = make_screen(self.sources, years, self.views(), self.reads)
        assert made["years"] == ["R7"]
        orgs: list[dict[str, Any]] = made["orgs"]
        return orgs


def test_headquarters_and_fund_are_not_added_but_share_the_name() -> None:
    main, fund = World().make()
    assert [(x["role"], x["total"], x["result"]) for x in (main, fund)] == [
        (HEADQUARTERS, 60, "合う"),
        (FUND, TOTAL, "合う"),
    ]
    assert main["companies"][0]["name"] == fund["companies"][0]["name"] == "乙株式会社"
    assert [g["amount"] for g in fund["companies"][0]["gifts"]] == [400, 1000]


def test_every_amount_has_a_page_and_a_state() -> None:
    world = World()
    world.reads = change(world.reads, (A, 9), lambda x: [row("", 500), *x[1:]])
    fund = world.make()[1]
    rows = [*fund["others"], *fund["unnamed"], *(g for c in fund["companies"] for g in c["gifts"])]
    assert {(r["part"], r["page"]) for r in rows} == {(1, 8), (1, 9), (2, 1), (2, 2)}
    assert {(r["method"], r["status"]) for r in rows} == {("ソフト", "未確認")}
    assert len(fund["unnamed"]) == 3
    assert sum(r["amount"] for r in rows) == TOTAL


def test_unread_pages_and_hidden_names_are_in_the_screen() -> None:
    world = World()
    world.reads = hide_names(
        change(stopped_page(world.reads), (A, 8), lambda x: [row("見本太郎", 100), *x[1:]])
    )
    fund = world.make()[1]
    assert (fund["pages"], fund["unread"]) == (4, [{"part": 2, "page": 1}])
    assert fund["result"] == "計算できない"
    pending = [c for c in fund["companies"] if c["name"] is None]
    assert [[g["amount"] for g in c["gifts"]] for c in pending] == [[100, 200]]
    text = donation_bytes({"years": ["R7"], "orgs": [fund]}).decode()
    assert "見本" not in text
    assert "確かめ中" not in text


def test_the_pages_that_do_not_add_up_are_in_the_screen_only_when_there_are_any() -> None:
    assert all("off" not in org for org in World().make())
    world = World()
    world.reads = change(world.reads, (A, 9), lambda x: [replace(x[0], amount=501), *x[1:]])
    main, fund = world.make()
    # 会社の小計が次のページにあるので、2つのページが合わない
    pages = [{"part": 1, "page": 9}, {"part": 2, "page": 1}]
    assert (fund["result"], fund["off"]) == ("合わない", pages)
    assert "off" not in main
    # 読めたが計算できないページも、読めないページも、合わないページに入れない
    unknown = World()
    unknown.reads = change(unknown.reads, (A, 8), lambda x: [replace(x[0], amount=None), *x[1:]])
    fund = unknown.make()[1]
    assert (fund["result"], "off" in fund) == ("計算できない", False)
    world.reads = stopped_page(world.reads)
    fund = world.make()[1]
    assert (fund["result"], fund["off"]) == ("合わない", [{"part": 1, "page": 9}])
    assert fund["unread"] == [{"part": 2, "page": 1}]


def test_a_gift_lost_while_gathering_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    whole = companies
    monkeypatch.setattr(donations, "companies", lambda *x: whole(*x)[:-1])
    with pytest.raises(FigureError, match="読んだ行と合わない"):
        World().make()


def test_an_unknown_party_stops() -> None:
    world = World()
    world.sources.funds["みほん協会"] = "不明"
    with pytest.raises(FetchError):
        world.make()


def test_the_file_is_the_same_data_and_the_same_every_time() -> None:
    made = {"years": ["R7"], "orgs": World().make()}
    assert json.loads(donation_bytes(made)) == made
    assert donation_bytes(made) == donation_bytes({"years": ["R7"], "orgs": World().make()})


# ---- 命令


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """命令が使う場所と表を、全部、作り物に替える。"""
    local = tmp_path / "local"
    (local / "donations").mkdir(parents=True)
    world = World()
    for name, value in {
        "LOCAL": local,
        "RAW": local / "donations",
        "DONATIONS_FILE": tmp_path / "donations.tsv",
        "SCREEN_FILE": tmp_path / "donations.json",
        "load_all": dict,
        "sections_of": lambda _: [SECTION],
        "_digests": lambda: DIGESTS,
        "_expected": lambda: world.expected,
        "_stated": lambda digests: {k: Stated(v, "") for k, v in world.expected.items()},
        "load_donation_reviews": lambda: world.reviews,
        "load_sources": lambda _: world.sources,
        "load_files": lambda _: {"R7": [world.main, world.fund]},
        "read_soft": lambda *_: [],
    }.items():
        monkeypatch.setattr(donations, name, value)
    return tmp_path


def run(command: str, name: str = "") -> int:
    return donations._run(argparse.Namespace(command=command, name=name))


def told(reads: Reads) -> Reads:
    return {place: replace(read, way=Way.TALK) for place, read in reads.items()}


def test_read_uses_two_talks_before_the_software(desk: Path) -> None:
    raw, out = desk / "local/donations", desk / "donations.tsv"
    save_reads(raw / "soft.tsv", lost_row(good()))
    assert run("read") == 1  # 検算が合わなければ、成功にしない
    assert load_reads(out)[A, 8].way is Way.SOFT
    seen = told({(A, 8): good()[A, 8]})
    save_reads(raw / "talk1.tsv", seen)
    save_reads(raw / "talk2.tsv", seen)
    assert run("read") == 0
    assert load_reads(out) == good() | seen


def test_a_note_is_not_a_success(desk: Path) -> None:
    raw = desk / "local/donations"
    save_reads(raw / "soft.tsv", good())
    assert run("read") == 0
    save_reads(raw / "talk1.tsv", told({(A, 8): good()[A, 8]}))
    save_reads(raw / "talk2.tsv", told(lost_row({(A, 8): good()[A, 8]})))
    assert run("read") == 1


def test_add_keeps_a_personal_name_out_of_git(
    desk: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    text = f"page\t{A}\t8\nrow\t見本太郎\t700\t7-1-1\npage_total\t\t700\t\n"
    for name in ("talk1", "talk2"):
        monkeypatch.setattr("sys.stdin", io.StringIO(text))
        assert run("add", name) == 1  # ほかのページをまだ読んでいない
        assert "見本太郎" in (desk / f"local/donations/{name}.tsv").read_text("utf-8")
    out = desk / "donations.tsv"
    assert "見本太郎" not in out.read_text("utf-8")
    assert is_pending(load_reads(out)[A, 8].lines[0].name)
    assert "見本太郎" not in capsys.readouterr().out


def test_check_tells_the_result_and_writes_nothing(desk: Path) -> None:
    out = desk / "donations.tsv"
    save_reads(out, good())
    save_reads(desk / "local/donations/soft.tsv", lost_one_page(lost_digit(good())))
    before = out.read_bytes()
    assert run("check") == 0
    assert out.read_bytes() == before
    save_reads(out, lost_row(good()))
    before = out.read_bytes()
    assert run("check") == 1
    assert out.read_bytes() == before
    assert not (desk / "donations.json").exists()


def test_build_writes_the_screen_from_the_file_in_git(desk: Path) -> None:
    save_reads(desk / "donations.tsv", good())
    save_reads(desk / "local/donations/soft.tsv", lost_row(good()))
    assert run("build") == 0
    made = json.loads((desk / "donations.json").read_bytes())
    assert made == {"years": ["R7"], "orgs": World().make()[1:]}


# ---- 本物のファイル


def test_the_saved_screen_file_is_up_to_date() -> None:
    """読みを変えて、作り直すのを忘れていないか。"""
    same = SCREEN_FILE.read_bytes() == donation_bytes(make_from_files())
    assert same  # 落ちたときに、中身が出ないように


def test_no_name_without_the_words_of_an_organization_is_in_git() -> None:
    # 落ちたときに名前が出ないよう、場所だけを比べる
    named = {
        (*place, at): line.name
        for place, read in load_reads(DONATIONS_FILE).items()
        for at, line in enumerate(read.lines, 1)
        if line.name and line.name != DITTO and not is_pending(line.name)
    }
    count = len(named)  # 落ちたときに、中身が出ないように
    assert count > 1000
    assert [where for where, name in named.items() if not is_organization(name)] == []
    orgs = json.loads(SCREEN_FILE.read_bytes())["orgs"]
    shown = [c["name"] for org in orgs for c in org["companies"] if c["name"] is not None]
    count = len(shown)
    assert count > 1000
    # 団体らしい言葉が無くても、人が報告書を見て団体の名前だと確かめたものは出る
    seen = {review.name for review in load_donation_reviews().names.values()}
    wrong = [at for at, name in enumerate(shown) if not (is_organization(name) or name in seen)]
    assert wrong == []


# ---- 「この頁の小計」の無い様式

ALONE = Section("R7", "みほん協会", ((A, 8),))
ROWS = (Line(Kind.ROW, "甲連盟", 70, "7-1-1"), Line(Kind.ROW, "乙連盟", 30, "7-1-2"))


def whole(amount: int | None) -> Line:
    return Line(Kind.TOTAL, "", amount)


@pytest.mark.parametrize(
    ("way", "section", "lines", "total", "expected"),
    [
        (Way.PERSON, ALONE, (*ROWS, whole(100)), 100, Result.MATCH),
        (Way.TALK, ALONE, (*ROWS, whole(100)), 100, Result.MATCH),
        (Way.TALK, ALONE, (*ROWS, Line(Kind.OTHER, "", 5), whole(105)), 105, Result.MATCH),
        # ソフトは、小計の行を落としたのかもしれない
        (Way.SOFT, ALONE, (*ROWS, whole(100)), 100, Result.UNKNOWN),
        # 行の額・合計・総括表のどれかが違う
        (Way.PERSON, ALONE, (*ROWS, whole(101)), 101, Result.MISMATCH),
        (Way.PERSON, ALONE, (*ROWS, whole(100)), 101, Result.MISMATCH),
        (Way.PERSON, ALONE, (*ROWS, Line(Kind.OTHER, "", 5), whole(100)), 100, Result.MISMATCH),
        # 読めない額がある、合計が無い、行が無い
        (Way.PERSON, ALONE, (*ROWS, whole(None)), 100, Result.UNKNOWN),
        (Way.PERSON, ALONE, (*ROWS, Line(Kind.OTHER, "", None), whole(100)), 100, Result.UNKNOWN),
        (Way.PERSON, ALONE, (replace(ROWS[0], amount=None), whole(100)), 100, Result.UNKNOWN),
        (Way.PERSON, ALONE, ROWS, 100, Result.UNKNOWN),
        (Way.PERSON, ALONE, (whole(100),), 100, Result.UNKNOWN),
        # 印刷してある小計が違えば、合計から出し直さない
        (
            *(Way.PERSON, ALONE, (*ROWS, Line(Kind.PAGE_TOTAL, "", 90), whole(100)), 100),
            Result.MISMATCH,
        ),
        # ほかにページがあれば、合計はこのページだけの額ではない
        (Way.PERSON, replace(ALONE, unknown=1), (*ROWS, whole(100)), 100, Result.UNKNOWN),
    ],
)
def test_a_form_without_the_total_of_the_page(
    way: Way, section: Section, lines: tuple[Line, ...], total: int, expected: Result
) -> None:
    assert check(section, {(A, 8): PageRead("a", way, lines)}, total).result is expected


def test_two_pages_without_the_total_of_the_page_are_not_sure() -> None:
    section = replace(ALONE, places=((A, 8), (A, 9)))
    reads = {
        (A, 8): PageRead("a", Way.PERSON, ROWS),
        (A, 9): PageRead("a", Way.PERSON, (*ROWS, whole(200))),
    }
    assert check(section, reads, 200).result is Result.UNKNOWN
