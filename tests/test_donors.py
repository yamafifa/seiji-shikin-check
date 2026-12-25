"""寄附者の区分の読み取り。作り物のページだけを使い、名前の行の代わりに灰色を塗る。"""

import hashlib
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from seiji_shikin import donors, sorting
from seiji_shikin.collect import FILES_FILE, File, Listing, save_json
from seiji_shikin.donors import (
    Answer,
    amount_range,
    answer_cell,
    circled,
    confirm,
    last_amounts,
    load_expected,
    parse_answer,
    read_donors,
    read_totals,
    sections,
    tidy,
)
from seiji_shikin.fetch import FetchError, Record, Store
from seiji_shikin.ocr import Token
from seiji_shikin.sorting import Donor, FormRecord, load_donors, save_records

WIDTH, HEIGHT = 1755, 1241
MARK = 120  # 名前の代わり。インクとして数えられる濃さ
TOP, ROW = 180, 40
P, C, G = Donor.PERSON, Donor.COMPANY, Donor.POLITICAL


def draw_donation(
    right: float = 0.97,
    dividers: tuple[float, ...] = (0.40, 0.53),
    top: int = TOP,
    first_row: int = ROW,
    lost: tuple[int, ...] = (),
) -> Image.Image:
    """1段目が区分、2段目が見出し、3段目から名前の行のつもりの表。lost は消す横線の番号。"""
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    left, end = round(0.066 * WIDTH), round(right * WIDTH)
    heights = [top, *range(top + first_row, top + 900, ROW)]
    representative = right - 0.09
    for x in dividers:
        draw.line((x * WIDTH, top, x * WIDTH, heights[1]), fill=0, width=3)
    for x in (0.108, 0.261, 0.395, 0.452, 0.78, representative):
        draw.line((x * WIDTH, heights[1], x * WIDTH, heights[-1]), fill=0, width=3)
    for x in (left, end):
        draw.line((x, top, x, heights[-1]), fill=0, width=3)
    for index, y in enumerate(heights):
        if index not in lost:
            draw.line((left, y, end, y), fill=0, width=3)
    draw.rectangle((0.55 * WIDTH, top + 12, 0.60 * WIDTH, top + 28), fill=0)  # 答え
    for y in heights[1:-1]:
        for x in (0.12, 0.46, 0.60, 0.70, 0.79, representative + 0.01):
            draw.rectangle((x * WIDTH, y + 10, x * WIDTH + 60, y + 30), fill=MARK)
    return image


def shows_name(image: Image.Image) -> bool:
    return bool((np.abs(np.asarray(image).astype(int) - MARK) < 15).any())


@pytest.mark.parametrize("right", [0.97, 0.89, 0.86])
@pytest.mark.parametrize("dividers", [(0.40, 0.53), (0.50, 0.64), (0.55, 0.80)])
def test_answer_cell_is_cut(right: float, dividers: tuple[float, ...]) -> None:
    cell = answer_cell(draw_donation(right, dividers))
    assert cell is not None
    assert not shows_name(cell)
    assert cell.height < ROW


@pytest.mark.parametrize("angle", [-0.5, 0.5])
def test_strokes_of_letters_are_not_rules(angle: float) -> None:
    """紙が傾いて段が低く見えると、文字の縦の線も段の高さいっぱいになる。"""
    page = draw_donation(dividers=(0.50, 0.70), first_row=27)
    lettered = page.copy()
    x = 0.62 * WIDTH
    ImageDraw.Draw(lettered).line((x, TOP + 4, x, TOP + 22), fill=0, width=3)
    expected, cell = (answer_cell(p.rotate(angle, fillcolor=255)) for p in (page, lettered))
    assert expected is not None
    assert cell is not None
    assert cell.size == expected.size


@pytest.mark.parametrize("right", [0.97, 0.89])
@pytest.mark.parametrize(
    "lost", [(0,), (1,), (2,), (0, 1), (1, 2), (0, 1, 2), (0, 2), (0, 1, 2, 3)]
)
def test_lost_rules_never_show_names(right: float, lost: tuple[int, ...]) -> None:
    cell = answer_cell(draw_donation(right, lost=lost))
    assert cell is None or not shows_name(cell)


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(draw_donation(dividers=()), id="1段目に仕切りが無い"),
        pytest.param(draw_donation(dividers=(0.40,)), id="仕切りが1本"),
        pytest.param(draw_donation(first_row=70), id="1段目が高い"),
        pytest.param(draw_donation(first_row=12), id="1段目が低い"),
        pytest.param(draw_donation(top=600), id="表が下にずれている"),
        pytest.param(Image.new("L", (WIDTH, HEIGHT), 255), id="白紙"),
        pytest.param(Image.new("L", (WIDTH, HEIGHT), 0), id="真っ黒"),
    ],
)
def test_unknown_layout_gives_no_cell(page: Image.Image) -> None:
    assert answer_cell(page) is None


