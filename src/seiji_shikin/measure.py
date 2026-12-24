"""正解データと比べて、読み取りの精度を表にする。

python -m seiji_shikin.measure read <読み方>    正解のある28ページを読んで比べる
python -m seiji_shikin.measure section <PDF>:<始め>-<終わり> ...
                                                続いた明細を読み、検算の結果だけを出す。
                                                会社・団体か政治団体と確かめたページだけに使う
                                                （個人のページは、名前と住所が塗られない）
python -m seiji_shikin.measure faults           正解にわざと誤りを入れ、検算で見つかる割合を出す
"""

import argparse
import csv
import re
import sys
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from itertools import pairwise
from pathlib import Path

from seiji_shikin.check import (
    EXPENSE_FORMULAS,
    SUMMARY_FORMULAS,
    PageCheck,
    Result,
    check_business,
    check_donations,
    check_income,
    check_section,
    check_table,
    open_rows,
)
from seiji_shikin.lines import Kind, Line, load_lines
from seiji_shikin.ocr import OcrError, stop_cleanly
from seiji_shikin.pages import LayoutError, page_rotation
from seiji_shikin.reading import Form, Method, PageId, read_pages
from seiji_shikin.sorting import NotConfirmedError, require_readable

PAGES = Path("data/truth_pages.tsv")
TRUTH = Path("data/truth")
PDFS = Path("local/pdf")
_CHUNK = 50  # 続いた明細を、読み取りソフトに1回で渡すページ数

METHODS = {
    "page150": Method("page150", 150, packed=False),
    "page300": Method("page300", 300, packed=False),
    "packed": Method("packed", 150, packed=True),
}
KINDS = {
    "table": "集計表",
    "company": "会社・団体",
    "political": "政治団体",
    "income": "その他の収入",
}
FORMS = {
    Form.SUMMARY: "集計表：総括表",
    Form.BUSINESS: "集計表：事業収入",
    Form.EXPENSE: "集計表：支出の総括表",
}


@dataclass(frozen=True)
class TruthPage:
    key: str
    kind: str
    source: PageId


@dataclass
class Score:
    pages: int = 0
    failed_pages: int = 0
    amounts: int = 0
    amounts_right: int = 0
    extra: int = 0
    names: int = 0
    names_right: int = 0
    dates: int = 0
    dates_right: int = 0
    wrong_pages: int = 0  # 金額に誤りがあるページ
    caught: int = 0  # そのうち、検算で「合う」にならなかったページ
    missed: int = 0  # そのうち、検算が「合う」になったページ（見逃し）
    false_alarms: int = 0  # 金額は正しいのに「合わない」になったページ（空振り）
    reread: int = 0  # 「合わない」「計算できない」のページ

    def __iadd__(self, other: "Score") -> "Score":
        for name, value in vars(other).items():
            setattr(self, name, getattr(self, name) + value)
        return self


def load_pages(path: Path = PAGES) -> list[TruthPage]:
    with path.open(encoding="utf-8", newline="") as file:
        return [
            TruthPage(
                row["id"],
                row["kind"],
                PageId(PDFS / row["pdf"], int(row["page"]), Form(row["form"])),
            )
            for row in csv.DictReader(file, delimiter="\t")
        ]


def check_page(form: Form, lines: list[Line]) -> PageCheck:
    if form is Form.DONATION:
        return check_donations(lines)
    if form is Form.BUSINESS:
        return check_business(lines)
    if form is Form.INCOME:
        return check_income(lines)
    return check_table(lines, SUMMARY_FORMULAS if form is Form.SUMMARY else EXPENSE_FORMULAS)


def plain_name(name: str) -> str:
    """空白・全角と半角・（株）と株式会社の違いをそろえる。"""
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", name)).replace("株式会社", "(株)")


