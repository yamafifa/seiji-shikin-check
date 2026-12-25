"""3年分の報告書を全部集めて、そろっているかを1枚の表で見る。

    python -m seiji_shikin.collect list     取るファイルの一覧を作る（PDF は取らない）
    python -m seiji_shikin.collect fetch    一覧にある PDF を取る。手元にあるものは取らない
    python -m seiji_shikin.collect status   年と団体ごとに、そろっているかを表で出す（つながない）
    python -m seiji_shikin.collect watch    出し直しと、一覧の変わったところを知らせる

一覧は data/files.json、取った記録は data/manifest.json、出し直しを見た記録は data/watch.json。
党の名前と、どのページから集めるかは data/sources.toml にだけ書く。

見つけられないもの：URL も名前も同じまま、中身だけが替わった PDF。一度見た追加分・解散分のページに、
あとから足された団体。
"""

import argparse
import hashlib
import json
import re
import sys
import time
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from seiji_shikin.fetch import (
    REPORTS,
    Client,
    FetchError,
    LinkParser,
    NetworkError,
    NotFoundError,
    RefusedError,
    Store,
    check_contents,
    fetch_file,
    is_pdf,
    join,
    only_one,
    parse_links,
    public_name,
    write_whole,
)

INDEX = "/senkyo/seiji_s/seijishikin/index.html"
HEADQUARTERS = "政党本部"
FUND = "政治資金団体"
GRANT_SUMMARY = "総括文書(本部及び支部分)"
REPORT = "収支報告書"
GRANT = "使途等報告書"
UNKNOWN = "不明"
ALL = "全部"

SOURCES_FILE = Path("data/sources.toml")
FILES_FILE = Path("data/files.json")
MANIFEST_FILE = Path("data/manifest.json")
WATCH_FILE = Path("data/watch.json")
LOCAL = Path("local")

# 続けてこの数だけつながらなかったら、サイト全体の不調とみて止める
MAX_FAILURES = 5

# 追加分・解散分のページの区分のうち、対象の団体が入らないもの。
# ここに無い区分は、政党本部や政治資金団体かもしれないので、全部知らせる
OTHER_SECTIONS = {
    "政党の支部",
    "資金管理団体",
    "資金管理団体(国会議員関係政治団体を除く。)",
    "国会議員関係政治団体(政党の支部を除く。)",
    "その他の政治団体",
}


def normal(text: str) -> str:
    """全角・半角と空白の違いをなくし、画面の表示を変える文字を除く。"""
    joined = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    return "".join(char for char in joined if char.isprintable())


# ---- どこから集めるか


@dataclass(frozen=True)
class Year:
    year: str
    reports: str
    grants: str
    headquarters: int
    funds: int
    report_files: int
    grant_files: int
    paid: str = ""  # 政党交付金の、党ごとの1年分の交付額の PDF


@dataclass(frozen=True)
class Sources:
    years: list[Year]
    parties: dict[str, str]
    funds: dict[str, str]
    former: set[str]


def load_sources(path: Path) -> Sources:
    raw = tomllib.loads(path.read_text("utf-8"))
    parties: dict[str, str] = {}
    former: set[str] = set()
    for party in raw["party"]:
        for name in party["names"]:
            if normal(name) in parties:
                raise FetchError(f"{path} に同じ名前が2回ある: {name}")
            parties[normal(name)] = party["name"]
        former.update(normal(name) for name in party.get("former", []))
    funds = {normal(fund["name"]): fund["party"] for fund in raw["fund"]}
    if unknown := set(funds.values()) - set(parties.values()) - {UNKNOWN}:
        raise FetchError(
            f"{path} の政治資金団体の党が、党の一覧に無い: {'、'.join(sorted(unknown))}"
        )
    return Sources([Year(**year) for year in raw["year"]], parties, funds, former)


# ---- 総務省のページを読む


@dataclass
class _Cell:
    header: bool
    text: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)


