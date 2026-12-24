"""金額の欄だけの画像。作り物の表に、欄の外の「名前」の代わりの灰色を置いて試す。"""

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from seiji_shikin import amounts
from seiji_shikin.amounts import main, render_amount_page
from seiji_shikin.pages import LayoutError
from seiji_shikin.sorting import NotConfirmedError

WIDTH, HEIGHT = 1755, 1241
LEFT, RIGHT = 110, 1662
HEADING = 45  # 見出しの1行。外枠だけが、ここまで上にのびる
NAME, MONEY = 200, 120  # 欄の外の「名前」と、欄の中の「金額」


@pytest.fixture
def form(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> int:
    """仕分けの一覧に無い作り物なので、様式の番号を直に決める（入口は test_sorting.py で試す）。"""
    number: int = request.param
    monkeypatch.setattr(amounts, "_form", lambda *_: number)
    return number


def across(ratio: float) -> int:
    return LEFT + round(ratio * (RIGHT - LEFT))


def blank() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    return image, ImageDraw.Draw(image)


def upright(draw: ImageDraw.ImageDraw, ratio: float, top: int, bottom: int) -> None:
    draw.line((across(ratio), top, across(ratio), bottom), fill=0, width=2)


def draw_expense(columns: tuple[float, ...] = (0.306, 0.516, 0.726)) -> Image.Image:
    image, draw = blank()
    for ratio in (0.0, 1.0):
        upright(draw, ratio, 250 - HEADING, 1100)
    for ratio in columns:
        upright(draw, ratio, 250, 1100)
    for y in range(250, 1101, 50):
        draw.line((LEFT, y, RIGHT, y), fill=0, width=2)
    draw.rectangle((across(0.02), 310, across(0.28), 340), fill=NAME)
    draw.rectangle((across(0.75), 310, across(0.98), 340), fill=NAME)
    draw.rectangle((across(0.33), 310, across(0.5), 340), fill=MONEY)
    draw.rectangle((across(0.3), 1130, across(0.6), 1160), fill=NAME)
    return image


def draw_summary(first: float = 0.345, second: float = 0.673) -> Image.Image:
    image, draw = blank()
    for top, bottom in ((180, 380), (440, 560)):
        for ratio in (0.0, second, 1.0):
            upright(draw, ratio, top, bottom)
        for y in range(top, bottom + 1, 40):
            draw.line((LEFT, y, RIGHT, y), fill=0, width=2)
    for ratio in (0.0, 1.0):
        upright(draw, ratio, 640 - HEADING, 1100)
    for ratio in (first, second):
        upright(draw, ratio, 640, 1100)
    for y in range(640, 1101, 46):
        draw.line((LEFT, y, RIGHT, y), fill=0, width=2)
    draw.rectangle((across(0.02), 190, across(0.3), 210), fill=NAME)
    draw.rectangle((across(0.02), 700, across(0.3), 720), fill=NAME)
    draw.rectangle((across(second + 0.02), 700, across(0.98), 720), fill=NAME)
    draw.rectangle((across(0.8), 190, across(0.98), 210), fill=MONEY)
    draw.rectangle((across(first + 0.05), 700, across(second - 0.05), 720), fill=MONEY)
    return image


def render(folder: Path, image: Image.Image) -> Image.Image:
    path = folder / "a.pdf"
    image.save(path, resolution=150)
    return render_amount_page(path, 1, 150)


def solid(image: Image.Image, color: int) -> int:
    """その濃さで塗ったかたまりの大きさ（画素）。線のふちの灰色は数えない。"""
    near = np.abs(np.asarray(image).astype(int) - color) < 20
    return int((near[8:, 8:] & near[:-8, :-8] & near[8:, :-8] & near[:-8, 8:]).sum())


def streak(image: Image.Image) -> Image.Image:
    """寄附の表の右よりに、読み取りのすじが走ったページ。"""
    ImageDraw.Draw(image).line((across(0.58), 0, across(0.58), HEIGHT), fill=60, width=2)
    return image


def tilt(image: Image.Image, angle: float) -> Image.Image:
    return image.rotate(angle, fillcolor=255, resample=Image.Resampling.BICUBIC)


@pytest.mark.parametrize("form", [13], indirect=True)
@pytest.mark.parametrize("angle", [0.0, 0.3, -0.3])
def test_expense_page_shows_only_the_money(form: int, tmp_path: Path, angle: float) -> None:
    original = draw_expense()
    image = render(tmp_path, tilt(original, angle))
    assert solid(image, NAME) == 0
    assert solid(image, MONEY) > 0.9 * solid(original, MONEY)


@pytest.mark.parametrize("form", [2], indirect=True)
@pytest.mark.parametrize("columns", [(0.345, 0.673), (0.447, 0.726)])
@pytest.mark.parametrize("angle", [0.0, 0.3, -0.3])
def test_summary_page_shows_only_the_money(
    form: int, tmp_path: Path, columns: tuple[float, float], angle: float
) -> None:
    image = draw_summary(*columns)
    result = render(tmp_path, tilt(image, angle))
    assert solid(result, NAME) == 0
    assert solid(result, MONEY) > 0.9 * solid(image, MONEY)


@pytest.mark.parametrize("form", [2], indirect=True)
def test_summary_page_with_a_streak_still_hides_the_names(form: int, tmp_path: Path) -> None:
    assert solid(render(tmp_path, streak(draw_summary())), NAME) == 0


@pytest.mark.parametrize("form", [2], indirect=True)
def test_a_correction_right_of_the_table_is_shown(form: int, tmp_path: Path) -> None:
    image = draw_summary()
    ImageDraw.Draw(image).rectangle((RIGHT + 10, 190, RIGHT + 50, 210), fill=MONEY)
    before = solid(render(tmp_path, draw_summary()), MONEY)
    assert solid(render(tmp_path, image), MONEY) > before


@pytest.mark.parametrize("form", [13], indirect=True)
def test_a_seal_below_the_expense_table_does_not_stop_it(form: int, tmp_path: Path) -> None:
    image = draw_expense()
    ImageDraw.Draw(image).line((across(0.6), 1095, across(0.6), 1190), fill=0, width=2)
    assert solid(render(tmp_path, image), MONEY) > 0


@pytest.mark.parametrize("form", [13], indirect=True)
@pytest.mark.parametrize(
    "columns",
    [
        (0.306, 0.516),  # 1本無い
        (0.306, 0.516, 0.65, 0.726),  # 知らない線がある
        (0.196, 0.347, 0.405, 0.822, 0.951),  # 寄附の明細
        (0.175, 0.25, 0.326, 0.402, 0.477, 0.558, 0.84, 0.984),
    ],
)
def test_unknown_expense_shapes_give_no_image(
    form: int, tmp_path: Path, columns: tuple[float, ...]
) -> None:
    with pytest.raises(LayoutError):
        render(tmp_path, draw_expense(columns))


@pytest.mark.parametrize("form", [2], indirect=True)
@pytest.mark.parametrize("image", [draw_summary(0.2, 0.5), draw_expense(), blank()[0]])
def test_unknown_summary_shapes_give_no_image(
    form: int, tmp_path: Path, image: Image.Image
) -> None:
    with pytest.raises(LayoutError):
        render(tmp_path, image)


def test_command_leaves_no_image_when_it_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "local" / "a.png"
    output.parent.mkdir()

    def refuse(*_: object) -> Image.Image:
        raise NotConfirmedError("個人のページ")

    monkeypatch.setattr(sys, "argv", ["amounts", "a.pdf", "1", "local/a.png"])
    monkeypatch.setattr(amounts, "render_amount_page", lambda *_: blank()[0])
    assert main() == 0
    assert output.exists()
    monkeypatch.setattr(amounts, "render_amount_page", refuse)
    assert main() == 1
    assert not output.exists()
    assert "止めた" in capsys.readouterr().err


def fade(image: Image.Image, ratios: tuple[float, ...], top: int, bottom: int) -> Image.Image:
    """縦の線の一部がかすれて消えたページ。"""
    draw = ImageDraw.Draw(image)
    for ratio in ratios:
        draw.rectangle((across(ratio) - 5, top, across(ratio) + 5, bottom), fill=255)
    return image


@pytest.mark.parametrize("form", [13], indirect=True)
@pytest.mark.parametrize("ratios", [(0.306,), (0.516,), (0.306, 0.516)])
@pytest.mark.parametrize("rows", [(245, 302), (1048, 1105), (245, 402), (948, 1105)])
def test_an_expense_line_that_lost_an_end_never_loses_a_row(
    form: int, tmp_path: Path, ratios: tuple[float, ...], rows: tuple[int, int]
) -> None:
    with pytest.raises(LayoutError):
        render(tmp_path, fade(draw_expense(), ratios, *rows))


@pytest.mark.parametrize("form", [2], indirect=True)
@pytest.mark.parametrize(
    ("ratios", "rows"),
    [
        *(
            (ratios, rows)
            for ratios in ((0.345,), (0.673,), (0.345, 0.673))
            for rows in ((635, 688), (1052, 1105))
        ),
        ((0.673,), (175, 262)),  # 上の表の始め
        ((0.673,), (518, 565)),  # 上の表の終わり
    ],
)
def test_a_summary_line_that_lost_an_end_never_loses_a_row(
    form: int, tmp_path: Path, ratios: tuple[float, ...], rows: tuple[int, int]
) -> None:
    with pytest.raises(LayoutError):
        render(tmp_path, fade(draw_summary(), ratios, *rows))


@pytest.mark.parametrize("form", [2], indirect=True)
@pytest.mark.parametrize("shift", [(0.0, 0.0), (0.007, -0.007), (-0.007, 0.007), (0.007, 0.007)])
def test_digits_next_to_a_shifted_line_are_not_cut(
    form: int, tmp_path: Path, shift: tuple[float, float]
) -> None:
    first, second = 0.345 + shift[0], 0.673 + shift[1]
    image = draw_summary(first, second)
    draw = ImageDraw.Draw(image)
    draw.rectangle((across(first) + 5, 1010, across(second) - 5, 1030), fill=MONEY)
    draw.rectangle((across(second) + 5, 270, across(0.98), 290), fill=MONEY)
    result = render(tmp_path, image)
    for top in (270, 1010):
        ends = []
        for picture in (image, result):
            near = np.abs(np.asarray(picture)[top + 5].astype(int) - MONEY) < 20
            # 線のふちの1画素だけの灰色は数えない
            ends.append(np.flatnonzero(near[1:-1] & (near[:-2] | near[2:])))
        assert abs(ends[0].min() - ends[1].min()) <= 2
        assert abs(ends[0].max() - ends[1].max()) <= 2
