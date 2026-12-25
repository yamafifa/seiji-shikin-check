"""政党交付金：総務省が公表した党ごとの交付額と、報告書（その6）の行を比べて、画面の数字にする。

python -m seiji_shikin.grants fetch                公表額の PDF を取り、data/grants.tsv を作る
python -m seiji_shikin.grants soft                 その6を全部ソフトで読む（約9分）
python -m seiji_shikin.grants add <talk1|talk2|person>
                                                   読みを標準入力から足す。1行に1ページ：
                                                   PDF、ページ、金額（タブで区切る）

残すのは、政党交付金の行の金額とページだけ。摘要の文字は、決まった言葉のほかを残さない。
行の合計が公表額と1円まで同じときだけ、ソフトの読みを使う。違うときは「要確認」にする。
合わせるために、読みや公表額を書き換えない。
"""

import argparse
import csv
import io
import re
import sys
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from itertools import batched
from pathlib import Path

import pypdfium2 as pdfium

from seiji_shikin.collect import (
    LOCAL,
    MANIFEST_FILE,
    SOURCES_FILE,
    Sources,
    load_sources,
)
from seiji_shikin.fetch import (
    Client,
    FetchError,
    RefusedError,
    Store,
    fetch_file,
    one_writer,
    only_one,
    write_whole,
)
from seiji_shikin.figures import (
    GRANT,
    Checked,
    Figure,
    FigureError,
    Method,
    State,
    Status,
    Value,
    parse_value,
    rows_in_order,
)
from seiji_shikin.lines import Kind, Line
from seiji_shikin.measure import METHODS
from seiji_shikin.ocr import OcrError, stop_cleanly
from seiji_shikin.pages import LayoutError
from seiji_shikin.reading import Form, PageId, read_pages
from seiji_shikin.reviews import Basis, Desk, page_mark
from seiji_shikin.sorting import OTHER_INCOME, PDFS, NotConfirmedError, load_all

GRANTS_FILE = Path("data/grants.tsv")
GRANTS_MANIFEST = Path("data/grants_manifest.json")
PAID_FOLDER = "交付額"
_PAID_PATH = re.compile(r"/main_content/[0-9A-Za-z]+\.pdf")
READS_FILE = Path("data/readings/grants.tsv")

# ---- 総務省の公表額


@dataclass(frozen=True)
class Grant:
    """1つの党が1年に受け取った額。total ＝ before（既交付額）＋ december（12月の交付額）。"""

    year: str
    party: str
    before: int
    december: int
    total: int
    url: str


_AMOUNT = r"(-|\d{1,3}(?:,\d{3})+)"
_DATE = r"令和\d+年\d+月\d+日"
_ROW = re.compile(rf"\([^()]+\){_AMOUNT}{_DATE}{_AMOUNT}{_AMOUNT}")
_SUM = re.compile(rf"合計{_AMOUNT}{_AMOUNT}{_AMOUNT}")


def _yen(text: str) -> int:
    return 0 if text == "-" else int(text.replace(",", ""))


def parse_grants(year: str, text: str, parties: Iterable[str], url: str) -> list[Grant]:
    """「12月分の請求及び交付額」の表。知らない党・合わない足し算が1つでもあれば止める。

    党の額を全部足して「合計」の行と比べるので、党を1つ落としても気づける。
    令和6年分の「特定交付金」（政党でなくなった団体の分）は別の表で、ここには入れない。
    """
    plain = re.sub(r"\s", "", unicodedata.normalize("NFKC", text))
    # 4月・7月・10月の表では、年の途中までの額になる
    if f"令和{year[1:]}年分政党交付金" not in plain or "12月分の請求及び交付額" not in plain:
        raise FigureError(f"{year} の政党交付金の表ではない")
    grants = []
    names = "|".join(map(re.escape, sorted(parties, key=len, reverse=True)))
    rows = list(re.finditer(rf"({names}){_ROW.pattern}", plain))
    if not rows or len(rows) != len(_ROW.findall(plain)):
        raise FigureError(f"{year} の表に、党の一覧に無い名前がある")
    for row in rows:
        # 「新○○党」を「○○党」と読まないよう、名前のすぐ前が、見出しか前の行の金額か確かめる
        if not re.search(r"(?:交付総額|\d)$", plain[: row.start()]):
            raise FigureError(f"{year} の表に、党の一覧に無い名前がある")
        before, december, total = map(_yen, row.groups()[1:])
        if before + december != total:
            raise FigureError(f"{year} {row[1]} の既交付額と12月の額を足しても、総額にならない")
        grants.append(Grant(year, row[1], before, december, total, url))
    if len({g.party for g in grants}) != len(grants):
        raise FigureError(f"{year} の表に、同じ党が2つある")
    whole = _SUM.search(plain)
    sums = (
        sum(g.before for g in grants),
        sum(g.december for g in grants),
        sum(g.total for g in grants),
    )
    if whole is None or tuple(map(_yen, whole.groups())) != sums:
        raise FigureError(f"{year} の党ごとの額を足しても、表の合計にならない")
    return grants