class _TableParser(HTMLParser):
    """表を、行とます目にする。表の中の表は、別の表として数える。"""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[_Cell]]] = []
        self._open: list[list[list[_Cell]]] = []
        self._href: str | None = None
        self._text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            table: list[list[_Cell]] = []
            self.tables.append(table)
            self._open.append(table)
        elif tag == "tr" and self._open:
            self._open[-1].append([])
        elif tag in ("th", "td") and self._open and self._open[-1]:
            self._open[-1][-1].append(_Cell(tag == "th"))
        elif tag == "a":
            self._href, self._text = dict(attrs).get("href"), ""

    def handle_data(self, data: str) -> None:
        self._text += data
        if self._open and self._open[-1] and self._open[-1][-1]:
            self._open[-1][-1][-1].text += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._open:
            self._open.pop()
        elif tag == "a" and self._href is not None:
            if self._open and self._open[-1] and self._open[-1][-1]:
                self._open[-1][-1][-1].links.append((self._href, normal(self._text)))
            self._href = None


def _decode(page: bytes) -> str:
    return page.decode("cp932", errors="replace")


def parse_columns(page: bytes) -> dict[str, list[tuple[str, str]]]:
    """見出しに「政党本部」のある表から、見出しごとのリンク（URL と名前）を取り出す。"""
    parser = _TableParser()
    parser.feed(_decode(page))
    parser.close()
    found = [
        table
        for table in parser.tables
        if table and any(cell.header and normal(cell.text) == HEADQUARTERS for cell in table[0])
    ]
    if len(found) != 1:
        raise FetchError(f"「{HEADQUARTERS}」の表が {len(found)} 個ある（1個のはず）")
    header, *rows = found[0]
    columns: dict[str, list[tuple[str, str]]] = {normal(cell.text): [] for cell in header}
    if len(columns) != len(header) or any(len(row) != len(header) for row in rows):
        raise FetchError(f"「{HEADQUARTERS}」の表の形が、知っている形と違う")
    for row in rows:
        for title, cell in zip(columns, row, strict=True):
            columns[title].extend(cell.links)
    return columns


def _column(columns: dict[str, list[tuple[str, str]]], title: str) -> list[tuple[str, str]]:
    links = columns.get(title)
    if not links:
        raise FetchError(f"「{title}」の欄が無いか、空になっている")
    names = [name for _, name in links]
    if len(set(names)) < len(names):
        raise FetchError(f"「{title}」の欄に、同じ名前が2つ以上ある")
    return links


# ---- 取るファイルの一覧


@dataclass(frozen=True)
class File:
    name: str
    url: str
    contents: str


@dataclass(frozen=True)
class Listing:
    """1つの団体の、1種類の報告書。"""

    kind: str
    role: str
    org: str
    files: list[File]


def party_of(sources: Sources, role: str, org: str) -> str:
    table = sources.parties if role == HEADQUARTERS else sources.funds
    if org not in table:
        raise FetchError(
            f"{SOURCES_FILE} に無い名前が出た。どの党のものか確かめて足す: {public_name(org)}"
        )
    return table[org]


def _report_files(client: Client, year: Year, org: str, page: str) -> list[File]:
    links = parse_links(client.get(page))
    if not links:
        raise FetchError(f"{year.year} {org} のページに PDF のリンクが無い")
    if wrong := {link.org for link in links if normal(link.org) != org}:
        names = "、".join(sorted(public_name(name) for name in wrong))
        raise FetchError(f"{year.year} {org} のページに、ほかの名前がある: {names}")
    total = links[0].total
    if (
        len(links) != total
        or any(link.total != total for link in links)
        or {link.part for link in links} != set(range(1, total + 1))
    ):
        raise FetchError(f"{year.year} {org} の PDF が 1〜{total} の全部そろっていない")
    return [
        File(
            f"{year.year}/{org}/{REPORT}_{link.part:02d}-{total:02d}.pdf",
            join(join(client.origin, page), link.href),
            link.contents,
        )
        for link in sorted(links, key=lambda link: link.part)
    ]


