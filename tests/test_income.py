"""その他の収入の表。作り物の紙だけを使い、摘要と備考の字の代わりに灰色を塗る。"""

from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from seiji_shikin import amounts, income, reading, tables
from seiji_shikin.check import Result, check_income
from seiji_shikin.income import OTHER, classify, render_income_page
from seiji_shikin.lines import Kind, Line
from seiji_shikin.ocr import Token
from seiji_shikin.pages import LayoutError
from seiji_shikin.reading import Form, Method, PageId, read_pages
from seiji_shikin.sorting import NotConfirmedError

WIDTH, HEIGHT = 3510, 2482
LEFT, RIGHT, TOP, BOTTOM = 300, 3200, 400, 2100
MARK = 120  # 名前の代わり
FONT = ImageFont.load_default(size=42)
SECRET = "甲野乙郎"  # 作り物の名前


@pytest.fixture(autouse=True)
def confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """作り物の PDF は仕分けの一覧に無いので、入口の検査を外す（入口は test_sorting.py で試す）。"""
    monkeypatch.setattr(income, "require_readable", lambda *_: None)
    says(monkeypatch, "1000")


def says(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    """会話で見る画像の、名前の確かめに使う文字読み取りの代わり。"""
    tokens = [Token(text, 0, 0, 1, 1)]
    monkeypatch.setattr(amounts, "read_images", lambda images: dict.fromkeys(images, tokens))


@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("政党交付金", "政党交付金"),
        ("政党交付金(第1回)", "政党交付金"),
        ("令和7年分 政党交付金", "政党交付金"),
        ("立法事務費(衆議院)", "立法事務費"),
        ("参議院立法事務費", "立法事務費"),
        ("普通預金利息", "利息"),
        # 決まった言葉のほかに何かあれば、残さない
        ("政党交付金返還", OTHER),
        ("政党交付金の利息", OTHER),
        ("過年度政党交付金の返還", OTHER),
        ("12 政党交付金", "政党交付金"),
        ("委託費(立法事務費)", "立法事務費"),
        ("受取利息 甲乙銀行", "利息"),
        ("甲乙法務局供託金利息", "利息"),
        ("甲乙法務局供託金返還", "供託金"),
        (f"政党交付金 {SECRET}", OTHER),
        (f"家賃 {SECRET}", OTHER),
        (SECRET, OTHER),
        ("", OTHER),
    ],
)
def test_only_fixed_words_are_kept(text: str, word: str) -> None:
    assert classify(text) == (Kind.ITEM, word)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("この頁の小計", Kind.PAGE_TOTAL),
        ("1件10万円未満のもの", Kind.OTHER),
        ("合 計", Kind.TOTAL),
        ("小計", Kind.SUBTOTAL),
        ("合計額の返還", Kind.ITEM),
    ],
)
def test_labels_at_the_bottom(text: str, kind: Kind) -> None:
    assert classify(text)[0] is kind


def draw_income(
    inner: tuple[float, ...] = (0.305, 0.60), amounts: tuple[str, ...] = ()
) -> Image.Image:
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    places = [LEFT + x * (RIGHT - LEFT) for x in inner]
    for x in (LEFT, *places, RIGHT):
        draw.line((x, TOP, x, BOTTOM), fill=0, width=5)
    for y in range(TOP, BOTTOM + 1, 100):
        draw.line((LEFT, y, RIGHT, y), fill=0, width=3)
    left, right = places[0] if places else RIGHT, places[-1] if places else LEFT
    for y in range(TOP + 20, BOTTOM, 100):
        for start, end in ((LEFT + 20, left - 12), (right + 12, RIGHT - 20)):
            if start < end:
                draw.rectangle((start, y, end, y + 50), fill=MARK)
    for index, text in enumerate(amounts):
        for place, digit in enumerate(reversed(text)):
            x = right - 14 - 43 * place
            draw.text((x, TOP + 180 + 100 * index), digit, 0, FONT, anchor="rs")
    return image


def only_amounts(image: Image.Image, inner: tuple[float, ...] = (0.305, 0.60)) -> bool:
    """金額の欄に数字があり、欄の外は真っ白か。"""
    left, right = (
        round((LEFT + x * (RIGHT - LEFT)) * image.width / WIDTH) for x in (inner[0], inner[-1])
    )
    marks = np.asarray(image)
    outside = min(marks[:, :left].min(), marks[:, right:].min())
    return bool(outside == 255 and marks[:, left:right].min() < 100)


SHAPES = [
    (0.305, 0.60),
    (0.40, 0.54),
    (0.25, 0.56),
    (0.39, 0.446, 0.502, 0.558, 0.615),
]


