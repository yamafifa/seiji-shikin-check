"""会社・団体の寄附の明細（その7）を読み、1件ずつの表にして、党の詳しい画面のデータを作る。

python -m seiji_shikin.donations read              会社・団体のページをソフトで全部読み、検算する
                                                   （約17分。途中で止めても続きから）
python -m seiji_shikin.donations add <talk1|talk2> 会話の読みを標準入力から足す。ページごとに
                                                   「page・PDF・ページ」の行と、「種類・名前・金額・日付」の行
python -m seiji_shikin.donations check             検算の結果だけを出す。読まない
python -m seiji_shikin.donations build             web/src/donations.json を作る

出すのは数とページの番号だけで、名前は出さない。代表者の氏名と所在地は、読まず、欄も持たない。
団体らしい言葉の無い名前は、個人の名前かもしれないので local/ の中だけに置き、git に入れる
data/readings/donations.tsv には「確かめ中」と番号を書く。
"""

import argparse
import csv
import io
import json
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from itertools import batched
from pathlib import Path
from typing import Any

from seiji_shikin.check import PageCheck, Result, check_donations, check_section, compare, open_rows
from seiji_shikin.collect import (
    FILES_FILE,
    LOCAL,
    MANIFEST_FILE,
    SOURCES_FILE,
    UNKNOWN,
    Listing,
    Sources,
    load_files,
    load_sources,
    party_of,
)
from seiji_shikin.donors import TOTALS_FILE, load_expected
from seiji_shikin.fetch import FetchError, Store, one_writer, only_one, write_whole
from seiji_shikin.figures import FigureError, Status, rows_in_order
from seiji_shikin.lines import DITTO, Kind, Line
from seiji_shikin.measure import METHODS
from seiji_shikin.ocr import OcrError, stop_cleanly
from seiji_shikin.pages import LayoutError
from seiji_shikin.reading import Form, PageId, read_pages
from seiji_shikin.sorting import (
    DETAIL_YEARS,
    DONATION,
    PDFS,
    Donor,
    NotConfirmedError,
    Page,
    Verdict,
    check_same,
    load_all,
    report_listings,
)

DONATIONS_FILE = Path("data/readings/donations.tsv")
SCREEN_FILE = Path("web/src/donations.json")
# 名前を伏せる前の読み。git に入れない
RAW = LOCAL / "donations"
SOFT = "soft"
TALKS = ("talk1", "talk2")
_CHUNK = 20  # 読み取りソフトに1回で渡すページ数。止めても、ここまでは残る

STOPPED = "表の形が分からない"
UNREADABLE = "読めない"
_NO_NAME = "（読めない）"
_PENDING = re.compile(r"（確かめ中(\d+)）")
_DATE = re.compile(r"[1-9]\d?-([1-9]|1[0-2])-([1-9]|[12]\d|3[01])")
_KINDS = frozenset({Kind.ROW, Kind.SUBTOTAL, Kind.PAGE_TOTAL, Kind.OTHER, Kind.TOTAL})


class Way(StrEnum):
    SOFT = "ソフト"
    TALK = "会話で2回"


@dataclass(frozen=True)
class PageRead:
    """1ページの読み。寄附の行の名前の空は「読めない」。stopped は、読まずに止まったわけ。"""

    sha256: str  # 読んだときの PDF の中身の指紋
    way: Way
    lines: tuple[Line, ...] = ()
    stopped: str = ""


Place = tuple[str, int]
Reads = dict[Place, PageRead]


@dataclass(frozen=True)
class Section:
    """1つの報告書の、会社・団体の明細。places は報告書の順。"""

    year: str
    org: str
    places: tuple[Place, ...]
    unknown: int = 0  # 寄附者の区分が分からない明細のページ。会社・団体かもしれない
    gaps: frozenset[Place] = frozenset()  # 前のページと続いていないページ


def _may_be_company(pages: Sequence[Page], at: int) -> bool:
    """種類の分からないページが、会社・団体の明細かもしれないか。

    様式の番号は後ろへ進むだけで、寄附の明細は個人・会社や団体・政治団体の順に並ぶ
    （donors.confirm と同じ決まり）。政治団体のページより後ろか、
    個人のページより前なら、会社・団体ではない。
    """
    page = pages[at]
    if page.verdict is not Verdict.UNKNOWN or page.form not in (DONATION, None):
        return False
    before = [p for p in pages[:at] if p.form is not None]
    after = [p for p in pages[at + 1 :] if p.form is not None]
    return not (
        any(p.form > DONATION or p.reason == _reason(Donor.POLITICAL) for p in before if p.form)
        or any(p.form < DONATION or p.reason == _reason(Donor.PERSON) for p in after if p.form)
    )