def _grant_files(
    client: Client, year: Year, org: str, page: str, summary: str | None
) -> list[File]:
    """使途等報告書。リンクに番号が無いので、総務省のページの順に番号を付ける。"""
    if summary is None:
        raise FetchError(f"{year.year} {org} の{GRANT}の総括文書が無い")
    parser = LinkParser()
    parser.feed(_decode(client.get(page)))
    parser.close()
    links = [(h, normal(t)) for h, t in parser.links if is_pdf(h)]
    if not links:
        raise FetchError(f"{year.year} {org} の{GRANT}のページに PDF のリンクが無い")
    files: list[File] = []
    for number, (href, text) in enumerate(links, 1):
        if not (text.startswith(f"{org}(") and text.endswith(")")):
            raise FetchError(
                f"{year.year} {org} の{GRANT}のページに、ほかの形の名前がある: {number} 番目"
            )
        files.append(
            File(
                f"{year.year}/{org}/{GRANT}_{number:02d}-{len(links):02d}.pdf",
                join(join(client.origin, page), href),
                text[len(org) + 1 : -1],
            )
        )
    files.append(File(f"{year.year}/{org}/{GRANT}_総括文書.pdf", summary, GRANT_SUMMARY))
    return files


def read_year(
    client: Client, sources: Sources, year: Year
) -> tuple[list[Listing], dict[tuple[str, str], str]]:
    """1年分のページを読む。読めなかった団体は（種類・名前）と理由を返し、ほかの団体は読む。"""
    listings: list[Listing] = []
    unread: dict[tuple[str, str], str] = {}

    def add(kind: str, role: str, org: str, read: Callable[[], list[File]]) -> None:
        try:
            party_of(sources, role, org)
            files = read()
            for file in files:
                check_contents(file.contents, file.name)
        except (RefusedError, NetworkError):
            raise
        except FetchError as error:
            unread[kind, org] = str(error)
        else:
            listings.append(Listing(kind, role, org, files))

    def columns_of(kind: str, base: str) -> dict[str, list[tuple[str, str]]] | None:
        try:
            return parse_columns(client.get(base))
        except NotFoundError as error:
            # 使途等報告書のほうが約2か月早く公表され、早く消える。もう1つは読み続ける
            unread[kind, ALL] = (
                f"{kind}のページが無い（公表から3年で消える）。手元の分は残す: {error}"
            )
            return None

    base = f"{REPORTS}/{year.reports}/"
    columns = columns_of(REPORT, base)
    for role in (HEADQUARTERS, FUND):
        for href, org in _column(columns, role) if columns else []:
            add(REPORT, role, org, partial(_report_files, client, year, org, join(base, href)))

    base = f"{REPORTS}/{year.grants}/"
    columns = columns_of(GRANT, base)
    summaries = {o: href for href, o in _column(columns, GRANT_SUMMARY)} if columns else {}
    for href, org in _column(columns, HEADQUARTERS) if columns else []:
        summary = summaries.pop(org, None)
        url = None if summary is None else join(join(client.origin, base), summary)
        add(
            GRANT,
            HEADQUARTERS,
            org,
            partial(_grant_files, client, year, org, join(base, href), url),
        )
    for org in summaries:
        name = public_name(org)
        unread[GRANT, org] = f"{year.year} の総括文書だけに名前がある: {name}"
    _check_unique(year.year, listings)
    return listings, unread


def list_year(client: Client, sources: Sources, year: Year) -> list[Listing]:
    """1年分の、取るファイルの一覧を作る。PDF は取らない。数は count_problems で確かめる。"""
    listings, unread = read_year(client, sources, year)
    if unread:
        raise FetchError("／".join(unread.values()))
    return listings


