"""収支報告書の全ページを「読む・合計だけ・読まない・不明」に仕分ける。

python -m seiji_shikin.sorting           年と団体ごとの、ページ数の表を出す
python -m seiji_shikin.sorting pages     読むページと不明のページを、総務省の URL と一緒に出す
python -m seiji_shikin.sorting all       読まないページも出す

確かめていないページを文字読み取りや画像にしないための入口（require_readable）もここにある。
"""

import argparse
import csv
import hashlib
import json
import sys
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from itertools import groupby, pairwise
from pathlib import Path

from seiji_shikin.collect import (
    FILES_FILE,
    LOCAL,
    MANIFEST_FILE,
    REPORT,
    Listing,
    load_files,
    pad,
)
from seiji_shikin.fetch import FetchError, Store, write_whole

FORMS_FILE = Path("data/forms.json")
DONORS_FILE = Path("data/donors.json")
SEEN_FILE = Path("data/seen_forms.tsv")
PDFS = LOCAL / "pdf"

DONATION = 7
# 全体を読む集計表：総括表・事業の収入・支出の総括表
WHOLE = frozenset({2, 3, 13})
# その他の収入は、摘要の欄に個人の名前が載ることがある。income.py だけで扱い、全体の画像は作らない
OTHER_INCOME = 6
# 借入先は個人のことがあり、交付金は支部ごとの行が要らないので、最後のページの合計だけを読む
TOTAL_ONLY = frozenset({4, 5})
FORM_NAMES = {
    1: "表紙",
    2: "収支の総括表",
    3: "事業による収入",
    4: "借入金",
    5: "本部・支部からの交付金",
    6: "その他の収入",
    7: "寄附の内訳",
    10: "特定パーティーの対価",
    13: "支出の総括表",
    14: "経常経費の内訳",
    15: "政治活動費の内訳",
    16: "本部・支部への交付金",
    17: "資産等の総括表",
    18: "資産等の内訳",
    20: "宣誓書",
}
LAST_FORM = 20
# 会社・団体と政治団体の明細を読むのは、最初の版ではこの年だけ
DETAIL_YEARS = frozenset({"R7"})


class NotConfirmedError(Exception):
    """読んでよいと確かめていないページなので、文字読み取りにも画像にもしない。"""


class Donor(StrEnum):
    PERSON = "個人"
    COMPANY = "会社・団体"
    POLITICAL = "政治団体"


class Verdict(StrEnum):
    READ = "読む"
    TOTAL = "合計だけ"
    SKIP = "読まない"
    UNKNOWN = "不明"


@dataclass(frozen=True)
class FormRecord:
    """1つの PDF の、ページごとの様式の番号。読めなかったページは None。"""

    sha256: str
    forms: tuple[int | None, ...]


@dataclass(frozen=True)
class DonorRecord:
    """1つの PDF の、寄附の明細のページごとの区分。手がかりが足りないページは None。"""

    sha256: str
    donors: dict[int, Donor | None]


@dataclass(frozen=True)
class Page:
    pdf: str
    page: int
    form: int | None
    verdict: Verdict
    reason: str


def load_forms(path: Path) -> dict[str, FormRecord]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text("utf-8"))
    return {k: FormRecord(v["sha256"], tuple(v["forms"])) for k, v in data.items()}


_SEEN_COLUMNS = ("pdf", "page", "form", "sha256")


def load_seen(path: Path) -> list[tuple[str, int, int, str]]:
    """人が手で書く表。エラーには行の番号だけを出す。書いた文字は、名前かもしれない。

    並びは、ファイルに書いてある順。1つ目が2行目。
    """
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, delimiter="\t")
        if tuple(reader.fieldnames or ()) != _SEEN_COLUMNS:
            raise FetchError(f"{path} の列が違う")
        for number, row in enumerate(reader, start=2):
            if reader.line_num != number:
                raise FetchError(f"{path} の {number} 行目が空か、1つの行に収まっていない")
            if None in row or None in row.values():
                raise FetchError(f"{path} の {number} 行目の欄の数が違う")
            try:
                rows.append((row["pdf"], int(row["page"]), int(row["form"]), row["sha256"]))
            except ValueError:
                raise FetchError(f"{path} の {number} 行目に、決めていない言葉がある") from None
    return rows