def _reason(donor: Donor) -> str:
    return f"寄附の内訳：{donor}"


def sections_of(sorted_pages: Mapping[tuple[str, str], Sequence[Page]]) -> list[Section]:
    """読む年の団体の全部。明細の無い団体も入れる。"""
    company = _reason(Donor.COMPANY)
    result = []
    for (year, org), pages in sorted_pages.items():
        if year not in DETAIL_YEARS:
            continue
        found = [
            (at, (p.pdf, p.page))
            for at, p in enumerate(pages)
            if p.form == DONATION and p.verdict is Verdict.READ and p.reason == company
        ]
        numbers = {at for at, _ in found}
        unknown = sum(_may_be_company(pages, at) for at in range(len(pages)))
        gaps = {place for at, place in found[1:] if at - 1 not in numbers}
        result.append(
            Section(year, org, tuple(place for _, place in found), unknown, frozenset(gaps))
        )
    return result


# ---- 1件1行のファイル

_COLUMNS = (
    *("pdf", "page", "line", "kind", "name", "amount", "date"),
    *("method", "stopped", "sha256"),
)


def save_reads(path: Path, reads: Mapping[Place, PageRead]) -> None:
    file = io.StringIO()
    writer = csv.writer(file, delimiter="\t", lineterminator="\n")
    writer.writerow(_COLUMNS)
    for (pdf, page), read in sorted(reads.items()):
        end = [read.way, read.stopped, read.sha256]
        if read.stopped:
            writer.writerow([pdf, page, 0, "", "", "", "", *end])
        for number, line in enumerate(read.lines, start=1):
            if len(line.name.splitlines()) > 1 or line.name.endswith(("\n", "\r")):
                raise FigureError(
                    f"名前が1つの行に収まらない: {pdf} の {page} ページの {number} 行"
                )
            is_row = line.kind is Kind.ROW
            name = line.name or (_NO_NAME if is_row else "")
            amount = UNREADABLE if line.amount is None else line.amount
            date = line.date or (UNREADABLE if is_row else "")
            writer.writerow([pdf, page, number, line.kind, name, amount, date, *end])
    write_whole(path, file.getvalue().encode())


def load_reads(path: Path) -> Reads:
    """エラーには行の番号だけを出す。書いてある文字は、名前かもしれない。"""
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, delimiter="\t")
        rows = rows_in_order(path, reader)
    if tuple(reader.fieldnames or ()) != _COLUMNS:
        raise FigureError(f"{path} の列が違う")
    result: Reads = {}
    for number, row in enumerate(rows, start=2):
        if None in row or None in row.values():
            raise FigureError(f"{path} の {number} 行目の欄の数が違う")
        try:
            place = row["pdf"], _whole(row["page"])
            at = _whole(row["line"])
            new = PageRead(row["sha256"], Way(row["method"]), (), row["stopped"])
            if new.stopped not in ("", STOPPED) or bool(new.stopped) != (at == 0) or place[1] < 1:
                raise ValueError
            line = None if new.stopped else _line(row)
            if new.stopped and any(row[x] for x in ("kind", "name", "amount", "date")):
                raise ValueError
        except ValueError:
            raise FigureError(f"{path} の {number} 行目に、決めていない言葉がある") from None
        old = result.get(place, new)
        # 行の番号は1から続く。同じ行が2つある、行が抜けた、止まったのに行がある、のどれも止める
        if replace(old, lines=()) != new or at != len(old.lines) + (line is not None):
            raise FigureError(f"{path} の {number} 行目が、同じページのほかの行と合わない")
        if line is None and place in result:
            raise FigureError(f"{path} に同じページが2つある: {number} 行目")
        result[place] = old if line is None else replace(old, lines=(*old.lines, line))
    return result


def _whole(text: str) -> int:
    if not (text.isascii() and text.isdigit()) or text != str(int(text)):
        raise ValueError
    return int(text)


