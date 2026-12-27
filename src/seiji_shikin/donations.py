"""会社・団体の寄附の明細（その7）を読み、1件ずつの表にして、党の詳しい画面のデータを作る。

python -m seiji_shikin.donations read              会社・団体のページをソフトで全部読み、検算する
                                                   （約17分。途中で止めても続きから）
python -m seiji_shikin.donations add <talk1|talk2> 会話の読みを標準入力から足す。ページごとに
                                                   「page・PDF・ページ」の行と、「種類・名前・金額・日付」の行
python -m seiji_shikin.donations check             検算の結果だけを出す。読まない
python -m seiji_shikin.donations build             web/src/donations.json を作る

人が名前と金額を確かめた記録（donation_reviews.py）は、読みに当ててから画面のデータにする。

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
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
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
from seiji_shikin.donation_reviews import (
    COMPANY_RECORDS,
    NOT_ORGANIZATION,
    SUMMED,
    DonationReviews,
    NameReview,
    PairReview,
    Records,
    Spot,
    SumReview,
    digest,
    load_donation_reviews,
)
from seiji_shikin.donation_reviews import Verdict as PairVerdict
from seiji_shikin.donors import TOTALS_FILE, load_expected
from seiji_shikin.fetch import FetchError, Store, one_writer, only_one, write_whole
from seiji_shikin.figures import SEEN, FigureError, Status, Value, load_figures, rows_in_order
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

SUMMARY_ITEM = "法人その他の団体からの寄附"  # 総括表での、会社・団体の寄附の項目の名前
STOPPED = "表の形が分からない"
UNREADABLE = "読めない"
_NO_NAME = "（読めない）"
_PENDING = re.compile(r"（確かめ中(\d+)）")
_DATE = re.compile(r"[1-9]\d?-([1-9]|1[0-2])-([1-9]|[12]\d|3[01])")
_KINDS = frozenset({Kind.ROW, Kind.SUBTOTAL, Kind.PAGE_TOTAL, Kind.OTHER, Kind.TOTAL})


class Way(StrEnum):
    SOFT = "ソフト"
    TALK = "会話で2回"
    PERSON = "人が PDF を見て入力"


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


def _may_be(pages: Sequence[Page], at: int, donor: Donor) -> bool:
    """種類の分からないページが、この区分の明細かもしれないか。

    様式の番号は後ろへ進むだけで、寄附の明細は個人・会社や団体・政治団体の順に並ぶ
    （donors.confirm と同じ決まり）。たとえば、政治団体のページより後ろか、
    個人のページより前なら、会社・団体ではない。
    """
    order = list(Donor)
    place = order.index(donor)
    later = {_reason(d) for d in order[place + 1 :]}
    earlier = {_reason(d) for d in order[:place]}
    page = pages[at]
    if page.verdict is not Verdict.UNKNOWN or page.form not in (DONATION, None):
        return False
    before = [p for p in pages[:at] if p.form is not None]
    after = [p for p in pages[at + 1 :] if p.form is not None]
    return not (
        any(p.form > DONATION or p.reason in later for p in before if p.form)
        or any(p.form < DONATION or p.reason in earlier for p in after if p.form)
    )


def _reason(donor: Donor) -> str:
    return f"寄附の内訳：{donor}"


def sections_of(sorted_pages: Mapping[tuple[str, str], Sequence[Page]]) -> list[Section]:
    """会社・団体の明細。読む年の団体の全部で、明細の無い団体も入れる。"""
    return sections_for(sorted_pages, Donor.COMPANY)


def sections_for(
    sorted_pages: Mapping[tuple[str, str], Sequence[Page]], donor: Donor
) -> list[Section]:
    """1つの区分の明細。区分は必ず渡す。個人の明細は読まない。"""
    if donor not in (Donor.COMPANY, Donor.POLITICAL):
        raise NotConfirmedError("個人の寄附の明細は読まない")
    wanted = _reason(donor)
    result = []
    for (year, org), pages in sorted_pages.items():
        if year not in DETAIL_YEARS:
            continue
        found = [
            (at, (p.pdf, p.page))
            for at, p in enumerate(pages)
            if p.form == DONATION and p.verdict is Verdict.READ and p.reason == wanted
        ]
        numbers = {at for at, _ in found}
        unknown = sum(_may_be(pages, at, donor) for at in range(len(pages)))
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


def hide_names(reads: Reads, shown: Callable[[str], bool] = is_organization) -> Reads:
    """団体らしい言葉の無い名前を、番号に替える。同じ名前は同じ番号（同じ寄附者の続きと分かるように）。

    shown は、名前をそのまま出してよいか。初めは会社・団体の決まり。
    """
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
        if shown(name):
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
    sections: Sequence[Section],
    digests: Mapping[str, str],
    old: Reads,
    soft: Reads,
    talks: tuple[Reads, Reads],
    *,
    entered: Reads | None = None,
    shown: Callable[[str], bool] = is_organization,
) -> tuple[Reads, list[str]]:
    """ページごとに使う読みと、使えなかったわけ。

    人が入れたもの（前からのものも）、会話で2回、前からの会話の読み、ソフトの順。人が入れた行は、
    打ち直すしかないので、使えないときは必ず知らせ、対象から外れたページの分も捨てない。
    """
    result: Reads = {}
    notes = []
    listed = {place for section in sections for place in section.places}
    # 手元の打ち直しを優先する。ただし、古い PDF の行で、git にある行を消さない
    typed_again = {
        place: read
        for place, read in (entered or {}).items()
        if place not in old or read.sha256 == digests.get(place[0])
    }
    for place, earlier in {**old, **typed_again}.items():
        if earlier.way is Way.PERSON and place not in listed:
            result[place] = earlier
            notes.append(
                "人が入れたページが、いまは対象でない（行は残し、数えない。"
                f"消し方は docs/political.md）: "
                f"{place[0]} の {place[1]} ページ"
            )
    for section in sections:
        for place in section.places:
            where = f"{place[0]} の {place[1]} ページ"
            every = [source.get(place) for source in (*talks, old, soft, entered or {})]
            now = [r if r and r.sha256 == digests[place[0]] else None for r in every]
            first, second, before, machine, person = now
            both = agree(first, second) if first and second else None
            if first and second and both is None:
                notes.append(f"会話の2回で、行の数か種類が違う: {where}")
            kept = before if before and before.way is not Way.SOFT else None
            typed = person or (before if before and before.way is Way.PERSON else None)
            read = typed or both or kept or machine or before
            stale = not typed and any(r and r.way is Way.PERSON for r in every)
            if stale:
                notes.append(f"人が入れたあとに PDF が替わっている（人の行は使わない）: {where}")
            if read:
                result[place] = read
            elif first or second:
                notes.append(f"会話で1回しか読んでいない（使わない）: {where}")
            elif any(every) and not stale:
                notes.append(f"読んだあとに PDF が替わっている（古い読みは使わない）: {where}")
    return hide_names(result, shown), notes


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


def _to_check(section: Section, reads: Reads, place: Place) -> list[Line] | None:
    """検算に使う行。明細が1ページだけで、「この頁の小計」の無い様式は、合計から小計を出す。

    小計の行が無いと言えるのは、人か会話が目で見たページだけ。ソフトの読みは、行を落としたのかも
    しれない。小計は「合計 − その他の寄附」なので、行を足した額と合計が違えば「合わない」になる。
    """
    lines = _lines_of(reads, place)
    if lines is None or len(section.places) != 1 or section.unknown:
        return lines
    ends = {x.kind: x.amount for x in lines if x.kind in (Kind.PAGE_TOTAL, Kind.OTHER, Kind.TOTAL)}
    whole, others = ends.get(Kind.TOTAL), ends.get(Kind.OTHER, 0)
    if reads[place].way is Way.SOFT or Kind.PAGE_TOTAL in ends or whole is None or others is None:
        return lines
    return [*lines, Line(Kind.PAGE_TOTAL, "", whole - others)]


def check(section: Section, reads: Reads, total: int) -> SectionCheck:
    """どのページも合い、全ページの小計＋その他の寄附＝合計＝総括表の額、のときだけ「合う」。"""
    pages: dict[Place, PageCheck | None] = {}
    # 前にあるのが別の区分のページと分かっていれば、続きは無い
    carried: list[Line] | None = None if section.unknown else []
    for place in section.places:
        if place in section.gaps:
            carried = None
        lines = _to_check(section, reads, place)
        if lines is None:
            pages[place] = carried = None
            continue
        # 行が無いと信じるのは、小計の0を人が書いたときだけ。_to_check が作った小計では信じない
        written = any(x.kind is Kind.PAGE_TOTAL for x in reads[place].lines)
        seen = reads[place].way is Way.PERSON and written
        pages[place] = check_donations(lines, carried, seen=seen)
        carried = open_rows(lines, carried)
    if not section.places:
        nothing = total == 0 and not section.unknown
        return SectionCheck(pages, Result.MATCH if nothing else Result.UNKNOWN, total)
    found = [_to_check(section, reads, place) for place in section.places]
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
    line: int  # そのページの中の行の番号
    written: bool  # 名前が書いてある行か（「〃」でない）
    read: str = ""  # 名前が書いてある行の、人の記録を当てる前の名前
    status: Status = Status.UNCONFIRMED  # 名前を人が見たか。「〃」は、その上の名前と同じ
    basis: str = ""  # 名前が書いてある行の、人の記録と結ぶ指紋
    below: tuple[int, int] = (0, 0)  # 下に続く「〃」の数と、足した額

    @property
    def spot(self) -> Spot:
        return *self.place, self.line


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
        # 検算と同じ小計を使う。別にすると、検算は「合う」のに、続きの寄附だけが抜ける
        checked = _to_check(section, reads, place) or []
        totals = [x.amount for x in checked if x.kind is Kind.PAGE_TOTAL]
        whole = totals[0] if len(totals) == 1 else None
        # 寄附の行が無く、前のページからの小計だけのページは、この頁の小計が0
        sure = compare("この頁の小計", amounts or [0], whole).result is Result.MATCH
        following = following and sure and place not in section.gaps
        if not following:
            forget()
        for at_line, line in enumerate(read.lines, start=1):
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
            written = line.name != DITTO
            result.append(
                Gift(name, chain, line.amount, line.date, place, read.way, at_line, written)
            )
            following = sure and bool(name)
    forget()
    return result


def _unnumbered(name: str) -> str:
    """伏せた名前の番号は、ほかの行が増えると変わるので、指紋に入れない。"""
    return "（確かめ中）" if is_pending(name) else name


def _lines_basis(lines: Iterable[Line]) -> list[object]:
    parts: list[object] = []
    for x in lines:
        parts += [x.kind, _unnumbered(x.name), x.amount, x.date]
    return parts


def name_basis(gift: Gift, below: Iterable[Gift], reads: Reads) -> str:
    """名前を見たときの前提。そのページの全部の行と、下に続く「〃」。

    伏せた名前の番号は、出た順なので、行が増えると別の人の番号になる。番号は使わず、ページの全部の行の
    金額・日付と結ぶ。伏せた名前そのものの指紋は、当てられるので入れない。
    """
    read = reads[gift.place]
    parts: list[object] = [read.sha256, gift.line, *_lines_basis(read.lines)]
    for g in below:  # 別の PDF に続くこともある
        parts += [*g.spot, reads[g.place].sha256, g.amount]
    return digest(parts)


def with_names(
    gifts: Iterable[Gift], reads: Reads, reviews: Mapping[Spot, NameReview]
) -> tuple[list[Gift], set[Spot]]:
    """人が見た名前を当てる。戻り値の2つ目は、使えた記録。

    PDF か、そのページの読みが、見たときと違う記録は使わない。「〃」は、すぐ上の名前と同じにする。
    """
    gifts = list(gifts)
    below: dict[Spot, list[Gift]] = {}
    for gift in gifts:
        if gift.name and gift.written:
            mine = below[gift.spot] = []
        elif gift.name:
            mine.append(gift)
    result = []
    used = set()
    name, status = "", Status.UNCONFIRMED
    for gift in gifts:
        if not gift.name:
            result.append(gift)
            continue
        if gift.written:
            name, status = gift.name, Status.UNCONFIRMED
            mine = below[gift.spot]
            gift = replace(
                gift,
                read=gift.name,
                basis=name_basis(gift, mine, reads),
                below=(len(mine), sum(g.amount or 0 for g in mine)),
            )
            review = reviews.get(gift.spot)
            if review and _usable(review, gift, reads[gift.place].sha256):
                used.add(gift.spot)
                same = review.name in (gift.name, NOT_ORGANIZATION)
                name = gift.name if same else review.name
                status = Status.CONFIRMED if same else Status.FIXED
        result.append(replace(gift, name=name, status=status))
    return result, used


def _usable(review: NameReview, gift: Gift, sha256: str) -> bool:
    if (review.sha256, review.basis) != (sha256, gift.basis):
        return False
    # 名前が出ている会社を「団体ではない」とした記録を使うと、名前が出たまま「確認済み」になる
    return review.name != NOT_ORGANIZATION or is_pending(gift.name)


PairKey = tuple[str, str, str, str]


@dataclass(frozen=True)
class Joined:
    """似た名前の記録を当てた結果。"""

    roots: Mapping[str, str]  # まとめた名前から、残す名前
    different: frozenset[frozenset[str]]  # 別の会社と確かめた組（残す名前どうし）
    used: frozenset[PairKey]
    conflicts: frozenset[PairKey]  # ほかの記録と食い違うので、使わない記録

    def root(self, name: str) -> str:
        return self.roots.get(name, name)


NOT_JOINED = Joined({}, frozenset(), frozenset(), frozenset())


def pair_basis(gifts: Iterable[Gift], reads: Reads, names: Collection[str]) -> str:
    """2つの名前が書いてある所の全部の指紋。所が増えても、名前を直しても変わる。"""
    parts: list[object] = []
    for gift in gifts:
        if gift.written and gift.name in names:
            read = _unnumbered(gift.read)
            parts += [*gift.spot, reads[gift.place].sha256, read, gift.name]
    return digest(parts)


def join_names(
    key: tuple[str, str],
    gifts: Sequence[Gift],
    reads: Reads,
    reviews: Mapping[PairKey, PairReview],
) -> Joined:
    known = {gift.name for gift in gifts if gift.name}
    valid = [
        r
        for r in reviews.values()
        if (r.year, r.org) == key
        and {r.first, r.second} <= known
        and r.basis == pair_basis(gifts, reads, (r.first, r.second))
    ]
    same = [r for r in valid if r.verdict is PairVerdict.SAME]
    different = [r for r in valid if r.verdict is PairVerdict.DIFFERENT]
    together: list[set[str]] = []
    for r in same:
        touching = [x for x in together if x & {r.first, r.second}]
        together = [x for x in together if x not in touching]
        together.append({r.first, r.second}.union(*touching))
    roots: dict[str, str] = {}
    conflicts = set()
    for names in together:
        mine = [r for r in same if r.first in names]
        kept = names - {r.second if r.keep == r.first else r.first for r in mine}
        # 残す名前が1つに決まり、中に「別の会社」の組が無いときだけ、まとめる
        if len(kept) == 1 and not any({r.first, r.second} <= names for r in different):
            roots |= dict.fromkeys(names - kept, kept.pop())
        else:
            conflicts |= {r.key for r in mine}
    apart = {frozenset(roots.get(x, x) for x in (r.first, r.second)) for r in different}
    used = {r.key for r in valid} - conflicts
    return Joined(roots, frozenset(apart), frozenset(used), frozenset(conflicts))


@dataclass(frozen=True)
class Company:
    """name の None は「団体の名前か確かめ中」か、団体の名前ではないと人が確かめたもの。"""

    key: str  # まとめるときの名前。「確かめ中」の番号のこともあるので、画面のデータには書かない
    name: str | None
    names: list[str]  # 人が同じ会社と確かめて、まとめたほかの名前
    similar: list[str]
    apart: bool  # 同じ名前が、離れた所にも出る
    gifts: list[Gift]

    @property
    def size(self) -> int:
        return sum(g.amount or 0 for g in self.gifts)

    @property
    def status(self) -> Status:
        """名前を人が見たか。書いてある所の全部を見るまでは「未確認」。"""
        found = {g.status for g in self.gifts}
        if not found <= SEEN:
            return Status.UNCONFIRMED
        return Status.FIXED if Status.FIXED in found else Status.CONFIRMED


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


def similar_pairs(gifts: Iterable[Gift], joined: Joined) -> list[tuple[str, str]]:
    """1字違いで、同じ会社か別の会社かを、まだ決めていない組。"""
    alike = similar_names(g.name for g in gifts if g.name and not is_pending(g.name))
    return [
        (name, other)
        for name, others in alike.items()
        for other in others
        if name < other
        and joined.root(name) != joined.root(other)
        and frozenset((joined.root(name), joined.root(other))) not in joined.different
    ]


def companies(gifts: Sequence[Gift], joined: Joined = NOT_JOINED) -> list[Company]:
    """会社ごとの行。名前が読めないものは入れない。「確かめ中」は、名前を None にする。"""
    groups: dict[str, list[Gift]] = {}
    for gift in gifts:
        if gift.name:
            groups.setdefault(joined.root(gift.name), []).append(gift)
    alike: dict[str, set[str]] = {}
    for one, other in similar_pairs(gifts, joined):
        alike.setdefault(joined.root(one), set()).add(other)
        alike.setdefault(joined.root(other), set()).add(one)

    result = []
    for key, mine in groups.items():
        chains = sorted({g.chain for g in mine})
        apart = chains[-1] - chains[0] >= len(chains)
        shown = None if is_pending(key) else key
        others = sorted({g.name for g in mine} - {key})
        result.append(Company(key, shown, others, sorted(alike.get(key, ())), apart, mine))
    return sorted(result, key=lambda c: (-c.size, c.key))


TOP = 30  # 人が名前を見る会社の数。web/src/donation.ts の、始めに出す数と同じ


@dataclass(frozen=True)
class Look:
    """人が見る所の決まり。区分ごとに違う。始めの値は、会社・団体のもの。"""

    top: int | None = None  # 名前を見る数。None なら TOP
    short: int = 0  # 2つともこの字数までの似た名前は、聞かない


@dataclass(frozen=True)
class Targets:
    """人が見る所。"""

    names: frozenset[str]  # 会社（Company.key）
    pairs: tuple[tuple[str, str], ...]
    skipped: int = 0  # まとめると上位が変わるが、名前が短いので聞かない組の数


_COMPANY_LOOK = Look()


def targets(
    groups: Sequence[Company],
    pairs: Iterable[tuple[str, str]],
    joined: Joined,
    look: Look = _COMPANY_LOOK,
) -> Targets:
    """上位の会社（最後と同じ額も入れる）、「確かめ中」、まとめると上位の顔ぶれか額が変わる組。

    組は2つずつ見る。まとめた組は1つの会社として、残りの組をもう一度見る。
    """
    top = TOP if look.top is None else look.top
    sizes = {c.key: c.size for c in groups}
    last = sorted(sizes.values(), reverse=True)[top - 1] if len(sizes) >= top else 0
    names = {c.key for c in groups if c.size >= last or c.name is None}
    # いま残っている名前どうしで聞く。もうまとめた名前で聞くと、選んだ名前と違う名前が残る
    links: set[tuple[str, str]] = set()
    short: set[tuple[str, str]] = set()
    for pair in pairs:
        one, other = sorted(map(joined.root, pair))
        # 片方が上位にあれば、足した額も必ず届く
        if sizes[one] + sizes[other] >= last:
            # 字数は、似ていると分かった名前で見る。まとめた先の長い名前で見ると、短い組まで聞く
            (short if max(map(len, pair)) <= look.short else links).add((one, other))
    asked = sorted(links)
    return Targets(frozenset(names.union(*asked)), tuple(asked), len(short - links))


# ---- 人の記録を当てた、団体ごとの今


@dataclass(frozen=True)
class View:
    section: Section
    total: int  # 総括表の、その区分の寄附の額
    checked: SectionCheck
    gifts: list[Gift]
    groups: list[Company]
    joined: Joined
    targets: Targets
    used: frozenset[Spot]  # 使えた名前の記録
    basis: str  # 金額を「検算済み」にするときの前提の指紋
    refused: tuple[str, ...]  # 「検算済み」にできないわけ
    summed: bool

    @property
    def key(self) -> tuple[str, str]:
        return self.section.year, self.section.org


@dataclass(frozen=True)
class Stated:
    """総括表の、その区分の寄附の額。確認の画面で直したあとのもの。"""

    value: Value
    source: str  # 総括表のある PDF とページと、その PDF の中身の指紋
    moved: bool = False  # 額を読んだあとに、PDF が替わったか


def sum_basis(section: Section, reads: Reads, total: int, source: str) -> str:
    parts: list[object] = [total, source, section.unknown]
    for place in section.places:
        read = reads.get(place)
        parts += [*place, read.sha256 if read else "", read.stopped if read else UNREADABLE]
        parts += _lines_basis(read.lines if read else ())
    return digest(parts)


NO_PAGES = "明細のページが無い"


def _refused(
    section: Section,
    reads: Reads,
    gifts: Iterable[Gift],
    checked: SectionCheck,
    stated: Stated | None,
) -> tuple[str, ...]:
    """総括表と1円まで合い、読めない行も読めていないページも無い、と言えないわけ。"""
    rows = [x for x in _all_lines(section, reads) if x.kind is Kind.ROW]
    found = {
        NO_PAGES: not section.places,
        "まだ読めていないページがある": None in checked.pages.values(),
        "種類の分からない明細のページがある": section.unknown > 0,
        "読めない金額・名前・日付の行がある": any(
            x.amount is None or not x.name or not x.date for x in rows
        )
        or any(not gift.name for gift in gifts),  # だれの続きか決まらない「〃」
        f"明細と総括表が「{checked.result}」": checked.result is not Result.MATCH,
        "総括表の額が、確認の画面で別の額になっている": stated is None
        or stated.value != checked.total,
        "総括表の PDF が、額を読んだあとに替わっている": stated is not None and stated.moved,
    }
    return tuple(why for why, bad in found.items() if bad)


def view_of(
    section: Section,
    reads: Reads,
    total: int,
    stated: Stated | None,
    reviews: DonationReviews,
    look: Look = _COMPANY_LOOK,
) -> View:
    key = section.year, section.org
    checked = check(section, reads, total)
    gifts, used = with_names(gifts_of(section, reads), reads, reviews.names)
    joined = join_names(key, gifts, reads, reviews.pairs)
    groups = companies(gifts, joined)
    basis = sum_basis(section, reads, total, stated.source if stated else "")
    refused = _refused(section, reads, gifts, checked, stated)
    record = reviews.sums.get(key)
    summed = bool(record) and record == SumReview(*key, total, basis) and not refused
    return View(
        *(section, total, checked, gifts, groups, joined),
        targets(groups, similar_pairs(gifts, joined), joined, look),
        *(frozenset(used), basis, refused, summed),
    )


def review_problems(
    views: Iterable[View], reviews: DonationReviews, records: Records = COMPANY_RECORDS
) -> list[str]:
    """使っていない記録の知らせ。名前は出さず、ファイルの行の番号と、分かっているページだけを書く。"""
    views = list(views)
    used = {spot for view in views for spot in view.used}
    places = {place for view in views for place in view.section.places}
    result = []
    for number, spot in enumerate(reviews.names, start=2):
        if spot not in used:
            at = f"（{spot[0]} の {spot[1]} ページ）" if spot[:2] in places else ""
            result.append(
                "名前を確認したあとに読みか PDF が変わったので、未確認に戻した: "
                f"{records.names} の {number} 行目{at}"
            )
    joined = {key for view in views for key in view.joined.used}
    conflicts = {key for view in views for key in view.joined.conflicts}
    for number, pair in enumerate(reviews.pairs, start=2):
        if pair in conflicts:
            result.append(
                f"「{records.same}」の記録が、ほかの記録と食い違うので使っていない: "
                f"{records.pairs} の {number} 行目"
            )
        elif pair not in joined:
            result.append(
                "似た名前の組を決めたあとに、名前か書いてある所が変わったので、未確認に戻した: "
                f"{records.pairs} の {number} 行目"
            )
    summed = {view.key for view in views if view.summed}
    for number, org in enumerate(reviews.sums, start=2):
        if org not in summed:
            result.append(
                f"「{SUMMED}」にしたあとに前提が変わったので、金額を未確認に戻した: "
                f"{records.sums} の {number} 行目"
            )
    return result


def make_screen(
    sources: Sources,
    years: Mapping[str, list[Listing]],
    views: Iterable[View],
    reads: Reads,
) -> dict[str, Any]:
    """本部と政治資金団体は別の行。足した額は作らない。"""
    listings = {(year, x.org): x for year, x in report_listings(dict(years))}
    orgs = []
    for view in views:
        section, checked, gifts = view.section, view.checked, view.gifts
        listing = listings[section.year, section.org]
        party = party_of(sources, listing.role, listing.org)
        if party == UNKNOWN:
            raise FetchError(f"どの党の団体か分からない: {listing.org}")
        parts = {file.name: part for part, file in enumerate(listing.files, 1)}
        state = SUMMED if view.summed else str(Status.UNCONFIRMED)

        def spot(place: Place, parts: Mapping[str, int] = parts) -> dict[str, Any]:
            return {"part": parts[place[0]], "page": place[1]}

        def number(
            amount: int | None, place: Place, way: Way, state: str = state
        ) -> dict[str, Any]:
            return {"amount": amount, **spot(place), "method": str(way), "status": state}

        def row(gift: Gift) -> dict[str, Any]:
            return {**number(gift.amount, gift.place, gift.way), "date": gift.date}

        others = [
            number(line.amount, place, reads[place].way)
            for place in section.places
            for line in _lines_of(reads, place) or []
            if line.kind is Kind.OTHER
        ]
        # 合わないページは、あるときだけ書く。無ければ、データのファイルは変わらない
        off = [p for p, x in checked.pages.items() if x and x.result is Result.MISMATCH]
        unnamed = [g for g in gifts if not g.name]
        kept = [*unnamed, *(gift for company in view.groups for gift in company.gifts)]
        shown = sum(g.amount or 0 for g in kept) + sum(x["amount"] or 0 for x in others)
        if len(kept) != len(gifts) or shown != _sum(_all_lines(section, reads)):
            raise FigureError(f"まとめた寄附が、読んだ行と合わない: {section.year} {section.org}")
        orgs.append(
            {
                "year": section.year,
                "party": party,
                "role": listing.role,
                "org": section.org,
                "total": view.total,
                "result": str(checked.result),
                "sum": state,
                "pages": len(section.places),
                "unsorted": section.unknown,
                "unread": [spot(p) for p, page in checked.pages.items() if page is None],
                **({"off": [spot(p) for p in off]} if off else {}),
                "others": others,
                "unnamed": [row(g) for g in unnamed],
                "companies": [
                    {
                        "name": c.name,
                        "names": c.names,
                        "status": str(c.status),
                        "similar": c.similar,
                        "apart": c.apart,
                        "gifts": [row(g) for g in c.gifts],
                    }
                    for c in view.groups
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


def _stated(digests: Mapping[str, str], item: str = SUMMARY_ITEM) -> dict[tuple[str, str], Stated]:
    return {
        (f.year, f.org): Stated(
            f.value, f"{f.pdf} {f.page} {f.sha256}", moved=digests.get(f.pdf) != f.sha256
        )
        for f in load_figures()
        if f.item == item
    }


def views_now(reviews: DonationReviews) -> tuple[list[View], Reads, list[str]]:
    """今のファイルに記録を当てた、読む年の団体の全部と、使った読みと、知らせ。"""
    sections = sections_of(load_all())
    digests = _digests()
    reads, notes = settle(sections, digests, load_reads(DONATIONS_FILE), {}, ({}, {}))
    expected, stated = _expected(), _stated(digests)
    views = [
        view_of(s, reads, expected[s.year, s.org], stated.get((s.year, s.org)), reviews)
        for s in sections
    ]
    return views, reads, notes + review_problems(views, reviews)


def make_from_files() -> dict[str, Any]:
    views, reads, notes = views_now(load_donation_reviews())
    for note in notes:
        print(f"要確認 {note}")
    return screen_of(views, reads)


def screen_of(views: Iterable[View], reads: Reads) -> dict[str, Any]:
    return make_screen(load_sources(SOURCES_FILE), load_files(FILES_FILE), views, reads)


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
    lines: Iterable[str],
    sections: Iterable[Section],
    digests: Mapping[str, str],
    old: Reads,
    *,
    donor: Donor = Donor.COMPANY,
    way: Way = Way.TALK,
) -> Reads:
    """会話か人の読みを足した全部。1行でも合わなければ止める。エラーには、渡された文字を書かない。"""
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
                raise FigureError(f"{at} 行目：{donor}の寄附の明細のページではない")
            before = old.get(now)
            if now in added or (before and before.sha256 == digests[now[0]]):
                raise FigureError(f"{at} 行目：もう読んである")
            added[now] = PageRead(digests[now[0]], way)
            continue
        if now is None or len(cells) != 4:
            raise FigureError(f"{at} 行目：種類・名前・金額・日付の4つの欄ではない")
        kind, name, amount, date = cells
        # 会話で読めなかった名前は「（読めない）」、金額と日付は「読めない」と書く
        name = re.sub(r"\s", "", unicodedata.normalize("NFKC", name))
        name = _NO_NAME if name == unicodedata.normalize("NFKC", _NO_NAME) else name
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
        reads, _ = settle(sections, digests, reads, {}, ({}, {}))
        _, _, notes = views_now(load_donation_reviews())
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