def _check_unique(year: str, listings: list[Listing]) -> None:
    files = [file for listing in listings for file in listing.files]
    for what, values in (("URL", [f.url for f in files]), ("名前", [f.name for f in files])):
        if twice := [value for value, count in Counter(values).items() if count > 1]:
            raise FetchError(f"{year} の一覧に、同じ{what}が2つ以上ある: {twice[0]}")


def count_problems(year: Year, listings: list[Listing]) -> list[str]:
    """団体と PDF の数が、手で数えた数と違うところ。"""

    def files(kind: str) -> int:
        return sum(len(listing.files) for listing in listings if listing.kind == kind)

    def orgs(role: str) -> int:
        return sum(listing.kind == REPORT and listing.role == role for listing in listings)

    counts = (
        (f"{REPORT}の{HEADQUARTERS}", year.headquarters, orgs(HEADQUARTERS)),
        (f"{REPORT}の{FUND}", year.funds, orgs(FUND)),
        (f"{REPORT}の PDF", year.report_files, files(REPORT)),
        (f"{GRANT}の PDF", year.grant_files, files(GRANT)),
    )
    return [
        f"{what} の数が {SOURCES_FILE} と違う: {expected} のはずが {actual}"
        for what, expected, actual in counts
        if expected != actual
    ]


def load_files(path: Path) -> dict[str, list[Listing]]:
    if not path.exists():
        return {}
    raw: dict[str, list[dict[str, Any]]] = json.loads(path.read_text("utf-8"))
    return {
        year: [Listing(**{**item, "files": [File(**f) for f in item["files"]]}) for item in items]
        for year, items in raw.items()
    }


def save_json(path: Path, content: object) -> None:
    write_whole(path, (json.dumps(content, ensure_ascii=False, indent=2) + "\n").encode())


def save_files(path: Path, years: dict[str, list[Listing]]) -> None:
    save_json(path, {year: [asdict(item) for item in items] for year, items in years.items()})


def differences(old: list[Listing], new: list[Listing]) -> list[str]:
    """前に作った一覧と、今の総務省のページの違い。"""
    before = {file.name: file for listing in old for file in listing.files}
    after = {file.name: file for listing in new for file in listing.files}
    found = [f"ページから無くなった: {name}" for name in before.keys() - after.keys()]
    found += [f"ページに増えた: {name} {after[name].url}" for name in after.keys() - before.keys()]
    for name in before.keys() & after.keys():
        if before[name].url != after[name].url:
            found.append(f"URL が変わった（差し替えかもしれない）: {name} {after[name].url}")
        elif before[name].contents != after[name].contents:
            found.append(f"中身の説明が変わった: {name}")
    return sorted(found)


# ---- 命令


class _Failures:
    """1つの失敗では止めずに次へ進む。断られたときと、続けてつながらないときだけ止める。

    総務省から消えたものや、記録との違いは、サイトの不調ではないので、いくつあっても次へ進む。
    """

    def __init__(self) -> None:
        self.count = 0
        self._in_a_row = 0

    def add(self, error: FetchError) -> None:
        self.count += 1
        if isinstance(error, RefusedError):
            raise error
        if isinstance(error, NetworkError):
            self._in_a_row += 1
        elif isinstance(error, NotFoundError):  # サイトは返事をしている
            self.reset()
        if self._in_a_row >= MAX_FAILURES:
            raise FetchError(f"続けて {MAX_FAILURES} 件つながらないので止めた: {error}") from error

    def reset(self) -> None:
        self._in_a_row = 0


def make_list(client: Client, sources: Sources) -> int:
    """取るファイルの一覧を作る。前に作った年は書き換えず、違いだけを出す。"""
    years = load_files(FILES_FILE)
    failures = _Failures()
    told = 0
    for year in sources.years:
        try:
            listings = list_year(client, sources, year)
        except FetchError as error:
            print(f"要確認 {year.year}: {error}", flush=True)
            failures.add(error)
            continue
        failures.reset()
        lines = count_problems(year, listings)
        if year.year in years:
            lines += differences(years[year.year], listings)
        elif not lines:
            years[year.year] = listings
            save_files(FILES_FILE, years)
        for line in lines:
            told += 1
            print(f"要確認 {year.year}: {line}", flush=True)
        if not lines:
            print(
                f"{year.year}: {HEADQUARTERS} {year.headquarters}・{FUND} {year.funds}、"
                f"{REPORT} {year.report_files}・{GRANT} {year.grant_files} ファイル",
                flush=True,
            )
    return 1 if told or failures.count else 0


