"""名前・金額・日付だけを残す画像。ページは作り物で、消す所の「名前」は灰色で塗ってある。"""

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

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
MARK, KEPT = 180, 215  # 消す所と、残す所の中身の濃さ（どちらも、線とは見なされない）
PLACE = ("R7/みほん党/a.pdf", 1)


def x_of(shape: Shape, at: int) -> int:
    return LEFT + round(shape.lines[at] * (RIGHT - LEFT))


def draw(shape: Shape, rows: int = ROWS, gap: int = 0) -> Image.Image:
    """区分の行・見出し・明細・下の3段がある、本物と同じ作りの表。表の外の全部にも「名前」がある。

    gap は、表の外の「名前」と、表の間のすき間。
    """
    end = HEAD + rows * STEP
    bottom = end + 3 * 90
    image = Image.new("L", (WIDTH, HEIGHT), MARK)
    pen = ImageDraw.Draw(image)
    amount_left, amount_right = shape.amount
    if gap:
        pen.rectangle((LEFT - gap, TOP - gap, RIGHT + gap, bottom + gap), fill=255)
        pen.rectangle((x_of(shape, shape.date_right), TOP, RIGHT, end), fill=MARK)
    pen.rectangle((LEFT, TOP, x_of(shape, shape.date_right), end), fill=KEPT)
    pen.rectangle((LEFT, end, x_of(shape, amount_right), bottom), fill=KEPT)
    for at in range(len(shape.lines)):
        x = x_of(shape, at)
        start = TOP if at in (0, shape.date_right, len(shape.lines) - 1) else HEAD
        start = BODY if amount_left < at < amount_right else start
        pen.line((x, start, x, bottom if at <= amount_right else end), fill=0, width=5)
    for y in (TOP, *range(HEAD, end + 1, STEP)):
        pen.line((LEFT, y, RIGHT, y), fill=0, width=5)
    for y in range(end + 90, bottom + 1, 90):
        pen.line((LEFT, y, x_of(shape, amount_right), y), fill=0, width=5)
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
            stopped(image, "数か位置が違う|とぎれている|通っていない")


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


def headed(*texts: str) -> list[Token]:
    """names・amount・date・representative の順の、見出しの文字。1回目の並びだけにある。"""
    height = 1 / (4 * left._COPIES)
    return [
        Token(text, 0.1, height * (at + 0.3), 0.5, height * (at + 0.6))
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
        ("", "", "", ""),
    ],
)
def test_a_wrong_heading_stops_without_telling_the_words(cut: Cut, texts: tuple[str, ...]) -> None:
    with pytest.raises(LayoutError) as caught:
        check_heading(cut, headed(*texts))
    assert "寄附者の氏名" not in str(caught.value)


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


def read(images: dict[str, Image.Image]) -> dict[str, list[Token]]:
    return {key: headed("氏名", "金額", "年月日", "代表者") for key in images}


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
    assert run(monkeypatch, "check") == 0
    assert "1 ページのうち、残す所だけの画像を作れる：1" in capsys.readouterr().out
    monkeypatch.setattr(left, "render_page", lambda *_: Image.new("L", (WIDTH, HEIGHT), 255))
    assert run(monkeypatch, "check") == 0
    assert "止めた 1 ページ" in capsys.readouterr().out
    assert list(Path("local").iterdir()) == []