def with_seen(forms: dict[str, FormRecord], path: Path) -> dict[str, FormRecord]:
    """ソフトが読めず、人か会話が目で見て決めた番号を入れる。PDF が替わっていたら止まる。"""
    result = dict(forms)
    for number, (name, page, form, sha256) in enumerate(load_seen(path), start=2):
        record = result.get(name)
        if record is None or record.sha256 != sha256 or not 1 <= page <= len(record.forms):
            raise FetchError(f"{path} の {number} 行目が、今の PDF と合わない")
        if not 1 <= form <= LAST_FORM:
            raise FetchError(f"{path} の {number} 行目の、様式の番号が違う")
        seen = [*record.forms]
        seen[page - 1] = form
        result[name] = FormRecord(record.sha256, tuple(seen))
    return result


def load_donors(path: Path) -> dict[str, DonorRecord]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text("utf-8"))
    return {
        name: DonorRecord(
            value["sha256"],
            {int(page): Donor(d) if d else None for page, d in value["donors"].items()},
        )
        for name, value in data.items()
    }


def save_records(records: dict[str, FormRecord] | dict[str, DonorRecord], path: Path) -> None:
    """1つの PDF を1行にする。"""
    lines = [
        f"{json.dumps(name, ensure_ascii=False)}: {json.dumps(vars(record), ensure_ascii=False)}"
        for name, record in sorted(records.items())
    ]
    text = ",\n".join(lines)
    write_whole(path, ("{\n" + text + "\n}\n").encode())


def settle(forms: Iterable[int | None]) -> list[int | None]:
    """1つの報告書の番号の並びを確かめる。番号は後ろへ進むだけなので、戻る所は読み違い。

    読めなかったページも、前後が同じ番号なら、その番号と分かる。1ページ目は表紙、終わりは宣誓書など。
    """
    result = list(forms)
    kept = _surely_rising(result)
    result = [form if index in kept else None for index, form in enumerate(result)]
    known = [index for index, form in enumerate(result) if form is not None]
    if not known:
        return result
    for before, after in pairwise(known):
        if result[before] == result[after]:
            result[before:after] = [result[before]] * (after - before)
    first = result[known[0]]
    if first is not None and first <= 2:
        result[:1] = [1] if known[0] else result[:1]
    last = result[known[-1]]
    if last is not None and last >= 17:
        result[known[-1] + 1 :] = [LAST_FORM] * (len(result) - known[-1] - 1)
    return result


def _surely_rising(forms: list[int | None]) -> set[int]:
    """戻らずに進む、いちばん長い並びに必ず入る位置。並びが1つに決まらない所は入れない。"""
    known = [(index, form) for index, form in enumerate(forms) if form is not None]
    before = _lengths([form for _, form in known])
    after = _lengths([-form for _, form in reversed(known)])[::-1]
    longest = max(before, default=0)
    # 長さが足りる位置のうち、何番目かが同じものがほかに無ければ、必ず通る
    on_way = [
        (rank, index)
        for (index, _), rank, rest in zip(known, before, after, strict=True)
        if rank + rest - 1 == longest
    ]
    count = Counter(rank for rank, _ in on_way)
    return {index for rank, index in on_way if count[rank] == 1}


def _lengths(values: list[int]) -> list[int]:
    """それぞれの位置で終わる、戻らない並びの長さ。"""
    ends: list[int] = []
    lengths = []
    for value in values:
        place = bisect_right(ends, value)
        ends[place : place + 1] = [value]
        lengths.append(place + 1)
    return lengths


def sort_listing(
    year: str, names: list[str], forms: dict[str, FormRecord], donors: dict[str, DonorRecord]
) -> list[Page]:
    """1つの報告書（いくつかの PDF に分かれている）の、全ページの仕分け。"""
    places = [(name, page) for name in names for page in range(1, len(forms[name].forms) + 1)]
    settled = settle(form for name in names for form in forms[name].forms)
    pages = []
    for index, ((name, page), form) in enumerate(zip(places, settled, strict=True)):
        following = settled[index + 1] if index + 1 < len(settled) else LAST_FORM
        verdict, reason = _judge(year, name, page, form, following, donors)
        pages.append(Page(name, page, form, verdict, reason))
    return pages


