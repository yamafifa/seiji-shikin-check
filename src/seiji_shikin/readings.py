"""総括表（その2）と支出の総括表（その13）の読みを集め、突き合わせて、画面に出す数字にする。

python -m seiji_shikin.readings add <talk1|talk2>   会話の読みを標準入力から足す。1行に1ページ：
                                                    PDF、ページ、有効か取り消し、金額（空白で区切る）
python -m seiji_shikin.readings soft                ソフトで全部読む（照らし合わせにだけ使う）
python -m seiji_shikin.readings compare             読みの違う所を、ページと行の位置だけで出す。
                                                    どの読みの値も見せない（つられて読まないため）
python -m seiji_shikin.readings build               data/figures.tsv を作る

会話の2回の読みが同じならその値、違えば data/readings/decided.tsv（拡大した画像の3回目の読み）の値、
それも無ければ「読めない」。ソフトの読みで値を決めることはない。
人が報告書と見比べた記録（data/readings/reviews.tsv）があれば、その値を使って検算する。
"""

import argparse
import csv
import io
import sys
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from seiji_shikin import grants
from seiji_shikin.check import EXPENSE_FORMULAS, SUMMARY_FORMULAS, Result, compare
from seiji_shikin.collect import LOCAL, MANIFEST_FILE, SOURCES_FILE, load_sources
from seiji_shikin.fetch import FetchError, Store, one_writer, write_whole
from seiji_shikin.figures import (
    BUSINESS_TOTAL,
    FIGURES_FILE,
    ITEMS,
    SEEN,
    Checked,
    Figure,
    FigureError,
    Method,
    State,
    Status,
    Value,
    load_figures,
    parse_value,
    rows_in_order,
    save_figures,
)
from seiji_shikin.lines import Kind, Line
from seiji_shikin.measure import METHODS, check_page
from seiji_shikin.ocr import OcrError, stop_cleanly
from seiji_shikin.pages import LayoutError, render_table_page
from seiji_shikin.reading import Form, PageId, read_pages
from seiji_shikin.reviews import REVIEWS_FILE, Basis, Desk, Review, load_reviews
from seiji_shikin.sorting import PDFS, NotConfirmedError, load_all

FOLDER = Path("data/readings")
DECIDED_FILE = FOLDER / "decided.tsv"
TALKS = ("talk1", "talk2")
SOFT = "soft"
FORMULAS = {Form.SUMMARY: SUMMARY_FORMULAS, Form.EXPENSE: EXPENSE_FORMULAS}


class Mark(StrEnum):
    """訂正で取り消したページ（全体に×印がある）も、報告書の PDF に残っている。"""

    LIVE = "有効"
    CANCELLED = "取り消し"
    UNSEEN = "見ていない"  # ソフトは見分けない


@dataclass(frozen=True)
class Place:
    year: str
    org: str
    form: Form
    pdf: str
    page: int
    sha256: str = ""  # 今の PDF の中身の指紋

    def __str__(self) -> str:
        return f"{self.pdf} の {self.page} ページ（その{self.form}）"


@dataclass(frozen=True)
class Reading:
    """1ページの読み。values は様式の項目の順。stopped は、ソフトが読めなかったわけ。"""

    mark: Mark
    values: tuple[Value, ...] = ()
    stopped: str = ""
    sha256: str = ""  # 読んだときの PDF の中身の指紋


Readings = dict[tuple[str, int], Reading]
_COLUMNS = ("pdf", "page", "mark", "values", "stopped", "sha256")
_DECIDED_COLUMNS = ("pdf", "page", "item", "value", "sha256")
# ソフトが読めなかったわけは、この2つだけ
SHAPE = "形が分からない"
GUARDED = "守りで断られた"


def all_groups() -> list[tuple[str, str]]:
    """数字があるはずの、年と団体。"""
    return list(load_all())


def doubtful_groups() -> set[tuple[str, str]]:
    """様式の番号が分からないページのある、年と団体。事業収入（その3）が無いとは言い切れない。"""
    return {group for group, pages in load_all().items() if any(p.form is None for p in pages)}


def all_places() -> list[Place]:
    records = Store(LOCAL, MANIFEST_FILE).records
    return [
        Place(year, org, Form(str(p.form)), p.pdf, p.page, records[p.pdf].sha256)
        for (year, org), pages in load_all().items()
        for p in pages
        if p.form in (2, 3, 13)
    ]


