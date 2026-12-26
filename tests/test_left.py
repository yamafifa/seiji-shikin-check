"""名前・金額・日付だけを残す画像。ページは作り物で、消す所の「名前」は灰色で塗ってある。"""

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from seiji_shikin import left, sorting
from seiji_shikin.left import SHAPES, Cut, Shape, check_heading, cut_left, main, render_left
from seiji_shikin.ocr import Token
from seiji_shikin.pages import LayoutError
from seiji_shikin.sorting import Donor, NotConfirmedError, Page, Verdict

WIDTH, HEIGHT = 3511, 2482
LEFT, RIGHT, TOP, STEP = 230, 3420, 320, 100
ROWS = 16  # 見出しと、明細の15行
HEAD, BODY = TOP + STEP, TOP + 2 * STEP
END = HEAD + ROWS * STEP
BOTTOM = END + 3 * 90
MARK, KEPT = 235, 245  # 消す所と、残す所の中身の濃さ（どちらも、線にも字にも見なされない）
NAME, AMOUNT = 240, 250  # 見出しの行の、氏名と金額の欄の濃さ（年月日は KEPT、代表者は MARK）
WORDS = {NAME: "寄附者の氏名", AMOUNT: "金額", KEPT: "年月日", MARK: "代表者の氏名"}
PLACE = ("R7/みほん党/a.pdf", 1)
FONT = ImageFont.load_default(size=42)


def x_of(shape: Shape, at: int) -> int:
    return LEFT + round(shape.lines[at] * (RIGHT - LEFT))


def write(image: Image.Image, shape: Shape, y: int, digits: str) -> None:
    """金額の欄に、右づめで書く。"""
    right = x_of(shape, shape.amount[1]) - 30
    pen = ImageDraw.Draw(image)
    pen.fontmode = "1"
    for at, digit in enumerate(reversed(digits)):
        pen.text((right - 43 * at, y), digit, 0, FONT, anchor="mm")


def draw(shape: Shape, rows: int = ROWS, gap: int = 0, first: int = 50) -> Image.Image:
    """区分の行・見出し・明細・下の3段がある、本物と同じ作りの表。表の外の全部にも「名前」がある。

    gap は、表の外の「名前」と、表の間のすき間。first は、1行目の金額の高さ。
    """
    end = HEAD + rows * STEP
    bottom = end + 3 * 90
    image = Image.new("L", (WIDTH, HEIGHT), MARK)
    pen = ImageDraw.Draw(image)
    pen.fontmode = "1"  # 数字のふちに、ぼけた濃さを作らない
    amount_left, amount_right = shape.amount
    if gap:
        pen.rectangle((LEFT - gap, TOP - gap, RIGHT + gap, bottom + gap), fill=255)
        pen.rectangle((x_of(shape, shape.date_right), TOP, RIGHT, end), fill=MARK)
    pen.rectangle((LEFT, TOP, x_of(shape, shape.date_right), end), fill=KEPT)
    pen.rectangle((LEFT, end, x_of(shape, amount_right), bottom), fill=KEPT)
    pen.rectangle((LEFT, HEAD, x_of(shape, amount_left), BODY), fill=NAME)
    pen.rectangle((x_of(shape, amount_left), HEAD, x_of(shape, amount_right), BODY), fill=AMOUNT)
    for at in range(len(shape.lines)):
        x = x_of(shape, at)
        start = TOP if at in (0, shape.date_right, len(shape.lines) - 1) else HEAD
        start = BODY if amount_left < at < amount_right else start
        pen.line((x, start, x, bottom if at <= amount_right else end), fill=0, width=5)
    for y in (TOP, *range(HEAD, end + 1, STEP)):
        pen.line((LEFT, y, RIGHT, y), fill=0, width=5)
    for y in range(end + 90, bottom + 1, 90):
        pen.line((LEFT, y, x_of(shape, amount_right), y), fill=0, width=5)
    # 明細の最後の行だけ、数字が無い
    amounts = [HEAD + STEP * n + 50 for n in range(1, rows - 1)]
    for y in (*amounts, *(end + 90 * n + 45 for n in range(3))):
        write(image, shape, y - 50 + first if y == amounts[0] else y, "1234")
        if y < end:
            middle = (x_of(shape, amount_right) + x_of(shape, amount_right + 1)) // 2
            pen.text((middle, y), "7-2-3", 0, FONT, anchor="mm")
    return image


def near(image: Image.Image, gray: int) -> bool:
    return bool((np.abs(np.asarray(image).astype(int) - gray) < 5).any())


