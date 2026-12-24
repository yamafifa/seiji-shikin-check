"""総括表・支出の総括表の、金額の欄だけの画像。

傾きやすじで罫線がとぎれ、寄附の明細かもしれないとして render_table_page が断るページのための道。
断る守りはゆるめず、様式の番号が確かなページの、金額の欄と分かった所だけを残し、ほかは白にする。
"""

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from seiji_shikin import tables
from seiji_shikin.pages import DEFAULT_DPI, LayoutError, output_path, render_page, save_image
from seiji_shikin.sorting import NotConfirmedError, require_readable

_SUMMARY, _EXPENSE = 2, 13
# 表の左右の外枠を 0 と 1 とした、縦の線の位置
_SUMMARY_COLUMNS = ((0.345, 0.673), (0.447, 0.726))
_EXPENSE_COLUMNS = (0.306, 0.516, 0.726)
_NEAR = 0.008
_MARGIN = 6
# 300dpi の画素の数。実物の1行は約85、そろっている線の端のずれは13まで、見出しは90まで
_SLACK = 25
_HEADING = 125

Rule = tuple[int, int, int]  # 横の位置・上・下
Box = tuple[int, int, int, int]


def render_amount_page(pdf: Path, page: int, dpi: int = DEFAULT_DPI) -> Image.Image:
    form = _form(pdf, page)
    whole = render_page(pdf, page, tables.DPI)
    rules = _rules(whole)
    boxes = _summary_boxes(rules, whole) if form == _SUMMARY else _expense_boxes(rules, whole)
    image = Image.new("L", whole.size, 255)
    for box in boxes:
        image.paste(whole.crop(box), box)
    scale = dpi / tables.DPI
    return image.resize((round(image.width * scale), round(image.height * scale)))


def _form(pdf: Path, page: int) -> int:
    """仕分けで確かめた様式の番号。その2かその13のほかは断る。"""
    try:
        require_readable(pdf, page, _SUMMARY)
    except NotConfirmedError:
        require_readable(pdf, page, _EXPENSE)
        return _EXPENSE
    return _SUMMARY


def _rules(image: Image.Image) -> list[Rule]:
    ink = tables.vertical_rules(tables.ink_of(image))
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    return [
        (int(x + w / 2), int(y), int(y + h)) for x, y, w, h, _ in np.asarray(stats)[1:] if w < 40
    ]


def _near(rules: list[Rule], left: int, right: int, ratio: float) -> list[Rule]:
    width = right - left
    return [r for r in rules if abs((r[0] - left) / width - ratio) <= _NEAR]


def _frames(rules: list[Rule], image: Image.Image) -> list[tuple[int, int]]:
    """外枠かもしれない左右の組。広いものから。"""
    xs = sorted({r[0] for r in rules})
    pairs = [(a, b) for a in xs for b in xs if b - a > 0.6 * image.width]
    return sorted(pairs, key=lambda pair: pair[0] - pair[1])


def _span(rules: list[Rule]) -> tuple[int, int]:
    return min(r[1] for r in rules), max(r[2] for r in rules)


def _require_whole(columns: list[list[Rule]], edge: list[Rule]) -> tuple[int, int]:
    """金額の欄の線の上の端と下の端。となりの線や外枠とそろわなければ、行が欠けるので止める。

    外枠（edge）は、見出しの1行分だけ、欄の線より上から始まる。
    欄の外には項目の名前や備考がいつもあるので、「範囲の外に字が残れば止める」は使えない。
    代わりに、線の端がそろうことで、行が全部入っていると確かめる。
    """
    if not edge:
        raise LayoutError("表の外枠が見つからない")
    spans = [_span(c) for c in columns]
    top, bottom = min(s[0] for s in spans), max(s[1] for s in spans)
    edge_top, edge_bottom = _span(edge)
    uneven = any(s[0] - top > _SLACK or bottom - s[1] > _SLACK for s in spans)
    if uneven or abs(edge_bottom - bottom) > _SLACK or not -_SLACK <= top - edge_top <= _HEADING:
        raise LayoutError("線の端がそろわず、金額の行が欠けるかもしれない")
    return top, bottom


def _summary_boxes(rules: list[Rule], image: Image.Image) -> list[Box]:
    """上の2つの表の右の欄と、寄附の表のまん中の欄。"""
    for left, right in _frames(rules, image):
        for first, second in _SUMMARY_COLUMNS:
            inner = _near(rules, left, right, first)
            top = min((r[1] for r in inner), default=0)
            wall = _near(rules, left, right, second)
            upper = [r for r in wall if r[2] < top]
            lower = [r for r in wall if r[2] >= top]
            # 上の表には、まん中の欄の左の線が無い。寄附の表は、紙の下の半分にある
            if not inner or len(upper) < 2 or not lower or top < 0.45 * image.height:
                continue
            edge = _near(rules, left, right, 0)
            low, high = _require_whole([inner, lower], [r for r in edge if r[2] >= top])
            start, end = _require_whole([upper], [r for r in edge if r[2] < top])
            # 訂正の「不明」は、表の右の外に書かれることがある
            outside = min(right + round(0.06 * (right - left)), image.width)
            xs = [r[0] for r in upper]
            return [
                # 1行目の数字が線の端にかかることがあるので、1行分ほど上から写す
                (min(xs) - _MARGIN, max(start - 100, 0), outside, end),
                (min(r[0] for r in inner) - _MARGIN, low, max(r[0] for r in lower) + _MARGIN, high),
            ]
    raise LayoutError("総括表の金額の欄が分からない")


def _expense_boxes(rules: list[Rule], image: Image.Image) -> list[Box]:
    for left, right in _frames(rules, image):
        inner = [_near(rules, left, right, x) for x in _EXPENSE_COLUMNS]
        if not all(inner):
            continue
        low, high = _span(inner[0] + inner[1])
        # 知っている3本のほかに、表の高さに線があれば、違う様式かもしれない。表の下の印影は数えない
        start = left + 0.13 * (right - left)
        inside = [
            r
            for r in rules
            if start < r[0] < right - 15 and min(r[2], high) - max(r[1], low) > 0.1 * (high - low)
        ]
        if len(inside) != sum(map(len, inner)):
            continue
        # 右の線は、見出しが2段で、最後の行にも無いので、端を比べない
        low, high = _require_whole(inner[:2], _near(rules, left, right, 0))
        # 金額の右の欄は、交付金にかかる支出の数字。訂正の「不明」がここに書かれることがある
        xs = [r[0] for r in inner[0]], [r[0] for r in inner[2]]
        return [(min(xs[0]) - _MARGIN, low, max(xs[1]) + _MARGIN, high)]
    raise LayoutError("支出の総括表の金額の欄が分からない")


def main() -> int:
    parser = argparse.ArgumentParser(description="総括表のページを、金額の欄だけの画像にする")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("page", type=int, help="1から数えたページ番号")
    parser.add_argument("output", type=output_path, help="local/ の下の .png")
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    args = parser.parse_args()
    args.output.unlink(missing_ok=True)
    try:
        image = render_amount_page(args.pdf, args.page, args.dpi)
    except (LayoutError, NotConfirmedError, ValueError) as error:
        print(f"画像を出さずに止めた: {error}", file=sys.stderr)
        return 1
    save_image(image, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
