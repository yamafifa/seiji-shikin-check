"""その他の収入（その6）の表。摘要の欄には、個人の名前が載っていることがある。

守り方は2つ。
- 摘要は、決まった言葉に合うものだけをその言葉に直し、ほかは「その他」にする。読んだままの文字は
  この部品と reading.py の外に出さない
- 人や会話で見る画像は、金額の欄のほかを全部白くする。欄の場所が、知っている表の形と
  合わなければ画像にしない

python -m seiji_shikin.income <PDF> <ページ> local/page.png    金額の欄だけの画像を作る
"""

import argparse
import re
import sys
import unicodedata
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from seiji_shikin import tables
from seiji_shikin.amounts import for_names, require_no_names
from seiji_shikin.lines import PAGE_TOTAL, Kind
from seiji_shikin.ocr import OcrError, stop_cleanly
from seiji_shikin.pages import (
    DEFAULT_DPI,
    LayoutError,
    output_path,
    refuse_donation,
    render_page,
    save_image,
)
from seiji_shikin.sorting import OTHER_INCOME, NotConfirmedError, require_readable

OTHER = "その他"
UNDER, TOTAL = "1件10万円未満のもの", "合計"
FOOTER = (PAGE_TOTAL, UNDER, TOTAL)

# 残すのは左の言葉だけ。読んだままの文字は残さない。
# 言葉の前には、行の番号（読み違えて1文字の別の字になることがある）が付くことがある
_START = r"(?:\d{1,3}|.)?"
_PART = r"(?:衆議院|参議院|衆院|参院|令和\d+年度?分?|第?\d+回目?分?|\d+月分?|[(){}・,.、])*"
_WORDS = (
    ("政党交付金", _START + _PART + r"政党(?:助成)?交付金" + _PART),
    ("立法事務費", _START + _PART + r"(?:委?託費\(?)?立法事務費(?:交付金)?" + _PART),
    # どこからの利息か、どこの供託金かは残さない
    # 「利子」は人の名前にもあるので、前後に別の文字があれば利息としない
    (
        "利息",
        r".*(?:供託金|預金|貯金)の?(?:利息|利子)|"
        + _START
        + r"(?:(?:受取)?利息.*|受取利子.*)|\d{0,3}利子",
    ),
    ("供託金", r".*供託金.{0,4}"),
)
_LABELS = (
    (Kind.PAGE_TOTAL, PAGE_TOTAL, r"この.{0,3}小計|.{0,3}頁.{0,2}計"),
    (Kind.OTHER, UNDER, r".{0,8}10万円未満.{0,8}"),
    (Kind.TOTAL, TOTAL, r"合計"),
    (Kind.SUBTOTAL, "小計", r"小計"),
)

# 測った様式の、金額の欄の左端と右端（表の幅を1とする）と、3けたごとに「,」が入るか。
# ここから離れた線は、すじかもしれない。「,」があるかを間の広さで決めると、けたの列が全部の行で
# 消えたときに「,」と取り違えるので、様式で決める。確かめていない様式は「無い」とする
_KNOWN_COLUMNS = (
    ((0.40, 0.54), False),
    ((0.305, 0.60), True),
    ((0.39, 0.615), False),
    ((0.25, 0.56), False),
    ((0.25, 0.59), False),
    ((0.333, 0.537), True),
    ((0.285, 0.447), False),
)
_TOLERANCE = 0.012
# 表の下の欄の、段の数と高さ（ページの高さを1とする）。実物では 0.068〜0.080 と 0.110〜0.119
_FOOTER_HEIGHTS = {2: (0.060, 0.088), 3: (0.102, 0.127)}
_MARGIN = 4
# 数字の行として残す高さ（下の端から上と下へ）と、いちばん右の数字が右の線から離れてよい幅
_ROW_ABOVE, _ROW_BELOW = 60, 12
_RIGHT_END = 60


def classify(text: str) -> tuple[Kind, str]:
    """摘要の文字を、行の種類と、残してよい言葉に直す。"""
    plain = re.sub(r"\s", "", unicodedata.normalize("NFKC", text))
    for kind, label, pattern in _LABELS:
        if re.fullmatch(pattern, plain):
            return kind, label
    for word, pattern in _WORDS:
        if re.fullmatch(pattern, plain):
            return Kind.ITEM, word
    return Kind.ITEM, OTHER


def amount_column(block: tables.Block) -> tuple[int, int, bool]:
    """金額の欄の左右の線（画素）と、「,」の入る様式か。右の「備考」の欄は入らない。"""
    lines = block.inner
    widths = [after - before for before, after in pairwise(lines)]
    # 金額の欄は、分かれていないか、同じ幅の4つに分かれている
    even = len(widths) == 4 and max(widths) - min(widths) <= 0.1 * max(widths)
    if len(lines) != 2 and not even:
        raise LayoutError("金額の欄の線が見つからない")
    width = block.right - block.left
    place = [(x - block.left) / width for x in (lines[0], lines[-1])]
    found = [
        commas
        for column, commas in _KNOWN_COLUMNS
        if all(abs(x - known) <= _TOLERANCE for x, known in zip(place, column, strict=True))
    ]
    if not found:
        raise LayoutError(f"知っている様式と違う（欄が {place[0]:.3f}〜{place[1]:.3f}）")
    return lines[0], lines[-1], found[0] and not even


