"""人が報告書と見比べた記録（data/readings/reviews.tsv）。1行に、数字1つ。

読みと同じ値なら「確認済み」、違えば「直した」になる。data/figures.tsv は、いつも読みとこの記録から
作り直す。行を消して作り直せば、元の読みと「未確認」に戻る。
見比べたページか PDF の中身が今と違う行は、使わずに残して知らせる。

政党交付金は、人の値を data/readings/grants.tsv に持つ。ここに入れるのは、総務省の交付先の一覧に
無いので0円とした数字を、人が確かめた記録だけ。
"""

import csv
import hashlib
import io
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, fields
from enum import StrEnum
from pathlib import Path

from seiji_shikin.fetch import write_whole
from seiji_shikin.figures import (
    ITEMS,
    FigureError,
    State,
    Status,
    Value,
    parse_value,
    rows_in_order,
)
from seiji_shikin.reading import Form

REVIEWS_FILE = Path("data/readings/reviews.tsv")
# 金額のほかに、報告書に書いてあると人が言えるのは、この2つだけ
STATED = (State.BLANK, State.STATED_UNKNOWN)

Key = tuple[str, str, Form, str]
_MARKS = re.compile(r"([0-9a-f]{12}( [0-9a-f]{12})*)?")


def page_mark(pdf: str, page: int, sha256: str) -> str:
    """1ページの目印。PDF が替わると変わる。"""
    return hashlib.sha256(f"{pdf}\t{page}\t{sha256}".encode()).hexdigest()[:12]


class Basis(StrEnum):
    PAGE = "読んだページ"
    # ページが無いので0円とした数字など。出典は総括表のページを借りている
    BORROWED = "借りたページ"


@dataclass(frozen=True)
class Review:
    year: str
    org: str
    form: Form
    item: str
    seen: Value  # 見比べたときに画面に出ていた読み
    value: Value  # 人が報告書で見た値
    basis: Basis
    pdf: str
    page: int
    sha256: str
    # 交付先の一覧に無い政党交付金だけ。確かめたとき、行があるかソフトでは言えなかったページの目印
    unsure: str = ""

    def __post_init__(self) -> None:
        where = f"{self.year} {self.org} その{self.form} {self.item}"
        if self.item not in ITEMS.get(self.form, ()):
            raise FigureError(f"見直しの記録に入れない項目: {where}")
        if self.form is Form.INCOME and (self.basis, self.value) != (Basis.BORROWED, 0):
            raise FigureError(f"読んだ政党交付金は、見直しの記録に入れない: {where}")
        if not _MARKS.fullmatch(self.unsure) or (self.unsure and self.form is not Form.INCOME):
            raise FigureError(f"ページの目印の形が違う: {where}")
        if not is_stated(self.value):
            raise FigureError(f"人が見た値は、0以上の金額か、空欄か、不明だけ: {where}")
        if self.basis is Basis.BORROWED and self.value != self.seen:
            raise FigureError(f"ページの無い数字は直せない: {where}")
        if not self.pdf.startswith(f"{self.year}/{self.org}/") or self.page < 1:
            raise FigureError(f"見比べたページが、年と団体に合わない: {where}")

    @property
    def key(self) -> Key:
        return self.year, self.org, self.form, self.item


def is_stated(value: Value) -> bool:
    return value in STATED if isinstance(value, State) else value >= 0


_COLUMNS = tuple(field.name for field in fields(Review))
_BEFORE = _COLUMNS[:-1]  # unsure が無かったときの形


