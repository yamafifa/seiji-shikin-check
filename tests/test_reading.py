"""作り物の表の絵で、行と欄の見つけ方を試す。読み取りソフトは、偽の結果を返す。"""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from seiji_shikin import pages, reading, tables
from seiji_shikin.check import Result, check_donations
from seiji_shikin.lines import DITTO, Kind, Line
from seiji_shikin.ocr import Token
from seiji_shikin.pages import LayoutError
from seiji_shikin.reading import EXPENSE_ITEMS, SUMMARY_ITEMS, Form, Method, PageId, read_pages

FONT = ImageFont.load_default(size=42)
WIDTH, HEIGHT = 3510, 2482
LEFT, RIGHT, TOP, BODY, BOTTOM = 227, 3331, 400, 2100, 2315
COLUMNS = [0.196, 0.347, 0.405, 0.822, 0.951]
PACKED = Method("packed", 150, packed=True)


@pytest.fixture(autouse=True)
def confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """作り物の PDF は仕分けの一覧に無いので、入口の検査を外す（入口は test_sorting.py で試す）。"""
    for module in (pages, reading):
        monkeypatch.setattr(module, "require_readable", lambda *_: None)


def at(ratio: float) -> int:
    return LEFT + round(ratio * (RIGHT - LEFT))


def digits(draw: ImageDraw.ImageDraw, right: int, bottom: int, text: str, pitch: int = 43) -> None:
    """1けたずつ、枠の右からつめて書く。"""
    for index, digit in enumerate(reversed(text)):
        draw.text((right - pitch * index, bottom), digit, 0, FONT, anchor="rs")


def units(draw: ImageDraw.ImageDraw, right: int, bottom: int) -> None:
    """「十億 百万 千 円」の代わりの、数字くらいの大きさの字。"""
    for x in (right - 370, right - 344, right - 140, right - 110, right - 20):
        draw.text((x, bottom), "8", 0, FONT, anchor="rs")


