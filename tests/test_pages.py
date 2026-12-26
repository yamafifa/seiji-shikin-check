"""作り物の PDF だけを使う。実在の人の名前は使わない。"""

import contextlib
import sys
from itertools import combinations
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw

from seiji_shikin import pages
from seiji_shikin.pages import (
    LayoutError,
    main,
    number_band,
    render_donation_page,
    render_page,
    render_table_page,
)

WIDTH, HEIGHT = 1755, 1241
# 実物で測った2つの様式の、縦線の位置（表の幅を1とする）
LAYOUT_A = [0.0, 0.196, 0.347, 0.405, 0.822, 0.951, 1.0]
LAYOUT_B = [0.0, 0.175, 0.25, 0.326, 0.402, 0.477, 0.558, 0.84, 0.984, 1.0]
MARK = 200  # 欄の中の「名前」の代わりに塗る灰色（罫線と見なされない濃さ）


@pytest.fixture(autouse=True)
def confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """作り物の PDF は仕分けの一覧に無いので、入口の検査を外す（入口は test_sorting.py で試す）。"""
    monkeypatch.setattr(pages, "require_readable", lambda *_: None)
    monkeypatch.setattr(pages, "require_company", lambda *_: None)


def draw_page(columns: list[float], left: int = 110, right: int = 1662) -> Image.Image:
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    xs = [left + round(c * (right - left)) for c in columns]
    for x in xs:
        draw.line((x, 180, x, 1100), fill=0, width=2)
    for y in range(180, 1101, 46):
        draw.line((left, y, right, y), fill=0, width=2)
    if len(xs) >= 3:
        draw.rectangle((xs[-3] + 6, 300, xs[-2] - 6, 1050), fill=MARK)
    draw.rectangle((1550, 1180, 1650, 1200), fill=0)  # 右下の番号
    return image


def save_pdf(path: Path, image: Image.Image, rotation: int = 0) -> Path:
    """rotation は PDF の回転の印。見た目が image と同じになるよう、中の絵を逆に回しておく。"""
    image.rotate(rotation, expand=True).save(path, resolution=150)
    if rotation:
        document = pdfium.PdfDocument(path)
        document[0].set_rotation(rotation)
        rotated = path.with_name("rotated.pdf")
        document.save(rotated)
        document.close()
        return rotated
    return path


def has_mark(image: Image.Image) -> bool:
    near = np.abs(np.asarray(image).astype(int) - MARK) < 20
    # 線のふちにも薄い灰色が出るので、4画素四方の角がそろうかたまりだけを数える
    solid = near[4:, 4:] & near[:-4, :-4] & near[4:, :-4] & near[:-4, 4:]
    return bool(solid.any())


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_page_is_upright(tmp_path: Path, rotation: int) -> None:
    original = draw_page(LAYOUT_A)
    pdf = save_pdf(tmp_path / "a.pdf", original, rotation)
    image = render_page(pdf, 1, 150)
    assert abs(image.width - WIDTH) <= 2 and abs(image.height - HEIGHT) <= 2
    difference = np.asarray(image.resize((WIDTH, HEIGHT))).astype(int) - np.asarray(original)
    assert np.abs(difference).mean() < 5


def test_dpi_changes_size(tmp_path: Path) -> None:
    pdf = save_pdf(tmp_path / "a.pdf", draw_page(LAYOUT_A))
    assert render_page(pdf, 1, 300).width == pytest.approx(WIDTH * 2, abs=4)


@pytest.mark.parametrize("page", [0, 2, -1])
def test_missing_page_is_an_error(tmp_path: Path, page: int) -> None:
    pdf = save_pdf(tmp_path / "a.pdf", draw_page(LAYOUT_A))
    with pytest.raises(ValueError, match="ページは無い"):
        render_page(pdf, page)


def test_number_band_has_only_the_number(tmp_path: Path) -> None:
    band = number_band(render_page(save_pdf(tmp_path / "a.pdf", draw_page(LAYOUT_A)), 1))
    assert (np.asarray(band) < 50).any()
    assert not has_mark(band)
    assert band.height < HEIGHT * 0.11


@pytest.mark.parametrize("columns", [LAYOUT_A, LAYOUT_B])
@pytest.mark.parametrize("tilt", [0.0, 0.3, -0.3])
@pytest.mark.parametrize("dpi", [110, 150, 300])
def test_representative_column_is_painted(
    tmp_path: Path, columns: list[float], tilt: float, dpi: int
) -> None:
    page = draw_page(columns).rotate(tilt, fillcolor=255)
    pdf = save_pdf(tmp_path / "a.pdf", page)
    assert has_mark(render_page(pdf, 1, dpi))
    painted = render_donation_page(pdf, 1, dpi)
    assert not has_mark(painted)
    # ほかの欄まで塗っていない
    assert (np.asarray(painted) < 50).mean() < 0.25