def _line(row: Mapping[str, str]) -> Line:
    kind = Kind(row["kind"])
    name, date = row["name"], row["date"]
    if kind not in _KINDS:
        raise ValueError
    if kind is Kind.ROW:
        if not name or not (date == UNREADABLE or _DATE.fullmatch(date)):
            raise ValueError
        name = "" if name == _NO_NAME else name
        date = "" if date == UNREADABLE else date
    elif name or date:
        raise ValueError
    amount = None if row["amount"] == UNREADABLE else _whole(row["amount"])
    return Line(kind, name, amount, date)


# ---- 名前

# 同じ団体とみなす書き方の違い。空白・全角と半角のほかは、この略し方だけをそろえる
_SHORT = {
    "(株)": "株式会社",
    "(有)": "有限会社",
    "(資)": "合資会社",
    "(名)": "合名会社",
    "(同)": "合同会社",
    "(一社)": "一般社団法人",
    "(一財)": "一般財団法人",
    "(公社)": "公益社団法人",
    "(公財)": "公益財団法人",
    "(相)": "相互会社",
    "(医)": "医療法人",
    "(学)": "学校法人",
    "(福)": "社会福祉法人",
    "(宗)": "宗教法人",
}
_ORGANIZATION = re.compile(
    r"\(協\)|"  # 協同組合か協会。どちらか決められないので、名前は直さない
    "会社|組合|法人|連盟|連合|協会|協議会|同友会|同業会|工業会|商工会|振興会|懇話会|会議所|"
    "銀行|金庫|機構|財団|社団|団体|事務所|研究所|製作所|工業所|本部|支部|支社|支店|"
    "センター|グループ|ホールディングス|クラブ"
)
# 名前の欄に、代表者の名前も書いてあるかもしれない
_PERSONAL = re.compile(
    "代表|取締役|会長|社長|理事|組合長|支店長|支部長|支社長|本部長|所長|院長|委員長|会頭|頭取|総裁|専務|"
    "常務|役員|職員|会社員|館長|校長|学長|総長|園長|部長|課長|工場長|支配人|監事|幹事|顧問|店主|住職"
)
# 頭か、ほかの団体の言葉のすぐあとにある、「組合長」「支部長」など。「見本組合長野支部」と
# 見分けられないので、ほかの所の「組合長」は肩書きと決めない。「副組合長」のように「副」が付けば、
# どこにあっても肩書きとする。「社団法人長野〇〇」のように、法人のあとの「長」は肩書きと決めない
_CHIEF = _ORGANIZATION.pattern.replace("|法人", "").replace("|社団", "")
_HEAD = re.compile(
    rf"(?:^\W?|{_ORGANIZATION.pattern}|副)(?:副|前|元|第[0-9一二三四五六七八九十]+)*"
    rf"(?:協同|企業|協業)?(?:{_CHIEF})会?長"
)
# 法人の名前のあとの資格も、肩書き。「〇〇税理士会」「〇〇弁護士事務所」は団体の名前
_LICENSED = re.compile(
    "法人.*(?:弁護士|弁理士|税理士|会計士|労務士|司法書士|行政書士)(?!法人|会|協会|協同組合|連合会|事務所|政治連盟)."
)
# 名前の前に付く、団体の種類。頭に記号が1つ混じる読み違いもある
_FRONT = re.compile(
    r"\W?(?:(?:株式|有限|合同|合資|合名|相互)会社|(?:協同|企業|協業)組合|\(協\)|(?:(?:一般|公益)?(?:社団|財団)|"
    "医療|学校|国立大学|社会福祉|宗教|特定非営利活動|農事組合|独立行政|監査|税理士|弁護士|"
    "司法書士|行政書士|社会保険労務士|特許業務)法人)"
)
# 団体の言葉のあとに続いてもよい終わり方（〇〇協会△△会、〇〇株式会社△△店 など）。
# 「部」だけでは「阿部」「服部」と見分けられないので、部の種類まで見る
_TAIL = re.compile(
    "(?:会|営業所|出張所|事業所|工場|病院|医院|会館|本社|(?<![商書酒薬])店|(?:事業|営業|青年|女性|婦人)部)$"
)


def plain(name: str) -> str:
    """同じ団体かを決める名前。株式会社が前か後ろか、支店の有無、1字の違いは、そろえない。"""
    text = re.sub(r"\s", "", unicodedata.normalize("NFKC", name))
    for short, whole in _SHORT.items():
        text = text.replace(short, whole)
    return text