def _rows(path: Path, columns: tuple[str, ...]) -> list[dict[str, str]]:
    """列が決めたとおりの表。書き足したメモなど、決めていない欄があれば止める。

    手で書く表なので、エラーには行の番号だけを出す。書いた文字は、名前かもしれない。
    """
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, delimiter="\t")
        rows = rows_in_order(path, reader)
    if tuple(reader.fieldnames or ()) != columns:
        raise FigureError(f"{path} の列が違う")
    for number, row in enumerate(rows, start=2):
        if None in row or None in row.values():
            raise FigureError(f"{path} の {number} 行目の欄の数が違う")
    return rows


def load_readings(name: str, folder: Path = FOLDER) -> Readings:
    path = folder / f"{name}.tsv"
    if not path.exists():
        return {}
    result: Readings = {}
    for number, row in enumerate(_rows(path, _COLUMNS), start=2):
        try:
            if row["stopped"] not in ("", SHAPE, GUARDED):
                raise ValueError
            key = row["pdf"], int(row["page"])
            values = tuple(map(parse_value, row["values"].split()))
            reading = Reading(Mark(row["mark"]), values, row["stopped"], row["sha256"])
        except ValueError:
            raise FigureError(f"{path} の {number} 行目に、決めていない言葉がある") from None
        if key in result:
            raise FigureError(f"{path} に同じページが2つある: {number} 行目")
        result[key] = reading
    return result


def save_readings(name: str, readings: Readings, folder: Path = FOLDER) -> None:
    file = io.StringIO()
    writer = csv.writer(file, delimiter="\t", lineterminator="\n")
    writer.writerow(_COLUMNS)
    for (pdf, page), r in sorted(readings.items()):
        writer.writerow([pdf, page, r.mark, " ".join(map(str, r.values)), r.stopped, r.sha256])
    folder.mkdir(parents=True, exist_ok=True)
    write_whole(folder / f"{name}.tsv", file.getvalue().encode())


def load_decided(path: Path) -> dict[tuple[str, int, str, str], Value]:
    """指紋も見出しに入れる。PDF が替わる前の読みは、使われずに残って build が知らせる。

    並びは、ファイルに書いてある順。build が行の番号を知らせるのに使う。
    """
    if not path.exists():
        return {}
    result: dict[tuple[str, int, str, str], Value] = {}
    for number, row in enumerate(_rows(path, _DECIDED_COLUMNS), start=2):
        if not any(row["item"] in items for items in ITEMS.values()):
            raise FigureError(f"{path} の {number} 行目に、決めていない項目がある")
        try:
            key = row["pdf"], int(row["page"]), row["item"], row["sha256"]
            value = parse_value(row["value"])
        except ValueError:
            raise FigureError(f"{path} の {number} 行目に、決めていない言葉がある") from None
        if key in result:
            raise FigureError(f"{path} に同じ項目が2つある: {number} 行目")
        result[key] = value
    return result


def _fits(form: Form, values: tuple[Value, ...]) -> bool:
    """金額の数が様式に合うか。事業収入の行の数は決まっていないが、行・小計・合計の3つはある。"""
    return len(values) >= 3 if form is Form.BUSINESS else len(values) == len(ITEMS[form])


def add_talk(name: str, lines: Iterable[str], places: list[Place], folder: Path = FOLDER) -> int:
    """1行でも合わなければ、1つも足さない。前に読んだページは上書きしない。

    エラーには、渡された文字を書かない。名前を貼り間違えることがあるため。
    """
    known = {(p.pdf, str(p.page)): p for p in places}
    readings = load_readings(name, folder)
    count = 0
    for at, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        cells = line.rstrip("\r\n").split("\t")
        if len(cells) != 4:
            raise FigureError(
                f"{at} 行目：PDF・ページ・有効か取り消し・金額を、タブで区切った4つの欄ではない"
            )
        pdf, page, mark, values = cells
        place = known.get((pdf, page))
        if place is None:
            raise FigureError(f"{at} 行目：読むページ（総括表・事業収入・支出の総括表）ではない")
        key = place.pdf, place.page
        if key in readings:
            raise FigureError(f"{at} 行目：もう読んである: {place}")
        try:
            amounts = tuple(map(parse_value, values.split()))
            reading = Reading(Mark(mark), amounts, sha256=place.sha256)
        except ValueError:
            raise FigureError(
                f"{at} 行目：「有効」「取り消し」か、金額の書き方が違う（コンマは付けない）"
            ) from None
        if not _fits(place.form, reading.values):
            raise FigureError(f"{at} 行目：金額の数が違う（{len(reading.values)} 個）: {place}")
        readings[key] = reading
        count += 1
    save_readings(name, readings, folder)
    return count