def test_rotated_page_is_painted(tmp_path: Path) -> None:
    pdf = save_pdf(tmp_path / "a.pdf", draw_page(LAYOUT_A), 90)
    assert not has_mark(render_donation_page(pdf, 1))


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(Image.new("L", (WIDTH, HEIGHT), 255), id="表が無い"),
        pytest.param(draw_page([0, 0.2, 0.35, 0.4, 0.95, 1.0]), id="線が1本足りない"),
        pytest.param(draw_page([0, 0.2, 0.3, 0.4, 0.5, 0.7, 1.0]), id="欄の位置が違う"),
        pytest.param(draw_page(LAYOUT_A).rotate(180), id="上下が逆"),
        pytest.param(draw_page(LAYOUT_B).rotate(180), id="上下が逆（様式B）"),
        pytest.param(draw_page(LAYOUT_A).rotate(90, expand=True), id="絵だけが横向き"),
    ],
)
def test_unknown_layout_gives_no_image(tmp_path: Path, page: Image.Image) -> None:
    with pytest.raises(LayoutError):
        render_donation_page(save_pdf(tmp_path / "a.pdf", page), 1)


@pytest.mark.usefixtures("confirmed")
def test_command_writes_only_in_local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = save_pdf(tmp_path / "a.pdf", draw_page(LAYOUT_A))
    monkeypatch.chdir(tmp_path)

    def run(output: str) -> int:
        monkeypatch.setattr(sys, "argv", ["pages", str(pdf), "1", output, "--kind", "donation"])
        return main()

    assert run("local/a.png") == 0
    assert not has_mark(Image.open(tmp_path / "local/a.png"))
    with pytest.raises(SystemExit):
        run("a.png")
    with pytest.raises(SystemExit):
        run("local/../a.png")
    assert not (tmp_path / "a.png").exists()


@pytest.mark.usefixtures("confirmed")
def test_command_leaves_no_image_when_layout_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = save_pdf(tmp_path / "a.pdf", Image.new("L", (WIDTH, HEIGHT), 255))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["pages", str(pdf), "1", "local/a.png", "--kind", "donation"])
    (tmp_path / "local").mkdir()
    (tmp_path / "local/a.png").write_bytes(b"old")
    assert main() == 1
    assert not (tmp_path / "local/a.png").exists()


@pytest.mark.parametrize("columns", [LAYOUT_A, LAYOUT_B])
@pytest.mark.parametrize("tilt", [1.0, -1.0, 3.0, -3.0])
def test_strong_tilt_is_painted_or_stopped(
    tmp_path: Path, columns: list[float], tilt: float
) -> None:
    """塗り残した画像だけは、決して返さない。"""
    pdf = save_pdf(tmp_path / "a.pdf", draw_page(columns).rotate(tilt, fillcolor=255))
    try:
        painted = render_donation_page(pdf, 1)
    except LayoutError:
        return
    assert not has_mark(painted)


@pytest.mark.parametrize("columns", [LAYOUT_A, LAYOUT_B])
@pytest.mark.parametrize("extra", [0.81, 0.845, 0.857, 0.87, 0.9, 0.94, 0.97])
def test_extra_line_is_painted_or_stopped(
    tmp_path: Path, columns: list[float], extra: float
) -> None:
    image = draw_page(columns)
    x = 110 + round(extra * (1662 - 110))
    ImageDraw.Draw(image).line((x, 0, x, HEIGHT), fill=0, width=2)
    try:
        painted = render_donation_page(save_pdf(tmp_path / "a.pdf", image), 1)
    except LayoutError:
        return
    assert not has_mark(painted)


@pytest.mark.parametrize("columns", [LAYOUT_A, LAYOUT_B])
@pytest.mark.parametrize("extra", [-0.04, 0.81, 0.845, 0.857, 0.9, 0.94, 0.97, 1.03, 1.05])
def test_table_stops_even_when_the_column_is_unclear(
    tmp_path: Path, columns: list[float], extra: float
) -> None:
    image = draw_page(columns)
    x = 110 + round(extra * (1662 - 110))
    ImageDraw.Draw(image).line((x, 0, x, HEIGHT), fill=0, width=2)
    pdf = save_pdf(tmp_path / "a.pdf", image)
    with pytest.raises(LayoutError):
        render_table_page(pdf, 1)
    ImageDraw.Draw(image).rectangle((1424, 1130, 1580, 1170), fill=MARK)
    with contextlib.suppress(LayoutError):
        assert not has_mark(number_band(image))


@pytest.mark.parametrize("columns", [LAYOUT_A, LAYOUT_B])
def test_faint_line_beside_a_streak_stops(tmp_path: Path, columns: list[float]) -> None:
    """本物の左端がかすれ、すぐ右にすじがあるとき。"""
    image = draw_page(columns)
    draw = ImageDraw.Draw(image)
    true_left = 110 + round(columns[-3] * (1662 - 110))
    draw.rectangle((true_left - 3, 180, true_left + 3, 800), fill=255)
    streak = 110 + round((columns[-3] + 0.018) * (1662 - 110))
    draw.line((streak, 0, streak, HEIGHT), fill=0, width=2)
    with pytest.raises(LayoutError):
        render_donation_page(save_pdf(tmp_path / "a.pdf", image), 1)