def is_organization(name: str) -> bool:
    """団体の名前と言えるか。団体の言葉のあとに続く字は、代表者の名前かもしれないので、言えないとする。

    「株式会社甲見本太郎」のように、前に付く種類だけがある形は、見分けられない。
    """
    text = plain(name)
    words = list(_ORGANIZATION.finditer(text))
    # 肩書きは、団体の言葉で区切ってから探す。
    # 「株式会社長〇〇」の「社長」、「協会長崎支部」の「会長」は、肩書きでない
    if not words or any(x.search(text) for x in (_HEAD, _LICENSED)):
        return False
    if _PERSONAL.search(_ORGANIZATION.sub("／", text)):
        return False
    front = _FRONT.match(text)
    last = words[-1].end()
    if last == len(text) or (front and last <= front.end()):
        return True
    return bool(_TAIL.search(text))


def is_pending(name: str) -> bool:
    return bool(_PENDING.fullmatch(name))


def hide_names(reads: Reads) -> Reads:
    """団体らしい言葉の無い名前を、番号に替える。同じ名前は同じ番号（同じ寄附者の続きと分かるように）。"""
    used = [
        int(found[1])
        for read in reads.values()
        for line in read.lines
        if (found := _PENDING.fullmatch(line.name))
    ]
    numbers: dict[str, int] = {}

    def hide(line: Line) -> Line:
        name = line.name
        if line.kind is not Kind.ROW or name in ("", DITTO) or is_pending(name):
            return line
        if is_organization(name):
            return line
        number = numbers.setdefault(plain(name), max(used, default=0) + len(numbers) + 1)
        return replace(line, name=f"（確かめ中{number}）")

    return {
        place: replace(read, lines=tuple(map(hide, read.lines)))
        for place, read in sorted(reads.items())
    }


# ---- 読みをまとめる


def agree(first: PageRead, second: PageRead) -> PageRead | None:
    """会話の2回の読み。同じ欄だけを使い、違う欄は「読めない」。行の数か種類が違えば None。"""
    if [x.kind for x in first.lines] != [x.kind for x in second.lines]:
        return None
    lines = tuple(
        Line(
            a.kind,
            a.name if a.name == b.name else "",
            a.amount if a.amount == b.amount else None,
            a.date if a.date == b.date else "",
        )
        for a, b in zip(first.lines, second.lines, strict=True)
    )
    return PageRead(first.sha256, Way.TALK, lines)


def settle(
    sections: Iterable[Section],
    digests: Mapping[str, str],
    old: Reads,
    soft: Reads,
    talks: tuple[Reads, Reads],
) -> tuple[Reads, list[str]]:
    """ページごとに使う読みと、使えなかったわけ。会話で2回、前からの会話の読み、ソフトの順。"""
    result: Reads = {}
    notes = []
    for section in sections:
        for place in section.places:
            where = f"{place[0]} の {place[1]} ページ"
            every = [source.get(place) for source in (*talks, old, soft)]
            now = [r if r and r.sha256 == digests[place[0]] else None for r in every]
            first, second, before, machine = now
            both = agree(first, second) if first and second else None
            if first and second and both is None:
                notes.append(f"会話の2回で、行の数か種類が違う: {where}")
            kept = before if before and before.way is Way.TALK else None
            read = both or kept or machine or before
            if read:
                result[place] = read
            elif first or second:
                notes.append(f"会話で1回しか読んでいない（使わない）: {where}")
            elif any(every):
                notes.append(f"読んだあとに PDF が替わっている（古い読みは使わない）: {where}")
    return hide_names(result), notes


# ---- 検算


@dataclass(frozen=True)
class SectionCheck:
    pages: dict[Place, PageCheck | None]  # None は、読めていないページ
    result: Result
    total: int  # 総括表の、会社・団体の寄附の額


def _lines_of(reads: Reads, place: Place) -> list[Line] | None:
    read = reads.get(place)
    if read is None or read.stopped:
        return None
    # 同じ会社がページの頭で別の略し方で書いてあっても、続きと分かるように、名前をそろえて検算する
    return [x if is_pending(x.name) else replace(x, name=plain(x.name)) for x in read.lines]


