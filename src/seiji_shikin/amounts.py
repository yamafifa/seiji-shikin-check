"""総括表・事業収入・支出の総括表の、金額の欄だけの画像。

傾きやすじで罫線がとぎれ、寄附の明細かもしれないとして render_table_page が断るページのための道。
断る守りはゆるめず、様式の番号が確かなページの、金額の欄と分かった所だけを残し、ほかは白にする。
事業収入（その3）は、事業の名前や備考に人の名前が載りうるので、いつもこの道だけを使う。切り出した欄に、
数字や決まった言葉のほかの字が無いことも、PC の中の文字読み取りで確かめる。
"""

import argparse
import re
import sys
import unicodedata
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from seiji_shikin import tables
from seiji_shikin.ocr import OcrError, read_images, stop_cleanly
from seiji_shikin.pages import DEFAULT_DPI, LayoutError, output_path, render_page, save_image
from seiji_shikin.sorting import NotConfirmedError, require_readable

_SUMMARY, _BUSINESS, _EXPENSE = 2, 3, 13
# 表の左右の外枠を 0 と 1 とした、縦の線の位置
_SUMMARY_COLUMNS = ((0.345, 0.673), (0.447, 0.726))
_EXPENSE_COLUMNS = (0.306, 0.516, 0.726)
# 事業収入の、金額の欄の左右の線。自民党と「,」の無い様式では、間が4つに分かれている
_BUSINESS_COLUMNS = (
    (0.301, 0.478),
    (0.316, 0.607),
    (0.391, 0.629),
    (0.296, 0.598),
    (0.247, 0.565),
    (0.305, 0.533),
    (0.270, 0.559),
)
_NEAR = 0.008
_MARGIN = 6
# 300dpi の画素の数。実物の1行は約85、そろっている線の端のずれは13まで、見出しは90まで
_SLACK = 25
_HEADING = 125
# 事業収入の欄の上に、何も無いはずの高さ。ページの題は、実物では表の150より上にある
_CLEAR = 100
_LETTER = 14  # これより高いかたまりは、字か線
# 右の線をまたぐ字の高さは、実物では2まで
_CROSSING = 4
# 左の線から数字までは、実物では50より広い。左へはみ出した数字は、次のけたがこれより近くにある
_LEFT_GAP = 40
# 金額の欄にあってよい字。ほかの字が2つ続けば、名前かもしれない
_LETTERS = r"々〆\u3040-\u30fa\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff"
_WORDS = re.compile(
    rf"金額|単位|に?よる収入|不明|小計|合計|該当なし|なし|(?<![{_LETTERS}])円(?![{_LETTERS}])"
    r"|[IlO](?![a-km-z])"
)
# けたの見出し。罫線が「一」に読まれることもある。名前に混ざった字は通さず、全部がこの字のときだけ
_UNITS = re.compile(r"[一十百千万億円\s]+")
# 横の罫線が「ー」に読まれるので、「ー」はかなの後ろだけを数える
_NAME = re.compile(rf"[{_LETTERS}]{{2}}|[\u3040-\u30fa]ー|[A-Za-z]{{3}}")

Rule = tuple[int, int, int]  # 横の位置・上・下
Box = tuple[int, int, int, int]


def render_amount_page(pdf: Path, page: int, dpi: int = DEFAULT_DPI) -> Image.Image:
    form = _form(pdf, page)
    whole = render_page(pdf, page, tables.DPI)
    rules = _rules(whole)
    if form == _BUSINESS:
        boxes = [_business_box(rules, whole)]
    else:
        boxes = _summary_boxes(rules, whole) if form == _SUMMARY else _expense_boxes(rules, whole)
    image = Image.new("L", whole.size, 255)
    for box in boxes:
        image.paste(whole.crop(box), box)
    if form == _BUSINESS:
        require_no_names(for_names(image))
    return _resized(image, dpi)