def _pairs(read: list[Line], truth: list[Line]) -> Iterator[tuple[Line | None, Line | None]]:
    """金額の並びで行を対応させる。片方にしか無い行は None と組にする。"""
    matcher = SequenceMatcher(
        None, [line.amount for line in read], [line.amount for line in truth], autojunk=False
    )
    for _, a, b, c, d in matcher.get_opcodes():
        for index in range(max(b - a, d - c)):
            yield (
                read[a + index] if a + index < b else None,
                truth[c + index] if c + index < d else None,
            )


def score_page(form: Form, read: list[Line] | LayoutError, truth: list[Line]) -> Score:
    score = Score(pages=1)
    lines = [] if isinstance(read, LayoutError) else read
    score.failed_pages = int(isinstance(read, LayoutError))
    for got, want in _pairs(lines, truth):
        if want is None:
            score.extra += 1
            continue
        score.amounts += 1
        score.amounts_right += got is not None and got.amount == want.amount
        # 総括表・支出の総括表の項目名は、決まった順番で当てているので数えない
        reads_name = want.kind is Kind.ROW or (
            form is Form.BUSINESS and want.name not in ("この頁の小計", "合計")
        )
        if reads_name:
            score.names += 1
            score.names_right += got is not None and plain_name(got.name) == plain_name(want.name)
        if want.date:
            score.dates += 1
            score.dates_right += got is not None and got.date == want.date
    wrong = score.amounts_right < score.amounts or score.extra > 0
    result = check_page(form, lines).result
    score.wrong_pages = int(wrong)
    score.caught = int(wrong and result is not Result.MATCH)
    score.missed = int(wrong and result is Result.MATCH)
    score.false_alarms = int(not wrong and result is Result.MISMATCH)
    score.reread = int(result is not Result.MATCH)
    return score


def _rate(right: int, total: int) -> str:
    return f"{right / total:.1%} ({right}/{total})" if total else "測れない (0)"


HEADER = (
    "| 分け方 | ページ | 金額 | 余分 | 名前 | 日付 "
    "| 検算で見つかる率 | 見逃し | 空振り | 読み直し |\n"
    "|---|---|---|---|---|---|---|---|---|---|"
)


def table_row(label: str, score: Score) -> str:
    cells = [
        label,
        str(score.pages) + (f"（読めない {score.failed_pages}）" if score.failed_pages else ""),
        _rate(score.amounts_right, score.amounts),
        str(score.extra),
        _rate(score.names_right, score.names),
        _rate(score.dates_right, score.dates),
        _rate(score.caught, score.wrong_pages),
        str(score.missed),
        str(score.false_alarms),
        _rate(score.reread, score.pages),
    ]
    return "| " + " | ".join(cells) + " |"


def measure_reading(method: Method) -> None:
    pages = load_pages()
    started = time.monotonic()
    results = read_pages({page.key: page.source for page in pages}, method)
    seconds = time.monotonic() - started
    totals: dict[str, Score] = {}
    differences = []
    for page in pages:
        truth, read = load_lines(TRUTH / f"{page.key}.tsv"), results[page.key]
        score = score_page(page.source.form, read, truth)
        party = page.source.pdf.parent.name
        turned = "回転あり" if page_rotation(page.source.pdf, page.source.page) else "回転なし"
        labels = ["全部", KINDS[page.kind], turned, party]
        if page.source.form in FORMS:
            labels.append(FORMS[page.source.form])
        for label in labels:
            totals.setdefault(label, Score())
            totals[label] += score
        if isinstance(read, LayoutError):
            differences.append(f"- {page.key}: {read}")
            continue
        for got, want in _pairs(read, truth):
            unseen = page.source.form is Form.INCOME and got and want and got.kind is want.kind
            if got and want and (unseen or plain_name(got.name) == plain_name(want.name)):
                got = replace(got, name=want.name)
            if got != want:
                differences.append(f"- {page.key}: 読み {_show(got)} ／ 正解 {_show(want)}")
    order = ["全部", "集計表", *FORMS.values(), *list(KINDS.values())[1:], "回転なし", "回転あり"]
    print(f"## {method.name}（{len(pages)}ページ、{seconds:.0f}秒）\n\n{HEADER}")
    for label in sorted(totals, key=lambda x: (order.index(x) if x in order else 99, x)):
        print(table_row(label, totals[label]))
    print("\n総括表と支出の総括表の項目名は、決まった順番で当てているので、名前は測っていない")
    print("その他の収入は、摘要に個人の名前があるかもしれず、人も会話も見ないので、名前は測れない")
    print(
        "1ページずつ検算するので、前のページから続く寄附者の小計は、読めても「計算できない」になる"
    )
    print(f"\n違った行 {len(differences)}\n" + "\n".join(differences))


