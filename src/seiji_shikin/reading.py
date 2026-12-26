"""報告書のページを、NDLOCR-Lite で行の一覧にする。"""

import re
import statistics
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import pairwise
from pathlib import Path

from PIL import Image

from seiji_shikin import income, tables
from seiji_shikin.lines import DITTO, Kind, Line
from seiji_shikin.ocr import Token, read_images
from seiji_shikin.pages import LayoutError, render_donation_page, render_table_page
from seiji_shikin.sorting import require_readable
from seiji_shikin.tables import DigitRow


class Form(StrEnum):
    """ページの左上の「(その2)」などの、様式の番号。"""

    SUMMARY = "2"
    BUSINESS = "3"
    INCOME = "6"
    DONATION = "7"
    EXPENSE = "13"


SUMMARY_ITEMS = (
    ("収入総額", "前年からの繰越額", "本年の収入額", "支出総額", "翌年への繰越額"),
    ("党費・会費", "員数"),
    (
        "個人からの寄附",
        "うち特定寄附",
        "法人その他の団体からの寄附",
        "政治団体からの寄附",
        "寄附小計",
        "あっせん",
        "政党匿名寄附",
        "寄附合計",
    ),
)
EXPENSE_ITEMS = (
    "人件費",
    "光熱水費",
    "備品・消耗品費",
    "事務所費",
    "経常経費小計",
    "組織活動費",
    "選挙関係費",
    "機関紙誌の発行その他の事業費",
    "機関紙誌の発行事業費",
    "宣伝事業費",
    "政治資金パーティー開催事業費",
    "その他の事業費",
    "調査研究費",
    "寄附・交付金",
    "その他の経費",
    "政治活動費小計",
    "合計",
)


@dataclass(frozen=True)
class PageId:
    pdf: Path
    page: int
    form: Form


@dataclass(frozen=True)
class Method:
    """読み方。packed は、数字だけを詰め直した画像で金額と日付を読む。"""

    name: str
    text_dpi: int
    packed: bool


@dataclass
class _Row:
    kind: Kind
    label: str
    amount: DigitRow | None
    date: DigitRow | None = None
    complete: bool = True  # けたの抜けが無い


@dataclass
class _Layout:
    """1ページの表の形。長さは画像の幅・高さを1とした値。"""

    rows: list[_Row]
    pitch: float
    name_range: tuple[float, float]
    amount_ranges: list[tuple[float, float]] = field(default_factory=list)
    date_range: tuple[float, float] | None = None


def _render(page: PageId, dpi: int) -> Image.Image:
    # どれも、仕分けで「読む」と確かめたページだけを画像にする
    if page.form is Form.DONATION:
        return render_donation_page(page.pdf, page.page, dpi)
    if page.form is Form.INCOME:
        return income.render_ocr_page(page.pdf, page.page, dpi)
    # 集計表どうしの取り違えも止める
    require_readable(page.pdf, page.page, int(page.form))
    return render_table_page(page.pdf, page.page, dpi)


def _footer(
    ink: tables.Marks,
    left: int,
    right: int,
    top: int,
    bottom: int,
    lines: Sequence[int] = (),
    tiers: int = 3,
) -> list[_Row]:
    """表の下の枠：この頁の小計・その他（10万円未満）・合計。2段なら、後ろの2つ。"""
    height = (bottom - top) / tiers
    ends = []
    for index in range(tiers):
        start = round(top + height * index)
        found = tables.digit_rows(ink, left + 4, right - 3, start, round(start + height), lines)
        if len(found) > 1:
            raise LayoutError("表の下の枠に、数字の行が2つ以上ある")
        ends.append(found[0] if found else None)
    kinds = (Kind.PAGE_TOTAL, Kind.OTHER, Kind.TOTAL)[-tiers:]
    rows = [_Row(kind, "", end) for kind, end in zip(kinds, ends, strict=True)]
    # 3段の様式では、下の2つは最後のページにだけある。片方だけ見つかったら、もう片方は「読めない」
    return rows if tiers == 2 or ends[1] or ends[2] else rows[:1]


