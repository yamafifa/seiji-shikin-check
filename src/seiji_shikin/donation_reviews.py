"""人が、寄附の名前を報告書と見比べた記録と、金額を「検算済み」にした記録。

会社・団体と、政治団体（political_*.tsv）で、ファイルを分ける。列と決まりは同じ。

data/readings/donation_names.tsv   名前。1行に、報告書に書いてある名前1つ（「〃」の行は持たない）
data/readings/donation_pairs.tsv   似た名前の2つが、同じ会社か別の会社か
data/readings/donation_sums.tsv    団体ごとに、明細の金額が総括表と1円まで合うと認めた記録

どれも、見たときの前提（PDF の指紋・ページ・行・名前など）と結ぶ。前提が変わった記録は、消さずに
残し、使わずに知らせる。団体の名前ではないと確かめたときは、その名前を書かない。
"""

import csv
import hashlib
import io
from collections.abc import Callable, Iterable, Mapping
from dataclasses import astuple, dataclass, field, fields
from enum import StrEnum
from pathlib import Path

from seiji_shikin.fetch import write_whole
from seiji_shikin.figures import FigureError, rows_in_order

NAMES_FILE = Path("data/readings/donation_names.tsv")
PAIRS_FILE = Path("data/readings/donation_pairs.tsv")
SUMS_FILE = Path("data/readings/donation_sums.tsv")
POLITICAL_NAMES_FILE = Path("data/readings/political_names.tsv")
POLITICAL_PAIRS_FILE = Path("data/readings/political_pairs.tsv")
POLITICAL_SUMS_FILE = Path("data/readings/political_sums.tsv")

SUMMED = "検算済み"
# 人が見て、団体の名前ではなかった。その名前は、どこにも書かない
NOT_ORGANIZATION = "（団体ではない）"

Spot = tuple[str, int, int]  # PDF・ページ・そのページの中の行の番号


class Verdict(StrEnum):
    SAME = "同じ会社"
    DIFFERENT = "別の会社"


@dataclass(frozen=True)
class Records:
    """寄附した側の区分ごとの、記録の置き場と、似た名前の組の言葉。

    言葉が違うので、片方の組の記録をもう片方の場所に置くと、読むときに止まる。
    """

    names: Path
    pairs: Path
    sums: Path
    same: str
    different: str

    def word(self, verdict: Verdict) -> str:
        return self.same if verdict is Verdict.SAME else self.different

    def verdict(self, word: str) -> Verdict:
        """決めていない言葉なら ValueError。"""
        found = {self.word(x): x for x in Verdict}
        if word not in found:
            raise ValueError
        return found[word]


COMPANY_RECORDS = Records(NAMES_FILE, PAIRS_FILE, SUMS_FILE, Verdict.SAME, Verdict.DIFFERENT)
POLITICAL_RECORDS = Records(
    *(POLITICAL_NAMES_FILE, POLITICAL_PAIRS_FILE, POLITICAL_SUMS_FILE),
    *("同じ団体", "別の団体"),
)


def check_name(text: str) -> None:
    """記録に書ける名前か。ほかは ValueError（理由だけで、打った文字は入れない）。"""
    if not text:
        raise ValueError("何も入っていません。報告書の名前を入れてください")
    if not text.isprintable() or any(x.isspace() for x in text):
        raise ValueError("名前に使えない文字があります")


@dataclass(frozen=True)
class NameReview:
    pdf: str
    page: int
    line: int
    sha256: str
    basis: str  # 見比べたときの読みの指紋（donations.name_basis）。元の読みは書かない
    name: str  # 人が報告書で見た名前。団体でなければ NOT_ORGANIZATION

    def __post_init__(self) -> None:
        if self.page < 1 or self.line < 1 or not self.pdf or not self.sha256 or not self.basis:
            raise ValueError
        check_name(self.name)

    @property
    def key(self) -> Spot:
        return self.pdf, self.page, self.line


@dataclass(frozen=True)
class PairReview:
    """first と second は、文字の順。keep は、同じ会社のときに残す名前。"""

    year: str
    org: str
    first: str
    second: str
    verdict: Verdict
    keep: str
    basis: str  # 2つの名前が書いてある所の全部の指紋

    def __post_init__(self) -> None:
        check_name(self.first)
        check_name(self.second)
        kept = (self.first, self.second) if self.verdict is Verdict.SAME else ("",)
        if not self.first < self.second or self.keep not in kept:
            raise ValueError

    @property
    def key(self) -> tuple[str, str, str, str]:
        return self.year, self.org, self.first, self.second


