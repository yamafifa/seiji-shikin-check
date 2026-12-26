"""寄附者の区分が「不明」のページを、人の答えと金額の2つの手がかりで、政治団体と決める。

python -m seiji_shikin.unsorted check   どのページが決まり、どこが足りないかと、答えを書く行を出す
python -m seiji_shikin.unsorted read    人が「政治団体」と答えたページの、金額の欄の数字を読む

人は、総務省の PDF の1段目の「寄附者の区分」だけを見て、data/seen_donors.tsv に答えを書く。
次の全部がそろったときだけ、政治団体のページとして開く。1つでも欠ければ「不明」のまま。
1. 答えが「政治団体」で、見たときの PDF と今の PDF が同じ
2. ソフトの結果が「不明」。個人や会社・団体と決まったページは、ここでは変えられない
3. 前と後ろの、区分の決まったページが、どちらも政治団体
4. その団体の、決まった政治団体のページの小計と「その他の寄附」に、「不明」のページの小計を
   全部足すと、総括表の額と1円まで同じになる。そうなる数の組が1つだけ
"""

import argparse
import csv
import io
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import islice, product
from pathlib import Path

from seiji_shikin.collect import LOCAL, MANIFEST_FILE
from seiji_shikin.fetch import FetchError, Store, one_writer, write_whole
from seiji_shikin.figures import FigureError
from seiji_shikin.lines import Kind
from seiji_shikin.ocr import OcrError, stop_cleanly
from seiji_shikin.sorting import DETAIL_YEARS, DONATION, PDFS, Donor, Page, Verdict, check_same

ANSWERS_FILE = Path("data/seen_donors.tsv")
AMOUNTS_FILE = Path("data/unsorted_amounts.tsv")
READS_FILE = Path("data/readings/political.tsv")
_ANSWER_COLUMNS = ("pdf", "page", "donor", "sha256")
_AMOUNT_COLUMNS = ("pdf", "page", "amounts", "sha256")
_MOST = 5000  # 数の組がこれより多ければ、たまたま合うことがあるので決めない

Place = tuple[str, int]
Sorted = dict[tuple[str, str], list[Page]]


@dataclass(frozen=True)
class Clues:
    """手がかりの全部。digests は、今の PDF の指紋。"""

    digests: Mapping[str, str]
    answers: Mapping[Place, tuple[Donor, str]]
    amounts: Mapping[Place, tuple[frozenset[int], str]]
    subtotals: Mapping[Place, tuple[int | None, str]]  # 決まったページの、小計とその他の寄附の和
    totals: Mapping[tuple[str, str], int]  # 総括表の、政治団体の寄附の額


def _rows(path: Path, columns: tuple[str, ...]) -> list[dict[str, str]]:
    """人が手で書くこともある表。エラーには行の番号だけを出す。"""
    if not path.exists():
        return []
    try:
        path.read_text(encoding="utf-8")
    except UnicodeError:
        raise FetchError(f"{path} の文字コードが UTF-8 でない") from None
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, delimiter="\t")
        if tuple(reader.fieldnames or ()) != columns:
            raise FetchError(f"{path} の列が違う")
        rows = []
        for number, row in enumerate(reader, start=2):
            if reader.line_num != number:
                raise FetchError(f"{path} の {number} 行目が空か、1つの行に収まっていない")
            if None in row or None in row.values():
                raise FetchError(f"{path} の {number} 行目の欄の数が違う")
            rows.append(row)
    return rows


def load_answers(path: Path) -> dict[Place, tuple[Donor, str]]:
    result: dict[Place, tuple[Donor, str]] = {}
    for number, row in enumerate(_rows(path, _ANSWER_COLUMNS), start=2):
        try:
            place, answer = (row["pdf"], int(row["page"])), Donor(row["donor"])
        except ValueError:
            raise FetchError(f"{path} の {number} 行目に、決めていない言葉がある") from None
        if place in result:
            raise FetchError(f"{path} に同じページが2つある: {number} 行目")
        result[place] = answer, row["sha256"]
    return result


def load_amounts(path: Path) -> dict[Place, tuple[frozenset[int], str]]:
    result: dict[Place, tuple[frozenset[int], str]] = {}
    for number, row in enumerate(_rows(path, _AMOUNT_COLUMNS), start=2):
        try:
            place = row["pdf"], int(row["page"])
            amounts = frozenset(map(int, row["amounts"].split()))
        except ValueError:
            raise FetchError(f"{path} の {number} 行目に、決めていない言葉がある") from None
        if place in result:
            raise FetchError(f"{path} に同じページが2つある: {number} 行目")
        result[place] = amounts, row["sha256"]
    return result