def footer(ink: tables.Marks, block: tables.Block) -> tuple[int, int]:
    """表のすぐ下に付いている欄の、下の端と段の数。欄が無ければ、表の下の端と 0。

    段は「小計・10万円未満・合計」の3つか、後ろの2つ。どれとも決まらなければ止まる。
    形の見分けが外れても気づけるよう、決めた下の端より下に、字や縦の線が1つでも残っていれば
    止まる。欄を見落とすと、合計を確かめないまま「合う」になるため。表の上の端が決まらないときも、
    上の行が欠けるので止まる。
    """
    left, right, _ = amount_column(block)
    if _starts_higher(ink, block.top, (left, right)):
        raise LayoutError("表の上の端が分からない")
    height = ink.shape[0]
    ends = []
    for x in (left, right):
        strip = tables.vertical_rules(ink[block.bottom - 40 :, x - 12 : x + 13]).any(axis=1)
        gaps = np.flatnonzero(~strip)
        ends.append((int(gaps[0]) if gaps.size else strip.size) - 40)
    found = None
    if max(ends) <= 20:
        found = block.bottom, 0
    elif abs(ends[0] - ends[1]) <= 0.006 * height:
        for tiers, (least, most) in _FOOTER_HEIGHTS.items():
            if least * height < min(ends) and max(ends) < most * height:
                found = block.bottom + min(ends), tiers
    if found is None or _remains(ink[found[0] + 12 :, left - 20 : right + 20]):
        raise LayoutError("表の下の欄の形が分からない")
    return found


def _starts_higher(ink: tables.Marks, top: int, lines: tuple[int, int]) -> bool:
    """表の始まりより上に、金額の欄の縦の線が続いているか。左の外枠の上が消えると、始まりが下がる。"""
    above = ink[max(top - 60, 0) : max(top - 20, 0)].astype(np.uint8)
    if above.shape[0] < 40:
        return False
    thick = cv2.dilate(above, np.ones((1, 3), np.uint8))
    return any(bool((thick[:, x - 12 : x + 13] > 0).all(axis=0).any()) for x in lines)


def _remains(below: tables.Marks) -> bool:
    """字か縦の線が残っているか。実物の、ごみの点と紙の下の飾りの横線は、高さ11画素まで。"""
    _, _, stats, _ = cv2.connectedComponentsWithStats(below.astype(np.uint8), connectivity=8)
    return bool((np.asarray(stats)[1:, cv2.CC_STAT_HEIGHT] >= 14).any())


def hide_notes(image: Image.Image, right: float) -> None:
    """金額の欄より右（備考）を白くする。right は画像の幅を1とした値。"""
    image.paste(255, (round(right * image.width) + _MARGIN, 0, image.width, image.height))


def render_income_page(pdf: Path, page: int, dpi: int = DEFAULT_DPI) -> Image.Image:
    """金額の欄の、数字のある行だけを残した画像。摘要と備考は写らない。

    空いた行には、名字の入った訂正印が押してあることがあるので、白くする。3けたまでの金額の行も
    白くなる。行は字の大きさだけで選ぶので、名前らしい字が残っていれば、画像を出さずに止める。
    数字のすぐそばの訂正印は、文字として読めなければ残る。
    """
    require_readable(pdf, page, OTHER_INCOME)
    whole = render_page(pdf, page, tables.DPI)
    ink = tables.ink_of(whole)
    blocks = tables.find_blocks(ink)
    if len(blocks) != 1:
        raise LayoutError(f"表の数が違う（{len(blocks)} 個）")
    left, right, _ = amount_column(blocks[0])
    image = Image.new("L", whole.size, 255)
    bottom, _ = footer(ink, blocks[0])
    rows = _amount_rows(whole, (left, blocks[0].top, right, bottom))
    if not rows:
        raise LayoutError("金額の行が見つからない")
    for low in rows:
        top, end = max(low - _ROW_ABOVE, blocks[0].top), min(low + _ROW_BELOW, bottom)
        box = (left + _MARGIN, top, right - _MARGIN, end)
        image.paste(whole.crop(box), box)
    # 行の下の端から、数字の高さの半分ほど上
    require_no_names(for_names(image), [(low - 17) / whole.height for low in rows])
    scale = dpi / tables.DPI
    return image.resize((round(image.width * scale), round(image.height * scale)))


def _amount_rows(whole: Image.Image, box: tuple[int, int, int, int]) -> list[int]:
    """右の線にそろった、4けた以上の数字の行の、下の端（画素）。字の大きさは様式で違う。"""
    found = []
    for scale in (1.0, 0.8):
        size = round(whole.width * scale), round(whole.height * scale)
        ink = tables.ink_of(whole.resize(size))
        left, top, right, bottom = (round(x * scale) for x in box)
        for row in tables.digit_rows(ink, left + 4, right - 3, top, bottom):
            if len(row.glyphs) >= 4 and right - row.glyphs[-1].center < _RIGHT_END * scale:
                found.append(round(row.y * whole.height))
    return found


def render_ocr_page(pdf: Path, page: int, dpi: int) -> Image.Image:
    """PC の中の文字読み取りにだけ渡す、摘要も写った画像。人にも会話にも見せない。"""
    require_readable(pdf, page, OTHER_INCOME)
    image = render_page(pdf, page, dpi)
    refuse_donation(image)
    return image


def main() -> int:
    parser = argparse.ArgumentParser(description="その他の収入のページを、金額の欄だけの画像にする")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("page", type=int, help="1から数えたページ番号")
    parser.add_argument("output", type=output_path, help="local/ の中の .png")
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    args = parser.parse_args()
    stop_cleanly()
    args.output.unlink(missing_ok=True)
    try:
        image = render_income_page(args.pdf, args.page, args.dpi)
    except (LayoutError, NotConfirmedError, OcrError, ValueError) as error:
        print(f"画像を出さずに止めた: {error}", file=sys.stderr)
        return 1
    save_image(image, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