def read_soft(places: list[Place]) -> Readings:
    """全部のページを、どれかの結果にする。黙って飛ばさない。"""
    pages = {str(i): PageId(PDFS / p.pdf, p.page, p.form) for i, p in enumerate(places)}
    results = read_pages(pages, METHODS["packed"])
    readings: Readings = {}
    for i, place in enumerate(places):
        found = results[str(i)]
        if isinstance(found, LayoutError):
            reading = Reading(Mark.UNSEEN, (), GUARDED if _is_guard(place) else SHAPE)
        else:
            amounts = [State.UNREADABLE if x.amount is None else x.amount for x in found]
            reading = Reading(Mark.UNSEEN, tuple(amounts))
        readings[place.pdf, place.page] = replace(reading, sha256=place.sha256)
    return readings


def _is_guard(place: Place) -> bool:
    """寄附の明細かもしれないと見て、画像にする前に断ったページか。"""
    try:
        render_table_page(PDFS / place.pdf, place.page)
    except LayoutError:
        return True
    return False


def soft_result(place: Place, reading: Reading | None) -> str:
    if reading is None:
        return "読んでいない"
    if reading.stopped:
        return reading.stopped
    lines = as_lines(place.form, reading.values)
    return str(check_page(place.form, lines).result)


def as_lines(form: Form, values: tuple[Value, ...]) -> list[Line]:
    names = ITEMS[form]
    if len(names) != len(values):
        return []
    return [Line(Kind.ITEM, n, _number(v)) for n, v in zip(names, values, strict=True)]


def _number(value: Value) -> int | None:
    """式に入れる数。空欄は、何も無かったものとして 0 で足す。"""
    if value is State.BLANK:
        return 0
    return None if isinstance(value, State) else value


def differences(place: Place, first: Reading | None, second: Reading | None) -> str:
    """2つの読みの違い。値は出さず、行の位置（上から数えた番号）だけを返す。同じなら空。"""
    if first is None or second is None:
        return "読みが無い"
    if {first.sha256, second.sha256} != {place.sha256}:
        return "読んだあとに PDF が替わっている"
    if first.stopped or second.stopped:
        return "ソフトが読めない"
    fits = _fits(place.form, first.values) and _fits(place.form, second.values)
    if not fits or len(first.values) != len(second.values):
        return "行の数が違う"
    if Mark.UNSEEN not in (first.mark, second.mark) and first.mark is not second.mark:
        return "有効か取り消しかが違う"
    pairs = enumerate(zip(first.values, second.values, strict=True), start=1)
    rows = [str(row) for row, (a, b) in pairs if a != b]
    return f"違う行 {','.join(rows)}" if rows else ""


def print_comparison(places: list[Place], folder: Path = FOLDER) -> int:
    talk1, talk2, soft = (load_readings(n, folder) for n in (*TALKS, SOFT))
    count: Counter[str] = Counter()
    for place in places:
        key = place.pdf, place.page
        talks = differences(place, talk1.get(key), talk2.get(key))
        # 事業収入は、党ごとに表が違うので、ソフトでは読まない
        machine = (
            "ソフトが読めない"
            if place.form is Form.BUSINESS
            else differences(place, talk1.get(key), soft.get(key))
        )
        count["会話の2回が一致" if not talks else "会話の2回が一致しない"] += 1
        if not machine:
            count["ソフトとも一致"] += 1
        if talks:
            print(f"{place}: 会話の2回：{talks}")
        if machine and machine != "ソフトが読めない":
            print(f"{place}: 会話とソフト：{machine}")
    print(f"{len(places)} ページ：" + "、".join(f"{k} {v}" for k, v in count.items()))
    return count["会話の2回が一致しない"]