def _income_layout(page: PageId) -> tuple[Image.Image, _Layout]:
    """その他の収入は、数字の大きさが様式で違う。2つの大きさの画像から、多く
    拾えたほうを使う。使わないほうの同じ行に数字が多くあれば、けたが落ちているので「読めない」。
    """
    found = []
    for dpi in (tables.DPI, 240):
        image = _render(page, dpi)
        layout = _table_layout(image, page.form)
        found.append((sum(len(r.amount.glyphs) for r in layout.rows if r.amount), image, layout))
    _, image, layout = max(found, key=lambda one: one[0])
    # 行を飛ばして拾った画像では、間が広く見える。狭いほうで、同じ行かを決める
    pitch = min(one.pitch for _, _, one in found)
    others = [r.amount for _, _, other in found if other is not layout for r in other.rows]
    for row in layout.rows:
        if row.amount and any(
            abs(other.y - row.amount.y) < pitch / 3 and len(other.glyphs) > len(row.amount.glyphs)
            for other in others
            if other
        ):
            row.complete = False
    # 字の大きさが行ごとに違う様式がある。使わないほうの画像にしか無い行も、黙って落とさない
    ys = [row.amount.y for row in layout.rows if row.amount]
    lost = [
        row  # けたが欠けている印も、そのまま引き継ぐ
        for _, _, other in found
        if other is not layout
        for row in other.rows
        if row.kind is Kind.ITEM
        and row.amount
        and all(abs(row.amount.y - y) >= pitch / 3 for y in ys)
    ]
    if lost:
        # 会話の読みとは、上から何番目かで比べるので、上から順に並べる。下の欄は後ろのまま
        rows = [row for row in [*lost, *layout.rows] if row.kind is Kind.ITEM]
        placed = sorted(((r.amount, r) for r in rows if r.amount), key=lambda one: one[0].y)
        amounts = [amount for amount, _ in placed]
        # 片方の画像が「百万 千 円」の行だけを拾うことがある。間を広く見ると本物の行まで除くので、
        # 合わせたあとの間も使う
        pitch = min(pitch, _pitch([amount.y for amount in amounts]))
        heading = len(amounts) - len(tables.drop_headings(amounts, pitch))
        below = [row for row in layout.rows if row.kind is not Kind.ITEM]
        # 多く拾えたほうの行は、もう見出しを除いてあるので、ここでは落とさない
        items = [
            row
            for at, (_, row) in enumerate(placed)
            if at >= heading or not any(row is one for one in lost)
        ]
        layout.rows = [*items, *below]
        layout.pitch = pitch
    # 下の欄が片方の画像でしか見つからなければ、あることだけを残す
    kinds = {row.kind for row in layout.rows}
    layout.rows += [
        _Row(kind, label, None)
        for kind, label in zip((Kind.OTHER, Kind.TOTAL), income.FOOTER[1:], strict=True)
        if kind not in kinds and any(r.kind is kind for _, _, other in found for r in other.rows)
    ]
    return image, layout


def _donation_layout(image: Image.Image) -> _Layout:
    ink = tables.ink_of(image)
    columns = tables.donation_columns(image, ink)
    width = ink.shape[1]

    amounts = tables.digit_rows(
        ink,
        columns.name_right + 4,
        columns.amount_right - 3,
        columns.top,
        columns.body_bottom,
        columns.dividers,
    )
    dates = tables.digit_rows(
        ink, columns.amount_right + 4, columns.date_right - 3, columns.top, columns.body_bottom
    )
    # 見出しの枠が1つと、明細の枠が15個
    pitch = (columns.body_bottom - columns.top) / 16 / ink.shape[0]
    amounts = tables.drop_headings(amounts, pitch)
    rows = []
    for row in amounts:
        date = [other for other in dates if abs(other.y - row.y) < pitch / 3]
        rows.append(_Row(Kind.ROW, "", row, date[0] if len(date) == 1 else None))

    rows += _footer(
        ink,
        columns.name_right,
        columns.amount_right,
        columns.body_bottom,
        columns.bottom,
        columns.dividers,
    )
    _mark_incomplete(rows, columns.amount_right)
    # 区切りの線のそばの跡は数えないので、この様式では、白く消えた所が無いことも確かめる
    if columns.dividers and tables.white_streak(
        ink, columns.name_right + 4, columns.amount_right - 3, columns.top, columns.body_bottom
    ):
        for found in rows:
            found.complete = False
    return _Layout(
        rows,
        pitch,
        (columns.left / width, columns.name_right / width),
        [(columns.name_right / width, columns.amount_right / width)],
        (columns.amount_right / width, columns.date_right / width),
    )