def stopped(image: Image.Image, why: str = "を|が") -> None:
    with pytest.raises(LayoutError, match=why):
        cut_left(image)


every_shape = pytest.mark.parametrize("shape", SHAPES, ids=["A", "B", "C"])


@every_shape
@pytest.mark.parametrize("rows", [ROWS, 7])
def test_only_the_names_amounts_and_dates_are_left(shape: Shape, rows: int) -> None:
    kept = cut_left(draw(shape, rows)).image
    assert near(kept, KEPT)
    assert not near(kept, MARK)
    # 残す所の幅と高さ。下の段まで入っている
    assert abs(kept.width - (x_of(shape, shape.date_right) - LEFT)) < 40
    assert abs(kept.height - ((rows + 1) * STEP + 270)) < 40


@every_shape
def test_the_heading_is_cut_into_cells(shape: Shape) -> None:
    cut = cut_left(draw(shape))
    assert not any(near(cell, MARK) for cell in (cut.names, cut.amount, cut.date))
    assert near(cut.representative, MARK)
    at = shape.date_right + 1
    assert abs(cut.representative.width - (x_of(shape, at + 1) - x_of(shape, at))) < 20


@every_shape
@pytest.mark.parametrize("at", [0.02, 0.2, 0.44, 0.65, 0.92])
def test_an_extra_line_stops(shape: Shape, at: float) -> None:
    image = draw(shape)
    x = LEFT + round(at * (RIGHT - LEFT))
    ImageDraw.Draw(image).line((x, 900, x, 1100), fill=0, width=5)
    stopped(image, "数か位置が違う|太すぎる")


@every_shape
def test_every_missing_line_stops(shape: Shape) -> None:
    for at in range(len(shape.lines)):
        image = draw(shape)
        x = x_of(shape, at)
        ImageDraw.Draw(image).rectangle((x - 5, 0, x + 5, HEIGHT), fill=255)
        stopped(image)


@every_shape
@pytest.mark.parametrize("shift", [-30, 30])
def test_every_moved_line_stops(shape: Shape, shift: int) -> None:
    for at in range(1, len(shape.lines) - 1):
        ratio = shape.lines[at] + shift / (RIGHT - LEFT)
        lines = (*shape.lines[:at], ratio, *shape.lines[at + 1 :])
        stopped(draw(replace(shape, lines=lines)), "数か位置が違う")


@every_shape
def test_every_broken_line_stops(shape: Shape) -> None:
    """まん中でとぎれると2本に、端でとぎれると短い1本に見える。"""
    for at in range(len(shape.lines)):
        x = x_of(shape, at)
        for top, bottom in ((1000, 1010), (0, BODY + 60), (END - 60, HEIGHT)):
            image = draw(shape)
            ImageDraw.Draw(image).rectangle((x - 5, top, x + 5, bottom), fill=255)
            stopped(image, "数か位置が違う|とぎれている|通っていない|欠けている")


@every_shape
def test_the_edge_must_go_through_the_first_row(shape: Shape) -> None:
    image = draw(shape)
    x = x_of(shape, shape.date_right)
    ImageDraw.Draw(image).rectangle((x - 5, TOP + 5, x + 5, HEAD - 5), fill=255)
    stopped(image, "表の上から")


@every_shape
@pytest.mark.parametrize("tilt", [1.0, -1.0, 3.0, 90.0, 180.0])
def test_a_tilted_page_stops(shape: Shape, tilt: float) -> None:
    stopped(draw(shape).rotate(tilt, fillcolor=255))


@every_shape
@pytest.mark.parametrize("tilt", [0.2, -0.2, 0.4, -0.4])
def test_a_slightly_tilted_page_never_shows_the_hidden_part(shape: Shape, tilt: float) -> None:
    try:
        kept = cut_left(draw(shape, gap=40).rotate(tilt, fillcolor=255)).image
    except LayoutError:
        return
    assert not near(kept, MARK)


@every_shape
@pytest.mark.parametrize("y", [TOP + 50, HEAD + 50, 1050, END - 50])
def test_a_letter_over_the_edge_stops(shape: Shape, y: int) -> None:
    image = draw(shape)
    x = x_of(shape, shape.date_right)
    pen = ImageDraw.Draw(image)
    pen.rectangle((x - 40, y, x - 12, y + 6), fill=0)  # 線に届かない字は、止めない
    assert cut_left(image)
    pen.rectangle((x - 15, y, x + 15, y + 6), fill=0)
    stopped(image, "またいでいる")


