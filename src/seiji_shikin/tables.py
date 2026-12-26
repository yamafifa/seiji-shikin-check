"""表の罫線から行と欄を見つけ、数字だけを取り出す。

金額は1けたずつ点線の枠に入っていて、そのまま読むと点線が「-」や「1」に化ける。
罫線を消し、数字だけを詰めて並べ直した画像を作ると、ふつうの数として読める。
取り出した数字の個数と、読めたけた数が違うときは「読めない」にする。
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image

from seiji_shikin.ocr import Token
from seiji_shikin.pages import LayoutError, vertical_lines

DPI = 300  # この部品の長さは、すべて 300dpi の画素の数
_INK = 150
_FAR = 60  # 右端がこれより離れていれば、数字の行ではない
_SAME_COLUMN = 11  # けたの列の中心のずれは、これより小さい
_CELL = 39  # 1けたの幅。1けたの金額だけのページで使う

Marks = NDArray[np.uint8]


@dataclass(frozen=True)
class Glyph:
    left: int
    bottom: int
    shape: NDArray[np.bool_]

    @property
    def center(self) -> float:
        return float(self.left + self.shape.shape[1] / 2)


@dataclass(frozen=True)
class DigitRow:
    """横に並んだ数字のまとまり。y は数字の下端（画像の高さを1とする）。"""

    y: float
    glyphs: tuple[Glyph, ...]
    stains: tuple[float, ...] = ()  # 先頭の数字より左にある、数字と見なさなかった線やインク


@dataclass(frozen=True)
class Block:
    """外枠で囲まれた1つの表。inner は途中の縦の実線。"""

    top: int
    bottom: int
    left: int
    right: int
    inner: tuple[int, ...]


def ink_of(image: Image.Image) -> Marks:
    return (np.asarray(image) < _INK).astype(np.uint8)


def _open(ink: Marks, height: int, width: int) -> Marks:
    kernel = np.ones((height, width), np.uint8)
    return cv2.morphologyEx(ink, cv2.MORPH_OPEN, kernel).astype(np.uint8)


def vertical_rules(ink: Marks) -> Marks:
    """縦の実線だけの絵。紙のわずかな傾きで横にずれても残る。"""
    return _open(cv2.dilate(ink, np.ones((1, 3), np.uint8)).astype(np.uint8), 110, 1)


def find_blocks(ink: Marks) -> list[Block]:
    """左の外枠の線ごとに、1つの表とみなす。"""
    solid = vertical_rules(ink)
    _, _, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    rules = sorted((int(x + w / 2), int(y), int(y + h)) for x, y, w, h, _ in stats[1:] if w < 40)
    if len(rules) < 3:
        raise LayoutError("表の縦の罫線が見つからない")
    left, right = rules[0][0], rules[-1][0]
    width = right - left
    blocks = []
    for x, top, bottom in sorted(rules, key=lambda rule: rule[1]):
        if x > left + 15:
            continue
        inner = tuple(
            rule_x
            for rule_x, rule_top, rule_bottom in rules
            if left + 0.13 * width < rule_x < right - 15
            and min(bottom, rule_bottom) - max(top, rule_top) > 0.6 * (bottom - top)
        )
        blocks.append(Block(top, bottom, left, right, inner))
    return blocks


def digit_rows(
    ink: Marks, left: int, right: int, top: int, bottom: int, known_lines: Sequence[int] = ()
) -> list[DigitRow]:
    """範囲の中の、数字の大きさのかたまりを、行ごとにまとめて上から返す。

    known_lines は、表にもともとある縦の線。数字を消したかもしれない線とは見なさない。
    """
    area = ink[top:bottom, left:right].copy()
    across = cv2.dilate(_open(area, 1, 60), np.ones((3, 1), np.uint8))
    down = cv2.dilate(_open(area, 60, 1), np.ones((1, 3), np.uint8))
    streaks = down.copy()
    for x in known_lines:
        streaks[:, max(x - left - 10, 0) : max(x - left + 11, 0)] = 0
    area[(across > 0) | (down > 0)] = 0
    _, labels, stats, _ = cv2.connectedComponentsWithStats(area, connectivity=8)
    glyphs = []
    blots = []
    for label, (x, y, width, height, size) in enumerate(stats[1:], start=1):
        shape = labels[y : y + height, x : x + width] == label
        # 破線の1つ1つは、すき間のない細長い四角
        if width < 13 and shape.mean() > 0.8:
            continue
        if not (24 <= height <= 44 and 8 <= width <= 36 and size > 90 and width < height * 1.15):
            if size > 40:
                blots.append((int(y), int(y + height), float(x + width / 2)))
            continue
        glyphs.append(Glyph(int(x) + left, int(y + height) + top, shape))

    rows: list[list[Glyph]] = []
    for glyph in sorted(glyphs, key=lambda glyph: glyph.bottom):
        if rows and glyph.bottom - np.mean([other.bottom for other in rows[-1]]) < 14:
            rows[-1].append(glyph)
        else:
            rows.append([glyph])

    def stains(row: list[Glyph]) -> tuple[float, ...]:
        low = round(float(np.mean([glyph.bottom for glyph in row]))) - top
        start = min(glyph.left for glyph in row) - left
        lines = np.flatnonzero(streaks[max(low - 34, 0) : low, :start].sum(axis=0) > 16)
        near = [x for y, end, x in blots if x < start and min(end, low) - max(y, low - 34) > 8]
        return tuple(float(x) + left for x in [*lines, *near])

    return [
        DigitRow(
            float(np.mean([glyph.bottom for glyph in row])) / ink.shape[0],
            tuple(sorted(row, key=lambda glyph: glyph.left)),
            stains(row),
        )
        for row in rows
    ]


def drop_headings(
    rows: list[DigitRow], pitch: float, *, uneven_ends: bool = False
) -> list[DigitRow]:
    """表の一番上の、見出しと「十億 百万 千 円」の行を、位置だけで見分けて除く。

    単位の字は1行目と同じ枠の上のほうにあり、次の行との間が半分ほどしかない。
    読めたかどうかでは決めない。読めなかった本物の行まで除くと、検算が「合う」に化けるため。

    uneven_ends は、右端が数字の列とそろわない行も見出しとみなす。右のけたを拾えなかった
    本物の行も消えるので、消えれば小計と必ず合わなくなる、事業収入の表だけで使う。
    """
    if len(rows) < 2:
        return rows
    ends = [row.glyphs[-1].center for row in rows]
    right = float(np.median(ends[1:]))
    start = 0
    for index in range(min(2, len(rows) - 1)):
        close = rows[index + 1].y - rows[index].y < 0.6 * pitch
        if close or (uneven_ends and abs(ends[index] - right) > _FAR):
            start = index + 1
    return rows[start:]


def complete_rows(rows: list[DigitRow], right: int, *, commas: bool = False) -> list[bool]:
    """けたの抜けが無い行は True。right は金額の欄の右の線（画素）。

    数字は決まった列に1けたずつ入る。線やすじに触れた数字を拾い落とすと、けたの少ない
    別の金額に見えるので、間のあき方・右端の位置・ほかの行の列・先頭の数字の1つ左にある
    線やインクの4つで見つける。
    左端のけたが、跡を残さず白く消えたものは分からない。

    commas は、3けたごとに「,」が入って、そこだけ間が2けた分ほどある様式。
    """
    centers = [[glyph.center for glyph in row.glyphs] for row in rows]
    gaps = [after - before for row in centers for before, after in pairwise(row)]
    # 3けたごとの区切りだけ広い様式があるので、狭いほうの間隔を1けたの幅とみなす
    cell = float(np.percentile(gaps, 25)) if gaps else _CELL
    # 1つ左のけたの中心がありうる遠さ。けたの区切りの線は、これより近いか遠い
    widest = max((gap for gap in gaps if gap <= cell * 1.8), default=cell)
    nearest, farthest = cell * 0.68, widest + cell * 0.38

    marks = sorted((center, index) for index, row in enumerate(centers) for center in row)
    columns: list[list[tuple[float, int]]] = []
    for mark in marks:
        if columns and mark[0] - columns[-1][-1][0] < _SAME_COLUMN:
            columns[-1].append(mark)
        else:
            columns.append([mark])
    needed = [
        (column[0][0], members)
        for column in columns
        if len(members := {index for _, index in column}) >= 2
    ]

    def comma(digits: int) -> bool:
        """右から数えて digits けたの左に「,」が入るか。"""
        return commas and digits % 3 == 0

    def gapped(row: list[float]) -> bool:
        return any(
            after - before > cell * (2.4 if comma(len(row) - 1 - i) else 1.8)
            for i, (before, after) in enumerate(pairwise(row))
        )

    def complete(index: int, row: list[float]) -> bool:
        limit = cell * 2.4 if comma(len(row)) else farthest
        if (
            right - row[-1] > cell * 1.1
            or gapped(row)
            or any(nearest < row[0] - x < limit for x in rows[index].stains)
        ):
            return False
        return all(index in members for x, members in needed if x > row[0] + _SAME_COLUMN)

    return [complete(index, row) for index, row in enumerate(centers)]


_STRIP_HEIGHT = 80
_STRIPS = 24
_COLUMNS = (100, 900)  # 並べ直した画像で、金額と日付を書き始める位置
_WIDTH = 1400
_MIN_DIGITS = 4

# 1行分の、金額と日付の数字
DigitPair = tuple[DigitRow | None, DigitRow | None]


def _repeats(row: DigitRow) -> int:
    """「0」だけのような短い行は、見落とされないよう、くり返して4けた以上にする。"""
    return -(-_MIN_DIGITS // len(row.glyphs))


def _height(pairs: list[DigitPair]) -> int:
    return _STRIP_HEIGHT * (max(_STRIPS, len(pairs)) + 1)


def compose(pairs: list[DigitPair]) -> Image.Image:
    """数字を詰めて、左に金額、右に日付を、1行ずつ同じ間隔で並べた画像を作る。"""
    canvas = np.full((_height(pairs), _WIDTH), 255, np.uint8)
    for index, pair in enumerate(pairs):
        baseline = _STRIP_HEIGHT * index + 90
        for start, row in zip(_COLUMNS, pair, strict=True):
            x, end = start, _COLUMNS[1] - 50 if start == _COLUMNS[0] else _WIDTH
            for glyph in row.glyphs * _repeats(row) if row else ():
                height, width = glyph.shape.shape
                if x + width > end:
                    break  # 欄に収まらないほど多い。けた数が合わず「読めない」になる
                canvas[baseline - height : baseline, x : x + width][glyph.shape] = 0
                x += max(width, 20) + 8
    return Image.fromarray(canvas)


def read_composed(
    pairs: list[DigitPair], tokens: list[Token]
) -> list[tuple[str | None, str | None]]:
    """compose の画像を読んだ結果を、行ごとの数字の並びに戻す。

    金額と日付はつながって読まれることがあるので、それぞれの数字の個数で分ける。
    読めた数字の数が合わない行は、どちらも None（読めない）にする。
    """
    height = _height(pairs)
    texts: list[list[Token]] = [[] for _ in pairs]
    for token in tokens:
        index = round((token.y * height - 75) / _STRIP_HEIGHT)
        if 0 <= index < len(pairs):
            texts[index].append(token)
    return [_restore(pair, found) for pair, found in zip(pairs, texts, strict=True)]


def _restore(pair: DigitPair, found: list[Token]) -> tuple[str | None, str | None]:
    text = digits_of("".join(t.text for t in sorted(found, key=lambda t: t.left))) or ""
    parts: list[str | None] = []
    for row in pair:
        if row is None:
            parts.append(None)
            continue
        count, repeats = len(row.glyphs), _repeats(row)
        part, text = text[: count * repeats], text[count * repeats :]
        if len(part) != count * repeats or part != part[:count] * repeats:
            return None, None
        parts.append(part[:count])
    return (None, None) if text else (parts[0], parts[1])


def digits_of(text: str) -> str | None:
    """空白を除いて数字だけならその数字、ほかの文字が混じっていれば None。"""
    plain = re.sub(r"\s", "", unicodedata.normalize("NFKC", text))
    return plain if re.fullmatch(r"[0-9]+", plain) else None


@dataclass(frozen=True)
class DonationColumns:
    """寄附の明細の欄の境目（画素）。"""

    left: int
    name_right: int
    amount_right: int
    date_right: int
    top: int
    body_bottom: int
    bottom: int
    dividers: tuple[int, ...] = ()  # 金額の欄を4つに分ける実線。分かれていない様式なら空


def _dividers(lines: Sequence[int]) -> tuple[int, ...]:
    """金額の欄の左の線から右の線までのうち、様式どおりに欄を4つに分ける3本。

    線が無いか1本なら、分かれていない様式（1本は、数字を消すすじかもしれないので、もともとある
    線とはしない）。2本以上あるのに同じ幅の4つでなければ、止める。欄の端の線が消えたり、太いすじと
    くっついてずれたりすると、どの行も端のけたが同じだけ欠け、小計と「合う」ことがあるため。
    """
    widths = [after - before for before, after in pairwise(lines)]
    if len(widths) <= 2:
        return ()
    if len(widths) != 4 or max(widths) - min(widths) > 0.1 * max(widths):
        raise LayoutError("金額の欄を分ける線が、様式と違う")
    return tuple(lines[1:-1])


def white_streak(ink: Marks, left: int, right: int, top: int, bottom: int) -> bool:
    """上から下まで白く消えた所があるか。横の線が、どの段でも同じ所で切れていることで見つける。"""
    area = cv2.dilate(ink[top:bottom, left:right], np.ones((3, 1), np.uint8)).astype(np.uint8)
    across = _open(area, 1, 60)
    heights = np.flatnonzero(across.sum(axis=1) > 0.3 * (right - left))
    if not heights.size:
        return True  # 横の線が無ければ、確かめられない
    groups = np.split(heights, np.flatnonzero(np.diff(heights) > 6) + 1)
    drawn = np.array([across[g[0] : g[-1] + 1].any(axis=0) for g in groups])
    return bool((drawn.mean(axis=0) < 0.5).any())


def donation_columns(image: Image.Image, ink: Marks) -> DonationColumns:
    """代表者の欄を塗りつぶした画像から、欄の境目を決める。"""
    lines = [round(x * image.width) for x in vertical_lines(image)]
    # 塗りつぶした代表者の欄は、左右の線とつながって1本の太い線に見える
    if len(lines) < 6:
        raise LayoutError(f"縦の罫線が足りない（{len(lines)} 本）")
    tall = max(find_blocks(ink), key=lambda block: block.bottom - block.top)
    # 右の外枠は明細の終わりまで、左の外枠は「合計」の下までのびている
    edge = _open(ink[:, tall.right - 20 : tall.right + 20], 110, 1).any(axis=1)
    body_bottom = int(np.flatnonzero(edge).max(initial=0)) + 1
    if not tall.top < body_bottom < tall.bottom - 100:
        raise LayoutError("明細の終わりの線が見つからない")
    return DonationColumns(
        lines[0],
        lines[1],
        lines[-4],
        lines[-3],
        tall.top,
        body_bottom,
        tall.bottom,
        _dividers(lines[1:-3]),
    )