def _text(pdf: Path) -> str:
    """公表額の PDF の文字。報告書の PDF は個人の名前があるので、ここでは開かない。"""
    if pdf.resolve().parent != (PDFS / PAID_FOLDER).resolve():
        raise FigureError(f"公表額の PDF ではない: {pdf}")
    document = pdfium.PdfDocument(pdf)
    try:
        return "\n".join(page.get_textpage().get_text_range() for page in document)
    finally:
        document.close()


def fetch_grants(client: Client, store: Store, sources: Sources) -> list[Grant]:
    """1年分が取れなくても、残りの年は取る。そろわなければ、表は作らずに全部の理由を知らせる。"""
    grants, failed = [], []
    for year in sources.years:
        name = f"{PAID_FOLDER}/{year.year}.pdf"
        try:
            if not _PAID_PATH.fullmatch(year.paid):
                raise FigureError(f"公表額の PDF の場所ではない: {year.paid}")
            fetch_file(client, store, name, year.paid, "")
            text = _text(store.local / "pdf" / name)
            names = set(sources.parties.values())
            grants += parse_grants(year.year, text, names, store.records[name].url)
        except RefusedError:
            raise  # 断られたら、残りの年も取りに行かない
        except (FetchError, FigureError) as error:
            failed.append(f"{year.year}: {error}")
    if failed:
        raise FigureError("公表額がそろわないので、表は前のまま。" + " ／ ".join(failed))
    return grants


_GRANT_COLUMNS = tuple(f.name for f in fields(Grant))


def save_grants(grants: list[Grant], path: Path = GRANTS_FILE) -> None:
    rows = [[getattr(g, name) for name in _GRANT_COLUMNS] for g in grants]
    write_whole(path, _tsv(_GRANT_COLUMNS, rows))


def load_grants(path: Path = GRANTS_FILE) -> dict[tuple[str, str], Grant]:
    grants: dict[tuple[str, str], Grant] = {}
    for row in _rows(path, _GRANT_COLUMNS):
        before, december, total = (int(row[name]) for name in ("before", "december", "total"))
        grant = Grant(row["year"], row["party"], before, december, total, row["url"])
        key = grant.year, grant.party
        if not re.fullmatch(rf"https://www\.soumu\.go\.jp{_PAID_PATH.pattern}", grant.url):
            raise FigureError(f"{path} に、総務省の公表額ではない URL がある: {key}")
        if key in grants or grant.before + grant.december != grant.total:
            raise FigureError(f"{path} の行がおかしい: {key}")
        grants[key] = grant
    return grants


def _tsv(columns: tuple[str, ...], rows: Iterable[Iterable[object]]) -> bytes:
    file = io.StringIO()
    writer = csv.writer(file, delimiter="\t", lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return file.getvalue().encode()


def _rows(path: Path, columns: tuple[str, ...]) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, delimiter="\t")
        rows = rows_in_order(path, reader)
    if tuple(reader.fieldnames or ()) != columns:
        raise FigureError(f"{path} の列が違う")
    if any(None in row or None in row.values() for row in rows):
        raise FigureError(f"{path} の欄の数が違う")
    return rows


# ---- 報告書（その6）の、政党交付金の行


class Reader(StrEnum):
    SOFT = "soft"
    TALK1 = "talk1"  # 金額の欄だけの画像を、会話で読む。2回とも同じときだけ使う
    TALK2 = "talk2"
    PERSON = "person"  # 人が総務省の PDF を見て、1年分の合計を入れる


# ソフトが読めなかったわけ
SHAPE = "形が分からない"
_AGAIN = f"入れ直すときは、{READS_FILE} から、その団体・年の前の行を全部消す"
_AT_ONCE = 33