def check(section: Section, reads: Reads, total: int) -> SectionCheck:
    """どのページも合い、全ページの小計＋その他の寄附＝合計＝総括表の額、のときだけ「合う」。"""
    pages: dict[Place, PageCheck | None] = {}
    # 前にあるのが別の区分のページと分かっていれば、続きは無い
    carried: list[Line] | None = None if section.unknown else []
    for place in section.places:
        if place in section.gaps:
            carried = None
        lines = _lines_of(reads, place)
        if lines is None:
            pages[place] = carried = None
            continue
        pages[place] = check_donations(lines, carried)
        carried = open_rows(lines, carried)
    if not section.places:
        nothing = total == 0 and not section.unknown
        return SectionCheck(pages, Result.MATCH if nothing else Result.UNKNOWN, total)
    found = [_lines_of(reads, place) for place in section.places]
    lines_read = [lines for lines in found if lines is not None]
    results = {page.result for page in pages.values() if page}
    if len(lines_read) < len(found) or section.unknown:
        # 読めないページがあっても、読めたページの食い違いは隠さない
        partly = Result.MISMATCH if Result.MISMATCH in results else Result.UNKNOWN
        return SectionCheck(pages, partly, total)
    whole = [x.amount for lines in lines_read for x in lines if x.kind is Kind.TOTAL]
    results.add(check_section(lines_read).result)
    results.add(compare("総括表", whole, total).result)
    order = (Result.MISMATCH, Result.UNKNOWN, Result.MATCH)
    return SectionCheck(pages, next(r for r in order if r in results), total)


def print_check(
    sections: list[Section], reads: Reads, expected: Mapping[tuple[str, str], int]
) -> bool:
    """団体ごとの結果。名前は出さない。全部が「合う」なら True。"""
    good = True
    for section in sections:
        checked = check(section, reads, expected[section.year, section.org])
        good = good and checked.result is Result.MATCH
        count = Counter("読めない" if p is None else str(p.result) for p in checked.pages.values())
        told = "、".join(f"{k} {v}" for k, v in count.items()) or "明細のページは無い"
        print(
            f"{section.year} {section.org}: {checked.result}（{len(checked.pages)}ページ：{told}）"
        )
        if section.unknown:
            print(f"  要確認 区分の分からないページが {section.unknown} ある")
        lost: dict[str, list[int]] = {}
        for (pdf, page), one in checked.pages.items():
            if one is None:
                lost.setdefault(pdf, []).append(page)
        for pdf, numbers in lost.items():
            print(f"  読めていない: {pdf} の {'・'.join(map(str, numbers))} ページ")
        for (pdf, page), one in checked.pages.items():
            if one and one.result is not Result.MATCH:
                bad = {f"{c.label}:{c.result}" for c in one.checks if c.result is not Result.MATCH}
                print(f"  {one.result}: {pdf} の {page} ページ（{'、'.join(sorted(bad))}）")
        rows = [
            line
            for place in section.places
            for line in _lines_of(reads, place) or []
            if line.kind is Kind.ROW
        ]
        if rows:
            year = section.year.removeprefix("R")
            gap = checked.total - _sum(_all_lines(section, reads))
            print(
                f"  寄附 {len(rows)} 行：金額が読めない {sum(x.amount is None for x in rows)}、"
                f"日付が読めない {sum(not x.date for x in rows)}、"
                f"日付がこの年でない {sum(x.date.split('-')[0] not in ('', year) for x in rows)}、"
                f"名前が読めない {sum(not x.name for x in rows)}、"
                f"団体の名前か確かめ中 {sum(is_pending(x.name) for x in rows)}。"
                f"総括表との差 {gap:,} 円"
            )
    return good


def _all_lines(section: Section, reads: Reads) -> list[Line]:
    return [line for place in section.places for line in _lines_of(reads, place) or []]


def _sum(lines: Iterable[Line]) -> int:
    """読めた寄附と「その他の寄附」の合計。"""
    return sum(x.amount or 0 for x in lines if x.kind in (Kind.ROW, Kind.OTHER))


# ---- 会社ごとにまとめる


@dataclass(frozen=True)
class Gift:
    """寄附1件。chain は、続けて書いてある同じ寄附者の番号。name の空は「読めない」。"""

    name: str
    chain: int
    amount: int | None
    date: str
    place: Place
    way: Way