def save_amounts(path: Path, amounts: Mapping[Place, tuple[frozenset[int], str]]) -> None:
    file = io.StringIO()
    writer = csv.writer(file, delimiter="\t", lineterminator="\n")
    writer.writerow(_AMOUNT_COLUMNS)
    for (pdf, page), (found, sha256) in sorted(amounts.items()):
        writer.writerow([pdf, page, " ".join(map(str, sorted(found))), sha256])
    write_whole(path, file.getvalue().encode())


def _check_answers(answers: Mapping[Place, tuple[Donor, str]]) -> None:
    """人が手で書いて git に入れる表なので、名前やメモが紛れたら止める。書いてある字は出さない。"""
    for number, ((pdf, page), (_, sha256)) in enumerate(answers.items(), start=2):
        if not re.fullmatch(r"R[0-9]+/[^/\s]+/[^/\s]+\.pdf", pdf) or page < 1:
            raise FetchError(f"{ANSWERS_FILE} の {number} 行目の pdf か page の形が違う")
        if not re.fullmatch("[0-9a-f]{64}", sha256):
            raise FetchError(f"{ANSWERS_FILE} の {number} 行目の sha256 が、PDF の指紋の形でない")


def _unused(sorted_pages: Sorted, clues: Clues) -> list[int]:
    """PDF が替わったか、「不明」のページでないので、使っていない答えの行の番号。"""
    asked = {
        (pages[at].pdf, pages[at].page) for pages in sorted_pages.values() for at in unknown(pages)
    }
    return [
        number
        for number, (place, (_, sha256)) in enumerate(clues.answers.items(), start=2)
        if place not in asked or clues.digests.get(place[0]) != sha256
    ]


def unknown(pages: Sequence[Page]) -> list[int]:
    """寄附の明細かもしれない「不明」のページの、並びの番号。"""
    return [
        at
        for at, page in enumerate(pages)
        if page.form in (DONATION, None) and page.verdict is Verdict.UNKNOWN
    ]


def waiting(pages: Sequence[Page]) -> list[int]:
    """区分が「不明」で、前後の決まったページがどちらも政治団体の、並びの番号。"""
    political = f"寄附の内訳：{Donor.POLITICAL}"
    result = []
    for at, page in enumerate(pages):
        if page.form != DONATION or page.verdict is not Verdict.UNKNOWN:
            continue
        around = [
            next((p for p in side if p.verdict is not Verdict.UNKNOWN), None)
            for side in (reversed(pages[:at]), pages[at + 1 :])
        ]
        if all(p and p.form == DONATION and p.reason == political for p in around):
            result.append(at)
    return result


def refusal(key: tuple[str, str], pages: Sequence[Page], clues: Clues) -> str:
    """この団体の「不明」のページを開けないわけ。開けるなら空。"""
    unsorted = unknown(pages)
    if waiting(pages) != unsorted:
        return "前後が政治団体のページだと決まらない「不明」のページがある"
    places = [(pages[at].pdf, pages[at].page) for at in unsorted]
    for place in places:
        now = clues.digests.get(place[0])
        answer = clues.answers.get(place)
        if answer is None:
            return "人がまだ区分の欄を見ていないページがある"
        if now is None or answer[1] != now:
            return "区分の欄を見たあとに、PDF が替わっている"
        if answer[0] is not Donor.POLITICAL:
            return "人が、政治団体ではないと答えたページがある"
        if clues.amounts.get(place, (frozenset(), ""))[1] != now:
            return "金額の欄をまだ読んでいないか、読んだあとに PDF が替わっている"
    known = 0
    for p in pages:
        if p.form == DONATION and p.reason == f"寄附の内訳：{Donor.POLITICAL}":
            amount, sha256 = clues.subtotals.get((p.pdf, p.page), (None, ""))
            if amount is None or sha256 != clues.digests.get(p.pdf):
                return "決まったページに、小計の読めないものがある"
            known += amount
    choices = [sorted(clues.amounts[place][0]) for place in places]
    left = clues.totals.get(key, 0) - known
    groups = list(islice(product(*choices), _MOST + 1))
    if len(groups) > _MOST or sum(sum(group) == left for group in groups) != 1:
        return "小計を足しても、総括表の額と1円まで合うと言えない"
    return ""


def apply(sorted_pages: Sorted, clues: Clues) -> Sorted:
    """決まったページを政治団体にした仕分け。答えが無い団体は、そのまま返す。"""
    result = dict(sorted_pages)
    for key, pages in sorted_pages.items():
        if key[0] not in DETAIL_YEARS or not waiting(pages) or refusal(key, pages, clues):
            continue
        new = list(pages)
        for at in waiting(pages):
            reason = f"寄附の内訳：{Donor.POLITICAL}"
            new[at] = replace(pages[at], verdict=Verdict.READ, reason=reason)
        result[key] = new
    return result