@dataclass(frozen=True)
class PageRead:
    """1ページにある、政党交付金の行の金額（上から）。PERSON だけは、始めのページに1年分の合計1つ。

    PERSON の、金額の無いページは、合計に足した続きのページ。
    """

    pdf: str
    page: int
    reader: Reader
    amounts: tuple[Value, ...]
    stopped: str
    sha256: str  # 読んだときの PDF の中身の指紋


@dataclass(frozen=True)
class IncomePage:
    year: str
    org: str
    pdf: str
    page: int
    sha256: str  # 今の PDF の中身の指紋


_READ_COLUMNS = tuple(f.name for f in fields(PageRead))


def save_reads(reads: Iterable[PageRead], path: Path = READS_FILE) -> None:
    ordered = sorted(reads, key=lambda r: (r.reader, r.pdf, r.page))
    rows = [
        [r.pdf, r.page, r.reader, " ".join(map(str, r.amounts)), r.stopped, r.sha256]
        for r in ordered
    ]
    write_whole(path, _tsv(_READ_COLUMNS, rows))


def load_reads(path: Path = READS_FILE) -> list[PageRead]:
    if not path.exists():
        return []
    reads = []
    for number, row in enumerate(_rows(path, _READ_COLUMNS), start=2):
        try:
            if row["stopped"] not in ("", SHAPE):
                raise ValueError
            amounts = tuple(map(parse_value, row["amounts"].split()))
            reader, page = Reader(row["reader"]), int(row["page"])
        except ValueError:
            # 手で書いた文字は、名前かもしれないので出さない
            raise FigureError(f"{path} の {number} 行目に、決めていない言葉がある") from None
        reads.append(PageRead(row["pdf"], page, reader, amounts, row["stopped"], row["sha256"]))
    if len({(r.pdf, r.page, r.reader) for r in reads}) != len(reads):
        raise FigureError(f"{path} に同じページの読みが2つある")
    return reads


def income_pages(form: int | None = OTHER_INCOME) -> list[IncomePage]:
    """その他の収入のページ。None なら、様式の番号が分からないページ（その6かもしれない）。"""
    records = Store(LOCAL, MANIFEST_FILE).records
    return [
        IncomePage(year, org, p.pdf, p.page, records[p.pdf].sha256)
        for (year, org), pages in load_all().items()
        for p in pages
        if p.form == form
    ]


def _grant_amounts(lines: list[Line]) -> tuple[Value, ...]:
    found = [x.amount for x in lines if x.kind is Kind.ITEM and x.name == GRANT]
    return tuple(State.UNREADABLE if x is None else x for x in found)


def read_soft(pages: list[IncomePage]) -> list[PageRead]:
    """全部のページを、どれかの結果にする。黙って飛ばさない。"""
    ids = {str(i): PageId(PDFS / p.pdf, p.page, Form.INCOME) for i, p in enumerate(pages)}
    found: dict[str, list[Line] | LayoutError] = {}
    for part in batched(ids.items(), _AT_ONCE, strict=False):  # 画像を全部いちどに持たない
        found |= read_pages(dict(part), METHODS["packed"])
        print(f"{len(found)}/{len(ids)} ページ", file=sys.stderr, flush=True)
    reads = []
    for i, p in enumerate(pages):
        lines = found[str(i)]
        stopped = SHAPE if isinstance(lines, LayoutError) else ""
        amounts = () if isinstance(lines, LayoutError) else _grant_amounts(lines)
        reads.append(PageRead(p.pdf, p.page, Reader.SOFT, amounts, stopped, p.sha256))
    return reads


