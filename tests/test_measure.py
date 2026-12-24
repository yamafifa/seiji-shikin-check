"""正解データの形と、精度の数え方のテスト。"""

import re
from pathlib import Path

import pytest
from PIL import Image

from seiji_shikin import measure
from seiji_shikin.lines import DITTO, Kind, Line, load_lines
from seiji_shikin.measure import FAULTS, TRUTH, check_page, load_pages, plain_name, score_page
from seiji_shikin.ocr import OcrError
from seiji_shikin.pages import LayoutError
from seiji_shikin.reading import Form, PageId

TRUTH_LINES = [
    Line(Kind.ROW, "甲乙株式会社", 100, "7-1-1"),
    Line(Kind.ROW, DITTO, 200, "7-2-1"),
    Line(Kind.SUBTOTAL, "", 300),
    Line(Kind.PAGE_TOTAL, "", 300),
]


def test_every_page_has_truth() -> None:
    pages = load_pages()
    assert len({page.key for page in pages}) == len(pages) == 28
    assert {page.key for page in pages} == {path.stem for path in TRUTH.iterdir()}


def test_truth_has_no_private_columns() -> None:
    """所在地があるのは会社・団体の行だけ。政治団体の所在地は個人の家のことがある。"""
    for page in load_pages():
        for text in (TRUTH / f"{page.key}.tsv").read_text("utf-8").splitlines():
            cells = text.split("\t")
            limit = 5 if page.kind == "company" and cells[0] == "row" else 4
            assert len(cells) <= limit, page.key
            if len(cells) == 5:
                assert (
                    cells[4] == DITTO
                    or "区" in cells[4]
                    or "市" in cells[4]
                    or re.search(r"\d", cells[4])
                ), page.key


def test_notes_of_other_income_are_not_kept() -> None:
    """摘要には個人の名前があるかもしれない。正解にも、会話で見ていないので書かない。"""
    for page in load_pages():
        if page.source.form is Form.INCOME:
            lines = load_lines(TRUTH / f"{page.key}.tsv")
            assert {line.name for line in lines if line.kind is Kind.ITEM} == {"-"}


def test_truth_never_mismatches() -> None:
    for page in load_pages():
        lines = load_lines(TRUTH / f"{page.key}.tsv")
        result = check_page(page.source.form, lines)
        assert result.result != "合わない", page.key


def test_perfect_reading() -> None:
    read = [Line(Kind.ROW, "甲乙(株)", 100, "7-1-1"), *TRUTH_LINES[1:]]
    score = score_page(Form.DONATION, read, TRUTH_LINES)
    assert (score.amounts_right, score.amounts, score.extra) == (4, 4, 0)
    assert (score.names_right, score.names) == (2, 2)
    assert (score.wrong_pages, score.reread, score.missed) == (0, 0, 0)


def test_lost_row_shifts_nothing_else() -> None:
    score = score_page(Form.DONATION, TRUTH_LINES[1:], TRUTH_LINES)
    assert (score.amounts_right, score.extra) == (3, 0)
    assert (score.wrong_pages, score.caught) == (1, 1)


def test_extra_row_is_counted() -> None:
    read = [*TRUTH_LINES[:2], Line(Kind.ROW, "", 7), *TRUTH_LINES[2:]]
    score = score_page(Form.DONATION, read, TRUTH_LINES)
    assert (score.amounts_right, score.extra, score.wrong_pages) == (4, 1, 1)


def test_cancelling_errors_are_a_miss() -> None:
    read = [
        Line(Kind.ROW, "甲乙株式会社", 110, "7-1-1"),
        Line(Kind.ROW, DITTO, 190, "7-2-1"),
        *TRUTH_LINES[2:],
    ]
    score = score_page(Form.DONATION, read, TRUTH_LINES)
    assert (score.wrong_pages, score.caught, score.missed) == (1, 0, 1)


def test_unread_amount_never_equals_truth() -> None:
    read = [Line(Kind.ROW, "甲乙株式会社", None), *TRUTH_LINES[1:]]
    assert score_page(Form.DONATION, read, TRUTH_LINES).amounts_right == 3


def test_plain_name() -> None:
    assert plain_name("㈱ＩＨＩ") == plain_name("株式会社 IHI")


@pytest.mark.parametrize("name", FAULTS)
def test_faults_change_the_page(name: str) -> None:
    changed = list(FAULTS[name](TRUTH_LINES))
    assert changed
    assert all(lines != TRUTH_LINES for lines in changed)