def circle_cell(chosen: int | None) -> Image.Image:
    cell = Image.new("L", (870, 28), 255)
    draw = ImageDraw.Draw(cell)
    for index, x in enumerate((45, 215, 650)):
        draw.rectangle((x, 6, x + 12, 22), fill=0)
        if index == chosen:
            draw.line((x - 12, 4, x - 12, 24), fill=0, width=2)
            draw.line((x + 24, 4, x + 24, 24), fill=0, width=2)
    return cell


@pytest.mark.parametrize(("chosen", "donor"), [(0, P), (1, C), (2, G), (None, None)])
def test_circled_number(chosen: int | None, donor: Donor | None) -> None:
    text = "1個人2法人・その他の団体3政治団体"
    assert circled(circle_cell(chosen)) is donor
    assert parse_answer(text, circle_cell(chosen)) is donor


def test_blank_circle_cell_is_unknown() -> None:
    assert circled(Image.new("L", (870, 28), 255)) is None


@pytest.mark.parametrize(
    ("text", "donor"),
    [
        ("1.個人", P),
        ("１． 個 人", P),
        ("個人", P),
        ("2.法人その他の団体", C),
        ("3.政治団体", G),
        ("3.個人", None),
        ("1.法人その他の団体", None),
        ("2.政治団体", None),
        ("団体", None),
        ("", None),
    ],
)
def test_parse_answer(text: str, donor: Donor | None) -> None:
    assert parse_answer(text, Image.new("L", (870, 28), 255)) is donor


def test_tidy_drops_dust_and_margins() -> None:
    cell = Image.new("L", (800, 40), 255)
    draw = ImageDraw.Draw(cell)
    draw.rectangle((100, 10, 120, 30), fill=0)
    draw.rectangle((700, 5, 701, 6), fill=0)
    assert tidy(cell).width == 40
    assert tidy(Image.new("L", (800, 40), 255)).size == (800, 40)


def fake_reading(monkeypatch: pytest.MonkeyPatch, texts: tuple[str, str]) -> list[Image.Image]:
    sheets: list[Image.Image] = []

    def read(images: dict[str, Image.Image]) -> dict[str, list[Token]]:
        result = {}
        for key, image in images.items():
            sheets.append(image)
            sheet = donors._SHEETS[int(key[0])]
            result[key] = [
                Token(texts[int(key[0])], 0.1, y - 0.001, 0.2, y + 0.001)
                for y in ((60 + 20 + sheet.pitch * i) / image.height for i in range(sheet.rows))
            ]
        return result

    monkeypatch.setattr(donors, "read_images", read)
    return sheets


@pytest.mark.parametrize("count", [0, 1, 24, 25, 31])
def test_every_cell_gets_an_answer(monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    sheets = fake_reading(monkeypatch, ("1.個人", "1. 個人"))
    cell = answer_cell(draw_donation())
    assert cell is not None
    assert read_donors([cell] * count) == [P] * count
    # 空きの多い紙では文字が見つからないので、どの紙も下まで埋める
    for sheet in sheets:
        assert (np.asarray(sheet)[-250:] < 128).any()


def test_two_readings_must_agree(monkeypatch: pytest.MonkeyPatch) -> None:
    cell = Image.new("L", (870, 28), 255)
    fake_reading(monkeypatch, ("2.法人その他の団体", "3.政治団体"))
    assert read_donors([cell]) == [None]
    fake_reading(monkeypatch, ("2.法人その他の団体", ""))
    assert read_donors([cell]) == [None]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        # 実物で測った線の並び
        ([0.066, 0.108, 0.261, 0.395, 0.452, 0.796, 0.894, 0.969], (0.261, 0.395)),
        ([0.065, 0.118, 0.31, 0.477, 0.546, 0.761, 0.883, 0.976], (0.31, 0.477)),
        ([0.1, 0.5, 0.9], None),
        ([], None),
    ],
)
def test_amount_range(lines: list[float], expected: tuple[float, float] | None) -> None:
    assert amount_range(lines) == expected