def add_reads(
    reader: Reader, lines: Iterable[str], pages: list[IncomePage], old: list[PageRead]
) -> list[PageRead]:
    """1行でも合わなければ、1つも足さない。前の読みは上書きしない。

    エラーには、渡された文字を書かない。名前を貼り間違えることがあるため。
    """
    known = {(p.pdf, p.page): p for p in pages}
    seen = {(r.pdf, r.page) for r in old if r.reader is reader}
    done = {(known[at].year, known[at].org) for at in seen if at in known}
    reads = []
    for at, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        cells = line.rstrip("\r\n").split("\t")
        if len(cells) != 3:
            raise FigureError(f"{at} 行目：PDF・ページ・金額を、タブで区切った3つの欄ではない")
        pdf, numbers, values = cells
        if not re.fullmatch(r"[1-9][0-9]*(,[1-9][0-9]*)*", numbers):
            raise FigureError(f"{at} 行目：ページの番号ではない（またがるときは 4,5,6 と書く）")
        keys = [(pdf, int(number)) for number in numbers.split(",")]
        if keys != sorted(set(keys)) or (len(keys) > 1 and reader is not Reader.PERSON):
            raise FigureError(f"{at} 行目：ページの書き方が違う")
        if any(key not in known for key in keys):
            raise FigureError(f"{at} 行目：その他の収入のページではない")
        if seen & set(keys):
            raise FigureError(f"{at} 行目：もう読んである。{_AGAIN}")
        try:
            amounts = tuple(map(parse_value, values.split()))
        except ValueError:
            raise FigureError(f"{at} 行目：金額は数字だけで書く（コンマは付けない）") from None
        if not amounts or (reader is Reader.PERSON and len(amounts) != 1):
            raise FigureError(f"{at} 行目：金額の数が違う")
        group = known[keys[0]].year, known[keys[0]].org
        if reader is Reader.PERSON:
            if isinstance(amounts[0], State):
                raise FigureError(f"{at} 行目：人が入れるのは金額だけ")
            if group in done:
                raise FigureError(f"{at} 行目：1年分の合計は、もう入れてある。{_AGAIN}")
        done.add(group)
        seen |= set(keys)
        for key in keys:
            reads.append(PageRead(*key, reader, amounts, "", known[key].sha256))
            amounts = ()  # 続きのページは、出典に出すためだけに残す
    return [*old, *reads]


# ---- 公表額と比べて、画面の数字にする


def _page_amounts(
    page: IncomePage, reads: dict[tuple[str, int, Reader], PageRead]
) -> tuple[tuple[Value, ...] | None, bool]:
    """1ページの交付金の行と、会話で読んだか。行があるか言えないページは None。"""

    def valid(reader: Reader) -> PageRead | None:
        read = reads.get((page.pdf, page.page, reader))
        return read if read and read.sha256 == page.sha256 and not read.stopped else None

    soft = valid(Reader.SOFT)
    if soft is None:
        return None, False  # どの行が交付金かは、ソフトしか見ていない
    talks = [t for t in (valid(Reader.TALK1), valid(Reader.TALK2)) if t]
    if not talks:
        return soft.amounts, False
    if len(talks) == 2 and talks[0].amounts == talks[1].amounts:
        # 行の数が違えば、どの行を読んだのか決まらない。ソフトが読めた行とも比べる
        pairs = list(zip(soft.amounts, talks[0].amounts, strict=False))
        if len(soft.amounts) == len(talks[0].amounts) and all(
            a == b or a is State.UNREADABLE for a, b in pairs
        ):
            return talks[0].amounts, True
    return (State.UNREADABLE,) * max(len(soft.amounts), 1), True


def _pages_to_see(
    pages: list[IncomePage], reads: dict[tuple[str, int, Reader], PageRead]
) -> list[IncomePage]:
    """交付金の行があるページと、あるか言えないページ。読めなかったページも落とさない。"""
    return [p for p in pages if _page_amounts(p, reads)[0] != ()]


def _figure(
    base: Figure,
    value: Value,
    method: Method,
    checked: Checked,
    at: list[IncomePage],
    status: Status = Status.UNCONFIRMED,
    previous: tuple[Value, ...] = (),
) -> Figure:
    """at は出典のページ。無ければ、base のページを借りる。"""
    pdf, page, sha256 = (at[0].pdf, at[0].page, at[0].sha256) if at else _place(base)
    if {p.pdf for p in at} - {pdf}:
        raise FigureError(f"政党交付金の行が、2つ以上の PDF にある: {base.year} {base.org}")
    return replace(
        base,
        form=Form.INCOME,
        item=GRANT,
        value=value,
        pdf=pdf,
        page=page,
        method=method,
        status=status,
        checked=checked,
        sha256=sha256,
        previous=previous,
        more=tuple(p.page for p in at[1:]),
    )