def _subtotals(path: Path) -> dict[Place, tuple[int | None, str]]:
    """政治団体の読みの、ページごとの「この頁の小計」と「その他の寄附」の和。"""
    from seiji_shikin.donations import load_reads

    try:
        reads = load_reads(path)
    except FigureError as error:
        raise FetchError(str(error)) from error
    except UnicodeError:
        raise FetchError(f"{path} の文字コードが UTF-8 でない") from None
    result: dict[Place, tuple[int | None, str]] = {}
    for place, read in reads.items():
        page = [x.amount for x in read.lines if x.kind is Kind.PAGE_TOTAL]
        other = [x.amount for x in read.lines if x.kind is Kind.OTHER]
        whole = [x for x in (*page, *other) if x is not None]
        sure = len(page) == 1 and len(other) <= 1 and len(whole) == len(page) + len(other)
        result[place] = sum(whole) if sure else None, read.sha256
    return result


def load_clues() -> Clues:
    from seiji_shikin.donors import TOTALS_FILE, load_expected

    records = Store(LOCAL, MANIFEST_FILE).records
    answers = load_answers(ANSWERS_FILE)
    _check_answers(answers)
    return Clues(
        {name: r.sha256 for name, r in records.items()},
        answers,
        load_amounts(AMOUNTS_FILE),
        _subtotals(READS_FILE),
        {key: amounts[Donor.POLITICAL] for key, amounts in load_expected(TOTALS_FILE).items()},
    )


def with_answers(sorted_pages: Sorted) -> Sorted:
    """人の答えが1つも無ければ、何も変えない。"""
    if not load_answers(ANSWERS_FILE):
        return sorted_pages
    return apply(sorted_pages, load_clues())


def _places(sorted_pages: Sorted, clues: Clues) -> list[Place]:
    """金額を読むページ。人が、今の PDF を見て「政治団体」と答えたものだけ。ほかは開かない。"""
    places = [
        (pages[at].pdf, pages[at].page)
        for (year, _), pages in sorted_pages.items()
        if year in DETAIL_YEARS
        for at in waiting(pages)
    ]
    return [p for p in places if clues.answers.get(p) == (Donor.POLITICAL, clues.digests.get(p[0]))]


def _run(command: str) -> int:
    from seiji_shikin.donors import read_totals
    from seiji_shikin.sorting import load_sorted

    pages = load_sorted()
    clues = load_clues()
    if command == "read":
        places = _places(pages, clues)
        for name in dict.fromkeys(name for name, _ in places):
            check_same(PDFS / name, clues.digests[name])
        # 金額の欄の、下から3つの数字の行だけ。名前の欄には触れない
        found = read_totals([(PDFS / name, page) for name, page in places]) if places else []
        with one_writer(LOCAL):
            amounts = {
                place: (frozenset(one), clues.digests[place[0]])
                for place, one in zip(places, found, strict=True)
            }
            # 政治団体でないと分かったページの数字は残さない
            others = {p for p, (donor, _) in clues.answers.items() if donor is not Donor.POLITICAL}
            kept = {p: v for p, v in clues.amounts.items() if p not in others}
            save_amounts(AMOUNTS_FILE, {**kept, **amounts})
        clues = load_clues()
    good = True
    unanswered: list[Place] = []
    for key, listed in pages.items():
        at = unknown(listed) if key[0] in DETAIL_YEARS else []
        if not at:
            continue
        why = refusal(key, listed, clues)
        good = good and not why
        where = "、".join(f"{listed[n].pdf} の {listed[n].page} ページ" for n in at)
        print(
            f"{' '.join(key)}: {f'不明のまま（{why}）' if why else '政治団体と決まった'}: {where}"
        )
        for place in ((listed[n].pdf, listed[n].page) for n in waiting(listed)):
            answer = clues.answers.get(place)
            if answer is None or answer[1] != clues.digests.get(place[0]):
                unanswered.append(place)
    for number in _unused(pages, clues):
        good = False
        print(f"要確認 {ANSWERS_FILE} の {number} 行目は使わない（いまの「不明」のページでない）")
        print("  同じページが下に出ていれば、その行に替える。無ければ、この行を消す")
    if unanswered:
        print(f"{ANSWERS_FILE} に書く行（donor の欄だけを、見た答えに替える）:")
        print("\t".join(_ANSWER_COLUMNS))
        for pdf, page in unanswered:
            print(f"{pdf}\t{page}\t？\t{clues.digests.get(pdf, '')}")
    return 0 if good else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="区分が「不明」の寄附の明細を、2つの手がかりで決める"
    )
    parser.add_argument("command", choices=["read", "check"])
    args = parser.parse_args()
    stop_cleanly()
    try:
        return _run(args.command)
    except (FetchError, OcrError, OSError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