def _judge(
    year: str,
    name: str,
    page: int,
    form: int | None,
    following: int | None,
    donors: dict[str, DonorRecord],
) -> tuple[Verdict, str]:
    if form is None:
        return Verdict.UNKNOWN, "様式の番号が分からない"
    if form in WHOLE or form == OTHER_INCOME:
        return Verdict.READ, FORM_NAMES[form]
    if form in TOTAL_ONLY and following is None:
        return Verdict.UNKNOWN, f"{FORM_NAMES[form]}：最後のページか分からない"
    if form in TOTAL_ONLY and following != form:
        return Verdict.TOTAL, FORM_NAMES[form]
    if form != DONATION:
        return Verdict.SKIP, FORM_NAMES.get(form, f"その{form}")
    if year not in DETAIL_YEARS:
        return Verdict.SKIP, "寄附の内訳（明細を読む年ではない）"
    record = donors.get(name)
    donor = record.donors.get(page) if record else None
    if donor is None:
        return Verdict.UNKNOWN, "寄附者の区分が確かめられない"
    if donor is Donor.PERSON:
        return Verdict.SKIP, "寄附の内訳：個人"
    return Verdict.READ, f"寄附の内訳：{donor}"


def report_listings(years: dict[str, list[Listing]]) -> Iterator[tuple[str, Listing]]:
    """中身を読む報告書（収支報告書）。使途等報告書は、保存するだけで読まない。"""
    for year, listings in years.items():
        for listing in listings:
            if listing.kind == REPORT:
                yield year, listing


def sort_all(
    years: dict[str, list[Listing]],
    store: Store,
    forms: dict[str, FormRecord],
    donors: dict[str, DonorRecord],
) -> dict[tuple[str, str], list[Page]]:
    result = {}
    for year, listing in report_listings(years):
        names = [file.name for file in listing.files]
        for name in names:
            record = store.records.get(name)
            if record is None or name not in forms:
                raise FetchError(f"様式の番号をまだ読んでいない: {name}")
            if forms[name].sha256 != record.sha256 or len(forms[name].forms) != record.pages:
                raise FetchError(f"番号を読んだあとに PDF が替わっている: {name}")
            if name in donors and donors[name].sha256 != record.sha256:
                raise FetchError(f"区分を分けたあとに PDF が替わっている: {name}")
        result[year, listing.org] = sort_listing(year, names, forms, donors)
    if not result:
        raise FetchError("報告書の一覧が無い。collect の list を動かす")
    return result


def load_sorted() -> dict[tuple[str, str], list[Page]]:
    """ソフトの結果だけの仕分け。区分の「不明」は、不明のまま。"""
    result = sort_all(
        load_files(FILES_FILE),
        Store(LOCAL, MANIFEST_FILE),
        with_seen(load_forms(FORMS_FILE), SEEN_FILE),
        load_donors(DONORS_FILE),
    )
    check_seen(result, SEEN_FILE)
    return result


def load_all() -> dict[tuple[str, str], list[Page]]:
    # 区分の「不明」を、人の答えと金額で決める所は、このファイルの部品を使うので、ここで読み込む
    from seiji_shikin.unsorted import with_answers

    return with_answers(load_sorted())


def check_seen(sorted_pages: dict[tuple[str, str], list[Page]], path: Path) -> None:
    """目で見て決めた番号が、並びの確かめで捨てられていないか。"""
    found = {(p.pdf, p.page): p.form for pages in sorted_pages.values() for p in pages}
    for number, (name, page, form, _) in enumerate(load_seen(path), start=2):
        if found.get((name, page), form) != form:
            raise FetchError(f"{path} の {number} 行目の番号が、前後の番号と合わない")


@lru_cache(maxsize=1)
def _readable() -> tuple[dict[tuple[str, int], Page], dict[str, str]]:
    pages = {(p.pdf, p.page): p for listed in load_all().values() for p in listed}
    return pages, {name: r.sha256 for name, r in load_forms(FORMS_FILE).items()}


@lru_cache(maxsize=64)
def _digest(path: Path, size: int, changed: int) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_same(path: Path, sha256: str) -> None:
    stat = path.stat()
    if _digest(path, stat.st_size, stat.st_mtime_ns) != sha256:
        raise FetchError(f"PDF の中身が、取ったときと違う: {path.name}")


def require_readable(pdf: Path, page: int, *forms: int) -> None:
    """全体を読んでよいページだけを通す。一覧に無い PDF や、中身が替わった PDF も断る。"""
    path = pdf.resolve()
    if not path.is_relative_to(PDFS.resolve()):
        raise NotConfirmedError(f"{PDFS}/ の PDF ではない")
    name = path.relative_to(PDFS.resolve()).as_posix()
    try:
        pages, digests = _readable()
    except FetchError as error:
        raise NotConfirmedError(str(error)) from error
    found = pages.get((name, page))
    if found is None:
        raise NotConfirmedError(f"仕分けの一覧に無い: {name} の {page} ページ")
    if found.verdict is not Verdict.READ:
        raise NotConfirmedError(
            f"読むページではない（{found.verdict}：{found.reason}）: {name} の {page} ページ"
        )
    if found.form not in forms:
        raise NotConfirmedError(f"様式が違う（その{found.form}）: {name} の {page} ページ")
    try:
        check_same(path, digests[name])
    except (FetchError, OSError) as error:
        raise NotConfirmedError(f"PDF の中身が、仕分けたときと違う: {name}") from error