def _table_layout(image: Image.Image, form: Form) -> _Layout:
    ink = tables.ink_of(image)
    width = ink.shape[1]
    blocks = tables.find_blocks(ink)
    if len(blocks) != (3 if form is Form.SUMMARY else 1):
        raise LayoutError(f"表の数が違う（{len(blocks)} 個）")
    rows: list[_Row] = []
    ranges = []
    for index, block in enumerate(blocks):
        # 総括表の上の2つの表には「備考」の欄が無い
        has_note = form is not Form.SUMMARY or index == 2
        if len(block.inner) < (2 if has_note else 1):
            raise LayoutError("金額の欄の線が見つからない")
        left, right = block.inner[0], block.inner[-1] if has_note else block.right
        lines = [x for x in (*block.inner, block.right) if left <= x <= right]
        # 金額の欄は、分かれていないか、同じ幅の4つに分かれている。ほかの線は、数字を消すすじ
        widths = [after - before for before, after in pairwise(lines)]
        if len(widths) not in (1, 4) or max(widths) - min(widths) > 0.1 * max(widths):
            raise LayoutError("金額の欄に余分な線がある")
        commas = False
        if form is Form.INCOME:
            commas = income.amount_column(block)[2]  # 知らない表の形なら、ここで止まる
        found = tables.digit_rows(ink, left + 4, right - 3, block.top, block.bottom, lines)
        names: tuple[str, ...] | None = None
        if form is Form.SUMMARY:
            names = SUMMARY_ITEMS[index]
        elif form is Form.EXPENSE:
            names = EXPENSE_ITEMS
        if names is None:
            pitch = _pitch([row.y for row in found])
            found = tables.drop_headings(found, pitch, uneven_ends=True)
        elif len(names) <= len(found) <= len(names) + 1:
            # 上に1行多いのは単位の字。もし本物の行が抜けて単位の字が残っても、
            # けたの列に合わないので「読めない」になり、「合う」にはならない
            found = found[len(found) - len(names) :]
        else:
            raise LayoutError(f"金額の行が {len(names)} 行のはずが {len(found)} 行")
        block_rows = [
            _Row(Kind.ITEM, names[i] if names else "", row)
            for i, row in enumerate(found)
            if not (names and names[i] == "員数")
        ]
        parts = [block_rows]
        end, tiers = income.footer(ink, block) if form is Form.INCOME else (0, 0)
        if tiers:
            # 表の下の欄は、けたの列が欄ごとに少し横にずれているので、ほかの行と比べない
            footer = _footer(ink, left, right, block.bottom, end, lines, tiers)
            for row, label in zip(footer, income.FOOTER[-tiers:], strict=False):
                row.label = label
                parts.append([row])
        for part in parts:
            if form is Form.INCOME and len(widths) == 4:
                _drop_divider_stains(part, lines)
            _mark_incomplete(part, right, commas=commas)
            rows += part
        ranges.append((left / width, right / width))
    if form is Form.BUSINESS and len(rows) >= 2:
        rows[-2].label, rows[-1].label = "この頁の小計", "合計"
    pitch = _pitch([row.amount.y for row in rows if row.amount])
    return _Layout(rows, pitch, (blocks[0].left / width, ranges[0][0]), ranges)


def _drop_divider_stains(rows: list[_Row], lines: list[int]) -> None:
    """けたの区切りの線のにじみは、数字の跡ではない。数字は、線と線のまん中に入る。"""
    dividers = [
        before + (after - before) * i / 3 for before, after in pairwise(lines) for i in range(4)
    ]
    for row in rows:
        if row.amount:
            stains = [x for x in row.amount.stains if min(abs(x - d) for d in dividers) > 12]
            row.amount = replace(row.amount, stains=tuple(stains))


def _mark_incomplete(rows: list[_Row], right: int, *, commas: bool = False) -> None:
    found = [row for row in rows if row.amount]
    flags = tables.complete_rows([row.amount for row in found if row.amount], right, commas=commas)
    for row, complete in zip(found, flags, strict=True):
        row.complete = complete


def _pitch(ys: list[float]) -> float:
    """行の間隔。1行しか無いときは、様式の行の間隔（約4%）とみなす。"""
    gaps = [after - before for before, after in pairwise(ys)]
    return statistics.median(gaps) if gaps else 0.04


def _names(layout: _Layout, tokens: list[Token]) -> list[str]:
    """それぞれの行の、名前の欄の文字。"""
    left, right = layout.name_range
    ys = [row.amount.y if row.amount else -1.0 for row in layout.rows]
    pitch = layout.pitch
    found: list[list[Token]] = [[] for _ in ys]
    for token in tokens:
        if not left - 0.005 < token.x < right:
            continue
        for index, y in enumerate(ys):
            if y - pitch * 0.85 < token.y - 0.004 <= y:
                found[index].append(token)
                break
    # 2行に分かれた名前は、上の段から順につなぐ
    return [
        "".join(token.text for token in sorted(cell, key=lambda t: (round(t.y / 0.012), t.left)))
        for cell in found
    ]


# 「〃」は、形の似たほかの記号に読まれることがある
_DITTO = re.compile(r"[〃=＝\"”“″'’//ノ、,,．.・ソンニ二:：;；~-]{1,2}")


def _is_ditto(text: str) -> bool:
    return bool(_DITTO.fullmatch(re.sub(r"\s", "", text)))