def gifts_of(section: Section, reads: Reads) -> list[Gift]:
    """「〃」を、続いていると分かる行の名前に直す。分からなければ「読めない」。

    行を足して「この頁の小計」にならないページは、間の行が抜けているかもしれないので、続きを決めない。
    同じ寄附者の小計が無いまま次の名前に替わった続きと、小計と合わない続きも、別の名前を「〃」と
    読み違えたのかもしれないので決めない。
    """
    result: list[Gift] = []
    run: list[tuple[int, bool]] = []  # 小計を待っている続きの、result の番号と「〃」か

    def forget() -> None:
        for at, ditto in run if len(run) > 1 else []:
            if ditto:
                result[at] = replace(result[at], name="")
        run.clear()

    name = ""
    chain = 0
    following = False  # 直前の行から続くと分かっている
    for place in section.places:
        read = reads.get(place)
        if read is None or read.stopped:
            following = False
            forget()
            continue
        amounts = [x.amount for x in read.lines if x.kind is Kind.ROW]
        totals = [x.amount for x in read.lines if x.kind is Kind.PAGE_TOTAL]
        whole = totals[0] if len(totals) == 1 else None
        # 寄附の行が無く、前のページからの小計だけのページは、この頁の小計が0
        sure = compare("この頁の小計", amounts or [0], whole).result is Result.MATCH
        following = following and sure and place not in section.gaps
        if not following:
            forget()
        for line in read.lines:
            if line.kind is Kind.SUBTOTAL:
                following = False
                if line.amount == sum(result[at].amount or 0 for at, _ in run):
                    run.clear()
                forget()
            if line.kind is not Kind.ROW:
                continue
            now = line.name if is_pending(line.name) else plain(line.name)
            if not (following and (line.name == DITTO or (now and now == name))):
                name = "" if line.name == DITTO else now
                chain += 1
                forget()
            run.append((len(result), line.name == DITTO))
            result.append(Gift(name, chain, line.amount, line.date, place, read.way))
            following = sure and bool(name)
    forget()
    return result


@dataclass(frozen=True)
class Company:
    """name の None は「団体の名前か確かめ中」。"""

    name: str | None
    similar: list[str]
    apart: bool  # 同じ名前が、離れた所にも出る
    gifts: list[Gift]


def similar_names(names: Iterable[str]) -> dict[str, list[str]]:
    """1字だけ違う（1字の置きかえ・抜け・余分）名前。どちらが正しいかは決めない。"""
    names = sorted(set(names))
    known = set(names)
    found: dict[str, set[str]] = {name: set() for name in names}
    holes: dict[tuple[int, str], list[str]] = {}
    for name in names:
        for at in range(len(name)):
            rest = name[:at] + name[at + 1 :]
            if rest in known:
                found[name].add(rest)
                found[rest].add(name)
            holes.setdefault((at, rest), []).append(name)
    for group in holes.values():
        for name in group:
            found[name].update(other for other in group if other != name)
    return {name: sorted(others) for name, others in found.items() if others}


def companies(gifts: Sequence[Gift]) -> list[Company]:
    """会社ごとの行。名前が読めないものは入れない。「確かめ中」は、名前を None にする。"""
    groups: dict[str, list[Gift]] = {}
    for gift in gifts:
        if gift.name:
            groups.setdefault(gift.name, []).append(gift)
    alike = similar_names(name for name in groups if not is_pending(name))

    def size(name: str) -> tuple[int, str]:
        return -sum(g.amount or 0 for g in groups[name]), name

    result = []
    for name in sorted(groups, key=size):
        chains = sorted({g.chain for g in groups[name]})
        apart = chains[-1] - chains[0] >= len(chains)
        shown = None if is_pending(name) else name
        result.append(Company(shown, alike.get(name, []), apart, groups[name]))
    return result