def checked_items(form: Form, values: dict[str, Value]) -> dict[str, Checked]:
    """項目ごとの、その項目が入る式の結果。1つでも合わなければ「合わない」。

    式の無い項目も、読めていなければ「計算できない」にする。
    空欄は0として足すが、足す数があるのに合計が空欄のときと、全部が空欄のときは「計算できない」。
    """
    if all(value is State.BLANK for value in values.values()):
        return dict.fromkeys(values, Checked.UNKNOWN)
    found: dict[str, set[Result]] = {name: set() for name in values}
    for whole, parts in FORMULAS[form]:
        amounts = {name: _number(values[name]) for name in (whole, *parts)}
        result = compare(whole, [amounts[p] for p in parts], amounts[whole]).result
        if values[whole] is State.BLANK and any(type(values[p]) is int for p in parts):
            result = Result.UNKNOWN
        for name in amounts:
            found[name].add(result)
    for name, results in found.items():
        if not results and _number(values[name]) is None:
            results.add(Result.UNKNOWN)
    order = (Result.MISMATCH, Result.UNKNOWN, Result.MATCH)
    return {
        name: next((Checked(str(r)) for r in order if r in results), Checked.NO_FORMULA)
        for name, results in found.items()
    }


def check_rows(first: tuple[Value, ...], second: tuple[Value, ...]) -> Checked:
    """事業収入の表。行の合計＝この頁の小計＝合計。2回の読みが違えば、確かめたことにしない。

    小計の欄が無い様式では、小計を「空欄」と書き、行の合計を合計と比べる。
    """
    *rows, page_total, total = first
    if first != second or total is State.BLANK or all(x is State.BLANK for x in rows):
        return Checked.UNKNOWN
    wholes = [total] if page_total is State.BLANK else [page_total, total]
    parts = [_number(x) for x in rows]
    results = {compare("合計", parts, _number(x)).result for x in wholes}
    order = (Result.MISMATCH, Result.UNKNOWN, Result.MATCH)
    return Checked(str(next(r for r in order if r in results)))


def build(
    places: list[Place],
    folder: Path = FOLDER,
    doubtful: Collection[tuple[str, str]] = (),
    reviews: Iterable[Review] | None = None,
) -> tuple[list[Figure], list[str]]:
    """画面に出す数字と、数字にできなかったわけの一覧。

    reviews が無ければ、保存してある記録を使う。
    """
    if reviews is None:
        reviews = load_reviews(folder / REVIEWS_FILE.name).values()
    # 政党交付金の記録は、grants.py で使う
    forms = Form.SUMMARY, Form.EXPENSE, Form.BUSINESS
    desk = Desk(reviews, {(p.pdf, p.page) for p in places}, forms)
    talk1, talk2 = (load_readings(n, folder) for n in TALKS)
    decided = load_decided(folder / DECIDED_FILE.name)
    unused = set(decided)
    figures: list[Figure] = []
    problems: list[str] = []
    live: dict[tuple[str, str, Form], list[Place]] = {}
    for place in places:
        pair = [talks.get((place.pdf, place.page)) for talks in (talk1, talk2)]
        marks = {reading.mark for reading in pair if reading}
        if None in pair or len(marks) != 1:
            problems.append(f"会話の読みがそろっていない: {place}")
            marks = {Mark.LIVE}  # 有効かもしれないので、ほかのページを使わせない
        # 取り消しのページも、差し替わったあとの中身は分からない
        if any(reading and reading.sha256 != place.sha256 for reading in pair):
            problems.append(
                f"読んだあとに PDF が替わっている（古い読みの行を消して読み直す）: {place}"
            )
            marks = {Mark.LIVE}
        if marks == {Mark.LIVE}:
            live.setdefault((place.year, place.org, place.form), []).append(place)
    for year, org in dict.fromkeys((p.year, p.org) for p in places):
        for form in forms:
            pages = live.get((year, org, form), [])
            if len(pages) > 1:
                problems.append(f"どちらか決まらない（有効なページが {len(pages)}）: {pages[0]}")
            if len(pages) != 1:
                if form is Form.SUMMARY and not pages:
                    problems.append(f"有効な総括表が無い: {year} {org}")
                if form is Form.EXPENSE and not pages:
                    zeros = _seen_without_page(desk, _without_page(figures, year, org))
                    if any(f.value is State.NO_PAGE for f in zeros):
                        problems.append(f"支出が0円でないのに、支出の総括表が無い: {year} {org}")
                    figures += zeros
                if form is Form.BUSINESS and not pages:
                    unsure = (year, org) in doubtful or any(
                        (p.year, p.org, p.form) == (year, org, form) for p in places
                    )
                    if unsure:
                        problems.append(f"事業収入のページがあるか分からない: {year} {org}")
                    empty = _without_business(figures, year, org, unsure)
                    figures += _seen_without_page(desk, empty)
                continue
            place = pages[0]
            if form is Form.BUSINESS and (year, org) in doubtful:
                problems.append(f"事業収入のページがほかにもあるか分からない: {year} {org}")
            key = place.pdf, place.page
            if key not in talk1 or key not in talk2 or talk1[key].mark is not talk2[key].mark:
                continue
            if {talk1[key].sha256, talk2[key].sha256} != {place.sha256}:
                continue
            if not all(_fits(form, talks[key].values) for talks in (talk1, talk2)):
                problems.append(f"金額の数が違う: {place}")
                continue
            reads1, reads2 = (_items(form, talks[key].values) for talks in (talk1, talk2))
            values: dict[str, Value] = {}
            methods: dict[str, Method] = {}
            before: dict[str, tuple[Value, ...]] = {}
            statuses: dict[str, Status] = {}
            for i, item in enumerate(ITEMS[form]):
                first, second = reads1[i], reads2[i]
                values[item] = first if first == second else State.UNREADABLE
                methods[item] = Method.TALK
                third = *key, item, place.sha256
                if first != second and third in decided:
                    values[item] = decided[third]
                    methods[item] = Method.THIRD_LOOK
                    unused.discard(third)
                read = values[item]
                at = place.pdf, place.page, place.sha256
                values[item], statuses[item] = desk.settle(
                    (year, org, form, item), Basis.PAGE, at, read
                )
                if statuses[item] is Status.FIXED:
                    methods[item] = Method.PERSON
                before[item] = tuple(
                    dict.fromkeys(
                        x
                        for x in (first, second, read)
                        if x != values[item] and x is not State.UNREADABLE
                    )
                )
            if form is Form.BUSINESS:
                total = values[BUSINESS_TOTAL]
                rows1, rows2 = ((*t[key].values[:-1], total) for t in (talk1, talk2))
                if rows1 != rows2:
                    problems.append(f"事業収入の行の読みが、2回で違う: {place}")
                checks = {BUSINESS_TOTAL: check_rows(rows1, rows2)}
            else:
                checks = checked_items(form, values)
            for item in ITEMS[form]:
                figures.append(
                    Figure(
                        year,
                        org,
                        form,
                        item,
                        values[item],
                        place.pdf,
                        place.page,
                        methods[item],
                        statuses[item],
                        checks[item],
                        place.sha256,
                        before[item],
                    )
                )
    known = {(p.pdf, p.page) for p in places}
    problems += [
        # 今あるページでなければ、手で書いた文字でありうるので、行の番号だけを出す
        f"使われなかった3回目の読み: {pdf} の {page} ページ（{item}）"
        if (pdf, page) in known
        else f"使われなかった3回目の読み: {DECIDED_FILE} の {number} 行目"
        for number, (pdf, page, item, sha256) in enumerate(decided, start=2)
        if (pdf, page, item, sha256) in unused
    ]
    problems += desk.problems()
    return figures, problems


