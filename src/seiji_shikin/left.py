"""寄附の明細のページから、名前・金額・日付だけを残した画像を作る。

pages.render_donation_page が知っている様式と違う会社・団体のページは、代表者の氏名の欄を塗る場所が
決められない。ここでは逆に、残す所だけを決める。表の左端から日付の欄の右の線までを残し、
ほか（所在地・代表者の氏名・備考と、表の外の全部）は、画像に入れない。

python -m seiji_shikin.left check                     会社・団体の全部のページで、作れるかを確かめる
python -m seiji_shikin.left image <PDF> <ページ> <出力>  1ページを local/ の中の画像にする

画像を作るのは、次の3つが全部そろったときだけ。1つでも違えば、画像を出さずに止める。
1. 縦の線の数・位置・長さが、測った3つの様式のどれかと同じで、傾きも、とぎれも無い
2. 残す所の右端の線を、字がまたいでいない
3. 見出しの行を欄ごとにソフトで読むと、金額と年月日の欄、消す側の代表者の欄が、思った所にある
"""

import argparse
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image

from seiji_shikin import tables
from seiji_shikin.donations import Place, sections_of
from seiji_shikin.fetch import FetchError
from seiji_shikin.ocr import OcrError, Token, read_images, stop_cleanly
from seiji_shikin.pages import LayoutError, output_path, render_page, save_image
from seiji_shikin.sorting import (
    DONATION,
    PDFS,
    Donor,
    NotConfirmedError,
    load_all,
    require_donor,
    require_readable,
)


@dataclass(frozen=True)
class Shape:
    """1つの様式の縦の線。表の左端を0、右端を1とする。ほかの2つは、線の順番。

    どの様式も、残す所の右端の右は、住所・代表者の氏名・備考の3つの欄。
    """

    lines: tuple[float, ...]
    amount: tuple[int, int]  # 金額の欄の左と右の線。間の線は、けたの区切り
    date_right: int  # 残す所の右端


SHAPES = (
    Shape((0.0, 0.058, 0.268, 0.452, 0.528, 0.764, 0.8975, 1.0), (2, 3), 4),
    Shape((0.0, 0.0465, 0.307, 0.365, 0.424, 0.482, 0.5405, 0.5905, 0.838, 0.953, 1.0), (2, 6), 7),
    Shape((0.0, 0.175, 0.25, 0.325, 0.401, 0.477, 0.558, 0.789, 0.879, 1.0), (1, 5), 6),
)
_AWAY = 0.004  # 線の位置のずれ。測った9ページでは 0.001 まで
_TABLE_WIDTH = (0.80, 0.96)
# 下の長さは、すべて 300dpi の画素の数
_THICK = 28  # 線の太さと傾きを合わせた幅。測った9ページでは 21 まで
_END = 20  # 線の端が、横の線からこれより離れていれば、とぎれている
_BESIDE = 5  # 線のすぐ横の、字がまたいでいないかを見る幅
_ACROSS = 340  # これより長い横の線だけを、表の線とみなす
_MARGIN = 12
_INSIDE = 5  # 残す所を、外枠の線の内側へ狭める長さ。線の太さより短い
_COPIES = 3  # 見出しの欄だけでは文字が見つからないことがあるので、くり返して並べる

_AMOUNT, _DATE = ("金額",), ("年月日",)
_REPRESENTATIVE = ("代表者", "職業")
_NOT_KEPT = ("代表者", "職業", "住所", "所在地")


@dataclass(frozen=True)
class Rule:
    """縦の線1本。"""

    left: int
    right: int
    top: int
    bottom: int

    @property
    def center(self) -> float:
        return (self.left + self.right) / 2


@dataclass(frozen=True)
class Cut:
    """残す所の画像と、見出しの行の欄ごとの画像。"""

    image: Image.Image
    names: Image.Image  # 金額より左の全部
    amount: Image.Image
    date: Image.Image
    representative: Image.Image

    @property
    def cells(self) -> tuple[Image.Image, ...]:
        return self.names, self.amount, self.date, self.representative


def _rules(ink: tables.Marks) -> list[Rule]:
    _, _, stats, _ = cv2.connectedComponentsWithStats(tables.vertical_rules(ink), connectivity=8)
    found = [Rule(int(x), int(x + w), int(y), int(y + h)) for x, y, w, h, _ in stats[1:]]
    return sorted(found, key=lambda rule: rule.center)