def fetch_all(client: Client, store: Store, years: dict[str, list[Listing]]) -> int:
    """一覧にある PDF を全部取る。先に消える古い年から取り、取れないものは飛ばして知らせる。"""
    if not years:
        raise FetchError(f"{FILES_FILE} が無い。先に list を動かす")
    start = time.monotonic()
    total = 0
    failures = _Failures()
    for year in sorted(years, key=lambda name: int(name.removeprefix("R"))):
        for listing in years[year]:
            new = 0
            for file in listing.files:
                try:
                    if fetch_file(client, store, file.name, file.url, file.contents):
                        new += 1
                        failures.reset()
                except FetchError as error:
                    print(f"要確認 {year}: {error}", flush=True)
                    failures.add(error)
            total += new
            print(f"{year} {listing.org} {listing.kind}: 新しく取った {new} 件", flush=True)
    seconds = time.monotonic() - start
    print(f"新しく取った {total} 件、取れなかった {failures.count} 件（{seconds:.0f}秒）")
    return 1 if failures.count else 0


def _state(store: Store, file: File) -> str:
    path = store.local / "pdf" / file.name
    record = store.records.get(file.name)
    if record is None or not path.is_file():
        return "無い"
    if record.url != file.url or path.stat().st_size != record.size:
        return "違う"
    with path.open("rb") as stream:
        same = hashlib.file_digest(stream, "sha256").hexdigest() == record.sha256
    return "ある" if same else "違う"


def pad(text: str, width: int) -> str:
    wide = sum(unicodedata.east_asian_width(char) in "WFA" for char in text)
    return text + " " * (width - len(text) - wide)


def status(store: Store, sources: Sources, years: dict[str, list[Listing]]) -> int:
    """年と団体ごとの表を出す。全部そろっていれば 0。"""
    widths = (4, 26, 24, 12, 8, 12, 8, 8)
    titles = ("年", "団体", "党", REPORT, "ページ", GRANT, "ページ", "MB")
    print("  ".join(pad(t, w) for t, w in zip(titles, widths, strict=True)) + "  元の PDF")
    complete = True
    pdfs = pages = size = 0
    for year in sources.years:
        rows: dict[tuple[str, str], dict[str, Listing]] = {}
        for listing in years.get(year.year, []):
            # 本部は、2つの報告書で名前の書き方が違うことがあるので、党でまとめる
            party = party_of(sources, listing.role, listing.org)
            key = party if listing.role == HEADQUARTERS else listing.org
            kinds = rows.setdefault((listing.role, key), {})
            if listing.kind in kinds:
                raise FetchError(f"{year.year} {key} の{listing.kind}が2つある")
            kinds[listing.kind] = listing
        if not rows:
            complete = False
            print(f"{pad(year.year, 4)}  一覧がまだ無い")
        elif lines := count_problems(year, years[year.year]):
            # 一覧から欠けた団体やファイルは下の表に出ないので、ここで知らせる
            complete = False
            for line in lines:
                print(f"{pad(year.year, 4)}  一覧が欠けているかもしれない：{line}")
        for kinds in rows.values():
            first = next(iter(kinds.values()))
            party = party_of(sources, first.role, first.org)
            cells: list[str] = []
            bad: Counter[str] = Counter()
            row_size = 0
            for kind in (REPORT, GRANT):
                files = kinds[kind].files if kind in kinds else []
                states = [_state(store, file) for file in files]
                bad.update(state for state in states if state != "ある")
                good = [
                    store.records[f.name]
                    for f, state in zip(files, states, strict=True)
                    if state == "ある"
                ]
                kind_pages = sum(record.pages for record in good)
                cells += (
                    [f"{len(good)}/{len(files)}", str(kind_pages)] if files else ["一覧に無し", "-"]
                )
                pdfs, pages = pdfs + len(good), pages + kind_pages
                row_size += sum(record.size for record in good)
            size += row_size
            complete = complete and not bad
            result = "、".join(
                f"{word} {bad[state]}"
                for state, word in (("無い", "足りない"), ("違う", "記録と違う"))
                if bad[state]
            )
            values = (year.year, first.org, party, *cells, f"{row_size / 1e6:.1f}")
            line = "  ".join(pad(v, w) for v, w in zip(values, widths, strict=True))
            print(f"{line}  {result or 'そろっている'}")
    print(f"合計 {pdfs} ファイル、{pages} ページ、{size / 1e6:.0f}MB")
    return 0 if complete else 1


