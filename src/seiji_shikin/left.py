"""寄附の明細のページから、名前・金額・日付だけを残した画像を作る。

pages.render_donation_page が知っている様式と違う会社・団体のページは、代表者の氏名の欄を塗る場所が
決められない。ここでは逆に、残す所だけを決める。表の左端から日付の欄の右の線までを残し、
ほか（所在地・代表者の氏名・備考と、表の外の全部）は、画像に入れない。

python -m seiji_shikin.left check                     会社・団体の全部のページで、作れるかを確かめる
python -m seiji_shikin.left image <PDF> <ページ> <出力>  1ページを local/ の中の画像にする
どちらも、--political を付けると政治団体のページを見る。
政治団体の所在地は個人の自宅のことがあるので、会話や人に見せる画像は、ここで作るものだけにする。
国民政治協会の様式は、日付と所在地の字が境の線のすぐ両側まであるので、作らない（全部のページで測った）。

画像を作るのは、次の4つが全部そろったときだけ。1つでも違えば、画像を出さずに止める。
1. 縦の線の数・位置・長さが、測った3つの様式のどれかと同じで、傾きも、とぎれも無い
2. 残す所の上下左右の線を、字がまたいでいない
3. 見出しの行を欄ごとにソフトで読むと、氏名（名称）・金額・年月日の欄と、
   消す側の代表者の欄が、思った所にある
4. 金額と日付の欄に、名前らしい字（名字の入った訂正印など）が無い。数字の無い行は灰色で隠す
"""

import argparse
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image

from seiji_shikin import tables
from seiji_shikin.amounts import may_be_name
from seiji_shikin.donations import Place, sections_for, sections_of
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
# 線の両側の、字がまたいでいないかを見る幅と、線に沿ったずれ（斜めの画）。
# 測った9ページでは、_HIDE は幅15、_OUTER は幅8にすると、またいでいない隣どうしの字でも止まる
_HIDE = (10, 8)  # 線の向こうに、消す欄がある
_OUTER = (6, 4)  # 線の向こうは、表の外
_PALE = 230  # これより濃ければ、薄い字も数える
_ACROSS = 340  # これより長い横の線だけを、表の線とみなす
_MARGIN = 12
_INSIDE = 5  # 残す所を、外枠の線の内側へ狭める長さ。線の太さより短い
_HIDDEN = 200  # 数字が見つからず、隠した行の色
# 数字や見出しより大きいかたまり（訂正印の丸など）の、幅と高さ。どちらかの組より大きければ止める。
# 縦の線にかかって左右に割れた印は、幅が狭くても、高さで分かる。測った9ページの高さは 47 まで
_STAMPS = ((48, 48), (14, 55))
# 数字の行をソフトに渡す、行の間と大きさ。どれか1つだけでは、読みくずれて読めない行が出る
_LAYOUTS = ((16, 0.5), (16, 0.67), (30, 0.5), (30, 0.75))
_BROKEN = 10  # 漢字もかなも無く、これより長い字は、名前でなく読みくずれ
_AROUND = 8  # 数字の行の、上と下に残す幅
_COPIES = 3  # 見出しの欄だけでは文字が見つからないことがあるので、くり返して並べる

_NUMBER_WORDS = re.compile("[一ー〃年月日円]")
_JAPANESE = re.compile(r"[\u3040-\u30fa\u3400-\u9fff\uf900-\ufaff々〆]")
_NAME, _AMOUNT, _DATE = ("氏名", "名称"), ("金額",), ("年月日",)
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
    numbers: tuple[Image.Image, ...]  # 金額と日付の、数字のある行。けたの点線を消したもの
    # 同じ行の、何も消していないもの。点線と一緒に、名前の画まで消していないかを確かめる
    untouched: tuple[Image.Image, ...]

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