def _across(ink: tables.Marks) -> NDArray[np.bool_]:
    thick = cv2.dilate(ink, np.ones((5, 1), np.uint8))
    return cv2.morphologyEx(thick, cv2.MORPH_OPEN, np.ones((1, _ACROSS), np.uint8)) > 0


def _shape_of(rules: list[Rule], width: int) -> Shape:
    if len(rules) < 2:
        raise LayoutError("表の縦の罫線が見つからない")
    if any(rule.right - rule.left > _THICK for rule in rules):
        raise LayoutError("縦の線が太すぎるか、傾いている")
    left, right = rules[0].center, rules[-1].center
    if not _TABLE_WIDTH[0] <= (right - left) / width <= _TABLE_WIDTH[1]:
        raise LayoutError("表の幅が、測った様式と違う")
    ratios = [(rule.center - left) / (right - left) for rule in rules]
    for shape in SHAPES:
        if len(shape.lines) == len(ratios) and all(
            abs(a - b) <= _AWAY for a, b in zip(ratios, shape.lines, strict=True)
        ):
            return shape
    raise LayoutError(f"測った様式と、縦の線の数か位置が違う（{len(ratios)} 本）")


def _crossed(ink: tables.Marks, rows: NDArray[np.bool_], rule: Rule, top: int, bottom: int) -> bool:
    """縦の線のすぐ左とすぐ右の、同じ高さの両方にインクがあるか。横の線の高さは見ない。"""
    left = ink[top:bottom, rule.left - _BESIDE : rule.left - 1].any(axis=1)
    right = ink[top:bottom, rule.right + 1 : rule.right + _BESIDE].any(axis=1)
    return bool((left & right & ~rows[top:bottom]).any())


def cut_left(image: Image.Image) -> Cut:
    """300dpi のページから、表の左端から日付の右の線までを切り出す。様式と少しでも違えば止める。"""
    ink = tables.ink_of(image)
    rules = _rules(ink)
    shape = _shape_of(rules, image.width)
    across = _across(ink)[:, rules[0].left : rules[-1].right]
    heights = np.flatnonzero(across.any(axis=1))
    groups = np.split(heights, np.flatnonzero(np.diff(heights) > 1) + 1)
    # 区分の行の上、見出しの行の上と下、明細の1行目の下、で4本はある
    if len(groups) < 4:
        raise LayoutError("表の横の罫線が足りない")
    top, bottom = int(heights[0]), int(heights[-1]) + 1
    head, body = int(groups[1][0]), int(groups[2][0])

    # 右の外枠は明細の終わりまで、左の枠は「合計」の下まで
    end = rules[-1].bottom
    amount_left, amount_right = shape.amount
    for at, rule in enumerate(rules):
        start = body if amount_left < at < amount_right else head
        stop = bottom if 0 < at <= amount_right else end
        if rule.top > start + _END or rule.bottom < stop - _END:
            raise LayoutError("縦の線がとぎれている")
    edge, amount = rules[shape.date_right], rules[amount_right]
    if edge.top > top + _END or edge.bottom > end + _END:
        raise LayoutError("残す所の右端の線が、表の上から明細の終わりまで通っていない")

    rows = cv2.dilate(
        across.any(axis=1).astype(np.uint8).reshape(-1, 1), np.ones((9, 1), np.uint8)
    ).ravel()
    lines = rows > 0
    if _crossed(ink, lines, edge, top, edge.bottom) or _crossed(
        ink, lines, amount, edge.bottom, bottom
    ):
        raise LayoutError("残す所の右端の線を、字がまたいでいる")

    # 白い紙に、残す所だけを写す。明細より下は、金額の欄まで
    paper = np.full((image.height, image.width), 255, np.uint8)
    source = np.asarray(image)
    first, last = rules[0].left + _INSIDE, edge.bottom - _INSIDE
    for start, stop, right in (
        (top + _INSIDE, last, edge.left),
        (last, bottom - _INSIDE, amount.left),
    ):
        paper[start:stop, first:right] = source[start:stop, first:right]
    kept = Image.fromarray(paper).crop(
        (rules[0].left - _MARGIN, top - _MARGIN, edge.left + _MARGIN, bottom + _MARGIN)
    )

    def heading(before: int, after: int) -> Image.Image:
        return image.crop((rules[before].right + 1, head + 8, rules[after].left - 1, body))

    return Cut(
        kept,
        heading(0, amount_left),
        heading(amount_left, amount_right),
        heading(amount_right, shape.date_right),
        heading(shape.date_right + 1, shape.date_right + 2),
    )