def _items(form: Form, values: tuple[Value, ...]) -> tuple[Value, ...]:
    """数字として持つ項目の分。事業収入は、最後の合計だけ。"""
    return values[-1:] if form is Form.BUSINESS else values


def _seen_without_page(desk: Desk, figures: list[Figure]) -> list[Figure]:
    """ページが無いので出典を借りた数字に、人が見た印を付ける。値は変わらない。"""
    return [
        replace(f, status=desk.settle(f.key, Basis.BORROWED, (f.pdf, f.page, f.sha256), f.value)[1])
        for f in figures
    ]


def _without_business(figures: list[Figure], year: str, org: str, unsure: bool) -> list[Figure]:
    """事業収入のページが無いとき。出典は、本年の収入額のページにする。"""
    return [
        replace(
            f,
            form=Form.BUSINESS,
            item=BUSINESS_TOTAL,
            value=State.UNSURE if unsure else 0,
            method=Method.UNSURE_BUSINESS if unsure else Method.NO_BUSINESS,
            status=Status.UNCONFIRMED,
            checked=Checked.UNKNOWN if unsure else Checked.NO_FORMULA,
            previous=(),
        )
        for f in figures
        if f.key == (year, org, Form.SUMMARY, "本年の収入額")
    ]


def _without_page(figures: list[Figure], year: str, org: str) -> list[Figure]:
    """支出の総括表が無いとき。総括表の支出が0円と読めたときだけ、どの項目も0円とする。"""
    totals = [f for f in figures if f.key == (year, org, Form.SUMMARY, "支出総額")]
    if not totals:
        return []
    source = totals[0]
    zero = source.value == 0
    return [
        Figure(
            year,
            org,
            Form.EXPENSE,
            item,
            0 if zero else State.NO_PAGE,
            source.pdf,
            source.page,
            Method.ZERO_TOTAL if zero else source.method,
            Status.UNCONFIRMED,
            Checked.NO_FORMULA,
            source.sha256,
        )
        for item in ITEMS[Form.EXPENSE]
    ]