def _resized(image: Image.Image, dpi: int) -> Image.Image:
    scale = dpi / tables.DPI
    return image.resize((round(image.width * scale), round(image.height * scale)))


def _form(pdf: Path, page: int) -> int:
    """仕分けで確かめた様式の番号。その2・その3・その13のほかは断る。"""
    for form in (_SUMMARY, _BUSINESS):
        try:
            require_readable(pdf, page, form)
        except NotConfirmedError:
            continue
        return form
    require_readable(pdf, page, _EXPENSE)
    return _EXPENSE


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


def _business_box(rules: list[Rule], image: Image.Image) -> Box:
    """線がとぎれた紙もあるので、4本の線のどれかがある高さを、表の全部の高さとする。"""
    frames = _frames(rules, image)
    for left, right in frames:
        # 内側の線を外枠と見ると、別の欄を写すかもしれない
        if right - left < frames[0][1] - frames[0][0] - _SLACK:
            break
        for first, second in _BUSINESS_COLUMNS:
            sides = [_near(rules, left, right, x) for x in (first, second)]
            if not all(sides):
                continue
            quarters = [first + (second - first) * n / 4 for n in (1, 2, 3)]
            known = [r for x in (first, *quarters, second) for r in _near(rules, left, right, x)]
            start = left + 0.13 * (right - left)
            if {r for r in rules if start < r[0] < right - 15} - set(known):
                continue
            _require_whole(sides, sides[0])
            edges = _near(rules, left, right, 0) + _near(rules, left, right, 1)
            low, high = _span(edges + known)
            box = (max(r[0] for r in sides[0]), low, min(r[0] for r in sides[1]), high)
            _require_clear(image, box)
            _require_inside(image, box)
            # 欄の線は見出しの下から始まる。線がとぎれて始まりが分からなければ、見出しから写す
            start = _span(sides[0] + sides[1])[0]
            if start - low <= _HEADING:
                box = (box[0], start, box[2], high)
                _require_ruled(image, box)
            # 右端の数字は、右の線にかかることがある
            return box[0] + _MARGIN, box[1], box[2], high
    raise LayoutError("事業収入の金額の欄が分からない")


def _require_clear(image: Image.Image, box: Box) -> None:
    """欄のすぐ上か、下のどこかに字か線が残っていれば、行が欠けるかもしれないので止める。"""
    left, low, right, high = box
    ink = tables.ink_of(image)[:, left + _MARGIN : right - _MARGIN]
    for part in (ink[max(low - _CLEAR, 0) : max(low - 12, 0)], ink[high + 12 :]):
        if not part.size:
            continue
        _, _, stats, _ = cv2.connectedComponentsWithStats(part, connectivity=8)
        if (np.asarray(stats)[1:, cv2.CC_STAT_HEIGHT] >= _LETTER).any():
            raise LayoutError("金額の欄の外に字が残っている")


def _require_inside(image: Image.Image, box: Box) -> None:
    """字が左右の線をまたいでいれば、数字の端が欠けるかもしれないので止める。"""
    left, low, right, high = box
    whole = tables.ink_of(image)
    ink = (whole[low:high] > 0).astype(np.uint8)
    lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, 60), np.uint8))
    ink[cv2.dilate(lines, np.ones((5, 1), np.uint8)) > 0] = 0
    # 紙が傾いていると、縦の線も左右にまたがる
    uprights = (tables.vertical_rules(whole)[low:high] > 0).astype(np.uint8)
    ink[cv2.dilate(uprights, np.ones((1, 5), np.uint8)) > 0] = 0
    # 線そのものと、そのふちは数えない
    both = ink[:, max(right - 14, 0) : right - 4].any(axis=1) & ink[:, right + 5 : right + 15].any(
        axis=1
    )
    _, _, stats, _ = cv2.connectedComponentsWithStats(both.astype(np.uint8)[:, None])
    crossing = (np.asarray(stats)[1:, cv2.CC_STAT_HEIGHT] >= _CROSSING).any()
    # 見出しの字は、左の線のすぐ近くにあることがある
    inside = ink[_HEADING:, left + 5 : right]
    _, _, stats, _ = cv2.connectedComponentsWithStats(inside, connectivity=8)
    # 縦の線の残りは、幅が2までの細いすじになる
    touching = any(
        x <= _LEFT_GAP and width >= 4 and height >= 10
        for x, _, width, height, _ in np.asarray(stats)[1:]
    )
    if crossing or touching:
        raise LayoutError("金額の欄の線を字がまたいでいる")