@pytest.mark.parametrize("columns", [LAYOUT_A, LAYOUT_B])
@pytest.mark.parametrize("missing", [0, 1, -1, -2, -3])
def test_table_stops_when_a_line_is_missing(
    tmp_path: Path, columns: list[float], missing: int
) -> None:
    image = draw_page(columns)
    x = 110 + round(columns[missing] * (1662 - 110))
    ImageDraw.Draw(image).rectangle((x - 3, 170, x + 3, 1110), fill=255)
    with pytest.raises(LayoutError):
        render_table_page(save_pdf(tmp_path / "a.pdf", image), 1)


def test_table_and_band_never_show_the_column(tmp_path: Path) -> None:
    image = draw_page(LAYOUT_A)
    draw = ImageDraw.Draw(image)
    draw.rectangle((1400, 1130, 1580, 1170), fill=MARK)  # 帯の範囲まで続く「名前」
    pdf = save_pdf(tmp_path / "a.pdf", image)
    with pytest.raises(LayoutError, match="明細の形"):
        render_table_page(pdf, 1)
    assert not has_mark(number_band(render_page(pdf, 1)))


def test_output_must_be_a_png(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "local").mkdir()
    pdf = save_pdf(tmp_path / "local/a.pdf", draw_page(LAYOUT_A))
    monkeypatch.setattr(sys, "argv", ["pages", str(pdf), "1", "local/a.pdf", "--kind", "donation"])
    with pytest.raises(SystemExit):
        main()
    assert pdf.exists()


@pytest.mark.parametrize(("page", "expected"), [("1", 0), ("2", 1)])
@pytest.mark.parametrize("kind", ["table", "band"])
@pytest.mark.usefixtures("confirmed")
def test_command_other_kinds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, page: str, expected: int
) -> None:
    pdf = save_pdf(tmp_path / "a.pdf", draw_page([0.0, 0.5, 1.0]))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["pages", str(pdf), page, "local/b.png", "--kind", kind])
    assert main() == expected
    assert (tmp_path / "local/b.png").exists() == (expected == 0)


@pytest.mark.parametrize("columns", [LAYOUT_A, LAYOUT_B])
@pytest.mark.parametrize("tilt", [1.2, -1.2, 2.0, -3.0, 5.0])
def test_table_and_band_stop_when_tilted(tmp_path: Path, columns: list[float], tilt: float) -> None:
    image = draw_page(columns)
    ImageDraw.Draw(image).rectangle((1424, 1130, 1580, 1170), fill=MARK)
    pdf = save_pdf(tmp_path / "a.pdf", image.rotate(tilt, fillcolor=255))
    with pytest.raises(LayoutError):
        render_table_page(pdf, 1)
    with pytest.raises(LayoutError):
        number_band(render_page(pdf, 1))


@pytest.mark.parametrize("columns", [LAYOUT_A, LAYOUT_B])
def test_table_stops_when_any_two_lines_are_missing(tmp_path: Path, columns: list[float]) -> None:
    """欄の左端と、もう1本が両方消えても止まる。"""
    for first, second in combinations(range(len(columns)), 2):
        image = draw_page(columns)
        for index in (first, second):
            x = 110 + round(columns[index] * (1662 - 110))
            ImageDraw.Draw(image).rectangle((x - 3, 170, x + 3, 1110), fill=255)
        with pytest.raises(LayoutError):
            render_table_page(save_pdf(tmp_path / "a.pdf", image), 1)


@pytest.mark.parametrize("sign", [0.18, 0.83, 0.97])
def test_each_sign_of_a_donation_page_stops(tmp_path: Path, sign: float) -> None:
    image = draw_page([0.0, sign, 1.0])
    # 縦線の切れはしの数では止まらないよう、線の途中を消す
    ImageDraw.Draw(image).rectangle((1150, 560, 1540, 830), fill=255)
    with pytest.raises(LayoutError):
        render_table_page(save_pdf(tmp_path / "a.pdf", image), 1)


@pytest.mark.parametrize("columns", [[0.0, 1.0], [0.0, 0.30, 0.38, 0.45, 0.53, 0.61, 1.0]])
@pytest.mark.parametrize("tilt", [0.0, 0.5, 2.0])
def test_real_table_shapes_are_not_stopped(
    tmp_path: Path, columns: list[float], tilt: float
) -> None:
    page = draw_page(columns).rotate(tilt, fillcolor=255)
    assert render_table_page(save_pdf(tmp_path / "a.pdf", page), 1).size