@every_shape
def test_a_letter_over_the_edge_of_the_last_rows_stops(shape: Shape) -> None:
    image = draw(shape)
    x = x_of(shape, shape.amount[1])
    ImageDraw.Draw(image).rectangle((x - 15, END + 40, x + 15, END + 46), fill=0)
    stopped(image, "またいでいる")


@every_shape
@pytest.mark.parametrize("letter", ["8", "0", "N"])
@pytest.mark.parametrize("dx", [-3, 0, 3])
@pytest.mark.parametrize("y", [HEAD + 50, 1050, 1056])
def test_a_drawn_letter_over_the_edge_stops(shape: Shape, letter: str, dx: int, y: int) -> None:
    image = draw(shape)
    x = x_of(shape, shape.date_right)
    ImageDraw.Draw(image).text((x + dx, y), letter, 0, FONT, anchor="mm")
    stopped(image, "またいでいる")


@every_shape
@pytest.mark.parametrize("fill", [0, 220])
def test_a_letter_whose_gap_is_on_the_edge_stops(shape: Shape, fill: int) -> None:
    """「川」のように、線の上にすき間が来る字。薄い字でも止める。"""
    image = draw(shape)
    x = x_of(shape, shape.date_right)
    pen = ImageDraw.Draw(image)
    pen.rectangle((x - 14, 1030, x - 9, 1070), fill=fill)
    assert cut_left(image)  # 片側だけなら、止めない
    pen.rectangle((x + 9, 1030, x + 14, 1070), fill=fill)
    stopped(image, "またいでいる")


@every_shape
def test_a_slanting_stroke_over_the_edge_stops(shape: Shape) -> None:
    image = draw(shape)
    x = x_of(shape, shape.date_right)
    ImageDraw.Draw(image).line((x - 30, 1080, x + 30, 1020), fill=0, width=4)
    stopped(image, "またいでいる")


@every_shape
@pytest.mark.parametrize("tilt", [0.2, -0.2])
@pytest.mark.parametrize("y", [HEAD + 50, 1050, END - 50])
def test_a_letter_over_a_slightly_tilted_edge_stops(shape: Shape, tilt: float, y: int) -> None:
    """傾いた線では、字が線の幅の中だけに見えて、外の両側に届かないことがある。"""
    image = draw(shape, gap=40)
    assert cut_left(image.rotate(tilt, Image.Resampling.BICUBIC, fillcolor=255))
    x = x_of(shape, shape.date_right)
    ImageDraw.Draw(image).rectangle((x - 9, y - 10, x + 9, y + 10), fill=0)
    stopped(image.rotate(tilt, Image.Resampling.BICUBIC, fillcolor=255), "またいでいる")


@every_shape
def test_a_letter_over_any_other_side_stops(shape: Shape) -> None:
    right, amount = x_of(shape, shape.date_right), x_of(shape, shape.amount[1])
    for x, y in (
        (LEFT, 1050),
        (LEFT + 300, TOP),
        (right - 60, TOP),
        (right - 60, END),
        (LEFT + 300, BOTTOM),
        (amount - 60, BOTTOM),
    ):
        image = draw(shape)
        ImageDraw.Draw(image).rectangle((x - 9, y - 9, x + 9, y + 9), fill=0)
        stopped(image, "またいでいる")


@every_shape
@pytest.mark.parametrize("y", [TOP, HEAD, BODY, BOTTOM])
def test_a_missing_level_line_stops(shape: Shape, y: int) -> None:
    """縦の線は残っている。気づかないと、段が1つずれるか、いちばん下の段が落ちる。"""
    image = draw(shape)
    for at in range(len(shape.lines) - 1):
        box = (x_of(shape, at) + 4, y - 4, x_of(shape, at + 1) - 4, y + 4)
        ImageDraw.Draw(image).rectangle(box, fill=255)
    stopped(image, "罫線が欠けている|とぎれている|通っていない")


@every_shape
def test_only_the_rows_without_numbers_are_hidden(shape: Shape) -> None:
    image = draw(shape)
    x = x_of(shape, shape.amount[1])
    # 数字の無い行の、小さい印
    ImageDraw.Draw(image).ellipse((x - 90, END - 70, x - 70, END - 50), outline=0, width=3)
    cut = cut_left(image)
    kept = np.asarray(cut.image)
    column = kept[:, x - LEFT + left._MARGIN - 80]
    hidden = np.flatnonzero(column == left._HIDDEN) + TOP - left._MARGIN
    last = hidden[hidden > END - STEP]
    last = last[last < END]
    assert last[0] < END - STEP + 15
    assert last[-1] > END - 10
    assert len(last) == last[-1] - last[0] + 1
    for y in range(HEAD + STEP + 50, END - STEP, STEP):  # 数字の高さだけが残る
        assert not (abs(hidden - y) < 15).any()
        assert (abs(hidden - y) < 45).any()
    assert len(cut.numbers) == 2 * (ROWS - 2) + 3