def _crossed(
    gray: NDArray[np.uint8],
    upright: tables.Marks,
    rows: NDArray[np.bool_],
    rule: Rule,
    top: int,
    bottom: int,
    reach: tuple[int, int],
) -> bool:
    """縦の線の左と右の、ほぼ同じ高さの両方に字があるか。横の線の高さは見ない。

    線が少し傾いていても離れないように、線の左右の端は、高さごとに決める。
    """
    line = upright[top:bottom, rule.left : rule.right] > 0
    seen = np.flatnonzero(line.any(axis=1))
    if not len(seen):
        return True
    every = np.arange(top, bottom)
    first = line[seen].argmax(axis=1)
    last = line.shape[1] - 1 - line[seen, ::-1].argmax(axis=1)
    sides = []
    for edge, way in ((first, -1), (last, 1)):
        # 線がかすれた高さは、上下の線から決める
        at = rule.left + np.rint(np.interp(every, seen + top, edge)).astype(int)
        beside = np.zeros(len(every), np.uint8)
        # 線のすぐ隣の2画素は、線のぼけ
        for step in range(3, reach[0] + 1):
            beside |= gray[every, at + way * step] < _PALE
        beside[rows[top:bottom]] = 0
        tall = np.ones((2 * reach[1] + 1, 1), np.uint8)
        sides.append(cv2.dilate(beside.reshape(-1, 1), tall) > 0)
    return bool((sides[0] & sides[1]).any())


def _refuse_stamp(gray: NDArray[np.uint8], upright: tables.Marks) -> None:
    """見出しや数字より大きい、字か印があれば止める。薄い印も数える。"""
    marks = (gray < _PALE).astype(np.uint8)
    marks[cv2.dilate(upright, np.ones((1, 7), np.uint8)) > 0] = 0
    _, _, stats, _ = cv2.connectedComponentsWithStats(marks, connectivity=8)
    sizes = np.asarray(stats)[1:, 2:4]
    if any((sizes > large).all(axis=1).any() for large in _STAMPS):
        raise LayoutError("残す所に、数字や見出しより大きい字か印がある")


def _dashes(cell: NDArray[np.uint8]) -> list[tuple[int, int, int, int]]:
    """細くて詰まったかたまり（横・上・幅・高さ）。けたの区切りの点線か、「川」のような縦の画。"""
    ink = (cell < 150).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    return [
        (x, y, width, height)
        for x, y, width, height, size in np.asarray(stats)[1:].tolist()
        if width < 8 and size > 0.7 * width * height
    ]


def _dividers(cells: list[NDArray[np.uint8]], at: int) -> list[tuple[int, int, int, int]]:
    """at 段目の、けたの区切りの点線。上下の3段ずつの、半分より多くの段の同じ所にもあるものだけ。"""
    near = [
        [x + width / 2 for x, _, width, _ in _dashes(cells[other])]
        for other in range(max(at - 3, 0), min(at + 4, len(cells)))
        if other != at
    ]
    return [
        dash
        for dash in _dashes(cells[at])
        if sum(any(abs(dash[0] + dash[2] / 2 - x) <= 5 for x in xs) for xs in near)
        > max(len(near) / 2, 2)
    ]