def donation_image(
    rows: Sequence[tuple[str, tuple[str, str, str] | None]], ends: list[str]
) -> Image.Image:
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    draw.line((LEFT, TOP, LEFT, BOTTOM), 0, 5)
    for x in [*map(at, COLUMNS), RIGHT]:
        draw.line((x, TOP, x, BODY), 0, 5)
    for index in range(17):
        y = TOP + (BODY - TOP) * index // 16
        draw.line((LEFT, y, RIGHT, y), 0, 3)
    # けたの区切りの破線
    for x in range(at(0.196) + 45, at(0.347) - 10, 43):
        for y in range(TOP, BODY, 24):
            draw.line((x, y, x, y + 10), 0, 2)
    for x in (at(0.347), at(0.196)):
        draw.line((x, BODY, x, BOTTOM), 0, 5)
    for index in range(4):
        y = BODY + (BOTTOM - BODY) * index // 3
        draw.line((LEFT, y, at(0.347), y), 0, 3)
    units(draw, at(0.347) - 12, TOP + (BODY - TOP) * 2 // 16 - 25 - 50)
    for index, (amount, date) in enumerate(rows):
        bottom = TOP + (BODY - TOP) * (index + 2) // 16 - 25
        digits(draw, at(0.347) - 12, bottom, amount)
        if date:
            for column, part in enumerate(date):
                right = at(0.347) + round((at(0.405) - at(0.347)) * (column + 1) / 3) - 8
                digits(draw, right, bottom, part, 24)
    for index, amount in enumerate(ends):
        bottom = BODY + (BOTTOM - BODY) * (index + 1) // 3 - 16
        digits(draw, at(0.347) - 12, bottom, amount)
    draw.rectangle((at(0.822) - 12, 0, at(0.951) + 12, HEIGHT), 0)
    return image


def composed(texts: list[str]) -> list[Token]:
    height = 80 * (max(24, len(texts)) + 1)
    return [
        Token(text, 0.07, (80 * i + 55) / height, 0.5, (80 * i + 95) / height)
        for i, text in enumerate(texts)
        if text
    ]


def name(text: str, index: int) -> Token:
    y = (TOP + (BODY - TOP) * (index + 1.5) / 16) / HEIGHT
    return Token(text, 0.08, y - 0.01, 0.2, y + 0.01)


ROWS = [
    ("1000000", ("7", "11", "25")),
    ("500000", ("7", "7", "6")),
    ("300000", ("7", "12", "2")),
    ("800000", None),
]
ENDS = ["1800000"]
NAMES = [name("㈱ 甲乙", 0), name("丙丁（株）", 1), name("=", 2), name("小計", 3)]
# compose は、見出しを除いたあとの行だけを並べる
TEXTS = ["1000000 71125", "500000776776", "3000007122", "800000", "1800000"]


def run(
    monkeypatch: pytest.MonkeyPatch,
    image: Image.Image,
    tokens: dict[str, list[Token]],
    form: Form = Form.DONATION,
) -> list[Line] | LayoutError:
    def render(_pdf: Path, _page: int, dpi: int) -> Image.Image:
        assert dpi in (150, 300)
        return image

    def read(images: dict[str, Image.Image]) -> dict[str, list[Token]]:
        return {key: tokens[key.split("-")[1]] for key in images}

    monkeypatch.setattr(reading, "render_donation_page", render)
    monkeypatch.setattr(reading, "render_table_page", render)
    monkeypatch.setattr(reading, "read_images", read)
    return read_pages({"p": PageId(Path("x.pdf"), 1, form)}, PACKED)["p"]


def test_donation_page(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = run(monkeypatch, donation_image(ROWS, ENDS), {"text": NAMES, "digits": composed(TEXTS)})
    assert lines == [
        Line(Kind.ROW, "(株)甲乙", 1_000_000, "7-11-25"),
        Line(Kind.ROW, "丙丁(株)", 500_000, "7-7-6"),
        Line(Kind.ROW, DITTO, 300_000, "7-12-2"),
        Line(Kind.SUBTOTAL, "", 800_000),
        Line(Kind.PAGE_TOTAL, "", 1_800_000),
    ]


def test_last_page_has_other_and_total(monkeypatch: pytest.MonkeyPatch) -> None:
    image = donation_image(ROWS, ["1800000", "20", "1800020"])
    texts = [*TEXTS, "2020", "1800020"]
    lines = run(monkeypatch, image, {"text": NAMES, "digits": composed(texts)})
    assert isinstance(lines, list)
    assert [(x.kind, x.amount) for x in lines[-2:]] == [
        (Kind.OTHER, 20),
        (Kind.TOTAL, 1_800_020),
    ]


@pytest.mark.parametrize("wrong", ["", "50000776776", "5000007767", "5O0000776776", "500000776777"])
def test_different_count_is_unread(monkeypatch: pytest.MonkeyPatch, wrong: str) -> None:
    """けた数が合わない・数字でない文字が混じる・くり返しがそろわない行は「読めない」。"""
    texts = [TEXTS[0], wrong, *TEXTS[2:]]
    lines = run(monkeypatch, donation_image(ROWS, ENDS), {"text": NAMES, "digits": composed(texts)})
    assert isinstance(lines, list)
    assert [x.amount for x in lines] == [1_000_000, None, 300_000, 800_000, 1_800_000]


def test_missing_page_total_is_kept_as_unread(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = run(
        monkeypatch, donation_image(ROWS, []), {"text": NAMES, "digits": composed(TEXTS[:4])}
    )
    assert isinstance(lines, list)
    assert lines[-1] == Line(Kind.PAGE_TOTAL, "", None)


def test_white_page_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    white = Image.new("L", (WIDTH, HEIGHT), 255)
    for form in (Form.DONATION, Form.SUMMARY):
        assert isinstance(run(monkeypatch, white, {}, form), LayoutError)


def expense_image(count: int) -> Image.Image:
    image = Image.new("L", (2482, 3510), 255)
    draw = ImageDraw.Draw(image)
    for x in (300, 1000, 1700, 2200):
        draw.line((x, 400, x, 3000), 0, 5)
    for index in range(count):
        digits(draw, 1690, 560 + 130 * index, str(1000 + index))
    return image


def test_expense_table(monkeypatch: pytest.MonkeyPatch) -> None:
    texts = [str(1000 + i) for i in range(17)]
    lines = run(monkeypatch, expense_image(17), {"digits": composed(texts)}, Form.EXPENSE)
    assert lines == [Line(Kind.ITEM, item, 1000 + i) for i, item in enumerate(EXPENSE_ITEMS)]


@pytest.mark.parametrize("count", [16, 19])
def test_wrong_number_of_items_stops(monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    """項目名は順番で当てるので、行の数が違えば止める。"""
    assert isinstance(run(monkeypatch, expense_image(count), {}, Form.EXPENSE), LayoutError)


def test_too_many_digits_do_not_break_the_picture() -> None:
    glyph = tables.Glyph(0, 30, np.ones((30, 30), bool))
    row = tables.DigitRow(0.5, (glyph,) * 60)
    tables.compose([(row, row)])
    assert tables.read_composed([(row, None)], []) == [(None, None)]


@pytest.mark.parametrize("read", ["800000", "80000"])
def test_subtotal_at_the_top_is_never_dropped(monkeypatch: pytest.MonkeyPatch, read: str) -> None:
    """前のページから続く小計が1行目にあるとき。読めなくても、行が消えて「合う」にならない。"""
    rows = [("800000", None), ("300000", ("7", "12", "2"))]
    tokens = {
        "text": [name("小計", 0), name("甲", 1)],
        "digits": composed([read, "3000007122", "300000"]),
    }
    lines = run(monkeypatch, donation_image(rows, ["300000"]), tokens)
    assert isinstance(lines, list)
    assert lines[0] == Line(Kind.SUBTOTAL, "", 800_000 if read == "800000" else None)
    assert check_donations(lines).result is Result.UNKNOWN


@pytest.mark.parametrize("lost", [1, 2, 3, 4])
def test_top_subtotal_losing_right_digits_stays(monkeypatch: pytest.MonkeyPatch, lost: int) -> None:
    """右のけたを拾えなかった1行目の小計が、見出しとして消えない。"""
    image = donation_image([("800000", None), ("300000", ("7", "12", "2"))], ["300000"])
    bottom = TOP + (BODY - TOP) * 2 // 16 - 25
    right = at(0.347) - 10
    ImageDraw.Draw(image).rectangle((right - 43 * lost + 8, bottom - 38, right, bottom + 4), 255)
    kept = "800000"[: 6 - lost]
    tokens = {
        "text": [name("小計", 0), name("甲", 1)],
        "digits": composed([kept * -(-4 // len(kept)), "3000007122", "300000"]),
    }
    lines = run(monkeypatch, image, tokens)
    assert isinstance(lines, list)
    assert len(lines) == 3
    assert lines[0].amount is None
    assert check_donations(lines).result is Result.UNKNOWN


def test_first_row_unread_stays(monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = {"text": NAMES, "digits": composed(["", *TEXTS[1:]])}
    lines = run(monkeypatch, donation_image(ROWS, ENDS), tokens)
    assert isinstance(lines, list)
    assert len(lines) == 5
    assert lines[0].amount is None
    assert check_donations(lines).result is Result.UNKNOWN


def test_lost_digit_is_unread(monkeypatch: pytest.MonkeyPatch) -> None:
    """線に触れて1けた拾えなかった金額を、けたの少ない金額として出さない。"""
    image = donation_image(ROWS, ENDS)
    bottom = TOP + (BODY - TOP) * 3 // 16 - 25
    right = at(0.347) - 12 - 43 * 2
    ImageDraw.Draw(image).rectangle((right - 32, bottom - 40, right + 4, bottom + 4), 255)
    texts = [TEXTS[0], "50000776776", *TEXTS[2:]]
    lines = run(monkeypatch, image, {"text": NAMES, "digits": composed(texts)})
    assert isinstance(lines, list)
    assert [x.amount for x in lines] == [1_000_000, None, 300_000, 800_000, 1_800_000]


@pytest.mark.parametrize(
    "date", [("7", "13", "2"), ("7", "2", "32"), ("7", "0", "5"), ("0", "1", "3")]
)
def test_impossible_date_is_unread(
    monkeypatch: pytest.MonkeyPatch, date: tuple[str, str, str]
) -> None:
    rows = [("1000000", date), ("500000", ("7", "7", "6"))]
    text = "".join(date) * (2 if len("".join(date)) < 4 else 1)
    tokens = {"text": NAMES[:2], "digits": composed([f"1000000{text}", TEXTS[1], "1500000"])}
    lines = run(monkeypatch, donation_image(rows, ["1500000"]), tokens)
    assert isinstance(lines, list)
    assert [x.date for x in lines[:2]] == ["", "7-7-6"]


def test_company_name_with_kei_is_not_a_subtotal(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [("800000", None), ("300000", ("7", "12", "2"))]
    tokens = {
        "text": [name("甲乙設計(株)", 0), name("丙", 1)],
        "digits": composed(["800000", "3000007122", "1100000"]),
    }
    lines = run(monkeypatch, donation_image(rows, ["1100000"]), tokens)
    assert isinstance(lines, list)
    assert lines[0] == Line(Kind.ROW, "甲乙設計(株)", 800_000)


def summary_image(blocks: list[int], *, with_units: bool = True) -> Image.Image:
    """総括表。上の2つの表には備考の欄が無い。"""
    image = Image.new("L", (2482, 3510), 255)
    draw = ImageDraw.Draw(image)
    value = 1000
    for index, count in enumerate(blocks):
        top = 300 + 1050 * index
        for x in (300, 1000, 2200, *([1700] if index == 2 else [])):
            draw.line((x, top, x, top + 950), 0, 5)
        right = 1690 if index == 2 else 2190
        if with_units:
            units(draw, right, top + 60)
        for row in range(count):
            digits(draw, right, top + 150 + 100 * row, str(value))
            value += 1
    return image


def test_summary_table(monkeypatch: pytest.MonkeyPatch) -> None:
    names = [item for block in SUMMARY_ITEMS for item in block]
    expected = [Line(Kind.ITEM, item, 1000 + i) for i, item in enumerate(names) if item != "員数"]
    texts = [str(line.amount) for line in expected]
    image = summary_image([5, 2, 8])
    assert run(monkeypatch, image, {"digits": composed(texts)}, Form.SUMMARY) == expected


def test_lost_row_of_a_table_never_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    """1行抜けて単位の行が残ると、数だけは合う。単位の行は「読めない」になる。"""
    texts = ["88888", *[str(1000 + i) for i in range(5)], *[str(1000 + i) for i in range(6, 14)]]
    lines = run(monkeypatch, summary_image([4, 2, 8]), {"digits": composed(texts)}, Form.SUMMARY)
    assert isinstance(lines, list)
    assert lines[0].amount is None


def test_business_table_names_the_last_two(monkeypatch: pytest.MonkeyPatch) -> None:
    image = Image.new("L", (2482, 3510), 255)
    draw = ImageDraw.Draw(image)
    for x in (300, 1000, 1700, 2200):
        draw.line((x, 400, x, 3000), 0, 5)
    digits(draw, 1300, 500, "33")  # 表の見出しの番号
    units(draw, 1690, 650)
    for index, text in enumerate(("1000", "2000", "3000", "3000")):
        digits(draw, 1690, 700 + 110 * index, text)
    texts = ["1000", "2000", "3000", "3000"]
    names = [
        Token(t, 0.13, y / 3510, 0.2, y / 3510 + 0.005) for t, y in (("新聞", 670), ("書籍", 780))
    ]
    lines = run(monkeypatch, image, {"text": names, "digits": composed(texts)}, Form.BUSINESS)
    assert lines == [
        Line(Kind.ITEM, "新聞", 1000),
        Line(Kind.ITEM, "書籍", 2000),
        Line(Kind.ITEM, "この頁の小計", 3000),
        Line(Kind.ITEM, "合計", 3000),
    ]


def test_plain_reading_joins_the_tokens_of_a_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """詰め直さない読み方。区切りごとに分かれた数字をつなぐ。"""
    rows = [("1000000", ("7", "11", "25")), ("500000", ("7", "7", "6"))]
    image = donation_image(rows, ["1500000"])
    y = (TOP + (BODY - TOP) * 2 / 16 - 40) / HEIGHT
    parts = [Token(t, x, y, x + 0.01, y) for t, x in (("000", 0.35), ("1", 0.31), ("000", 0.33))]
    monkeypatch.setattr(reading, "render_donation_page", lambda *_: image)
    monkeypatch.setattr(reading, "read_images", lambda images: dict.fromkeys(images, parts))
    page = PageId(Path("x.pdf"), 1, Form.DONATION)
    lines = read_pages({"p": page}, Method("page150", 150, packed=False))["p"]
    assert isinstance(lines, list)
    assert [x.amount for x in lines] == [1_000_000, None, None]


def test_lost_first_digit_is_not_zero_yen(monkeypatch: pytest.MonkeyPatch) -> None:
    """左端の「1」が落ちた 100,000 円は、0 円ではなく「読めない」。"""
    rows = [("00000", ("7", "12", "2"))]
    tokens = {"text": [name("甲", 0)], "digits": composed(["000007122", "00000"])}
    lines = run(monkeypatch, donation_image(rows, ["00000"]), tokens)
    assert isinstance(lines, list)
    assert [x.amount for x in lines] == [None, None]
    assert check_donations(lines).result is Result.UNKNOWN


@pytest.mark.parametrize("place", [0, 1, 2, 3])
def test_streak_over_a_whole_column_is_unread(monkeypatch: pytest.MonkeyPatch, place: int) -> None:
    """すじで、全部の行の同じけたが消えたとき。全部が10分の1になって「合う」のを防ぐ。"""
    rows = [
        ("1000000", ("7", "11", "25")),
        ("500000", ("7", "7", "6")),
        ("300000", ("7", "12", "2")),
        ("800000", None),
    ]
    image = donation_image(rows, ["1800000"])
    right = at(0.347) - 12 - 43 * place
    ImageDraw.Draw(image).rectangle((right - 32, TOP + 10, right + 4, BOTTOM - 10), 255)
    short = [amount[:-1] for amount, _ in rows]
    dates = [" 71125", "776776", "7122", ""]
    texts = [*(a + d for a, d in zip(short, dates, strict=True)), "180000"]
    lines = run(monkeypatch, image, {"text": NAMES, "digits": composed(texts)})
    assert isinstance(lines, list)
    assert {x.amount for x in lines} == {None}


@pytest.mark.parametrize("ends", [["1800000", "20"], ["1800000", "", "1800020"]])
def test_half_of_the_last_page_is_kept_as_unread(
    monkeypatch: pytest.MonkeyPatch, ends: list[str]
) -> None:
    texts = [*TEXTS[:4], *(["1800000", "2020"] if len(ends) == 2 else ["1800000", "", "1800020"])]
    lines = run(monkeypatch, donation_image(ROWS, ends), {"text": NAMES, "digits": composed(texts)})
    assert isinstance(lines, list)
    assert [x.kind for x in lines[-2:]] == [Kind.OTHER, Kind.TOTAL]
    assert sum(x.amount is None for x in lines[-2:]) == 1
    assert check_donations(lines).result is Result.UNKNOWN


def test_failure_only_at_the_text_size_does_not_stop_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = donation_image(ROWS, ENDS)

    def render(pdf: Path, _page: int, dpi: int) -> Image.Image:
        if pdf.name == "bad.pdf" and dpi == 150:
            raise LayoutError("x")
        return image

    monkeypatch.setattr(reading, "render_donation_page", render)
    monkeypatch.setattr(
        reading,
        "read_images",
        lambda images: {k: composed(TEXTS) if "digits" in k else NAMES for k in images},
    )
    pages = {n: PageId(Path(f"{n}.pdf"), 1, Form.DONATION) for n in ("a", "bad", "c")}
    results = read_pages(pages, PACKED)
    assert list(results) == ["a", "bad", "c"]
    assert isinstance(results["bad"], LayoutError)
    assert results["a"] == results["c"] and isinstance(results["a"], list)


LONG = [("1200000", ("7", "11", "25")), ("300000", ("7", "7", "6"))]


@pytest.mark.parametrize("rows", [LONG, LONG[:1]])
@pytest.mark.parametrize("width", [1, 3, 10, 45])
def test_streak_over_the_first_digits_is_unread(
    rows: list[tuple[str, tuple[str, str, str] | None]], width: int
) -> None:
    """いちばん左のけたが、すじで全部の行から消えても、短い金額を「読めた」にしない。"""
    total = str(sum(int(amount) for amount, _ in rows))
    truth = [amount for amount, _ in rows] + [total]
    clean = donation_image(rows, [total])
    first = at(0.347) - 12 - 43 * 6
    for x in range(first - 45, first + 15, 3):
        image = clean.copy()
        ImageDraw.Draw(image).rectangle((x, 0, x + width - 1, HEIGHT), 0)
        try:
            layout = reading._donation_layout(image)
        except LayoutError:
            continue
        found = [row for row in layout.rows if row.amount]
        for row, amount in zip(found, truth, strict=False):
            assert row.amount
            assert len(row.amount.glyphs) == len(amount) or not row.complete, (x, amount)


def test_clean_page_is_complete() -> None:
    layout = reading._donation_layout(donation_image(LONG, ["1500000"]))
    assert [len(r.amount.glyphs) for r in layout.rows if r.amount] == [7, 6, 7]
    assert all(row.complete for row in layout.rows)


def test_extra_line_in_the_amounts_of_a_table_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    image = expense_image(17)
    assert not isinstance(run(monkeypatch, image, {"digits": []}, Form.EXPENSE), LayoutError)
    ink = tables.ink_of(image)
    block = tables.find_blocks(ink)[0]
    x = (block.inner[0] + block.inner[-1]) // 2 + 30
    ImageDraw.Draw(image).line((x, 0, x, HEIGHT), 0, 6)
    lines = run(monkeypatch, image, {"digits": []}, Form.EXPENSE)
    assert isinstance(lines, LayoutError)


def digit_row(centers: list[int]) -> tables.DigitRow:
    shape = np.ones((30, 20), np.bool_)
    return tables.DigitRow(0.5, tuple(tables.Glyph(x - 10, 100, shape) for x in centers))


def test_wide_gap_between_groups_of_three_is_not_a_lost_digit() -> None:
    row = digit_row([100, 140, 180, 246, 286, 326])
    assert tables.complete_rows([row, row], 346) == [True, True]
    lost = digit_row([100, 140, 180, 246, 326])
    assert tables.complete_rows([lost, lost], 346) == [False, False]


def test_zero_yen_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = {"text": [name("甲", 0)], "digits": composed(["00007122", "0000"])}
    lines = run(monkeypatch, donation_image([("0", ("7", "12", "2"))], ["0"]), tokens)
    assert isinstance(lines, list)
    assert [x.amount for x in lines] == [0, 0]