def load_reviews(path: Path = REVIEWS_FILE) -> dict[Key, Review]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as file:
        # 「"」で次の行まで1つの欄と読むと、行がだまって消える
        reader = csv.DictReader(file, delimiter="\t", quoting=csv.QUOTE_NONE)
        names, rows = tuple(reader.fieldnames or ()), rows_in_order(path, reader)
    if names not in (_COLUMNS, _BEFORE):
        raise FigureError(f"{path} の列が違う")
    result: dict[Key, Review] = {}
    for number, row in enumerate(rows, start=2):
        if None in row or None in row.values():
            raise FigureError(f"{path} の {number} 行目の欄の数が違う")
        try:
            review = Review(
                row["year"],
                row["org"],
                Form(row["form"]),
                row["item"],
                parse_value(row["seen"]),
                parse_value(row["value"]),
                Basis(row["basis"]),
                row["pdf"],
                int(row["page"]),
                row["sha256"],
                row.get("unsure", ""),
            )
        except (ValueError, FigureError):
            # 手で書いた文字は、名前かもしれないので出さない
            raise FigureError(f"{path} の {number} 行目に、決めていない言葉がある") from None
        if review.key in result:
            raise FigureError(f"{path} に同じ項目が2つある: {number} 行目")
        result[review.key] = review
    return result


def save_reviews(reviews: Iterable[Review], path: Path = REVIEWS_FILE) -> None:
    file = io.StringIO()
    writer = csv.writer(file, delimiter="\t", lineterminator="\n")
    writer.writerow(_COLUMNS)
    order = {(form, item): (form, i) for form, x in ITEMS.items() for i, item in enumerate(x)}
    for r in sorted(reviews, key=lambda r: (r.year, r.org, *order[r.form, r.item])):
        writer.writerow([getattr(r, name) for name in _COLUMNS])
    write_whole(path, file.getvalue().encode())


class Desk:
    """記録を読みに当てる。使わなかった行と、読みが変わった行を知らせる。

    pages は、今ある PDF とページ。reviews は、ファイルに書いてある順の全部で、使うのは forms の分。
    """

    def __init__(
        self,
        reviews: Iterable[Review],
        pages: Collection[tuple[str, int]],
        forms: Collection[Form] = tuple(Form),
    ) -> None:
        every = {r.key: r for r in reviews}
        self._numbers = {key: number for number, key in enumerate(every, start=2)}
        self._left = {key: r for key, r in every.items() if r.form in forms}
        self._pages = pages
        self._changed: list[str] = []

    def settle(
        self,
        key: Key,
        basis: Basis,
        at: tuple[str, int, str],
        read: Value,
        unsure: Collection[str] = (),
    ) -> tuple[Value, Status]:
        """read は記録を使わないときの値。at は、その PDF・ページ・中身の指紋。

        unsure は、行があるか言えないページの目印。人が見ていないものが増えたら、戻す。
        """
        review = self._left.get(key)
        if review is None or (review.basis, review.pdf, review.page, review.sha256) != (basis, *at):
            return read, Status.UNCONFIRMED
        del self._left[key]
        where = f"{review.year} {review.org} その{review.form} {review.item}"
        if not set(unsure) <= set(review.unsure.split()):
            self._changed.append(
                "確認したあとに、行があるか分からないページが増えたので、未確認に戻した: " + where
            )
            return read, Status.UNCONFIRMED
        if review.value == read:
            return read, Status.CONFIRMED
        if review.value == review.seen:
            self._changed.append(f"確認したあとに読みが変わったので、未確認に戻した: {where}")
            return read, Status.UNCONFIRMED
        if review.seen != read:
            self._changed.append(f"直したあとに読みが変わった（直した値を使っている）: {where}")
        return review.value, Status.FIXED

    def problems(self) -> list[str]:
        return self._changed + [
            f"見直しの記録が、今のページと合わないので使っていない: {self._where(r)}"
            for r in self._left.values()
        ]

    def _where(self, r: Review) -> str:
        """今ある PDF のページなら、その名前。無ければ、手で書いた文字かもしれず、行の番号だけ。"""
        if (r.pdf, r.page) not in self._pages:
            return f"{REVIEWS_FILE} の {self._numbers[r.key]} 行目"
        return f"{r.year} {r.org} その{r.form} {r.item}（{r.pdf} の {r.page} ページ）"