def _strip(
    cell: NDArray[np.uint8], dividers: list[tuple[int, int, int, int]]
) -> Image.Image | None:
    """1つの欄の、けたの区切りの点線と、ごみを消した画像。何も残らなければ None。"""
    clean = cell.copy()
    for x, y, width, height in dividers:
        # 切り出した所より上の点線は、終わりも負になる。そのままだと、列が下まで消える
        clean[max(y - 2, 0) : max(y + height + 2, 0), max(x - 2, 0) : x + width + 2] = 255
    ink = (clean < 150).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    left = 0
    for x, y, width, height, size in np.asarray(stats)[1:]:
        if size < 12:
            clean[max(y - 2, 0) : y + height + 2, max(x - 2, 0) : x + width + 2] = 255
        else:
            left += 1
    return Image.fromarray(clean) if left else None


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

    # 右の外枠は明細の終わりまで。左の枠は、下の段まで届かないものが実物にあるので、明細の
    # 終わりまでを確かめる。線が短いだけでなく長すぎても、横の線が1本欠けているので止める
    end = rules[-1].bottom
    amount_left, amount_right = shape.amount
    for at, rule in enumerate(rules):
        start = body if amount_left < at < amount_right else head
        stop = bottom if 0 < at <= amount_right else end
        if rule.top > start + _END or rule.bottom < stop - _END:
            raise LayoutError("縦の線がとぎれている")
        starts = (body,) if start == body else (top, head)
        if min(abs(rule.top - y) for y in starts) > _END or (at and rule.bottom > stop + _END):
            raise LayoutError("表の横の罫線が欠けている")
    # けたの区切りの線が無い様式では、見出しの下の線が欠けたことを、段の高さで見つける
    if amount_right - amount_left == 1 and body - head > 1.4 * (int(groups[3][0]) - body):
        raise LayoutError("表の横の罫線が欠けている")
    edge, amount = rules[shape.date_right], rules[amount_right]
    if edge.top > top + _END or edge.bottom > end + _END:
        raise LayoutError("残す所の右端の線が、表の上から明細の終わりまで通っていない")

    rows = cv2.dilate(
        across.any(axis=1).astype(np.uint8).reshape(-1, 1), np.ones((9, 1), np.uint8)
    ).ravel()
    lines = rows > 0
    source, upright = np.asarray(image.convert("L")), tables.vertical_rules(ink)
    # 横の線も、縦と横を入れ替えて同じように見る
    level = _across(ink).astype(np.uint8)
    posts = np.zeros(image.width, bool)
    for rule in rules:
        posts[rule.left - _MARGIN : rule.right + _MARGIN] = True
    low = min(groups, key=lambda group: abs(int(group[-1]) - edge.bottom))
    if abs(int(low[-1]) - edge.bottom) > _END:
        raise LayoutError("表の横の罫線が欠けている")
    first = rules[0]
    if (
        _crossed(source, upright, lines, edge, top, edge.bottom, _HIDE)
        or _crossed(source, upright, lines, amount, edge.bottom, bottom, _HIDE)
        or _crossed(source, upright, lines, first, first.top, first.bottom, _OUTER)
        or any(
            _crossed(
                source.T,
                level.T,
                posts,
                Rule(int(group[0]), int(group[-1]) + 1, start, stop),
                start,
                stop,
                _OUTER,
            )
            for group, start, stop in (
                (groups[0], first.right, edge.left),
                (low, amount.right, edge.left),
                (groups[-1], first.right, amount.left),
            )
        )
    ):
        raise LayoutError("残す所の端の線を、字がまたいでいる")

    # 白い紙に、残す所だけを写す。明細より下は、金額の欄まで
    paper = np.full((image.height, image.width), 255, np.uint8)
    inside, last = first.left + _INSIDE, edge.bottom - _INSIDE
    for start, stop, right in (
        (top + _INSIDE, last, edge.left),
        (last, bottom - _INSIDE, amount.left),
    ):
        paper[start:stop, inside:right] = source[start:stop, inside:right]

    # 区分の行と、見出しの行
    for above, below in pairwise(groups[:3]):
        area = slice(int(above[-1]) + 3, int(below[0]) - 2), slice(first.right + 2, edge.left - 2)
        _refuse_stamp(source[area], upright[area])

    # 金額と日付の欄は、数字のある行だけを残す
    numbers: list[Image.Image] = []
    untouched: list[Image.Image] = []
    known = [round(rule.center) for rule in rules]
    before = rules[amount_left].right + 2
    bands = [(int(above[-1]) + 3, int(below[0]) - 2) for above, below in pairwise(groups[2:])]
    amounts = [source[start:stop, before : amount.left - 2] for start, stop in bands]
    for at, (start, stop) in enumerate(bands):
        columns = [(before, amount.left - 2)]
        if stop < int(low[-1]):  # 明細の行。右端の線は、少し短いことがある
            columns.append((amount.right + 2, edge.left - 2))
        paper[start:stop, before : columns[-1][1]] = _HIDDEN
        # 残す高さは、金額と日付で別に決める。ずれていると、ほかの字まで残る
        found = []
        for column in columns:
            rows_in = tables.digit_rows(ink, *column, start, stop, known)
            # 1行目の金額の上には、「百万」「千」「円」の印刷がある
            if at == 0:
                rows_in = rows_in[-1:]
            if not rows_in:
                continue
            found.append((column, rows_in))
        # 行の高さに切る前に、まとめて見る。切ると丸に見えない。数字の無い行で残すのは、名前の欄だけ
        area = slice(start, stop), slice(first.right + 2, columns[-1][1] if found else before - 2)
        _refuse_stamp(source[area], upright[area])
        for column, rows_in in found:
            lows = [round(row.y * image.height) for row in rows_in]
            tall = max(glyph.shape.shape[0] for row in rows_in for glyph in row.glyphs)
            area = (
                slice(max(start, min(lows) - tall - _AROUND), min(stop, max(lows) + _AROUND)),
                slice(*column),
            )
            paper[area] = source[area]
            # 点線があるのは、金額の欄だけ
            dividers = _dividers(amounts, at) if column == columns[0] else []
            shift = area[0].start - start
            strip = _strip(source[area], [(x, y - shift, w, h) for x, y, w, h in dividers])
            if strip:
                numbers.append(strip)
                untouched.append(Image.fromarray(source[area]))
    if not numbers:
        raise LayoutError("金額の行が見つからない")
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
        tuple(numbers),
        tuple(untouched),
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


