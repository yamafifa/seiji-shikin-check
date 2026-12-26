"""人が、会社・団体の寄附の名前を報告書と見比べた記録と、金額を「検算済み」にした記録。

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

SUMMED = "検算済み"
# 人が見て、団体の名前ではなかった。その名前は、どこにも書かない
NOT_ORGANIZATION = "（団体ではない）"

Spot = tuple[str, int, int]  # PDF・ページ・そのページの中の行の番号


class Verdict(StrEnum):
    SAME = "同じ会社"
    DIFFERENT = "別の会社"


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


def _pair(row: dict[str, str]) -> PairReview:
    return PairReview(
        row["year"],
        row["org"],
        row["first"],
        row["second"],
        Verdict(row["verdict"]),
        row["keep"],
        row["basis"],
    )


def _sum(row: dict[str, str]) -> SumReview:
    return SumReview(row["year"], row["org"], _whole(row["total"]), row["basis"])


def load_donation_reviews() -> DonationReviews:
    return DonationReviews(
        {r.key: r for r in _load(NAMES_FILE, NameReview, _name)},
        {r.key: r for r in _load(PAIRS_FILE, PairReview, _pair)},
        {r.key: r for r in _load(SUMS_FILE, SumReview, _sum)},
    )


def _save(path: Path, kind: type, rows: Iterable[tuple[object, ...]]) -> None:
    file = io.StringIO()
    writer = csv.writer(
        file, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None
    )
    writer.writerow([x.name for x in fields(kind)])
    writer.writerows(rows)
    write_whole(path, file.getvalue().encode())


def save_names(reviews: Iterable[NameReview]) -> None:
    _save(NAMES_FILE, NameReview, [astuple(r) for r in sorted(reviews, key=lambda r: r.key)])


def save_pairs(reviews: Iterable[PairReview]) -> None:
    _save(PAIRS_FILE, PairReview, [astuple(r) for r in sorted(reviews, key=lambda r: r.key)])


def save_sums(reviews: Iterable[SumReview]) -> None:
    _save(SUMS_FILE, SumReview, [astuple(r) for r in sorted(reviews, key=lambda r: r.key)])