def make_screen(
    sources: Sources,
    years: Mapping[str, list[Listing]],
    sections: Iterable[Section],
    reads: Reads,
    expected: Mapping[tuple[str, str], int],
) -> dict[str, Any]:
    """本部と政治資金団体は別の行。足した額は作らない。"""
    listings = {(year, x.org): x for year, x in report_listings(dict(years))}
    orgs = []
    for section in sections:
        listing = listings[section.year, section.org]
        party = party_of(sources, listing.role, listing.org)
        if party == UNKNOWN:
            raise FetchError(f"どの党の団体か分からない: {listing.org}")
        parts = {file.name: part for part, file in enumerate(listing.files, 1)}
        total = expected[section.year, section.org]
        checked = check(section, reads, total)
        gifts = gifts_of(section, reads)
        groups = companies(gifts)

        def spot(place: Place, parts: Mapping[str, int] = parts) -> dict[str, Any]:
            return {"part": parts[place[0]], "page": place[1]}

        def number(amount: int | None, place: Place, way: Way) -> dict[str, Any]:
            # 人が確かめる画面は、まだ寄附の明細を扱わない
            return {
                "amount": amount,
                **spot(place),
                "method": str(way),
                "status": str(Status.UNCONFIRMED),
            }

        def row(gift: Gift) -> dict[str, Any]:
            return {**number(gift.amount, gift.place, gift.way), "date": gift.date}

        others = [
            number(line.amount, place, reads[place].way)
            for place in section.places
            for line in _lines_of(reads, place) or []
            if line.kind is Kind.OTHER
        ]
        unnamed = [g for g in gifts if not g.name]
        kept = [*unnamed, *(gift for company in groups for gift in company.gifts)]
        shown = sum(g.amount or 0 for g in kept) + sum(x["amount"] or 0 for x in others)
        if len(kept) != len(gifts) or shown != _sum(_all_lines(section, reads)):
            raise FigureError(f"まとめた寄附が、読んだ行と合わない: {section.year} {section.org}")
        orgs.append(
            {
                "year": section.year,
                "party": party,
                "role": listing.role,
                "org": section.org,
                "total": total,
                "result": str(checked.result),
                "pages": len(section.places),
                "unsorted": section.unknown,
                "unread": [spot(p) for p, page in checked.pages.items() if page is None],
                "others": others,
                "unnamed": [row(g) for g in unnamed],
                "companies": [
                    {
                        "name": c.name,
                        "similar": c.similar,
                        "apart": c.apart,
                        "gifts": [row(g) for g in c.gifts],
                    }
                    for c in groups
                ],
            }
        )
    return {"years": sorted({s["year"] for s in orgs}, reverse=True), "orgs": orgs}


def donation_bytes(screen: Mapping[str, Any]) -> bytes:
    """会社1つを1行にする。変わった所が見やすく、ファイルも大きくならない。"""

    def short(value: object) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    orgs = []
    for org in screen["orgs"]:
        fields = [
            f"{short(key)}:{short(value)}" for key, value in org.items() if key != "companies"
        ]
        lines = ",\n".join(short(company) for company in org["companies"])
        orgs.append("{" + ",\n".join([*fields, f'"companies":[\n{lines}\n]']) + "}")
    text = f'{{"years":{short(screen["years"])},"orgs":[\n' + ",\n".join(orgs) + "\n]}\n"
    return text.encode()


def _expected() -> dict[tuple[str, str], int]:
    return {key: amounts[Donor.COMPANY] for key, amounts in load_expected(TOTALS_FILE).items()}


def _digests() -> dict[str, str]:
    return {name: r.sha256 for name, r in Store(LOCAL, MANIFEST_FILE).records.items()}


def make_from_files() -> dict[str, Any]:
    sections = sections_of(load_all())
    reads, notes = settle(sections, _digests(), load_reads(DONATIONS_FILE), {}, ({}, {}))
    for note in notes:
        print(f"要確認 {note}")
    return make_screen(
        load_sources(SOURCES_FILE), load_files(FILES_FILE), sections, reads, _expected()
    )


# ---- 命令