def _number_sheet(numbers: tuple[Image.Image, ...], gap: int, size: float) -> Image.Image:
    """数字の行を、1段に1つずつ詰めて並べた紙。白い所が広いと、ソフトの読みが崩れる。"""
    step = max(number.height for number in numbers) + gap
    width = max(number.width for number in numbers) + 120
    sheet = Image.new("L", (width, step * len(numbers)), 255)
    for index, number in enumerate(numbers):
        sheet.paste(number, (60, gap // 2 + step * index))
    return sheet.resize((round(sheet.width * size), round(sheet.height * size)))


def _one_letter(number: Image.Image) -> bool:
    """「0」のような1文字だけか。1文字だけの数字は、ソフトが読めないことがある。"""
    ink = (np.asarray(number) < 150).astype(np.uint8)
    return bool(cv2.connectedComponents(ink, connectivity=8)[0] == 2)


def check_numbers(
    cut: Cut, readings: Iterable[Iterable[Token]], untouched: Iterable[Iterable[Token]] = ()
) -> None:
    """金額と日付の欄に、名前らしい字が無いか。readings は、並べ方ごとの読み。

    untouched は、点線を消していない画像の読み。点線を数字と読むことがあるので、
    数字を読めた行には数えない。

    名前らしい字は、どれか1つの読みにあれば止める。読んだ文字は、エラーに入れない。
    """
    count = len(cut.numbers)
    # 数字が読めない行は、名前も見落としているかもしれない
    read = {at for at, number in enumerate(cut.numbers) if _one_letter(number)}
    for tokens, counted in [(x, True) for x in readings] + [(x, False) for x in untouched]:
        for token in tokens:
            text = "".join(unicodedata.normalize("NFKC", token.text).split())
            if len(text) > _BROKEN and not _JAPANESE.search(text):
                continue
            # 1文字の名字もあるので、日付と金額の言葉のほかは、1文字でも止める
            if may_be_name(text) or _JAPANESE.search(_NUMBER_WORDS.sub("", text)):
                raise LayoutError("金額か日付の欄に、数字のほかの字があるかもしれない")
            if counted and re.search(r"\d", text):
                read.add(min(int(token.y * count), count - 1))
    if len(read) < count:
        raise LayoutError("数字を読めない行があり、名前が無いと確かめられない")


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
    for cell, words in enumerate((_NAME, _AMOUNT, _DATE, _REPRESENTATIVE)):
        if not found(cell, words):
            raise LayoutError(f"「{words[0]}」の見出しが、思った欄にあると確かめられない")


def render_left(
    places: Iterable[Place], donor: Donor = Donor.COMPANY
) -> dict[Place, Image.Image | LayoutError]:
    """明細のページごとの、残す所だけの画像。作れないページは、わけを返す。

    通すのは、donor と決まったページだけ。初めは会社・団体で、個人は渡せない。
    """
    if donor is Donor.PERSON:
        raise NotConfirmedError("個人の寄附の明細は、画像にしない")
    cuts: dict[Place, Cut] = {}
    result: dict[Place, Image.Image | LayoutError] = {}
    for place in places:
        pdf = PDFS / place[0]
        require_readable(pdf, place[1], DONATION)
        require_donor(place[0], place[1], donor)
        try:
            cuts[place] = cut_left(render_page(pdf, place[1], tables.DPI))
        except LayoutError as error:
            result[place] = error
    numbered = {f"{at:03d}": place for at, place in enumerate(cuts)}
    sheets = {f"{key}-head": _sheet(cuts[place]) for key, place in numbered.items()}
    sheets |= {
        f"{key}-{kind}{at}": _number_sheet(numbers, *layout)
        for key, place in numbered.items()
        for kind, numbers in (("rows", cuts[place].numbers), ("raw", cuts[place].untouched))
        for at, layout in enumerate(_LAYOUTS)
    }
    tokens: Mapping[str, list[Token]] = read_images(sheets)
    for key, place in numbered.items():
        try:
            check_heading(cuts[place], tokens[f"{key}-head"])
            rows, raw = (
                [tokens[f"{key}-{kind}{at}"] for at in range(len(_LAYOUTS))]
                for kind in ("rows", "raw")
            )
            check_numbers(cuts[place], rows, raw)
            result[place] = cuts[place].image
        except LayoutError as error:
            result[place] = error
    return result


def _check(donor: Donor) -> int:
    """どのページで作れるか。数とページの番号だけを出し、画像は残さない。"""
    pages = load_all()
    sections = sections_of(pages) if donor is Donor.COMPANY else sections_for(pages, donor)
    places = [place for section in sections for place in section.places]
    made = render_left(places, donor)
    good = [place for place, image in made.items() if isinstance(image, Image.Image)]
    print(f"{donor}の明細 {len(places)} ページのうち、残す所だけの画像を作れる：{len(good)}")
    for pdf in dict.fromkeys(pdf for pdf, _ in good):
        print(f"  {pdf} の {'・'.join(str(page) for name, page in good if name == pdf)} ページ")
    reasons = Counter(str(x) for x in made.values() if isinstance(x, LayoutError))
    for reason, number in reasons.most_common():
        print(f"  止めた {number} ページ：{reason}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="名前・金額・日付だけを残した画像を作る")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    image = commands.add_parser("image")
    for command in (check, image):
        command.add_argument("--political", action="store_true", help="政治団体のページを見る")
    image.add_argument("pdf", help=f"{PDFS}/ の中の場所（例 R7/党の名前/収支報告書_01-01.pdf）")
    image.add_argument("page", type=int, help="1から数えたページ番号")
    image.add_argument("output", type=output_path, help="local/ の中の画像ファイル")
    args = parser.parse_args()
    stop_cleanly()
    donor = Donor.POLITICAL if args.political else Donor.COMPANY
    try:
        if args.command == "check":
            return _check(donor)
        output: Path = args.output
        # 止まったときに、前に作った画像を今回のものと取り違えないようにする
        output.unlink(missing_ok=True)
        (made,) = render_left([(args.pdf, args.page)], donor).values()
        if isinstance(made, LayoutError):
            raise made
        save_image(made, output)
        return 0
    except (FetchError, LayoutError, NotConfirmedError, OcrError, ValueError) as error:
        print(f"画像を出さずに止めた: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