@every_shape
def test_the_units_above_the_first_row_are_hidden(shape: Shape) -> None:
    """1行目の上の「百万」「千」「円」は、読み違えると名前に見える。"""
    image = draw(shape, first=74)
    x = x_of(shape, shape.amount[1])
    pen = ImageDraw.Draw(image)
    pen.rectangle((x - 60, BODY + 10, x - 38, BODY + 38), fill=20)  # 数字と同じ大きさ
    cut = cut_left(image)
    assert not near(cut.image, 20)
    assert not any(near(number, 20) for number in cut.numbers)


@every_shape
def test_a_page_without_numbers_stops(shape: Shape) -> None:
    image = np.asarray(draw(shape)).copy()
    for at in range(shape.amount[0], shape.date_right):
        image[BODY + 6 :, x_of(shape, at) + 6 : x_of(shape, at + 1) - 5][
            image[BODY + 6 :, x_of(shape, at) + 6 : x_of(shape, at + 1) - 5] < 230
        ] = 255
    stopped(Image.fromarray(image), "横の罫線|金額の行が見つからない")


@every_shape
@pytest.mark.parametrize("column", ["name", "amount", "date"])
def test_a_big_stamp_beside_the_number_stops(shape: Shape, column: str) -> None:
    image = draw(shape)
    at = {"name": 0, "amount": shape.amount[0], "date": shape.amount[1]}[column]
    x = x_of(shape, at) + 12
    ImageDraw.Draw(image).ellipse((x, 1035, x + 51, 1086), outline=0, width=4)
    stopped(image, "より大きい")


@every_shape
@pytest.mark.parametrize("dx", [-60, -50, -35, -20, -10, 0])
@pytest.mark.parametrize("fill", [0, 215])
def test_a_stamp_on_a_line_stops(shape: Shape, dx: int, fill: int) -> None:
    """線にかかると左右に割れて、それぞれは小さく見える。薄い印も止める。"""
    x = x_of(shape, shape.amount[1])
    for y in (HEAD + 15, 1035):
        image = draw(shape)
        ImageDraw.Draw(image).ellipse((x + dx, y, x + dx + 70, y + 70), outline=fill, width=4)
        ImageDraw.Draw(image).line((x, HEAD, x, BOTTOM), fill=0, width=5)
        stopped(image, "より大きい")


def test_a_row_read_only_with_its_dashes_is_not_read() -> None:
    """消していない点線は、数字と読まれることがある。"""
    cut = cut_left(draw(SHAPES[0]))
    count = len(cut.numbers)
    rows = [Token("1,234", 0.1, at / count, 0.5, (at + 0.9) / count) for at in range(count)]
    left.check_numbers(cut, [rows], [[]])
    with pytest.raises(LayoutError, match="数字を読めない行"):
        left.check_numbers(cut, [rows[1:]], [rows])


@every_shape
def test_a_stamp_beside_a_name_stops_without_numbers(shape: Shape) -> None:
    image = draw(shape)
    pen = ImageDraw.Draw(image)
    top = HEAD + 5 * STEP
    for at in range(shape.amount[0], shape.date_right):
        pen.rectangle((x_of(shape, at) + 6, top + 12, x_of(shape, at + 1) - 6, top + 88), fill=255)
    cut_left(image)
    x = x_of(shape, shape.amount[0]) - 80  # 名前の欄の、縦の線にかからない所
    pen.ellipse((x, top + 25, x + 52, top + 77), outline=0, width=4)
    stopped(image, "大きい字か印")


def test_a_dash_above_the_cut_erases_nothing() -> None:
    cell = np.full((46, 60), 255, np.uint8)
    cell[8:38, 30:34] = 0
    strip = left._strip(cell, [(30, -20, 4, 6)])
    assert strip is not None
    assert np.array_equal(np.asarray(strip), cell)