def answers(*found: Donor | None) -> list[Answer]:
    return [("a.pdf", page, donor) for page, donor in enumerate(found, start=1)]


def amounts(person: int = 0, company: int = 0, political: int = 0) -> dict[Donor, int]:
    return {P: person, C: company, G: political}


def settled(
    listed: list[Answer], totals: list[set[int]], expected: dict[Donor, int]
) -> tuple[list[Donor | None], int]:
    result, problems = confirm(listed, totals, expected)
    return [result["a.pdf", page] for _, page, _ in listed], len(problems)


def listed_of(*donors: Donor | None) -> list[Answer]:
    return [("a.pdf", page, donor) for page, donor in enumerate(donors, 1)]


def test_sections_are_confirmed_by_the_summary() -> None:
    listed = answers(P, P, C, G)
    totals = [{1, 100}, {20}, {3}]
    assert settled(listed, totals, amounts(100, 20, 3)) == ([P, P, C, G], 0)


def test_one_yen_of_difference_leaves_the_section_unknown() -> None:
    listed = answers(P, P, C, G)
    result = settled(listed, [{100}, {21}, {3}], amounts(100, 20, 3))
    assert result == ([P, P, None, None], 2)
    assert settled(listed, [{100}, set(), {3}], amounts(100, 20, 3)) == result


def test_donor_missing_in_the_summary_is_unknown() -> None:
    assert settled(answers(P, C), [{100}, {0}], amounts(100)) == ([P, None], 1)


def test_scattered_sections_are_all_unknown() -> None:
    """個人の中に会社のページが1枚まざって見えたら、どちらかの読み違い。"""
    listed = answers(P, C, P)
    assert settled(listed, [{5}, {20}, {100}], amounts(100, 20)) == ([None, None, None], 3)


def test_person_misread_as_the_first_company_page_is_never_a_company() -> None:
    """個人の最後のページを会社と読み違えると、会社の合計は合っても、個人の合計が合わない。"""
    answers: list[Answer] = [("a", 1, P), ("a", 2, P), ("a", 3, C), ("a", 4, C), ("a", 5, G)]
    amounts = {P: 100, C: 20, G: 5}
    found, problems = confirm(answers, [{60}, {20}, {5}], amounts)
    assert set(found.values()) == {None}
    assert len(problems) == 3
    # 個人だけは、前が決まらなくても決めてよい（読まない側）
    found, _ = confirm([("a", 1, C), ("a", 2, P)], [{1}, {100}], amounts)
    assert found == {("a", 1): None, ("a", 2): P}
    # 個人のページが1枚だけで、それを読み違えたとき
    # 会社のページが見つからなければ、後ろの政治団体に会社がまざっているかもしれない
    assert settled(listed_of(P, G), [{10}, {30}], {P: 10, C: 20, G: 30})[0] == [P, None]
    assert settled(listed_of(C, P), [{20}, {10}], {P: 10, C: 20, G: 0})[0] == [None, P]
    assert settled([("a.pdf", 1, C), ("a.pdf", 2, C)], [{20}], {P: 60, C: 20, G: 0})[0] == [
        None,
        None,
    ]


def draw_amounts(ends: Sequence[str], *, rows: int = 18, lost: int | None = None) -> Image.Image:
    """300dpi の寄附の明細。金額の欄にだけ、下の3行の数字がある。lost は消す縦線の番号。"""
    image = Image.new("L", (3510, 2482), 255)
    draw = ImageDraw.Draw(image)
    lines = [round(x * 3510) for x in (0.066, 0.108, 0.261, 0.395, 0.452, 0.78, 0.88, 0.97)]
    top, bottom = 360, 360 + 100 * rows
    for index, x in enumerate(lines):
        if index != lost:
            draw.line((x, top, x, bottom), fill=0, width=5)
    for y in range(top, bottom + 1, 100):
        draw.line((lines[0], y, lines[-1], y), fill=0, width=5)
    font = ImageFont.load_default(size=42)
    for index, text in enumerate(ends):
        y = bottom - 100 * (len(ends) - 1 - index) - 22
        for place, digit in enumerate(reversed(text)):
            draw.text((lines[3] - 14 - 43 * place, y), digit, 0, font, anchor="rs")
        # 名前と住所の欄にも数字がある
        for x in (lines[2], lines[5]):
            draw.text((x - 60, y), "987", 0, font, anchor="rs")
    return image