def measure_section(sources: list[PageId]) -> None:
    """続いたページを読み、前のページからの続きも使って検算する。読んだ文字は出さない。"""
    pages = {f"{number:03d}": source for number, source in enumerate(sources)}
    started = time.monotonic()
    keys = list(pages)
    results: dict[str, list[Line] | LayoutError] = {}
    for start in range(0, len(keys), _CHUNK):
        chunk = {key: pages[key] for key in keys[start : start + _CHUNK]}
        results |= read_pages(chunk, METHODS["packed"])
    carried: list[Line] | None = None
    # 離れた範囲を渡されたら、そこで前のページからの続きを切る
    jumps = {
        f"{number:03d}"
        for number, (before, after) in enumerate(pairwise(sources), start=1)
        if (before.pdf, before.page + 1) != (after.pdf, after.page)
    }
    sections: list[list[Line]] = []
    counts = dict.fromkeys(Result, 0)
    unread = [0, 0, 0]
    for key, lines in results.items():
        if key in jumps:
            carried = None
        if isinstance(lines, LayoutError):
            print(f"{_place(pages[key])}: 読めない（{lines}）")
            counts[Result.UNKNOWN] += 1
            carried = None
            continue
        page = check_donations(lines, carried)
        carried = open_rows(lines, carried)
        sections.append(lines)
        counts[page.result] += 1
        rows = [line for line in lines if line.kind is Kind.ROW]
        unread[0] += len(rows)
        unread[1] += sum(not row.date for row in rows)
        unread[2] += sum(not row.name for row in rows)
        if page.result is not Result.MATCH:
            bad = [f"{c.label}:{c.result}" for c in page.checks if c.result is not Result.MATCH]
            print(f"{_place(pages[key])}: {page.result}（{'、'.join(bad)}）")
    print(f"{len(pages)}ページ、{time.monotonic() - started:.0f}秒：{dict(counts)}")
    print(f"寄附 {unread[0]} 行、日付が読めない {unread[1]}、名前が空 {unread[2]}")
    complete = len(sections) == len(pages) and not jumps
    whole = check_section(sections).result if complete else Result.UNKNOWN
    print(
        f"全ページの小計＋その他の寄附＝合計：{whole}（区分の始めから終わりまで、続けて読んだときだけ）"
    )


def _place(page: PageId) -> str:
    return f"{page.pdf.stem} の {page.page} ページ"


def parse_range(text: str) -> list[PageId]:
    """「PDF:始め-終わり」を、ページの一覧にする。"""
    pdf, _, numbers = text.rpartition(":")
    first, _, last = numbers.partition("-")
    pages = [PageId(Path(pdf), n, Form.DONATION) for n in range(int(first), int(last) + 1)]
    if not pdf or not pages or pages[0].page < 1:
        raise ValueError(text)
    return pages


def _show(line: Line | None) -> str:
    return "無し" if line is None else f"{line.name or line.kind.value} {line.amount} {line.date}"


Fault = Callable[[list[Line]], Iterator[list[Line]]]


def _changed(lines: list[Line], changes: dict[int, int]) -> list[Line]:
    return [
        replace(line, amount=changes[i]) if i in changes else line for i, line in enumerate(lines)
    ]


def _amounts(lines: list[Line]) -> list[tuple[int, int]]:
    """小計・合計ではない、0でない金額の位置と値。"""
    return [
        (i, line.amount)
        for i, line in enumerate(lines)
        if line.kind in (Kind.ROW, Kind.ITEM) and line.amount
    ]