@pytest.mark.usefixtures("home")
def test_both_the_erased_and_the_untouched_rows_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    image = draw(SHAPES[0])
    dash = x_of(SHAPES[0], SHAPES[0].amount[1]) - 30 - 43 * 4
    for at in range(BODY + 8, BOTTOM - 20, 10):
        if not any(abs(at - line) < 12 for line in range(HEAD, END + 1, STEP)):
            ImageDraw.Draw(image).rectangle((dash, at, dash + 4, at + 5), fill=0)
    cut = cut_left(image)
    given: dict[str, Image.Image] = {}
    monkeypatch.setattr(left, "render_page", lambda *_: image)
    monkeypatch.setattr(left, "read_images", lambda images: given.update(images) or read(images))
    render_left([PLACE])
    for at, layout in enumerate(left._LAYOUTS):
        for kind, rows in (("rows", cut.numbers), ("raw", cut.untouched)):
            assert given[f"000-{kind}{at}"].tobytes() == left._number_sheet(rows, *layout).tobytes()
        assert given[f"000-rows{at}"].tobytes() != given[f"000-raw{at}"].tobytes()


@every_shape
def test_only_the_dashes_between_digits_are_erased(shape: Shape) -> None:
    """「川口」の「川」まで点線として消すと、名前と読めなくなる。"""
    image = draw(shape)
    pen = ImageDraw.Draw(image)
    dash = x_of(shape, shape.amount[1]) - 30 - 43 * 4
    for y in range(BODY + 8, BOTTOM - 20, 10):
        if not any(abs(y - line) < 12 for line in range(HEAD, END + 1, STEP)):
            pen.rectangle((dash, y, dash + 4, y + 5), fill=0)
            # 日付の「川」と、欄の左からの長さが同じ所。日付の欄まで消してはいけない
            other = x_of(shape, shape.amount[0]) + 15
            pen.rectangle((other, y, other + 3, y + 5), fill=0)
    y = HEAD + 5 * STEP + 50
    river = [x_of(shape, shape.amount[0]) + 32, x_of(shape, shape.amount[1]) + 15]
    for x in river:
        for step in (0, 9, 18):
            pen.rectangle((x + step, y - 13, x + step + 3, y + 13), fill=0)
    cut = cut_left(image)
    numbers = [np.asarray(number) < 150 for number in cut.numbers]
    amount, date = numbers[2 * 4], numbers[2 * 4 + 1]
    left_of = dash - x_of(shape, shape.amount[0])
    assert np.count_nonzero(amount[:, :60].any(axis=0)) == 12
    assert np.count_nonzero(date[:, :24].any(axis=0)) == 8
    if left_of > 70:  # 桁の区切りの点線は、どの段でも消える
        assert not any(number[:, left_of - 6 : left_of + 4].any() for number in numbers[0:28:2])
        # 何も消していないほうには、残っている
        assert all(
            (np.asarray(raw)[:, left_of - 6 : left_of + 4] < 150).any()
            for raw in cut.untouched[0:28:2]
        )
    assert [raw.size for raw in cut.untouched] == [number.size for number in cut.numbers]


@every_shape
def test_a_missing_line_under_the_last_row_stops(shape: Shape) -> None:
    image = draw(shape)
    pen = ImageDraw.Draw(image)
    for at in range(len(shape.lines) - 1):
        pen.rectangle((x_of(shape, at) + 4, END - 4, x_of(shape, at + 1) - 4, END + 4), fill=KEPT)
    stopped(image, "欠けている")


@every_shape
def test_a_stamp_in_the_headings_stops(shape: Shape) -> None:
    for y in (TOP + 15, HEAD + 15):
        for x in (LEFT + 200, x_of(shape, shape.amount[0]) + 20):
            image = draw(shape)
            ImageDraw.Draw(image).ellipse((x, y, x + 70, y + 70), outline=0, width=4)
            stopped(image, "より大きい")


@every_shape
def test_the_last_date_is_hidden_even_if_the_edge_is_short(shape: Shape) -> None:
    image = draw(shape)
    x = x_of(shape, shape.date_right)
    pen = ImageDraw.Draw(image)
    pen.rectangle((x - 5, END - 12, x + 5, END - 4), fill=255)
    middle = (x_of(shape, shape.amount[1]) + x_of(shape, shape.amount[1] + 1)) // 2
    pen.rectangle((middle, END - 60, middle + 20, END - 40), fill=20)
    assert not near(cut_left(image).image, 20)


@every_shape
def test_a_thick_line_stops(shape: Shape) -> None:
    """線にすじが重なると、残す所の右端がどこか決められない。"""
    image = draw(shape)
    x = x_of(shape, shape.date_right)
    ImageDraw.Draw(image).rectangle((x - 18, 900, x + 18, 1100), fill=0)
    stopped(image, "太すぎる")