def _require_ruled(image: Image.Image, box: Box) -> None:
    """写し始める高さに横の線が無ければ、縦の線が欠けて、行の途中から写すことになるので止める。"""
    left, start, right, _ = box
    near = tables.ink_of(image)[max(start - 8, 0) : start + 9, left + 8 : right - 8]
    thick = cv2.dilate((near > 0).astype(np.uint8), np.ones((5, 1), np.uint8))
    lines = cv2.morphologyEx(thick, cv2.MORPH_OPEN, np.ones((1, 60), np.uint8))
    if lines.any(axis=0).mean() < 0.9:
        raise LayoutError("線の端がそろわず、金額の行が欠けるかもしれない")


def _may_be_name(text: str) -> bool:
    text = "".join(text.split())  # 「山 田」のように、間のあいた名前もある
    return not _UNITS.fullmatch(text) and _NAME.search(_WORDS.sub(" ", text)) is not None


def for_names(image: Image.Image) -> Image.Image:
    """名前の確かめに渡す大きさ。大きさで読みが変わるので、いつも同じにする。"""
    return _resized(image, DEFAULT_DPI)


def require_no_names(image: Image.Image, rows: Sequence[float] = ()) -> None:
    """切り出した欄に、名前かもしれない字があれば止める。読んだ文字は、エラーにも書かない。

    rows は、残した行の高さ（画像の高さを1とした値）。どの行でも数字が読めたことを確かめる。
    """
    box = ImageOps.invert(image).getbbox()
    if box is None:
        raise LayoutError("金額の欄に何も無い")
    # 白い所が広いままだと、ソフトの読みが崩れる。右の線も、かかっていると字に読まれるので外す
    inside = (box[0], box[1], box[2] - _MARGIN, box[3])
    close = ImageOps.expand(image.crop(inside), 60, 255)
    tokens = read_images({"page": close})["page"]
    texts = [unicodedata.normalize("NFKC", token.text) for token in tokens]
    # 金額があるはずなので、数字が1つも読めなければ、名前も見落としているかもしれない
    if not any(re.search(r"\d", text) for text in texts):
        raise LayoutError("金額の欄の数字を読めず、名前が無いと確かめられない")
    for y in rows:
        place = (y * image.height - box[1] + 60) / close.height
        if not any(
            token.top <= place <= token.bottom and re.search(r"\d", text)
            for token, text in zip(tokens, texts, strict=True)
        ):
            raise LayoutError("数字を読めない行があり、名前が無いと確かめられない")
    if any(map(_may_be_name, texts)):
        raise LayoutError("金額の欄に、数字のほかの字があるかもしれない")


def main() -> int:
    parser = argparse.ArgumentParser(description="総括表のページを、金額の欄だけの画像にする")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("page", type=int, help="1から数えたページ番号")
    parser.add_argument("output", type=output_path, help="local/ の下の .png")
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    args = parser.parse_args()
    stop_cleanly()
    args.output.unlink(missing_ok=True)
    try:
        image = render_amount_page(args.pdf, args.page, args.dpi)
    except (LayoutError, NotConfirmedError, OcrError, ValueError) as error:
        print(f"画像を出さずに止めた: {error}", file=sys.stderr)
        return 1
    save_image(image, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