def count_digits(monkeypatch: pytest.MonkeyPatch, page: Image.Image) -> list[int]:
    monkeypatch.setattr(donors, "render_page", lambda *_: page)
    return [len(row.glyphs) for row in last_amounts(Path("a.pdf"), 1, 300)]


@pytest.mark.parametrize("rows", [6, 18])
def test_last_amounts_are_only_the_amounts(monkeypatch: pytest.MonkeyPatch, rows: int) -> None:
    page = draw_amounts(["7000", "12345", "100", "12445"], rows=rows)
    assert count_digits(monkeypatch, page) == [5, 3, 5]


@pytest.mark.parametrize("lost", range(8))
def test_lost_line_never_reads_another_column(monkeypatch: pytest.MonkeyPatch, lost: int) -> None:
    page = draw_amounts(["12345", "100", "12445"], lost=lost)
    assert count_digits(monkeypatch, page) in ([5, 3, 5], [])


@pytest.mark.parametrize("streak", [0.13, 0.16, 0.19, 0.22, 0.24])
def test_streak_in_the_names_never_widens_the_amounts(streak: float) -> None:
    lines = [0.066, 0.108, 0.261, 0.395, 0.452, 0.78, 0.88, 0.97]
    assert amount_range(lines) == (0.261, 0.395)
    assert amount_range(sorted([*lines, streak])) in ((0.261, 0.395), None)


def test_blank_page_has_no_amounts(monkeypatch: pytest.MonkeyPatch) -> None:
    assert count_digits(monkeypatch, Image.new("L", (3510, 2482), 255)) == []


def test_totals_are_read_in_small_sheets(monkeypatch: pytest.MonkeyPatch) -> None:
    """1枚に多く並べると読めなくなる。読めなかった数は入れない。"""
    page = draw_amounts(["12345", "100", "12445"])
    monkeypatch.setattr(donors, "render_page", lambda *_: page)
    sizes: list[int] = []

    def read(images: dict[str, Image.Image]) -> dict[str, list[Token]]:
        sizes.extend(image.height for image in images.values())
        height = 80 * 25
        return {
            key: [
                Token(text, 0.07, (80 * i + 55) / height, 0.5, (80 * i + 95) / height)
                for i, text in enumerate(["12345", "", "12445"] * 8)
                if text
            ]
            for key in images
        }

    monkeypatch.setattr(donors, "read_images", read)
    pages = [(Path("a.pdf"), n) for n in range(1, 13)]
    assert read_totals(pages) == [{12345, 12445}] * 12
    assert sizes == [80 * 25] * 3
    assert read_totals([]) == []


def test_unread_page_between_people_is_a_person_but_never_a_company() -> None:
    listed = answers(P, None, P, C, None, C)
    result = settled(listed, [{100}, {20}], amounts(100, 20))
    assert result == ([P, P, P, C, None, C], 0)


def test_unread_page_at_a_border_is_unknown() -> None:
    listed = answers(None, P, None, C, None)
    assert [len(members) for _, members in sections(listed)] == [1, 1]
    assert settled(listed, [{100}, {20}], amounts(100, 20)) == ([None, P, None, C, None], 0)


def test_missing_donor_pages_are_told() -> None:
    assert settled(answers(P), [{100}], amounts(100, 20)) == ([P], 1)
    assert settled(answers(None), [], amounts(100)) == ([None], 1)


def test_summary_amounts_must_add_up(tmp_path: Path) -> None:
    path = tmp_path / "totals.tsv"
    head = "年\t団体\t個人\t会社・団体\t政治団体\t小計\n"
    path.write_text(head + "R7\t甲党\t100\t20\t3\t123\n", "utf-8")
    assert load_expected(path) == {("R7", "甲党"): amounts(100, 20, 3)}
    path.write_text(head + "R7\t甲党\t100\t20\t3\t124\n", "utf-8")
    with pytest.raises(FetchError, match="2 行目の足し算が合わない"):
        load_expected(path)


@pytest.mark.parametrize("row", ["R7\t山田\t山田\t20\t3\t123", "R7\t山田\t1\t1\t1\t山田", "山田"])
def test_written_words_are_not_shown(tmp_path: Path, row: str) -> None:
    path = tmp_path / "totals.tsv"
    path.write_text(f"年\t団体\t個人\t会社・団体\t政治団体\t小計\n{row}\n", "utf-8")
    with pytest.raises(FetchError, match="2 行目に、読めない欄がある") as told:
        load_expected(path)
    assert "山田" not in str(told.value)