def grant_figure(
    base: Figure,
    pages: list[IncomePage],
    reads: dict[tuple[str, int, Reader], PageRead],
    published: Grant | None,
) -> Figure:
    """人が入れた合計を、読みに重ねる。読みと同じなら「確認済み」、違えば「直した」。

    base は、ページが無いときに出典にする、同じ団体・年の数字。
    published が無いのは、総務省の一覧に載っていない団体。
    """
    read = _read_figure(base, pages, reads, published)
    person = [
        (p, r)
        for p in pages
        if (r := reads.get((p.pdf, p.page, Reader.PERSON))) and r.sha256 == p.sha256
    ]
    totals = [x for _, read in person for x in read.amounts]
    if person and len(totals) != 1:
        raise FigureError(f"人が入れた1年分の合計が、1つではない: {base.year} {base.org}")
    if not person:
        return read
    amount = totals[0]
    # 「要確認」と、一覧に無いので0円とした数字は、報告書から読めた金額ではない
    was_read = type(read.value) is int and read.method is not Method.NOT_LISTED
    if was_read and amount == read.value:
        return replace(read, status=Status.CONFIRMED)
    if published is None and amount == 0:
        checked = Checked.NO_FORMULA  # 比べる相手が無い
    else:
        # 総務省の一覧に無いのに、報告書に交付金があるなら、食い違っている
        same = published is not None and amount == published.total
        checked = Checked.MATCH if same else Checked.MISMATCH
    status = Status.FIXED if was_read else Status.CONFIRMED
    before = (read.value,) if was_read else ()
    at = [p for p, _ in person]
    return _figure(base, amount, Method.PERSON, checked, at, status, before)


def _read_figure(
    base: Figure,
    pages: list[IncomePage],
    reads: dict[tuple[str, int, Reader], PageRead],
    published: Grant | None,
) -> Figure:
    """ソフトと会話の読みだけから作る数字。"""
    amounts = {p: _page_amounts(p, reads) for p in pages}
    with_rows = [p for p, (values, _) in amounts.items() if values]
    to_see = _pages_to_see(pages, reads) or pages
    if published is None and not with_rows:
        return _figure(base, 0, Method.NOT_LISTED, Checked.NO_FORMULA, [])
    values = [x for found, _ in amounts.values() for x in found or ()]
    numbers = [x for x in values if not isinstance(x, State)]
    talked = [by_talk for found, by_talk in amounts.values() if found]
    whole = values and len(numbers) == len(values) and len({p.pdf for p in with_rows}) == 1
    if published and whole and sum(numbers) == published.total:
        method = Method.TALK if any(talked) else Method.SOFT_GRANT
        return _figure(base, sum(numbers), method, Checked.MATCH, with_rows)
    # 会話の読みでも、違えば数字にしない。訂正で取り消したページも足しているかもしれず、
    # それを見分けられるのは、元のページの全部を見た人だけ
    # 出典の PDF は1つだけ。2つに分かれていれば、行のあるほうにする
    pdf = (with_rows or to_see)[0].pdf
    first = [p for p in to_see if p.pdf == pdf]
    return _figure(base, State.TO_CHECK, Method.SOFT_GRANT, Checked.UNKNOWN, first)


def _place(base: Figure) -> tuple[str, int, str]:
    return base.pdf, base.page, base.sha256


def grant_figures(
    figures: list[Figure],
    pages: list[IncomePage],
    reads: list[PageRead],
    grants: dict[tuple[str, str], Grant],
    sources: Sources,
    desk: Desk | None = None,
    unnumbered: Iterable[IncomePage] = (),
) -> tuple[list[Figure], list[str]]:
    """団体・年ごとに1つの数字と、要確認の一覧。本年の収入額のある団体・年だけを作る。

    desk は、一覧に無いので0円とした数字を、人が確かめた記録。人が入れた合計があれば、そちらを使う。
    unnumbered は、様式の番号が分からないページ。
    """
    by_key = {(r.pdf, r.page, r.reader): r for r in reads}
    current = {(p.pdf, p.page): p.sha256 for p in pages}
    problems = [
        # 今ある PDF のページでなければ、手で書いた文字でありうるので、行の番号だけを出す
        f"政党交付金の読みが、今のページと合わない: {r.pdf} の {r.page} ページ（{r.reader}）"
        if (r.pdf, r.page) in current
        else f"政党交付金の読みが、今のページと合わない: {READS_FILE} の {number} 行目"
        for number, r in enumerate(reads, start=2)
        if current.get((r.pdf, r.page)) != r.sha256
    ]
    found = []
    for base in figures:
        if (base.form, base.item) != (Form.SUMMARY, "本年の収入額"):
            continue
        if base.year not in {year for year, _ in grants}:
            raise FigureError(f"政党交付金の公表額が無い年: {base.year}")
        # 政治資金団体は、政党ではないので、交付を受けない
        party = sources.parties.get(base.org, "")
        mine = [p for p in pages if (p.year, p.org) == (base.year, base.org)]
        figure = grant_figure(base, mine, by_key, grants.get((base.year, party)))
        if desk and figure.method is Method.NOT_LISTED:
            unsure = [
                page_mark(p.pdf, p.page, p.sha256)
                for p in mine
                if _page_amounts(p, by_key)[0] is None
            ]
            unsure += [
                page_mark(p.pdf, p.page, p.sha256)
                for p in unnumbered
                if (p.year, p.org) == (base.year, base.org)
            ]
            at = _place(figure)
            _, status = desk.settle(figure.key, Basis.BORROWED, at, figure.value, unsure)
            figure = replace(figure, status=status)
        found.append(figure)
        if figure.checked in (Checked.UNKNOWN, Checked.MISMATCH):
            places = "・".join(map(str, (figure.page, *figure.more)))
            what = "公表額と違う" if figure.checked is Checked.MISMATCH else "決まらない"
            also = "".join(
                f"、{p.pdf} の {p.page} ページ"
                for p in _pages_to_see(mine, by_key)
                if p.pdf != figure.pdf
            )
            problems.append(f"政党交付金が{what}: {figure.pdf} の {places} ページ{also}")
    return found, problems