def _parse_date(digits: str | None, row: DigitRow | None, span: tuple[float, float]) -> str:
    """年・月・日は細い線で3つに分かれている。取り出した位置で、何けたずつかを決める。"""
    if digits is None or row is None:
        return ""
    left, right = span
    counts = [0, 0, 0]
    for glyph in row.glyphs:
        ratio = (glyph.left - left) / (right - left)
        counts[0 if ratio < 0.33 else 1 if ratio < 0.65 else 2] += 1
    if len(digits) != sum(counts) or not all(1 <= count <= 2 for count in counts):
        return ""
    year, rest = digits[: counts[0]], digits[counts[0] :]
    month, day = int(rest[: counts[1]]), int(rest[counts[1] :])
    if not (int(year) >= 1 and 1 <= month <= 12 and 1 <= day <= 31):
        return ""
    return f"{int(year)}-{month}-{day}"


def _plain_digits(
    row: DigitRow | None, tokens: list[Token], ranges: list[tuple[float, float]], pitch: float
) -> str | None:
    """詰め直さない読み方：ページ全体を読んだ結果から、その行の欄にある文字をつなぐ。"""
    if row is None:
        return None
    line = [
        token
        for token in tokens
        if any(left < token.x < right for left, right in ranges)
        and -0.35 * pitch < row.y - token.y < 0.65 * pitch
        and row.y - token.y < 0.03
    ]
    return tables.digits_of("".join(t.text for t in sorted(line, key=lambda t: t.left)))


def read_pages(pages: dict[str, PageId], method: Method) -> dict[str, list[Line] | LayoutError]:
    """ページごとの行の一覧。表の形が分からないページは LayoutError を入れて返す。"""
    layouts: dict[str, _Layout] = {}
    results: dict[str, list[Line] | LayoutError] = {}
    images: dict[str, Image.Image] = {}
    widths: dict[str, int] = {}
    for key, page in pages.items():
        named = (Form.DONATION, Form.BUSINESS, Form.INCOME)
        needs_text = page.form in named or not method.packed
        try:
            if page.form is Form.INCOME:
                image, layout = _income_layout(page)
            else:
                image = _render(page, tables.DPI)
                layout = (
                    _donation_layout(image)
                    if page.form is Form.DONATION
                    else _table_layout(image, page.form)
                )
            if needs_text:
                text = image if method.text_dpi == tables.DPI else _render(page, method.text_dpi)
                if page.form is Form.INCOME:
                    income.hide_notes(text, layout.amount_ranges[0][1])
                images[f"{key}-text"] = text
        except LayoutError as error:
            results[key] = error
            continue
        layouts[key] = layout
        widths[key] = image.width
        if method.packed:
            pairs = [(row.amount, row.date) for row in layout.rows]
            images[f"{key}-digits"] = tables.compose(pairs)
    tokens = read_images(images)
    for key, layout in layouts.items():
        lines = _assemble(layout, key, tokens, widths[key])
        if pages[key].form is Form.INCOME:
            # 摘要には個人の名前があるかもしれない。決まった言葉のほかは、ここで捨てる
            lines = [
                Line(*income.classify(line.name), line.amount) if line.kind is Kind.ITEM else line
                for line in lines
            ]
        results[key] = lines
    return {key: results[key] for key in pages}


def _assemble(layout: _Layout, key: str, tokens: dict[str, list[Token]], width: int) -> list[Line]:
    text = tokens.get(f"{key}-text", [])
    if f"{key}-digits" in tokens:
        pairs = [(row.amount, row.date) for row in layout.rows]
        digits = tables.read_composed(pairs, tokens[f"{key}-digits"])
    else:
        pitch = layout.pitch
        date_ranges = [layout.date_range] if layout.date_range else []
        digits = [
            (
                _plain_digits(row.amount, text, layout.amount_ranges, pitch),
                _plain_digits(row.date, text, date_ranges, pitch),
            )
            for row in layout.rows
        ]

    lines: list[Line] = []
    for row, name, (amount, date) in zip(layout.rows, _names(layout, text), digits, strict=True):
        value = int(amount) if amount and row.complete else None
        # 「0」で始まる2けた以上の数は、左端のけたが落ちている
        if amount and len(amount) > 1 and amount.startswith("0"):
            value = None
        if row.kind is not Kind.ROW:
            lines.append(
                Line(row.kind, row.label or (_tidy(name) if row.kind is Kind.ITEM else ""), value)
            )
            continue
        # 小計の行には日付が無い
        if row.date is None and re.fullmatch(r"\W*.?計\W*", re.sub(r"\s", "", name)):
            lines.append(Line(Kind.SUBTOTAL, "", value))
            continue
        span = layout.date_range or (0.0, 0.0)
        when = _parse_date(date, row.date, (span[0] * width, span[1] * width))
        lines.append(Line(Kind.ROW, DITTO if _is_ditto(name) else _tidy(name), value, when))
    return lines


def _tidy(name: str) -> str:
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", name)).strip("「」")