def lost_marks(figures: list[Figure], old: list[Figure]) -> list[str]:
    """前に人が見た数字のうち、値か出典が変わったもの、「未確認」に戻ったもの、無くなったもの。

    印は前の data/figures.tsv から引き継がない。引き継ぐと、記録を消しても印が戻ってしまう。
    """
    now = {f.key: f for f in figures}
    notes = []
    for f in old:
        if f.status not in SEEN:
            continue
        new = now.get(f.key)
        where = f"{f.year} {f.org} {f.item}"
        if new is None:
            notes.append(f"人が見た数字が無くなった: {where}")
        elif new.status not in SEEN:
            notes.append(f"人が見た数字が、未確認に戻った: {where}")
        elif any(getattr(new, x) != getattr(f, x) for x in ("value", "pdf", "page", "more")):
            notes.append(f"人が見た数字か出典が変わった: {where}")
    return notes


def make_figures(
    reviews: Iterable[Review] | None = None, reads: list[grants.PageRead] | None = None
) -> tuple[list[Figure], list[str], list[str]]:
    """今ある読みと記録から作った全部の数字、要確認の一覧、数字が1つも無い所。何も書かない。

    reviews と reads（政党交付金の読み）が無ければ、保存してあるものを使う。
    """
    places = all_places()
    reviews = list(load_reviews().values() if reviews is None else reviews)
    figures, problems = build(places, doubtful=doubtful_groups(), reviews=reviews)
    desk = Desk(reviews, {(p.pdf, p.page) for p in places}, (Form.INCOME,))
    paid, more = grants.grant_figures(
        figures,
        grants.income_pages(),
        grants.load_reads() if reads is None else reads,
        grants.load_grants(),
        load_sources(SOURCES_FILE),
        desk,
        grants.income_pages(None),
    )
    more += desk.problems()
    figures += paid
    found = {(f.year, f.org, f.form) for f in figures}
    missing = [
        f"{year} {org} その{form}"
        for year, org in all_groups()
        for form in ITEMS
        if (year, org, form) not in found
    ]
    return figures, problems + more, missing


def _run(args: argparse.Namespace) -> int:
    places = all_places()
    if args.command == "add":
        lines = sys.stdin.readlines()  # 打ち終わるまで、ほかの命令を待たせない
        with one_writer(LOCAL):
            count_added = add_talk(args.name, lines, places)
        print(f"{count_added} ページ足した")
        return 0
    if args.command == SOFT:
        places = [p for p in places if p.form is not Form.BUSINESS]
        soft = read_soft(places)
        with one_writer(LOCAL):
            save_readings(SOFT, soft)
        count: Counter[str] = Counter()
        for place in places:
            result = soft_result(place, soft.get((place.pdf, place.page)))
            count[result] += 1
            print(f"{result}\t{place}")
        print(f"{len(places)} ページ：" + "、".join(f"{k} {v}" for k, v in count.items()))
        same = Counter((p.year, p.org, p.form) for p in places)
        for (year, org, form), pages in same.items():
            if pages > 1:
                print(f"要確認 同じ様式が {pages} ページある: {year} {org} その{form}")
        return 0
    if args.command == "compare":
        return 1 if print_comparison(places) else 0
    with one_writer(LOCAL):
        return _build()


def _build() -> int:
    figures, problems, missing = make_figures()
    for problem in problems:
        print(f"要確認 {problem}")
    if missing:
        for where in missing:
            print(f"要確認 数字が1つも無い: {where}")
        print("抜けた団体が画面から消えないよう、前の数字を残して、書かずに止めた")
        return 1
    for note in lost_marks(figures, load_figures() if FIGURES_FILE.exists() else []):
        print(note)
    save_figures(figures)
    print(f"{len(figures)} 個の数字を書いた。要確認 {len(problems)}")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="総括表と支出の総括表の読みを集める")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add").add_argument("name", choices=TALKS)
    for name in (SOFT, "compare", "build"):
        commands.add_parser(name)
    args = parser.parse_args()
    stop_cleanly()
    try:
        return _run(args)
    except (FetchError, FigureError, NotConfirmedError, OcrError, ValueError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