@pytest.mark.parametrize("inner", SHAPES)
def test_picture_has_only_the_amounts(
    monkeypatch: pytest.MonkeyPatch, inner: tuple[float, ...]
) -> None:
    page = draw_income(inner, ("1234567",))
    assert not only_amounts(page, inner)
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    image = render_income_page(Path("x.pdf"), 1, tables.DPI)
    assert image.size == page.size
    assert only_amounts(image, inner)


@pytest.mark.parametrize(
    "inner",
    [
        pytest.param((), id="線が無い"),
        pytest.param((0.305,), id="金額の欄の線が1本"),
        pytest.param((0.20, 0.305, 0.60), id="摘要の中にすじ"),
        pytest.param((0.20, 0.60), id="左の線が消えて、摘要の中にすじ"),
        pytest.param((0.305, 0.80), id="右の線が消えて、備考の中にすじ"),
        pytest.param((0.20, 0.39, 0.446, 0.502, 0.558), id="けたの線がずれている"),
    ],
)
def test_unknown_shape_gives_no_picture(
    monkeypatch: pytest.MonkeyPatch, inner: tuple[float, ...]
) -> None:
    monkeypatch.setattr(income, "render_page", lambda *_: draw_income(inner))
    with pytest.raises(LayoutError):
        render_income_page(Path("x.pdf"), 1)


AMOUNTS = ("300000", "200000", "500000", "10000", "510000")
WORDS = ("政党交付金", f"家賃 {SECRET}", "この頁の小計", "1件10万円未満のもの", "合計")


def word(text: str, index: int) -> Token:
    y = TOP + 140 + 100 * index
    return Token(text, 0.1, y / HEIGHT, 0.2, (y + 30) / HEIGHT)


def run(
    monkeypatch: pytest.MonkeyPatch,
    render: Callable[[Path, int, int], Image.Image],
    words: Sequence[str],
    amounts: Sequence[str],
) -> tuple[list[Line] | LayoutError, dict[str, Image.Image]]:
    given: dict[str, Image.Image] = {}

    def read(images: dict[str, Image.Image]) -> dict[str, list[Token]]:
        given.update(images)
        packed = [
            Token(text, 0.07, (80 * i + 55) / 2000, 0.5, (80 * i + 95) / 2000)
            for i, text in enumerate(amounts)
        ]
        return {"p-text": [word(w, i) for i, w in enumerate(words)], "p-digits": packed}

    monkeypatch.setattr(income, "render_ocr_page", render)
    monkeypatch.setattr(reading, "read_images", read)
    source = PageId(Path("x.pdf"), 1, Form.INCOME)
    return read_pages({"p": source}, Method("packed", 150, packed=True))["p"], given


