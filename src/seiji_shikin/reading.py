"""報告書のページを、NDLOCR-Lite で行の一覧にする。"""

import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import pairwise
from pathlib import Path

from PIL import Image

from seiji_shikin import tables
from seiji_shikin.lines import DITTO, Kind, Line
from seiji_shikin.ocr import Token, read_images
from seiji_shikin.pages import LayoutError, render_donation_page, render_table_page
from seiji_shikin.tables import DigitRow


class Form(StrEnum):
    """ページの左上の「(その2)」などの、様式の番号。"""

    SUMMARY = "2"
    BUSINESS = "3"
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
    if page.form is Form.DONATION:
        return render_donation_page(page.pdf, page.page, dpi)
    return render_table_page(page.pdf, page.page, dpi)


def _donation_layout(image: Image.Image) -> _Layout:
    ink = tables.ink_of(image)
    columns = tables.donation_columns(image, ink)
    width = ink.shape[1]

    amounts = tables.digit_rows(
        ink, columns.name_right + 4, columns.amount_right - 3, columns.top, columns.body_bottom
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

    # 表の下の3つの枠：この頁の小計・その他の寄附・合計
    third = (columns.bottom - columns.body_bottom) / 3
    ends = []
    for index in range(3):
        top = round(columns.body_bottom + third * index)
        found = tables.digit_rows(
            ink, columns.name_right + 4, columns.amount_right - 3, top, round(top + third)
        )
        if len(found) > 1:
            raise LayoutError("表の下の枠に、数字の行が2つ以上ある")
        ends.append(found[0] if found else None)
    rows.append(_Row(Kind.PAGE_TOTAL, "", ends[0]))
    # 下の2つは最後のページにだけある。片方だけ見つかったら、もう片方は「読めない」
    if ends[1] or ends[2]:
        rows += [_Row(Kind.OTHER, "", ends[1]), _Row(Kind.TOTAL, "", ends[2])]
    _mark_incomplete(rows, columns.amount_right)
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
        _mark_incomplete(block_rows, right)
        rows += block_rows
        ranges.append((left / width, right / width))
    if form is Form.BUSINESS and len(rows) >= 2:
        rows[-2].label, rows[-1].label = "この頁の小計", "合計"
    pitch = _pitch([row.amount.y for row in rows if row.amount])
    return _Layout(rows, pitch, (blocks[0].left / width, ranges[0][0]), ranges)


def _mark_incomplete(rows: list[_Row], right: int) -> None:
    found = [row for row in rows if row.amount]
    flags = tables.complete_rows([row.amount for row in found if row.amount], right)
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
    if not (1 <= month <= 12 and 1 <= day <= 31):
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
        needs_text = page.form in (Form.DONATION, Form.BUSINESS) or not method.packed
        try:
            image = _render(page, tables.DPI)
            layout = (
                _donation_layout(image)
                if page.form is Form.DONATION
                else _table_layout(image, page.form)
            )
            if needs_text:
                images[f"{key}-text"] = (
                    image if method.text_dpi == tables.DPI else _render(page, method.text_dpi)
                )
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
        results[key] = _assemble(layout, key, tokens, widths[key])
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