@pytest.mark.parametrize("between", ["\n", "R7\t甲党\t1\t1\t1\t3\n"])
def test_line_numbers_are_the_real_ones(tmp_path: Path, between: str) -> None:
    path = tmp_path / "totals.tsv"
    row = "R7\t甲党\t1\t1\t1\t3\n"
    path.write_text(f"年\t団体\t個人\t会社・団体\t政治団体\t小計\n{row}{between}{row}", "utf-8")
    with pytest.raises(FetchError, match="3 行目"):
        load_expected(path)


def test_an_unknown_group_is_told_by_the_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "totals.tsv"
    text = donors.TOTALS_FILE.read_text("utf-8")
    path.write_text(text + "R7\t山田\t1\t1\t1\t3\n", "utf-8")
    monkeypatch.setattr(donors, "TOTALS_FILE", path)
    with pytest.raises(FetchError, match=f"の {len(text.splitlines()) + 1} 行目の団体") as told:
        donors._run()
    assert "山田" not in str(told.value)


def test_summary_amounts_in_the_repository_add_up() -> None:
    assert load_expected(Path(__file__).parents[1] / donors.TOTALS_FILE)


NAME = "R7/甲党/収支報告書_01-01.pdf"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """総括表と、明細3ページ（個人・個人・会社）の報告書。"""
    monkeypatch.chdir(tmp_path)
    pdf = Path("local/pdf") / NAME
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"pdf")
    digest = hashlib.sha256(b"pdf").hexdigest()
    store = Store(Path("local"), Path("data/manifest.json"))
    store.records[NAME] = Record("https://example.com", "", "2026-12-24", digest, 3, 4)
    store.save()
    listing = Listing("収支報告書", "政党本部", "甲党", [File(NAME, "https://example.com", "")])
    save_json(FILES_FILE, {"R7": [asdict(listing)]})
    save_records({NAME: FormRecord(digest, (2, 7, 7, 7))}, sorting.FORMS_FILE)
    donors.TOTALS_FILE.write_text(
        "年\t団体\t個人\t会社・団体\t政治団体\t小計\nR7\t甲党\t100\t20\t0\t120\n", "utf-8"
    )
    found = {(NAME, 2): P, (NAME, 3): P, (NAME, 4): C}
    monkeypatch.setattr(donors, "find_answers", lambda places: {p: found[p] for p in places})
    monkeypatch.setattr(donors, "stop_cleanly", lambda: None)
    monkeypatch.setattr("sys.argv", ["donors"])
    sorting._digest.cache_clear()
    return tmp_path


def test_command_saves_the_donors(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(donors, "read_totals", lambda pages: [{100}, {20}])
    assert donors.main() == 0
    assert "個人 2、会社・団体 1、不明 0" in capsys.readouterr().out
    assert load_donors(sorting.DONORS_FILE)[NAME].donors == {2: P, 3: P, 4: C}


def test_command_tells_what_did_not_match(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(donors, "read_totals", lambda pages: [{100}, {21}])
    assert donors.main() == 0
    assert "要確認 会社・団体 の合計" in capsys.readouterr().out
    assert load_donors(sorting.DONORS_FILE)[NAME].donors == {2: P, 3: P, 4: None}


def test_missing_year_never_empties_the_donors(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """一覧に令和7年分が無いとき、前の結果を空で上書きしない。"""
    sorting.DONORS_FILE.write_text("前の結果", "utf-8")
    text = FILES_FILE.read_text("utf-8")
    other = text.replace('"甲党"', '"乙党"')
    for changed in ("{}", text.replace('"R7":', '"R6":'), other):
        FILES_FILE.write_text(changed, "utf-8")
        assert donors.main() == 1
        assert "一覧" in capsys.readouterr().err
    assert sorting.DONORS_FILE.read_text("utf-8") == "前の結果"


def test_changed_pdf_stops_before_reading(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(donors, "find_answers", lambda _: pytest.fail("読み始めた"))
    (Path("local/pdf") / NAME).write_bytes(b"changed")
    assert donors.main() == 1
    assert "取ったときと違う" in capsys.readouterr().err
    assert not sorting.DONORS_FILE.exists()