def one_digit(lines: list[Line]) -> Iterator[list[Line]]:
    for i, amount in _amounts(lines):
        text = str(amount)
        yield _changed(lines, {i: int(str(int(text[0]) % 9 + 1) + text[1:])})


def shifted(lines: list[Line]) -> Iterator[list[Line]]:
    for i, amount in _amounts(lines):
        yield _changed(lines, {i: amount * 10})


def lost_row(lines: list[Line]) -> Iterator[list[Line]]:
    for i, _ in _amounts(lines):
        yield lines[:i] + lines[i + 1 :]


def wrong_subtotal(lines: list[Line]) -> Iterator[list[Line]]:
    for i, line in enumerate(lines):
        if line.kind in (Kind.SUBTOTAL, Kind.PAGE_TOTAL) and line.amount:
            yield _changed(lines, {i: line.amount + 1000})


def cancelling(lines: list[Line]) -> Iterator[list[Line]]:
    amounts = _amounts(lines)
    for (i, first), (j, second) in pairwise(amounts):
        yield _changed(lines, {i: first + 1000, j: second - 1000})


def lost_row_and_total(lines: list[Line]) -> Iterator[list[Line]]:
    """1行と「この頁の小計」の両方が読めなかった。"""
    kept = [line for line in lines if line.kind is not Kind.PAGE_TOTAL]
    if len(kept) < len(lines):
        yield from lost_row(kept)


FAULTS: dict[str, Fault] = {
    "1けた違い": one_digit,
    "けたずれ（10倍）": shifted,
    "1行抜け": lost_row,
    "小計だけの誤り": wrong_subtotal,
    "打ち消し合う2つの誤り": cancelling,
    "行とこの頁の小計が両方抜けた": lost_row_and_total,
}


def measure_faults() -> None:
    every = [(page, load_lines(TRUTH / f"{page.key}.tsv")) for page in load_pages()]
    # 誤りを入れなくても「計算できない」ページを入れると、見つかった割合が高く出る
    pages = [x for x in every if check_page(x[0].source.form, x[1]).result is Result.MATCH]
    print(f"もとの検算が「合う」{len(pages)}ページで数える（全 {len(every)} ページ）\n")
    print("| 誤り | " + " | ".join(KINDS.values()) + " |\n|---|" + "---|" * len(KINDS))
    for label, fault in FAULTS.items():
        cells = []
        for kind in KINDS:
            results = [
                check_page(page.source.form, changed).result
                for page, lines in pages
                if page.kind == kind
                for changed in fault(lines)
            ]
            cells.append(_rate(sum(r is not Result.MATCH for r in results), len(results)))
        print(f"| {label} | " + " | ".join(cells) + " |")
    print("\n集計表の小計と合計の誤りは、「1けた違い」「けたずれ」の行に入っている")


def main() -> int:
    parser = argparse.ArgumentParser(description="読み取りの精度を測る")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("read").add_argument("method", choices=METHODS)
    section = commands.add_parser("section")
    section.add_argument("ranges", type=parse_range, nargs="+", metavar="PDF:始め-終わり")
    commands.add_parser("faults")
    args = parser.parse_args()
    stop_cleanly()
    if args.command == "section":
        # 長い読み取りのあとで止まらないよう、読んでよいページかと、ページがあるかを先に確かめる
        for pages in args.ranges:
            try:
                for page in pages:
                    require_readable(page.pdf, page.page, int(page.form))
                page_rotation(pages[-1].pdf, pages[-1].page)
            except (NotConfirmedError, OSError, ValueError) as error:
                parser.error(f"{pages[-1].pdf.name}: {error}")
    try:
        if args.command == "read":
            measure_reading(METHODS[args.method])
        elif args.command == "section":
            measure_section([page for pages in args.ranges for page in pages])
        else:
            measure_faults()
    except (NotConfirmedError, OcrError) as error:
        print(f"NG {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