def require_donor(name: str, page: int, donor: Donor) -> None:
    """寄附の明細のうち、この区分と決まったページだけを通す。"""
    found = _readable()[0].get((name, page))
    if found is None or found.reason != f"寄附の内訳：{donor}":
        raise NotConfirmedError(
            f"寄附者の区分が「{donor}」のページではない: {name} の {page} ページ"
        )


# 会話で読む見込み。ソフトで読む明細のうち、読み直しが要る割合（少ない＝実績、多い＝目安の上限）
_LOW, _HIGH = 0.033, 0.20
LIMIT = 700


def print_table(sorted_pages: dict[tuple[str, str], list[Page]]) -> bool:
    """年と団体ごとの表。収支の総括表が無い団体があれば False。"""
    widths = (4, 26, 8, 8, 8, 8, 10, 8)
    titles = ("年", "団体", "全部", "集計表", "明細", "合計", "読まない", "不明")
    print("  ".join(pad(t, w) for t, w in zip(titles, widths, strict=True)))
    complete = True
    sums: Counter[str] = Counter()
    for (year, org), pages in sorted_pages.items():
        count = Counter(p.verdict for p in pages)
        detail = sum(p.verdict is Verdict.READ and p.form == DONATION for p in pages)
        cells = {
            "全部": len(pages),
            "集計表": count[Verdict.READ] - detail,
            "明細": detail,
            "合計": count[Verdict.TOTAL],
            "読まない": count[Verdict.SKIP],
            "不明": count[Verdict.UNKNOWN],
        }
        sums.update(cells)
        row = (year, org, *(str(value) for value in cells.values()))
        print("  ".join(pad(t, w) for t, w in zip(row, widths, strict=True)))
        if not any(p.form == 2 for p in pages):
            complete = False
            print("      要確認 収支の総括表のページが見つからない")
        if not any(p.form == 13 for p in pages):
            print("      要確認 支出の総括表のページが見つからない（支出が0円なら、もともと無い）")
    row = ("合計", "", *(str(value) for value in sums.values()))
    print("  ".join(pad(t, w) for t, w in zip(row, widths, strict=True)))
    tables = sums["集計表"] + sums["合計"]
    low, high = (round(sums["明細"] * rate) + tables for rate in (_LOW, _HIGH))
    print(
        f"会話で読む見込み：{low}〜{high} ページ"
        f"（集計表と合計の全部 {tables}、明細の {_LOW:.1%}〜{_HIGH:.0%}）"
    )
    if high > LIMIT:
        print(f"要確認 会話で読む見込みが {LIMIT} ページを超える")
    return complete


def print_pages(
    sorted_pages: dict[tuple[str, str], list[Page]], urls: dict[str, str], *, everything: bool
) -> None:
    """続くページは1行にまとめる。URL は、ブラウザで始めのページが開く形。"""
    for listed in sorted_pages.values():
        keyed = groupby(listed, key=lambda p: (p.pdf, p.form, p.verdict, p.reason))
        for (pdf, form, verdict, reason), run in keyed:
            if verdict is Verdict.SKIP and not everything:
                continue
            numbers = [p.page for p in run]
            span = f"p{numbers[0]}" + (f"-{numbers[-1]}" if len(numbers) > 1 else "")
            url = f"{urls[pdf]}#page={numbers[0]}"
            print(f"{verdict}\t{pdf}\t{span}\tその{form or '？'}\t{reason}\t{url}")


def main() -> int:
    parser = argparse.ArgumentParser(description="収支報告書のページを仕分けた結果を出す")
    parser.add_argument("what", nargs="?", choices=["table", "pages", "all"], default="table")
    args = parser.parse_args()
    try:
        sorted_pages = load_all()
    except FetchError as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1
    if args.what != "table":
        listings = report_listings(load_files(FILES_FILE))
        urls = {file.name: file.url for _, listing in listings for file in listing.files}
        print_pages(sorted_pages, urls, everything=args.what == "all")
        return 0
    return 0 if print_table(sorted_pages) else 1


if __name__ == "__main__":
    # 直に動かすと、このファイルが2つに分かれ、unsorted.py の側の Verdict と別の物になる
    from seiji_shikin.sorting import main as only_main

    sys.exit(only_main())