@dataclass(frozen=True)
class GrantView:
    """1つの団体・年の政党交付金を、人が確かめるときに見るもの。"""

    read: Figure  # 人の値を重ねる前の数字
    published: Grant | None
    pages: tuple[IncomePage, ...]  # その団体・年の、その他の収入のページ全部
    unclear: tuple[IncomePage, ...]  # 交付金の行があるか、ソフトでは言えないページ
    with_rows: tuple[IncomePage, ...]
    unnumbered: tuple[IncomePage, ...] = ()  # 様式の番号が分からないページ


def grant_views(
    figures: list[Figure],
    pages: list[IncomePage],
    reads: list[PageRead],
    grants: dict[tuple[str, str], Grant],
    sources: Sources,
    unnumbered: Iterable[IncomePage] = (),
) -> dict[tuple[str, str], GrantView]:
    """年と団体から、画面で見るもの。引数は grant_figures と同じ。"""
    by_key = {(r.pdf, r.page, r.reader): r for r in reads}
    views = {}
    for base in figures:
        if (base.form, base.item) != (Form.SUMMARY, "本年の収入額"):
            continue
        published = grants.get((base.year, sources.parties.get(base.org, "")))
        mine = [p for p in pages if (p.year, p.org) == (base.year, base.org)]
        amounts = {p: _page_amounts(p, by_key)[0] for p in mine}
        views[base.year, base.org] = GrantView(
            _read_figure(base, mine, by_key, published),
            published,
            tuple(mine),
            tuple(p for p, values in amounts.items() if values is None),
            tuple(p for p, values in amounts.items() if values),
            tuple(p for p in unnumbered if (p.year, p.org) == (base.year, base.org)),
        )
    return views


def without_person(reads: Iterable[PageRead], year: str, org: str) -> list[PageRead]:
    """その団体・年に人が入れた合計を除いた読み。"""
    mine = f"{year}/{org}/"
    return [r for r in reads if r.reader is not Reader.PERSON or not r.pdf.startswith(mine)]


def _run(args: argparse.Namespace) -> None:
    if args.command == "fetch":
        with only_one(LOCAL):
            store = Store(LOCAL, GRANTS_MANIFEST)
            grants = fetch_grants(Client(), store, load_sources(SOURCES_FILE))
        with one_writer(LOCAL):
            save_grants(grants)
        print(f"{len(grants)} 党・年の公表額を書いた")
        return
    pages = income_pages()
    if args.command == "add":
        lines = sys.stdin.readlines()  # 打ち終わるまで、ほかの命令を待たせない
        with one_writer(LOCAL):
            old = load_reads()
            new = add_reads(Reader(args.name), lines, pages, old)
            save_reads(new)
        print(f"{len(new) - len(old)} ページ足した")
    else:
        soft = read_soft(pages)
        # 読んでいる間に足された読みを消さないよう、保存の前に読み直す
        with one_writer(LOCAL):
            save_reads([r for r in load_reads() if r.reader is not Reader.SOFT] + soft)
        print(
            f"{len(soft)} ページ：交付金の行がある {sum(bool(r.amounts) for r in soft)}、"
            f"形が分からない {sum(bool(r.stopped) for r in soft)}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="政党交付金の公表額と、報告書の行を集める")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fetch")
    commands.add_parser("soft")
    commands.add_parser("add").add_argument("name", choices=[r for r in Reader if r != Reader.SOFT])
    args = parser.parse_args()
    stop_cleanly()
    try:
        _run(args)
    except (FetchError, FigureError, NotConfirmedError, OcrError, OSError, ValueError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