def test_section_joins_pages_and_hides_names(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first = [Line(Kind.ROW, "ひみつ", 1, "7-1-1"), Line(Kind.PAGE_TOTAL, "", 1)]
    last = [
        Line(Kind.ROW, DITTO, 2, "7-1-2"),
        Line(Kind.SUBTOTAL, "", 3),
        Line(Kind.PAGE_TOTAL, "", 2),
        Line(Kind.OTHER, "", 10),
        Line(Kind.TOTAL, "", 13),
    ]
    results: dict[str, list[Line] | LayoutError] = {"000": first, "001": last}
    monkeypatch.setattr(measure, "read_pages", lambda *_: results)
    pages = measure.parse_range("a:b.pdf:1-2")
    measure.measure_section(pages)
    shown = capsys.readouterr().out
    assert "＝合計：合う" in shown
    assert "ひみつ" not in shown
    # 読めないページがあれば、合計は計算できない
    results["000"] = LayoutError("x")
    measure.measure_section(pages)
    assert "＝合計：計算できない" in capsys.readouterr().out


def test_range_covers_both_ends() -> None:
    pages = measure.parse_range("a:b.pdf:3-5")
    assert [(page.pdf, page.page) for page in pages] == [(Path("a:b.pdf"), n) for n in (3, 4, 5)]


@pytest.mark.parametrize("text", ["a.pdf", "a.pdf:5-3", ":1-2", "a.pdf:x-2", "a.pdf:0-1"])
def test_wrong_range_stops(text: str) -> None:
    with pytest.raises(ValueError):
        measure.parse_range(text)


def test_faults_count_only_pages_that_matched(capsys: pytest.CaptureFixture[str]) -> None:
    measure.measure_faults()
    shown = capsys.readouterr().out
    assert "25ページで数える（全 28 ページ）" in shown
    assert "| 1行抜け |" in shown


@pytest.mark.parametrize("ranges", [["a.pdf:1-1", "a.pdf:9-9"], ["a.pdf:1-1", "b.pdf:2-2"]])
def test_separate_ranges_are_not_joined(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ranges: list[str]
) -> None:
    """離れた範囲の始めの小計は、「合わない」ではなく「計算できない」。"""
    first = [Line(Kind.ROW, "甲", 1), Line(Kind.ROW, "乙", 1), Line(Kind.PAGE_TOTAL, "", 2)]
    last = [
        Line(Kind.ROW, DITTO, 2),
        Line(Kind.SUBTOTAL, "", 50),
        Line(Kind.PAGE_TOTAL, "", 2),
        Line(Kind.OTHER, "", 0),
        Line(Kind.TOTAL, "", 900),
    ]
    monkeypatch.setattr(measure, "read_pages", lambda *_: {"000": first, "001": last})
    measure.measure_section([page for text in ranges for page in measure.parse_range(text)])
    shown = capsys.readouterr().out
    assert "同じ寄附者の小計:計算できない" in shown
    assert "合わない" not in shown.replace("'合わない'", "").replace("MISMATCH", "")


def test_long_section_is_read_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    sizes = []

    def read(pages: dict[str, PageId], _: object) -> dict[str, list[Line] | LayoutError]:
        sizes.append(len(pages))
        return {key: LayoutError("x") for key in pages}

    monkeypatch.setattr(measure, "read_pages", read)
    measure.measure_section(measure.parse_range("a.pdf:1-120"))
    assert sizes == [50, 50, 20]


def test_table_of_results_by_form(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    truth = {page.key: load_lines(TRUTH / f"{page.key}.tsv") for page in load_pages()}
    monkeypatch.setattr(measure, "read_pages", lambda *_: dict(truth))
    monkeypatch.setattr(measure, "page_rotation", lambda _, page: page % 2)
    measure.measure_reading(measure.METHODS["packed"])
    shown = capsys.readouterr().out
    cells = [line.split(" | ") for line in shown.splitlines() if line.startswith("| ")]
    assert [(row[0].lstrip("| "), row[1]) for row in cells[1:9]] == [
        ("全部", "28"),
        ("集計表", "8"),
        ("集計表：総括表", "3"),
        ("集計表：事業収入", "2"),
        ("集計表：支出の総括表", "3"),
        ("会社・団体", "8"),
        ("政治団体", "4"),
        ("その他の収入", "8"),
    ]
    assert "名前は測っていない" in shown
    assert "違った行 0" in shown


def test_failed_program_is_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: object) -> None:
        raise OcrError("x")

    monkeypatch.setattr(measure, "measure_reading", fail)
    monkeypatch.setattr(measure, "stop_cleanly", lambda: None)
    monkeypatch.setattr("sys.argv", ["measure", "read", "packed"])
    assert measure.main() == 1
    assert capsys.readouterr().err == "NG x\n"


@pytest.mark.parametrize("name", ["a.pdf:1-2", "none.pdf:1-1"])
def test_missing_page_stops_before_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    Image.new("L", (100, 100), 255).save(tmp_path / "a.pdf")
    monkeypatch.setattr(measure, "stop_cleanly", lambda: None)
    monkeypatch.setattr(measure, "read_pages", lambda *_: pytest.fail("読み始めた"))
    monkeypatch.setattr("sys.argv", ["measure", "section", f"{tmp_path}/{name}"])
    with pytest.raises(SystemExit):
        measure.main()