def _step(cut: Cut) -> int:
    return max(cell.height for cell in cut.cells) + 60


def _sheet(cut: Cut) -> Image.Image:
    """見出しの欄を、1段に1つずつ、くり返して並べた紙。"""
    step = _step(cut)
    cells = cut.cells * _COPIES
    sheet = Image.new("L", (max(1400, *(c.width + 120 for c in cells)), step * len(cells)), 255)
    for index, cell in enumerate(cells):
        sheet.paste(cell, (60, 30 + step * index))
    return sheet


def check_heading(cut: Cut, tokens: Iterable[Token]) -> None:
    """欄の見出しが、思ったとおりの所にあるか。読んだ文字は、エラーに入れない。"""
    count = len(cut.cells)
    rows: list[list[Token]] = [[] for _ in range(count * _COPIES)]
    for token in tokens:
        rows[min(int(token.y * len(rows)), len(rows) - 1)].append(token)
    texts = [
        "".join("".join(t.text for t in sorted(r, key=lambda t: t.left)).split()) for r in rows
    ]

    def found(cell: int, words: tuple[str, ...]) -> bool:
        return any(word in text for text in texts[cell::count] for word in words)

    if any(found(cell, _NOT_KEPT) for cell in range(count - 1)):
        raise LayoutError("残す側に、消すはずの欄の見出しがある")
    for cell, words in ((1, _AMOUNT), (2, _DATE), (3, _REPRESENTATIVE)):
        if not found(cell, words):
            raise LayoutError(f"「{words[0]}」の見出しが、思った欄にあると確かめられない")


def render_left(places: Iterable[Place]) -> dict[Place, Image.Image | LayoutError]:
    """会社・団体の明細のページごとの、残す所だけの画像。作れないページは、わけを返す。"""
    cuts: dict[Place, Cut] = {}
    result: dict[Place, Image.Image | LayoutError] = {}
    for place in places:
        pdf = PDFS / place[0]
        require_readable(pdf, place[1], DONATION)
        require_donor(place[0], place[1], Donor.COMPANY)
        try:
            cuts[place] = cut_left(render_page(pdf, place[1], tables.DPI))
        except LayoutError as error:
            result[place] = error
    numbered = {f"{at:03d}": place for at, place in enumerate(cuts)}
    tokens: Mapping[str, list[Token]] = read_images(
        {key: _sheet(cuts[place]) for key, place in numbered.items()}
    )
    for key, place in numbered.items():
        try:
            check_heading(cuts[place], tokens[key])
            result[place] = cuts[place].image
        except LayoutError as error:
            result[place] = error
    return result


def _check() -> int:
    """どのページで作れるか。数とページの番号だけを出し、画像は残さない。"""
    places = [place for section in sections_of(load_all()) for place in section.places]
    made = render_left(places)
    good = [place for place, image in made.items() if isinstance(image, Image.Image)]
    print(f"会社・団体の明細 {len(places)} ページのうち、残す所だけの画像を作れる：{len(good)}")
    for pdf in dict.fromkeys(pdf for pdf, _ in good):
        print(f"  {pdf} の {'・'.join(str(page) for name, page in good if name == pdf)} ページ")
    reasons = Counter(str(x) for x in made.values() if isinstance(x, LayoutError))
    for reason, number in reasons.most_common():
        print(f"  止めた {number} ページ：{reason}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="名前・金額・日付だけを残した画像を作る")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    image = commands.add_parser("image")
    image.add_argument("pdf", help=f"{PDFS}/ の中の場所（例 R7/党の名前/収支報告書_01-01.pdf）")
    image.add_argument("page", type=int, help="1から数えたページ番号")
    image.add_argument("output", type=output_path, help="local/ の中の画像ファイル")
    args = parser.parse_args()
    stop_cleanly()
    try:
        if args.command == "check":
            return _check()
        output: Path = args.output
        # 止まったときに、前に作った画像を今回のものと取り違えないようにする
        output.unlink(missing_ok=True)
        (made,) = render_left([(args.pdf, args.page)]).values()
        if isinstance(made, LayoutError):
            raise made
        save_image(made, output)
        return 0
    except (FetchError, LayoutError, NotConfirmedError, OcrError, ValueError) as error:
        print(f"画像を出さずに止めた: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