# ---- 出し直しを知らせる


class UnreadablePageError(FetchError):
    """追加分・解散分のページの形が、知っている形と違う。"""


@dataclass(frozen=True)
class Notice:
    page: str
    year: str
    section: str
    name: str
    url: str
    reason: str


class _AmendmentParser(HTMLParser):
    """追加分・解散分のページから、年・区分・名前・URL を取り出す。"""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[tuple[str, str, str, str]] = []
        self.others: list[tuple[str, str, str, str]] = []
        self._year = self._section = self._text = ""
        self._href: str | None = None
        self._in_year = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("span", "strong", "a"):
            self._text = ""
        if tag == "span":
            self._in_year = dict(attrs).get("class") == "list-item"
        elif tag == "a":
            self._href = dict(attrs).get("href")

    def handle_data(self, data: str) -> None:
        self._text += data

    def handle_endtag(self, tag: str) -> None:
        text = normal(self._text)
        if tag == "span" and self._in_year:
            # 年が変わったら、区分は次の見出しまで「分からない」に戻す
            self._year, self._section, self._in_year = text, "", False
        elif tag == "strong":
            self._section = text.strip("[]")
        elif tag == "a" and self._href is not None:
            item = (self._year, self._section, text, self._href)
            if is_pdf(self._href):
                self.items.append(item)
            elif self._year:  # 一覧が始まってからの、PDF ではないリンク
                self.others.append(item)
            self._href = None


def _core(name: str) -> str:
    """「本部」などの、書いたり書かなかったりする言葉を除いた名前。"""
    return re.sub(r"^(一般|公益)(財団|社団)法人|(本部|中央本部|中央委員会)$", "", name)


def find_notices(sources: Sources, page: str, content: bytes) -> list[Notice]:
    """対象の団体かもしれないものだけを返す。かっこの中（人の名前がある）は残さない。"""
    parser = _AmendmentParser()
    parser.feed(_decode(content))
    parser.close()
    current = sources.parties.keys() | sources.funds.keys()
    similar = {_core(name) for name in current | sources.former}
    notices: list[Notice] = []
    for year, section, text, href in [*parser.items, *parser.others]:
        name = public_name(text)
        if text in current or (section and section not in OTHER_SECTIONS):
            reason = "出し直しかもしれない"
        elif _core(name) in similar:
            reason = "似た名前"
        elif not section and is_pdf(href):
            reason = "出し直しかもしれない"
        else:
            continue
        notices.append(Notice(page, year, public_name(section), name, href, reason))
    if not parser.items and not notices:
        raise UnreadablePageError(f"PDF のリンクが無い: {page}")
    return notices