@every_shape
def test_a_table_without_rows_stops(shape: Shape) -> None:
    image = draw(shape)
    pen = ImageDraw.Draw(image)
    for y in range(BODY, HEIGHT, 10):
        for at in range(len(shape.lines) - 1):
            pen.rectangle((x_of(shape, at) + 4, y, x_of(shape, at + 1) - 4, y + 10), fill=255)
    stopped(image, "横の罫線")


def test_a_page_without_a_table_stops() -> None:
    stopped(Image.new("L", (WIDTH, HEIGHT), 255), "見つからない")


def test_a_narrow_table_stops() -> None:
    small = draw(SHAPES[0]).resize((WIDTH // 2, HEIGHT // 2))
    page = Image.new("L", (WIDTH, HEIGHT), 255)
    page.paste(small, (0, 0))
    stopped(page, "表の幅")


# ---- 見出し


def headed(*texts: str, copy: int = 0) -> list[Token]:
    """names・amount・date・representative の順の、見出しの文字。copy 回目の並びだけにある。"""
    height = 1 / (4 * left._COPIES)
    return [
        Token(text, 0.1, height * (4 * copy + at + 0.3), 0.5, height * (4 * copy + at + 0.6))
        for at, text in enumerate(texts)
        if text
    ]


@pytest.fixture(scope="module")
def cut() -> Cut:
    return cut_left(draw(SHAPES[0]))


@pytest.mark.parametrize("last", ["職業(又は代表者の氏名)", "代表 者の氏名"])
def test_a_good_heading(cut: Cut, last: str) -> None:
    check_heading(cut, headed("寄附者の氏名", "金 額", "年月日", last))


@pytest.mark.parametrize(
    "texts",
    [
        ("寄附者の氏名", "金額", "年月日", ""),
        ("寄附者の氏名", "金額", "年月日", "備考"),
        ("寄附者の氏名", "", "年月日", "代表者の氏名"),
        ("寄附者の氏名", "金額", "", "代表者の氏名"),
        ("寄附者の氏名", "年月日", "金額", "代表者の氏名"),
        ("代表者の氏名", "金額", "年月日", "代表者の氏名"),
        ("氏名及び住所", "金額", "年月日", "職業"),
        ("寄附者の氏名", "金額所在地", "年月日", "職業"),
        ("寄附者の氏名", "金額", "年月日職業", "職業"),
        ("", "金額", "年月日", "代表者の氏名"),
        ("", "", "", ""),
    ],
)
def test_a_wrong_heading_stops_without_telling_the_words(cut: Cut, texts: tuple[str, ...]) -> None:
    with pytest.raises(LayoutError) as caught:
        check_heading(cut, headed(*texts))
    assert "寄附者の氏名" not in str(caught.value)


@pytest.mark.parametrize("copy", range(left._COPIES))
def test_a_heading_in_any_of_the_copies_counts(cut: Cut, copy: int) -> None:
    good = ("氏名", "金額", "年月日", "職業")
    check_heading(cut, headed(*good, copy=copy))
    for at, text in enumerate(good):  # 1つの欄だけが、その回にだけ読めた
        others = [t for i, t in enumerate(good) if i != at]
        others.insert(at, "")
        check_heading(cut, headed(*others) + headed(*[""] * at, text, copy=copy))
    for cell in range(3):  # 消すはずの見出しが、その回にだけ読めた
        with pytest.raises(LayoutError, match="消すはず"):
            check_heading(cut, headed(*good) + headed(*[""] * cell, "住所", copy=copy))


@pytest.mark.parametrize(
    "text", ["佐々木", "山﨑", "山 田", "Ito", "1234見本", "林", "7-2-3林", "み"]
)
def test_a_name_beside_the_numbers_stops_without_telling_it(cut: Cut, text: str) -> None:
    count = len(cut.numbers)
    good = [Token("1,234", 0.1, (at + 0.2) / count, 0.5, (at + 0.8) / count) for at in range(count)]
    left.check_numbers(cut, [good])
    left.check_numbers(cut, [good, [Token("7年2月3日", 0.6, 0.1 / count, 0.9, 0.9 / count)]])
    bad = Token(text, 0.6, 4.2 / count, 0.9, 4.8 / count)
    with pytest.raises(LayoutError) as caught:
        left.check_numbers(cut, [good, [bad]])
    assert text not in str(caught.value)

    def broken(at: int) -> list[Token]:
        return [Token("1l.-iI1l.-iI1l.", 0.1, (at + 0.2) / count, 0.5, (at + 0.8) / count)]

    left.check_numbers(cut, [broken(2), good])  # 読みくずれは、ほかの大きさで読めればよい
    for at in range(count):  # どの行でも、数字が読めなければ止める
        with pytest.raises(LayoutError, match="数字を読めない行"):
            left.check_numbers(cut, [good[:at] + good[at + 1 :], [], broken(at)])


def test_only_one_letter_may_be_unread() -> None:
    image = draw(SHAPES[0])
    y = HEAD + STEP + 50
    ImageDraw.Draw(image).rectangle(
        (x_of(SHAPES[0], 2) + 6, y - 30, x_of(SHAPES[0], 3) - 6, y + 30), fill=KEPT
    )
    write(image, SHAPES[0], y, "0")
    one = cut_left(image)
    count = len(one.numbers)
    rest = [Token("1", 0.1, (a + 0.2) / count, 0.5, (a + 0.8) / count) for a in range(1, count)]
    left.check_numbers(one, [rest])


# ---- 入口


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, int], Page]:
    """仕分けの一覧を作り物に替え、読み取りは正しい見出しを返す。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "local").mkdir()
    reason = f"寄附の内訳：{Donor.COMPANY}"
    pages = {PLACE: Page(*PLACE, 7, Verdict.READ, reason)}
    monkeypatch.setattr(sorting, "_readable", lambda: (pages, {PLACE[0]: "指紋"}))
    monkeypatch.setattr(sorting, "check_same", lambda *_: None)
    monkeypatch.setattr(left, "render_page", lambda *_: draw(SHAPES[1]))
    monkeypatch.setattr(left, "read_images", read)
    return pages


def words_on(sheet: Image.Image) -> list[Token]:
    """見出しを並べた紙を、上から見て、濃さごとに決めた言葉を返す。"""
    gray = np.asarray(sheet).astype(int)
    tokens = []
    for shade, word in WORDS.items():
        rows = np.flatnonzero((gray == shade).sum(axis=1) > 50)
        for part in np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1) if len(rows) else []:
            top, bottom = float(part[0]) / len(gray), float(part[-1]) / len(gray)
            tokens.append(Token(word, 0.1, top, 0.5, bottom))
    return tokens


def numbers_on(sheet: Image.Image) -> list[Token]:
    """字のある段ごとに、数字を返す。"""
    rows = np.flatnonzero((np.asarray(sheet) < 150).any(axis=1))
    parts = np.split(rows, np.flatnonzero(np.diff(rows) > 5) + 1)
    tall = sheet.height
    return [Token("1234", 0.1, float(p[0]) / tall, 0.5, float(p[-1]) / tall) for p in parts]


def read(images: dict[str, Image.Image]) -> dict[str, list[Token]]:
    # 渡した順と、返る順は、同じとは限らない
    return {
        key: (words_on if key.endswith("head") else numbers_on)(images[key])
        for key in reversed(images)
    }


def run(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["left", *args])
    return main()


@pytest.mark.usefixtures("home")
def test_the_command_writes_only_the_kept_part(monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(monkeypatch, "image", *map(str, PLACE), "local/a.png") == 0
    image = Image.open("local/a.png")
    assert near(image, KEPT)
    assert not near(image, MARK)
    with pytest.raises(SystemExit):
        run(monkeypatch, "image", *map(str, PLACE), "a.png")


@pytest.mark.parametrize("sheet", ["rows2", "raw2"])
def test_every_page_gets_its_own_image_and_reason(
    home: dict[tuple[str, int], Page], monkeypatch: pytest.MonkeyPatch, sheet: str
) -> None:
    bad = draw(SHAPES[0])
    x = x_of(SHAPES[0], SHAPES[0].date_right + 1)
    ImageDraw.Draw(bad).rectangle((x + 4, HEAD + 4, x + 400, BODY - 4), fill=255)
    images = {
        1: Image.new("L", (WIDTH, HEIGHT), 255),
        2: draw(SHAPES[1]),
        3: bad,
        4: draw(SHAPES[2]),
        5: draw(SHAPES[0]),
        6: draw(SHAPES[0], 7),
    }
    for page in images:
        home[PLACE[0], page] = replace(home[PLACE], page=page)
    monkeypatch.setattr(left, "render_page", lambda _, page, __: images[page])
    names = Token("見本", 0.1, 0.4, 0.5, 0.42)

    def with_a_name(sheets: dict[str, Image.Image]) -> dict[str, list[Token]]:
        # 名前が読めるのは、6ページ目（作れた画像の5つ目）の数字の行だけ
        return {
            k: [*found, names] if k == f"004-{sheet}" else found
            for k, found in read(sheets).items()
        }

    monkeypatch.setattr(left, "read_images", with_a_name)
    made = render_left([(PLACE[0], page) for page in images])
    assert "数字のほかの字" in str(made[PLACE[0], 6])
    assert "見つからない" in str(made[PLACE[0], 1])
    assert "「代表者」の見出し" in str(made[PLACE[0], 3])
    for page in (2, 4, 5):
        image = made[PLACE[0], page]
        assert isinstance(image, Image.Image)
        assert image.tobytes() == cut_left(images[page]).image.tobytes()


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("bad", ["page", "heading"])
def test_a_stopped_page_leaves_no_image(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    Path("local/a.png").write_bytes(b"old")
    if bad == "page":
        monkeypatch.setattr(left, "render_page", lambda *_: draw(SHAPES[1]).rotate(180))
    else:
        monkeypatch.setattr(left, "read_images", lambda images: {key: [] for key in images})
    assert run(monkeypatch, "image", *map(str, PLACE), "local/a.png") == 1
    assert not Path("local/a.png").exists()


@pytest.mark.parametrize(
    ("verdict", "reason", "form"),
    [
        (Verdict.READ, f"寄附の内訳：{Donor.POLITICAL}", 7),
        (Verdict.READ, f"寄附の内訳：{Donor.PERSON}", 7),
        (Verdict.SKIP, f"寄附の内訳：{Donor.COMPANY}", 7),
        (Verdict.UNKNOWN, "寄附者の区分が確かめられない", 7),
        (Verdict.READ, f"寄附の内訳：{Donor.COMPANY}", 6),
    ],
)
def test_only_pages_of_companies_are_opened(
    home: dict[tuple[str, int], Page],
    monkeypatch: pytest.MonkeyPatch,
    verdict: Verdict,
    reason: str,
    form: int,
) -> None:
    home[PLACE] = Page(*PLACE, form, verdict, reason)
    monkeypatch.setattr(left, "render_page", lambda *_: pytest.fail("画像にした"))
    with pytest.raises(NotConfirmedError):
        render_left([PLACE])


@pytest.mark.usefixtures("home")
def test_check_tells_only_numbers_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    section = type("S", (), {"places": (PLACE,)})
    monkeypatch.setattr(left, "load_all", dict)
    monkeypatch.setattr(left, "sections_of", lambda _: [section])
    monkeypatch.setattr(left, "sections_for", lambda *_: [])
    assert run(monkeypatch, "check") == 0
    assert "1 ページのうち、残す所だけの画像を作れる：1" in capsys.readouterr().out
    monkeypatch.setattr(left, "render_page", lambda *_: Image.new("L", (WIDTH, HEIGHT), 255))
    assert run(monkeypatch, "check") == 0
    assert run(monkeypatch, "check", "--political") == 0
    assert "止めた 1 ページ" in capsys.readouterr().out
    assert list(Path("local").iterdir()) == []


@pytest.mark.parametrize("shape", SHAPES, ids=["A", "B", "C"])
def test_a_page_of_a_political_group(
    home: dict[tuple[str, int], Page], monkeypatch: pytest.MonkeyPatch, shape: Shape
) -> None:
    home[PLACE] = Page(*PLACE, 7, Verdict.READ, f"寄附の内訳：{Donor.POLITICAL}")
    monkeypatch.setattr(left, "render_page", lambda *_: draw(shape))
    (made,) = render_left([PLACE], Donor.POLITICAL).values()
    assert isinstance(made, Image.Image)
    assert near(made, KEPT) and not near(made, MARK)
    # 会社・団体の道からは開かない
    with pytest.raises(NotConfirmedError):
        render_left([PLACE])
    assert run(monkeypatch, "image", *map(str, PLACE), "local/a.png") == 1
    assert run(monkeypatch, "image", "--political", *map(str, PLACE), "local/a.png") == 0


@pytest.mark.parametrize("donor", [Donor.PERSON, Donor.COMPANY, None])
def test_only_political_pages_are_opened_in_the_political_way(
    home: dict[tuple[str, int], Page], monkeypatch: pytest.MonkeyPatch, donor: Donor | None
) -> None:
    home[PLACE] = Page(*PLACE, 7, Verdict.READ, f"寄附の内訳：{donor}")
    monkeypatch.setattr(left, "render_page", lambda *_: pytest.fail("画像にした"))
    with pytest.raises(NotConfirmedError):
        render_left([PLACE], Donor.POLITICAL)
    with pytest.raises(NotConfirmedError):
        render_left([PLACE], Donor.PERSON)
