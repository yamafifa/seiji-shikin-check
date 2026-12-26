"""金額の欄が実線で4つに分かれた寄附の明細。作り物の絵で、けたの消えた金額を「読めた」にしないかを試す。"""

import numpy as np
import pytest
from PIL import Image, ImageDraw

from seiji_shikin import reading, tables
from seiji_shikin.lines import Kind
from seiji_shikin.pages import LayoutError
from test_reading import BODY, BOTTOM, FONT, HEIGHT, LEFT, RIGHT, TOP, WIDTH, at

NAME, DATE, ADDRESS, PERSON, NOTE = 0.174, 0.476, 0.558, 0.84, 0.984
CELL = (at(DATE) - at(NAME)) / 4
DIVIDERS = [round(at(NAME) + CELL * i) for i in (1, 2, 3)]
AMOUNTS = ["1600000000", "12000000", "75000", "1612075000"]


def right_of(place: int) -> int:
    """右から place けた目の数字の、右の端。1つの区画に3けたずつ入る。"""
    return round(at(DATE) - CELL / 3 * place - CELL / 6 + 12)


def divided(amounts: list[str] = AMOUNTS, lines: list[int] | None = None) -> Image.Image:
    """最後の金額は、この頁の小計。lines は、金額の欄の左の線から右の線まで。"""
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    inside = [at(NAME), *DIVIDERS, at(DATE)] if lines is None else lines
    draw.line((LEFT, TOP, LEFT, BOTTOM), 0, 5)
    for x in [*inside, at(ADDRESS), at(PERSON), at(NOTE), RIGHT]:
        draw.line((x, TOP, x, BODY), 0, 5)
    for index in range(17):
        y = TOP + (BODY - TOP) * index // 16
        draw.line((LEFT, y, RIGHT, y), 0, 3)
    for x in inside:
        draw.line((x, BODY, x, BOTTOM), 0, 5)
    for index in range(1, 4):
        y = BODY + (BOTTOM - BODY) * index // 3
        draw.line((LEFT, y, at(DATE), y), 0, 3)
    bottoms = [TOP + (BODY - TOP) * (i + 2) // 16 - 25 for i in range(len(amounts) - 1)]
    for amount, bottom in zip(amounts, [*bottoms, BODY + (BOTTOM - BODY) // 3 - 16], strict=True):
        for place, digit in enumerate(reversed(amount)):
            draw.text((right_of(place), bottom), digit, 0, FONT, anchor="rs")
    draw.rectangle((at(PERSON) - 12, 0, at(NOTE) + 12, HEIGHT), 0)
    return image


def complete(image: Image.Image) -> list[int] | None:
    """抜けが無いとした行の、けたの数。表の形で止まれば None。"""
    try:
        layout = reading._donation_layout(image)
    except LayoutError:
        return None
    return [len(row.amount.glyphs) for row in layout.rows if row.amount and row.complete]


TRUTH = [len(amount) for amount in AMOUNTS]


def never_short(image: Image.Image) -> None:
    """読めたとした行のけたの数は、どれも元のどれかの行と同じで、行ごとに短くなっていない。"""
    try:
        layout = reading._donation_layout(image)
    except LayoutError:
        return
    for row in layout.rows:
        if row.amount and row.complete:
            y = row.amount.y
            truth = min(zip(_heights(), TRUTH, strict=True), key=lambda one: abs(one[0] - y))[1]
            assert len(row.amount.glyphs) >= truth


def _heights() -> list[float]:
    rows = [TOP + (BODY - TOP) * (i + 2) // 16 - 25 for i in range(len(AMOUNTS) - 1)]
    return [y / HEIGHT for y in [*rows, BODY + (BOTTOM - BODY) // 3 - 16]]


def test_every_row_of_the_divided_form_is_complete() -> None:
    assert complete(divided()) == TRUTH


def test_known_lines_are_given_only_for_four_equal_parts() -> None:
    left, right = at(NAME), at(DATE)
    assert tables._dividers([left, *DIVIDERS, right]) == tuple(DIVIDERS)
    assert tables._dividers([left, right]) == ()
    assert tables._dividers([left, (left + right) // 2, right]) == ()
    for lines in (
        [left, *DIVIDERS, DIVIDERS[2] + 100, right],  # すじが1本多い
        [left, DIVIDERS[0] + 60, *DIVIDERS[1:], right],  # 1本が別の所にある
        [left, DIVIDERS[0], DIVIDERS[2], right],  # 1本足りない
        [left, *DIVIDERS],  # 端の線が無い
        [left, *DIVIDERS, right - 37],  # 端の線が、太いすじとくっついてずれている
    ):
        with pytest.raises(LayoutError):
            tables._dividers(lines)


@pytest.mark.parametrize("gone", range(5))
def test_lost_line_stops(gone: int) -> None:
    """端の線が消えると、端の区画の3けたが、どの行からも消える。"""
    lines = [at(NAME), *DIVIDERS, at(DATE)]
    del lines[gone]
    with pytest.raises(LayoutError, match="様式と違う"):
        reading._donation_layout(divided(lines=lines))


def test_broken_divider_never_shortens_an_amount() -> None:
    for x in DIVIDERS:
        for share in (0.2, 0.5, 0.8):
            image = divided()
            stop = TOP + round((BODY - TOP) * share)
            ImageDraw.Draw(image).rectangle((x - 5, TOP + 5, x + 5, stop), 255)
            never_short(image)


@pytest.mark.parametrize("tone", [0, 255])
@pytest.mark.parametrize("width", [1, 3, 10, 45])
def test_streak_never_shortens_an_amount(width: int, tone: int) -> None:
    """黒いすじと白いすじ。数字の上、区切りの線の上とすぐ横を通る。"""
    clean = divided()
    spots = [right_of(place) - 14 + shift for place in (0, 2, 4, 9) for shift in (-20, 0, 20)]
    spots += [x + shift for x in (DIVIDERS[1], at(DATE)) for shift in (-50, -30, -12, 0, 12, 30)]
    for x in spots:
        image = clean.copy()
        box = (x - width // 2, 0, x - width // 2 + width - 1, HEIGHT)
        ImageDraw.Draw(image).rectangle(box, tone)
        never_short(image)


def test_first_digits_that_vanish_with_a_streak_are_unread() -> None:
    """いちばん左の区画の数字が、どの行からも白く消える。横の線も切れているので分かる。"""
    image = divided(["1600000000", "1200000000", "2800000000"])
    x = right_of(9) - 14
    ImageDraw.Draw(image).rectangle((x - 20, 0, x + 20, HEIGHT), 255)
    assert complete(image) == []


def test_white_streak_needs_the_rules_to_be_cut() -> None:
    ink = tables.ink_of(divided())
    area = (at(NAME) + 4, at(DATE) - 3, TOP, BODY)
    assert not tables.white_streak(ink, *area)
    cut = ink.copy()
    cut[:, DIVIDERS[0] + 40 : DIVIDERS[0] + 44] = 0
    assert tables.white_streak(cut, *area)
    assert tables.white_streak(np.zeros_like(ink), *area)


def test_lost_page_total_is_not_dropped() -> None:
    image = divided()
    third = (BOTTOM - BODY) // 3
    ImageDraw.Draw(image).rectangle((at(NAME) + 5, BODY + 5, at(DATE) - 5, BODY + third - 5), 255)
    layout = reading._donation_layout(image)
    assert layout.rows[-1].kind is Kind.PAGE_TOTAL and layout.rows[-1].amount is None


@pytest.mark.parametrize("angle", [-0.3, -0.1, 0.1, 0.3])
def test_tilted_page_never_shortens_an_amount(angle: float) -> None:
    image = divided().rotate(angle, fillcolor=255)
    found = complete(image)
    assert found is None or all(count in TRUTH for count in found)