def read_soft(sections: Iterable[Section], digests: Mapping[str, str], path: Path) -> list[str]:
    """まだ読んでいないページを少しずつ読んで足す。読んでいる間は、書く順番待ちの鍵を持たない。"""
    reads = load_reads(path)
    notes = []
    waiting: list[Place] = []
    for pdf in dict.fromkeys(place[0] for section in sections for place in section.places):
        places = [p for s in sections for p in s.places if p[0] == pdf]
        left = [p for p in places if p not in reads or reads[p].sha256 != digests[pdf]]
        try:
            check_same(PDFS / pdf, digests[pdf])
        except (FetchError, OSError):
            notes.append(
                f"PDF が手元に無いか、替わっているので読まない: {pdf}（{len(places)}ページ）"
            )
            continue
        waiting += left
    for done, part in enumerate(batched(waiting, _CHUNK, strict=False)):
        pages = {str(i): PageId(PDFS / p[0], p[1], Form.DONATION) for i, p in enumerate(part)}
        for (pdf, page), found in zip(
            part, read_pages(pages, METHODS["packed"]).values(), strict=True
        ):
            stopped = isinstance(found, LayoutError)
            reads[pdf, page] = PageRead(
                digests[pdf],
                Way.SOFT,
                () if isinstance(found, LayoutError) else tuple(found),
                STOPPED if stopped else "",
            )
        save_reads(path, reads)
        print(f"{min((done + 1) * _CHUNK, len(waiting))}／{len(waiting)} ページ読んだ", flush=True)
    return notes


def add_talk(
    lines: Iterable[str], sections: Iterable[Section], digests: Mapping[str, str], old: Reads
) -> Reads:
    """会話の読みを足した全部。1行でも合わなければ止める。エラーには、渡された文字を書かない。"""
    known = {(place[0], str(place[1])): place for s in sections for place in s.places}
    added: Reads = {}
    now: Place | None = None
    for at, text in enumerate(lines, start=1):
        cells = text.rstrip("\r\n").split("\t")
        if not text.strip():
            continue
        if cells[0] == "page":
            now = known.get((cells[1], cells[2])) if len(cells) == 3 else None
            if now is None:
                raise FigureError(f"{at} 行目：会社・団体の寄附の明細のページではない")
            before = old.get(now)
            if now in added or (before and before.sha256 == digests[now[0]]):
                raise FigureError(f"{at} 行目：もう読んである")
            added[now] = PageRead(digests[now[0]], Way.TALK)
            continue
        if now is None or len(cells) != 4:
            raise FigureError(f"{at} 行目：種類・名前・金額・日付の4つの欄ではない")
        kind, name, amount, date = cells
        # 会話で読めなかった名前は「（読めない）」、金額と日付は「読めない」と書く
        name = name if name == _NO_NAME else re.sub(r"\s", "", unicodedata.normalize("NFKC", name))
        try:
            line = _line({"kind": kind, "name": name, "amount": amount, "date": date})
        except ValueError:
            raise FigureError(f"{at} 行目：種類か、金額か日付の書き方が違う") from None
        added[now] = replace(added[now], lines=(*added[now].lines, line))
    if any(not read.lines for read in added.values()):
        raise FigureError("行の無いページがある")
    return old | added


def _run(args: argparse.Namespace) -> int:
    sections = sections_of(load_all())
    digests, expected = _digests(), _expected()
    notes: list[str] = []
    if args.command == "read":
        with only_one(LOCAL):
            notes = read_soft(sections, digests, RAW / f"{SOFT}.tsv")
    elif args.command == "add":
        text = sys.stdin.readlines()  # 打ち終わるまで、ほかの命令を待たせない
        path = RAW / f"{args.name}.tsv"
        with one_writer(LOCAL):
            save_reads(path, add_talk(text, sections, digests, load_reads(path)))
    elif args.command == "build":
        with one_writer(LOCAL):
            write_whole(SCREEN_FILE, donation_bytes(make_from_files()))
        print(f"{SCREEN_FILE} を書いた")
        return 0
    if args.command == "check":
        reads = load_reads(DONATIONS_FILE)
        reads, notes = settle(sections, digests, reads, {}, ({}, {}))
    else:
        with one_writer(LOCAL):
            raw = [load_reads(RAW / f"{name}.tsv") for name in (SOFT, *TALKS)]
            reads, more = settle(
                sections, digests, load_reads(DONATIONS_FILE), raw[0], (raw[1], raw[2])
            )
            save_reads(DONATIONS_FILE, reads)
        notes += more
    for note in notes:
        print(f"要確認 {note}")
    return 0 if print_check(sections, reads, expected) and not notes else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="会社・団体の寄附の明細を読む")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add").add_argument("name", choices=TALKS)
    for name in ("read", "check", "build"):
        commands.add_parser(name)
    args = parser.parse_args()
    stop_cleanly()
    try:
        return _run(args)
    except (FetchError, FigureError, NotConfirmedError, OcrError, OSError, KeyError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