@dataclass(frozen=True)
class SumReview:
    year: str
    org: str
    total: int  # 認めたときの、総括表の額
    basis: str  # 総括表の額と、明細の全部の行の指紋

    def __post_init__(self) -> None:
        if self.total < 0:
            raise ValueError

    @property
    def key(self) -> tuple[str, str]:
        return self.year, self.org


@dataclass(frozen=True)
class DonationReviews:
    """並びは、ファイルに書いてある順。知らせに行の番号を使う。"""

    names: Mapping[Spot, NameReview] = field(default_factory=dict)
    pairs: Mapping[tuple[str, str, str, str], PairReview] = field(default_factory=dict)
    sums: Mapping[tuple[str, str], SumReview] = field(default_factory=dict)


def digest(parts: Iterable[object]) -> str:
    """前提の指紋。区切りが混ざらないよう、1つずつ引用符で囲んで並べる。"""
    return hashlib.sha256("\t".join(repr(str(x)) for x in parts).encode()).hexdigest()


def _whole(text: str) -> int:
    if not (text.isascii() and text.isdigit()) or text != str(int(text)):
        raise ValueError
    return int(text)


def _load[T: (NameReview, PairReview, SumReview)](
    path: Path, kind: type[T], make: Callable[[dict[str, str]], T]
) -> list[T]:
    """エラーには行の番号だけを出す。手で書いた文字は、個人の名前かもしれない。"""
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as file:
        # 「"」で次の行まで1つの欄と読むと、行がだまって消える
        reader = csv.DictReader(file, delimiter="\t", quoting=csv.QUOTE_NONE)
        names, rows = tuple(reader.fieldnames or ()), rows_in_order(path, reader)
    if names != tuple(x.name for x in fields(kind)):
        raise FigureError(f"{path} の列が違う")
    result: list[T] = []
    keys = set()
    for number, row in enumerate(rows, start=2):
        if None in row or None in row.values():
            raise FigureError(f"{path} の {number} 行目の欄の数が違う")
        try:
            review = make(row)
        except ValueError:
            raise FigureError(f"{path} の {number} 行目に、決めていない言葉がある") from None
        if review.key in keys:
            raise FigureError(f"{path} に同じ記録が2つある: {number} 行目")
        keys.add(review.key)
        result.append(review)
    return result


def _name(row: dict[str, str]) -> NameReview:
    at = _whole(row["page"]), _whole(row["line"])
    return NameReview(row["pdf"], *at, row["sha256"], row["basis"], row["name"])


def _pair(row: dict[str, str], records: Records) -> PairReview:
    return PairReview(
        row["year"],
        row["org"],
        row["first"],
        row["second"],
        records.verdict(row["verdict"]),
        row["keep"],
        row["basis"],
    )


def _sum(row: dict[str, str]) -> SumReview:
    return SumReview(row["year"], row["org"], _whole(row["total"]), row["basis"])


def load_donation_reviews(records: Records = COMPANY_RECORDS) -> DonationReviews:
    return DonationReviews(
        {r.key: r for r in _load(records.names, NameReview, _name)},
        {r.key: r for r in _load(records.pairs, PairReview, lambda row: _pair(row, records))},
        {r.key: r for r in _load(records.sums, SumReview, _sum)},
    )


def _save(path: Path, kind: type, rows: Iterable[tuple[object, ...]]) -> None:
    file = io.StringIO()
    writer = csv.writer(
        file, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None
    )
    writer.writerow([x.name for x in fields(kind)])
    writer.writerows(rows)
    write_whole(path, file.getvalue().encode())


def save_names(reviews: Iterable[NameReview], records: Records = COMPANY_RECORDS) -> None:
    _save(records.names, NameReview, [astuple(r) for r in sorted(reviews, key=lambda r: r.key)])


def save_pairs(reviews: Iterable[PairReview], records: Records = COMPANY_RECORDS) -> None:
    rows = [
        tuple(records.word(x) if isinstance(x, Verdict) else x for x in astuple(r))
        for r in sorted(reviews, key=lambda r: r.key)
    ]
    _save(records.pairs, PairReview, rows)


def save_sums(reviews: Iterable[SumReview], records: Records = COMPANY_RECORDS) -> None:
    _save(records.sums, SumReview, [astuple(r) for r in sorted(reviews, key=lambda r: r.key)])