def test_names_never_leave_the_reader(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    page = draw_income(amounts=AMOUNTS)
    lines, given = run(monkeypatch, lambda *_: page.copy(), WORDS, AMOUNTS)
    assert lines == [
        Line(Kind.ITEM, "政党交付金", 300_000),
        Line(Kind.ITEM, OTHER, 200_000),
        Line(Kind.PAGE_TOTAL, "この頁の小計", 500_000),
        Line(Kind.OTHER, "1件10万円未満のもの", 10_000),
        Line(Kind.TOTAL, "合計", 510_000),
    ]
    assert SECRET not in "".join(capsys.readouterr())
    # 備考は、読み取りソフトにも渡さない
    note = round((LEFT + 0.60 * (RIGHT - LEFT)) + 10)
    assert np.asarray(given["p-text"])[:, note:].min() == 255


DIVIDED = (0.39, 0.446, 0.502, 0.558, 0.615)


def with_footer(
    amounts: tuple[str, ...],
    ends: tuple[str, ...],
    inner: tuple[float, ...] = DIVIDED,
    tiers: int = 3,
) -> Image.Image:
    """小計・10万円未満・合計の欄が、表のすぐ下にある様式。2段なら、小計は表の中にある。"""
    image = draw_income(inner, amounts)
    draw = ImageDraw.Draw(image)
    left, right = (LEFT + x * (RIGHT - LEFT) for x in (inner[0], inner[-1]))
    for x in (LEFT + 120, left, right):
        draw.line((x, BOTTOM, x, BOTTOM + 90 * tiers), fill=0, width=5)
    for index in range(tiers + 1):
        y = BOTTOM + 90 * index
        draw.line((LEFT + 120, y, right, y), fill=0, width=3)
    for index, text in enumerate(ends):
        for place, digit in enumerate(reversed(text)):
            x, y = right - 14 - 43 * place, BOTTOM + 90 * index + 72
            draw.text((x, y), digit, 0, FONT, anchor="rs")
    return image


@pytest.mark.parametrize("ends", [("500000",), ("500000", "10000", "510000")])
def test_boxes_below_the_table_are_read_by_place(
    monkeypatch: pytest.MonkeyPatch, ends: tuple[str, ...]
) -> None:
    page = with_footer(("300000", "200000"), ends)
    words = ("政党交付金", "利息")
    lines, _ = run(monkeypatch, lambda *_: page.copy(), words, ("300000", "200000", *ends))
    assert isinstance(lines, list)
    kinds = [Kind.PAGE_TOTAL, Kind.OTHER, Kind.TOTAL][: len(ends)]
    assert [line.kind for line in lines] == [Kind.ITEM, Kind.ITEM, *kinds]
    assert check_income(lines).result is Result.MATCH


@pytest.mark.parametrize(
    ("total", "result"), [("510000", Result.MATCH), ("505000", Result.MISMATCH)]
)
def test_two_boxes_below_the_table_are_read(
    monkeypatch: pytest.MonkeyPatch, total: str, result: Result
) -> None:
    """10万円未満と合計だけが、表の下にある様式。"""
    amounts = ("300000", "200000", "500000")
    page = with_footer(amounts, ("10000", total), (0.305, 0.60), 2)
    words = ("政党交付金", "利息", "この頁の小計")
    lines, _ = run(monkeypatch, lambda *_: page.copy(), words, (*amounts, "10000", total))
    assert isinstance(lines, list)
    assert [line.kind for line in lines][2:] == [Kind.PAGE_TOTAL, Kind.OTHER, Kind.TOTAL]
    assert check_income(lines).result is result
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    image = np.asarray(render_income_page(Path("x.pdf"), 1, tables.DPI))
    assert (image[BOTTOM + 100 : BOTTOM + 170] < 100).any()


@pytest.mark.parametrize(
    ("tiers", "gap"), [(2, 5), (2, 60), (2, 130), (3, 5), (3, 60), (3, 130), (3, 160), (3, 215)]
)
@pytest.mark.parametrize("sides", [(0,), (1,), (0, 1)])
def test_broken_boxes_below_the_table_stop(
    monkeypatch: pytest.MonkeyPatch, tiers: int, sides: tuple[int, ...], gap: int
) -> None:
    """欄の線が切れて段の数が決まらなければ、欄が無いことにせずに止まる。"""
    page = with_footer(("300000",), ("300000", "10000"), DIVIDED, tiers)
    draw = ImageDraw.Draw(page)
    for side in sides:
        x = LEFT + (0.39, 0.615)[side] * (RIGHT - LEFT)
        draw.rectangle((x - 14, BOTTOM + gap, x + 14, BOTTOM + gap + 9), fill=255)
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    with pytest.raises(LayoutError):
        render_income_page(Path("x.pdf"), 1)
    lines, _ = run(monkeypatch, lambda *_: page.copy(), ("利息",), ("300000",))
    assert isinstance(lines, LayoutError)


@pytest.mark.parametrize("angle", [-0.5, -0.4, 0.0, 0.4, 0.5])
@pytest.mark.parametrize("tiers", [2, 3])
def test_broken_boxes_on_tilted_paper_stop(
    monkeypatch: pytest.MonkeyPatch, angle: float, tiers: int
) -> None:
    """傾きと線のとぎれが重なっても、下の欄を無いことにしない。"""
    amounts = ("300000", "200000", "500000")
    page = with_footer(amounts, ("10000", "999000"), (0.305, 0.60), tiers)
    draw = ImageDraw.Draw(page)
    for place in (0.305, 0.60):
        x = LEFT + place * (RIGHT - LEFT)
        draw.rectangle((x - 14, BOTTOM + 3, x + 14, BOTTOM + 13), fill=255)
    page = page.rotate(angle, fillcolor=255)
    lines, _ = run(monkeypatch, lambda *_: page.copy(), WORDS[:3], amounts)
    assert isinstance(lines, LayoutError)
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    with pytest.raises(LayoutError):
        render_income_page(Path("x.pdf"), 1)


@pytest.mark.parametrize("inner", [(0.305, 0.60), DIVIDED])
@pytest.mark.parametrize("lost", [80, 100, 300, 700])
@pytest.mark.parametrize("angle", [-0.5, 0.0, 0.5])
def test_lost_top_of_the_frame_stops(
    monkeypatch: pytest.MonkeyPatch, inner: tuple[float, ...], lost: int, angle: float
) -> None:
    """左の外枠の上が消えて表が下から始まって見えても、上の行を落とさない。"""
    page = draw_income(inner, AMOUNTS)
    ImageDraw.Draw(page).rectangle((LEFT - 10, TOP - 10, LEFT + 10, TOP + lost), fill=255)
    page = page.rotate(angle, fillcolor=255)
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    with pytest.raises(LayoutError):
        render_income_page(Path("x.pdf"), 1)
    lines, _ = run(monkeypatch, lambda *_: page.copy(), WORDS, AMOUNTS)
    assert isinstance(lines, LayoutError)


def test_boxes_found_in_one_size_are_not_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    large = with_footer(("300000", "200000"), ("500000",))
    small = with_footer((), ("5", "1", "9"))
    lines, _ = run(
        monkeypatch,
        lambda _pdf, _page, dpi: (large if dpi == 300 else small).copy(),
        ("利息", "利息"),
        ("300000", "200000", "500000"),
    )
    assert isinstance(lines, list)
    assert lines[-2:] == [
        Line(Kind.OTHER, "1件10万円未満のもの", None),
        Line(Kind.TOTAL, "合計", None),
    ]
    assert check_income(lines).result is Result.UNKNOWN


def test_digit_lost_in_one_size_is_unread(monkeypatch: pytest.MonkeyPatch) -> None:
    """小さいほうの画像でだけ左端の数字が落ちても、少ないけたの金額にしない。"""
    whole = draw_income((0.40, 0.54), ("1234560", "77", "1234560"))
    short = draw_income((0.40, 0.54), ("234560", "7777777", "234560"))
    words = ("利息", "利息", "この頁の小計")
    given = ("234560", "7777777", "234560")
    lines, _ = run(
        monkeypatch, lambda _pdf, _page, dpi: (whole if dpi == 300 else short).copy(), words, given
    )
    assert isinstance(lines, list)
    assert lines[0].amount is None
    assert lines[2].amount is None


def test_lost_outer_frame_never_cuts_the_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    page = draw_income(amounts=AMOUNTS)
    ImageDraw.Draw(page).rectangle((LEFT - 10, 1200, LEFT + 10, HEIGHT), fill=255)
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    with pytest.raises(LayoutError):
        render_income_page(Path("x.pdf"), 1)


def test_empty_page_total_below_the_table_is_unread(monkeypatch: pytest.MonkeyPatch) -> None:
    page = with_footer(("300000",), ())
    lines, _ = run(monkeypatch, lambda *_: page.copy(), ("利息",), ("300000",))
    assert lines == [Line(Kind.ITEM, "利息", 300_000), Line(Kind.PAGE_TOTAL, "この頁の小計", None)]


def test_picture_has_the_boxes_below_the_table(monkeypatch: pytest.MonkeyPatch) -> None:
    page = with_footer(("300000",), ("300000",))
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    image = render_income_page(Path("x.pdf"), 1, tables.DPI)
    assert only_amounts(image, (0.39, 0.615))
    assert np.asarray(image)[BOTTOM + 20 : BOTTOM + 80].min() < 100


@pytest.mark.parametrize("angle", [-0.5, 0.5])
def test_tilted_paper_shows_no_notes(monkeypatch: pytest.MonkeyPatch, angle: float) -> None:
    """紙が傾いても、摘要の字は写らない（写らないか、画像を作らずに止まる）。"""
    page = with_footer(("300000", "200000"), ("500000",))
    marks = np.asarray(page) == MARK
    marks[:, round(LEFT + 0.39 * (RIGHT - LEFT)) : round(LEFT + 0.615 * (RIGHT - LEFT))] = False
    assert marks.any()
    page = page.rotate(angle, fillcolor=255)
    noted = np.asarray(Image.fromarray(marks).rotate(angle))
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    try:
        image = np.asarray(render_income_page(Path("x.pdf"), 1, tables.DPI))
    except LayoutError:
        return
    assert (image[noted] == 255).all()


def test_the_size_with_more_digits_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """数字が大きくて 300dpi では拾えない様式は、240dpi の画像から読む。"""
    empty, page = draw_income(), draw_income(amounts=AMOUNTS)
    lines, _ = run(
        monkeypatch, lambda _pdf, _page, dpi: (page if dpi == 240 else empty).copy(), WORDS, AMOUNTS
    )
    assert isinstance(lines, list)
    assert [line.amount for line in lines] == [int(text) for text in AMOUNTS]


COMMA_ROWS = ("494810000", "24095500", "518905500")


def smudge(draw: ImageDraw.ImageDraw, x: float, y: float) -> None:
    """かすれた数字の残りのような、中の抜けた小さなしみ。"""
    draw.rectangle((x - 7, y - 20, x + 7, y - 4), outline=0, width=3)


def comma_page(
    lost: int | None = None, rows: Sequence[str] = COMMA_ROWS, column: int | None = None
) -> Image.Image:
    """3けたごとに「,」が入る様式。

    lost は、始めの行から消す数字（左から）。column は、全部の行から消すけた（右から）。
    """
    image = draw_income()
    draw = ImageDraw.Draw(image)
    right = LEFT + 0.60 * (RIGHT - LEFT)
    for index, text in enumerate(rows):
        y = TOP + 180 + 100 * index
        for place, digit in enumerate(reversed(text)):
            x = right - 14 - 29 * (place + place // 3)
            if index == 0 and len(text) - 1 - place == lost:
                smudge(draw, x - 11, y)
            elif place != column:
                draw.text((x, y), digit, 0, FONT, anchor="rs")
            if place and place % 3 == 0:
                draw.ellipse((x + 8, y - 4, x + 13, y + 6), fill=0)
    return image


def test_commas_are_not_lost_digits(monkeypatch: pytest.MonkeyPatch) -> None:
    words = ("政党交付金", "立法事務費", "この頁の小計")
    lines, _ = run(monkeypatch, lambda *_: comma_page(), words, COMMA_ROWS)
    assert isinstance(lines, list)
    assert [line.amount for line in lines] == [int(text) for text in COMMA_ROWS]


@pytest.mark.parametrize("lost", range(9))
def test_lost_digit_between_commas_is_unread(monkeypatch: pytest.MonkeyPatch, lost: int) -> None:
    left = COMMA_ROWS[0][:lost] + COMMA_ROWS[0][lost + 1 :]
    page = comma_page(lost)
    lines, _ = run(monkeypatch, lambda *_: page.copy(), (), (left, *COMMA_ROWS[1:]))
    assert isinstance(lines, list)
    assert lines[0].amount is None
    assert lines[1].amount == int(COMMA_ROWS[1])


@pytest.mark.parametrize("rows", [1, 2])
@pytest.mark.parametrize("lost", [1, 2, 4, 5])
def test_lost_digit_is_not_taken_for_a_comma(
    monkeypatch: pytest.MonkeyPatch, rows: int, lost: int
) -> None:
    """「,」の無い様式で、途中の数字が跡も残さず消えたら、「,」の間と見なさない。"""
    text = "13162429"
    page = draw_income((0.40, 0.54), (text[:lost] + " " + text[lost + 1 :], "5000")[:rows])
    given = (text[:lost] + text[lost + 1 :], "5000")[:rows]
    lines, _ = run(monkeypatch, lambda *_: page.copy(), (), given)
    assert isinstance(lines, list)
    assert lines[0].amount is None


@pytest.mark.parametrize("inner", [(0.40, 0.54), (0.305, 0.60), DIVIDED])
@pytest.mark.parametrize("lost", range(1, 6))
def test_lost_column_of_digits_is_never_a_match(
    monkeypatch: pytest.MonkeyPatch, inner: tuple[float, ...], lost: int
) -> None:
    """同じけたが全部の行で消えると、足し算は合ってしまう。間のあき方で気づく。"""
    amounts = ("3000000", "2000000", "5000000")
    place = len(amounts[0]) - 1 - lost
    page = draw_income(inner, tuple(a[:place] + " " + a[place + 1 :] for a in amounts))
    if inner == (0.305, 0.60):
        page = comma_page(rows=amounts, column=lost)
    given = tuple(a[:place] + a[place + 1 :] for a in amounts)
    words = ("政党交付金", "利息", "この頁の小計")
    lines, _ = run(monkeypatch, lambda *_: page.copy(), words, given)
    assert isinstance(lines, LayoutError) or check_income(lines).result is not Result.MATCH


@pytest.mark.parametrize(("place", "read"), [(5, True), (5.4, False)])
def test_blot_on_a_divider_is_not_a_lost_digit(
    monkeypatch: pytest.MonkeyPatch, place: float, read: bool
) -> None:
    """けたの区切りの線の上のにじみは無視する。数字の入る所のにじみは、消えた数字かもしれない。"""
    page = with_footer(("300000", "200000"), ("500000",))
    x = LEFT + (0.615 - 0.056 / 3 * place) * (RIGHT - LEFT)
    smudge(ImageDraw.Draw(page), x, TOP + 180)
    texts = ("300000", "200000", "500000")
    lines, _ = run(monkeypatch, lambda *_: page.copy(), ("利息", "利息"), texts)
    assert isinstance(lines, list)
    assert (lines[0].amount == 300_000) is read


def lines_of(*rows: tuple[Kind, int | None]) -> list[Line]:
    return [Line(kind, "", amount) for kind, amount in rows]


ITEM, SUB, PAGE, UNDER, TOTAL = (
    Kind.ITEM,
    Kind.SUBTOTAL,
    Kind.PAGE_TOTAL,
    Kind.OTHER,
    Kind.TOTAL,
)


@pytest.mark.parametrize(
    ("rows", "result", "unchecked"),
    [
        ([(ITEM, 3), (ITEM, 2), (PAGE, 5)], Result.MATCH, 0),
        ([(ITEM, 3), (ITEM, 2), (PAGE, 5), (UNDER, 1), (TOTAL, 6)], Result.MATCH, 0),
        # 前のページの分も入った合計は、確かめる式が無い
        ([(ITEM, 5), (PAGE, 5), (UNDER, 1), (TOTAL, 60)], Result.MATCH, 2),
        ([(ITEM, 5), (PAGE, 5), (UNDER, 1), (TOTAL, 4)], Result.MISMATCH, 0),
        # 小計より大きくても、10万円未満を足した額より小さい合計は、ありえない
        ([(ITEM, 100), (PAGE, 100), (UNDER, 50), (TOTAL, 120)], Result.MISMATCH, 0),
        ([(ITEM, 100), (PAGE, 100), (TOTAL, 120)], Result.UNKNOWN, 0),
        ([(ITEM, 100), (PAGE, 100), (TOTAL, 100)], Result.UNKNOWN, 0),
        ([(ITEM, 3), (ITEM, 2), (SUB, 5), (ITEM, 4), (PAGE, 9)], Result.MATCH, 0),
        # ページの始めの項目は、前のページから続いているかもしれない
        ([(ITEM, 3), (ITEM, 2), (SUB, 6), (ITEM, 4), (PAGE, 9)], Result.UNKNOWN, 0),
        ([(ITEM, 3), (SUB, 3), (ITEM, 2), (SUB, 6), (PAGE, 5)], Result.MISMATCH, 0),
        ([(ITEM, 3), (PAGE, 5)], Result.MISMATCH, 0),
        # 欠けたものは「合う」にしない
        ([(ITEM, None), (PAGE, 5)], Result.UNKNOWN, 0),
        ([(ITEM, 5), (PAGE, None)], Result.UNKNOWN, 0),
        ([(ITEM, 5)], Result.UNKNOWN, 0),
        ([(PAGE, 5)], Result.UNKNOWN, 0),
        ([(ITEM, 5), (PAGE, 5), (UNDER, None), (TOTAL, 6)], Result.UNKNOWN, 0),
        ([(ITEM, 5), (PAGE, 5), (UNDER, 1)], Result.UNKNOWN, 0),
        ([(ITEM, 5), (PAGE, 5), (PAGE, 5)], Result.UNKNOWN, 0),
        ([], Result.UNKNOWN, 0),
    ],
)
def test_check_income(rows: list[tuple[Kind, int | None]], result: Result, unchecked: int) -> None:
    page = check_income(lines_of(*rows))
    assert page.result is result
    assert len(page.unchecked) == unchecked


def test_command_refuses_other_forms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(_pdf: Path, _page: int, *forms: int) -> None:
        assert forms == (6,)
        raise NotConfirmedError("様式が違う")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(income, "require_readable", refuse)
    monkeypatch.setattr(income, "render_page", lambda *_: pytest.fail("画像にした"))
    monkeypatch.setattr("sys.argv", ["income", "x.pdf", "1", "local/a.png"])
    assert income.main() == 1
    assert "画像を出さずに止めた" in capsys.readouterr().err
    assert not Path("local/a.png").exists()


def test_command_writes_the_picture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(income, "require_readable", lambda *_: None)
    monkeypatch.setattr(income, "render_page", lambda *_: draw_income(amounts=AMOUNTS))
    monkeypatch.setattr("sys.argv", ["income", "x.pdf", "1", "local/a.png"])
    assert income.main() == 0
    with Image.open("local/a.png") as image:
        assert only_amounts(image)
    monkeypatch.setattr("sys.argv", ["income", "x.pdf", "1", "a.png"])
    with pytest.raises(SystemExit):
        income.main()


@pytest.mark.parametrize("text", ["林利子", "森利子 家賃", "利子田", "山田利子"])
def test_name_is_not_interest(text: str) -> None:
    """名前は、どれも作り物。"""
    assert classify(text) == (Kind.ITEM, OTHER)


@pytest.mark.parametrize("text", ["利子", "3利子", "受取利子", "預金利子", "受取利息(普通預金)"])
def test_interest(text: str) -> None:
    assert classify(text) == (Kind.ITEM, "利息")


@pytest.mark.parametrize("broken", [False, True])
def test_a_row_found_only_in_the_other_size_is_not_lost(
    monkeypatch: pytest.MonkeyPatch, broken: bool
) -> None:
    """字の大きい行と小さい行が1つの表にあると、どちらの画像でも全部の行は拾えない。"""
    big = draw_income(amounts=("3000 0" if broken else AMOUNTS[0],))
    small = draw_income(amounts=("", *AMOUNTS[1:]))
    lines, _ = run(
        monkeypatch, lambda _pdf, _page, dpi: (big if dpi == 240 else small).copy(), WORDS, AMOUNTS
    )
    assert isinstance(lines, list)
    assert (lines[0].name, lines[0].amount) == ("政党交付金", None if broken else 300000)
    assert len(lines) == len(AMOUNTS)


@pytest.mark.parametrize("dx", [-400, -150, 0])
@pytest.mark.parametrize("dy", [-40, 0, 40])
def test_a_seal_on_an_empty_row_is_not_in_the_picture(
    monkeypatch: pytest.MonkeyPatch, dx: int, dy: int
) -> None:
    page = draw_income(amounts=AMOUNTS[:2])
    right = LEFT + 0.60 * (RIGHT - LEFT)
    x, y = right - 200 + dx, TOP + 900 + dy
    draw = ImageDraw.Draw(page)
    draw.ellipse((x - 55, y - 55, x + 55, y + 55), outline=0, width=4)
    for i in range(-2, 3):  # 印の中の字の線
        draw.line((x - 25, y + i * 14, x + 25, y + i * 14 + 6), fill=0, width=4)
    draw.line((right - 900, y - 150, right, y + 150), fill=0, width=4)
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    image = np.asarray(render_income_page(Path("x.pdf"), 1, tables.DPI))
    assert image[TOP + 320 :].min() == 255  # 数字の行より下は真っ白
    assert image[TOP + 140 : TOP + 190].min() < 100
    assert image[TOP + 240 : TOP + 290].min() < 100


@pytest.mark.parametrize("at", range(3))
def test_rows_from_both_sizes_are_in_order_from_the_top(
    monkeypatch: pytest.MonkeyPatch, at: int
) -> None:
    """1行だけが別の大きさの画像にあっても、行は上から順に並ぶ。"""
    texts = ("300000", "200000", "500000")
    big = draw_income(amounts=tuple(a if i == at else "" for i, a in enumerate(texts)))
    small = draw_income(amounts=tuple("" if i == at else a for i, a in enumerate(texts)))
    monkeypatch.setattr(
        income, "render_ocr_page", lambda _pdf, _page, dpi: (big if dpi == 240 else small).copy()
    )
    _, layout = reading._income_layout(PageId(Path("x.pdf"), 1, Form.INCOME))
    ys = [row.amount.y for row in layout.rows if row.amount]
    assert len(ys) == 3
    assert ys == sorted(ys)


def test_short_amounts_are_hidden_and_seals_beside_the_digits_stay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """説明に書いた、この画像の限り。3けたまでの行は消え、数字の行の印は残る。"""
    page = draw_income(amounts=("999", "1000"))
    x = LEFT + 0.40 * (RIGHT - LEFT)
    ImageDraw.Draw(page).ellipse((x, TOP + 240, x + 40, TOP + 280), outline=0, width=4)
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    image = np.asarray(render_income_page(Path("x.pdf"), 1, tables.DPI))
    assert image[TOP + 145 : TOP + 185].min() == 255
    assert image[TOP + 245 : TOP + 275, round(x) : round(x) + 40].min() < 100


@pytest.mark.parametrize("text", [SECRET, "甲野", ""])
def test_no_picture_when_a_name_may_be_left(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    """数字の大きさの字が4つ並ぶと、名前でも行に見える。数字が読めないときも、確かめられない。"""
    monkeypatch.setattr(income, "render_page", lambda *_: draw_income(amounts=("1000",)))
    says(monkeypatch, text)
    with pytest.raises(LayoutError) as error:
        render_income_page(Path("x.pdf"), 1)
    assert "甲野" not in str(error.value)


def test_a_page_without_rows_gives_no_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(income, "render_page", lambda *_: draw_income(amounts=("999",)))
    with pytest.raises(LayoutError, match="行が見つからない"):
        render_income_page(Path("x.pdf"), 1)


@pytest.mark.parametrize("first", [{0, 2, 4}, {0, 3}, {1, 3}])
def test_rows_found_in_turns_are_all_kept_with_their_words(
    monkeypatch: pytest.MonkeyPatch, first: set[int]
) -> None:
    """行を飛ばして拾った画像の広い間隔を、そのまま使わない。"""
    texts = ("300000", "200000", "500000", "400000", "600000")
    big = draw_income(amounts=tuple(a if i in first else "" for i, a in enumerate(texts)))
    small = draw_income(amounts=tuple("" if i in first else a for i, a in enumerate(texts)))
    monkeypatch.setattr(
        income, "render_ocr_page", lambda _pdf, _page, dpi: (big if dpi == 240 else small).copy()
    )
    _, layout = reading._income_layout(PageId(Path("x.pdf"), 1, Form.INCOME))
    assert len(layout.rows) == 5
    assert layout.pitch == pytest.approx(100 / HEIGHT, rel=0.05)


def test_the_units_found_in_only_one_size_are_not_a_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """片方の画像が、1行目のすぐ上の「百万 千 円」だけを拾っても、行にしない。"""
    small = draw_income(amounts=("300000", "200000", "500000"))
    big = draw_income()
    right = LEFT + 0.60 * (RIGHT - LEFT)
    for place in range(4):
        spot = right - 14 - 43 * place, TOP + 140
        ImageDraw.Draw(big).text(spot, "8", 0, FONT, anchor="rs")
    monkeypatch.setattr(
        income, "render_ocr_page", lambda _pdf, _page, dpi: (big if dpi == 240 else small).copy()
    )
    _, layout = reading._income_layout(PageId(Path("x.pdf"), 1, Form.INCOME))
    assert len(layout.rows) == 3


@pytest.mark.parametrize("missed", [0, 1, 2])
def test_every_row_left_in_the_picture_must_be_read(
    monkeypatch: pytest.MonkeyPatch, missed: int
) -> None:
    """ほかの行の数字が読めても、読めない行があれば、名前が無いとは言えない。"""
    page = draw_income(amounts=("300000", "200000", "500000"))
    monkeypatch.setattr(income, "render_page", lambda *_: page)
    seen: list[Token] = []
    monkeypatch.setattr(amounts, "read_images", lambda images: dict.fromkeys(images, seen))
    # 残る画像は、1行目の下の端の60画素上から、3行目の12画素下まで。大きさは半分で、まわりに60画素
    height = (60 + 200 + 12) / 2 + 120
    for index in range(3):
        low = 60 + (60 + 100 * index) / 2
        seen.append(Token("300000", 0, (low - 18) / height, 1, (low + 2) / height))
    render_income_page(Path("x.pdf"), 1)
    del seen[missed]
    with pytest.raises(LayoutError, match="読めない行"):
        render_income_page(Path("x.pdf"), 1)


def test_far_rows_do_not_widen_the_place_of_the_words(monkeypatch: pytest.MonkeyPatch) -> None:
    """合わせた行がまばらでも、間隔を広げない。広げると、見出しの字が1行目の名前に入る。"""
    big = draw_income(amounts=("300000", "200000", "500000", "", "", "", "400000"))
    small = draw_income(amounts=(*[""] * 10, "600000", "", "", "", "700000"))
    monkeypatch.setattr(
        income, "render_ocr_page", lambda _pdf, _page, dpi: (big if dpi == 240 else small).copy()
    )
    _, layout = reading._income_layout(PageId(Path("x.pdf"), 1, Form.INCOME))
    assert len(layout.rows) == 6
    assert layout.pitch == pytest.approx(100 / HEIGHT, rel=0.05)


def test_a_blot_in_one_size_does_not_take_the_first_row_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    big = draw_income(amounts=("300000", "", "", "400000", "500000", "600000"))
    small = draw_income()
    right = LEFT + 0.60 * (RIGHT - LEFT)
    for place in range(2):
        spot = right - 14 - 43 * place, TOP + 180 + 55
        ImageDraw.Draw(small).text(spot, "8", 0, FONT, anchor="rs")
    monkeypatch.setattr(
        income, "render_ocr_page", lambda _pdf, _page, dpi: (big if dpi == 240 else small).copy()
    )
    _, layout = reading._income_layout(PageId(Path("x.pdf"), 1, Form.INCOME))
    ys = [round(row.amount.y * HEIGHT) for row in layout.rows if row.amount]
    assert any(abs(y - (TOP + 180)) < 10 for y in ys)