def watch_amendments(client: Client, sources: Sources, path: Path) -> Iterator[Notice]:
    """まだ見ていない公表のページだけを取り、対象の団体が出ていれば知らせる。

    見たページは1つずつ記録する。知らせを渡してから記録するので、途中で止まっても知らせは消えない。
    """
    raw: dict[str, Any] = json.loads(path.read_text("utf-8")) if path.exists() else {}
    seen: list[str] = raw.get("pages", [])
    notices = [Notice(**item) for item in raw.get("notices", [])]
    parser = LinkParser()
    parser.feed(_decode(client.get(INDEX)))
    parser.close()
    links: dict[str, None] = {}
    for href, _ in parser.links:
        with suppress(FetchError):  # 報告書と関係の無い、形のおかしいリンク
            path_of = urlsplit(join(INDEX, href)).path
            if path_of.startswith(f"{REPORTS}/S"):
                links[path_of] = None
    if not links:
        raise FetchError("公表の目次に、報告書のページが1つも無い")
    known = {f"{REPORTS}/{p}/" for year in sources.years for p in (year.reports, year.grants)}
    oldest = min(re.sub(r"\D", "", p)[:8] for y in sources.years for p in (y.reports, y.grants))
    failures = _Failures()
    for page in links:
        if page in seen or page in known:
            continue
        short = page.removeprefix(f"{REPORTS}/")
        if re.fullmatch(r"S[AD]\d{8}\.html", short):
            try:
                found = [
                    replace(n, url=join(join(client.origin, page), n.url))
                    for n in find_notices(sources, short, client.get(page))
                ]
            except FetchError as error:
                # 見たことにしないので、次に動かしたときにまた見る
                yield Notice(short, "", "", "", join(client.origin, page), "読めなかったページ")
                failures.add(error)
                continue
            failures.reset()
        elif "/KSS-" in short or re.sub(r"\D", "", short)[:8] < oldest:
            found = []  # 解散した支部の使途等報告書と、集める年より前の公表は、対象の外
        else:
            found = [Notice(short, "", "", "", join(client.origin, page), "新しい公表のページ")]
        yield from found
        notices += found
        seen.append(page)
        save_json(path, {"pages": seen, "notices": [asdict(n) for n in notices]})


def watch(client: Client, sources: Sources) -> int:
    count = 0

    def tell(line: str) -> None:
        nonlocal count
        count += 1
        print(f"要確認 {line}", flush=True)

    try:
        for n in watch_amendments(client, sources, WATCH_FILE):
            tell(" ".join(filter(None, (n.reason, n.page, n.year, n.section, n.name, n.url))))
    except RefusedError:
        raise
    except FetchError as error:
        tell(f"追加分・解散分を最後まで見ていない: {error}")

    years = load_files(FILES_FILE)
    for year in sources.years:
        try:
            listings, unread = read_year(client, sources, year)
        except RefusedError:
            raise
        except FetchError as error:
            tell(f"{year.year}: この年の変わったところを見ていない: {error}")
            continue
        for reason in unread.values():
            tell(f"{year.year}: 読めなかったところがある: {reason}")
        # 読めなかった団体は、無くなったのではないので比べない
        old = [
            x
            for x in years.get(year.year, [])
            if (x.kind, x.org) not in unread and (x.kind, ALL) not in unread
        ]
        lines = differences(old, listings)
        if not unread:
            lines += count_problems(year, listings)
        for line in lines:
            tell(f"{year.year}: {line}")
    print(f"新しい知らせ {count} 件。追加分・解散分の前の知らせは {WATCH_FILE} にある")
    return 1 if count else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="3年分の報告書を集める")
    parser.add_argument("command", choices=["list", "fetch", "status", "watch"])
    command = parser.parse_args().command
    try:
        sources = load_sources(SOURCES_FILE)
        if command == "status":
            return status(Store(LOCAL, MANIFEST_FILE), sources, load_files(FILES_FILE))
        client = Client()
        with only_one(LOCAL):
            if command == "list":
                return make_list(client, sources)
            if command == "watch":
                return watch(client, sources)
            return fetch_all(client, Store(LOCAL, MANIFEST_FILE), load_files(FILES_FILE))
    except FetchError as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
