"""画面に出す数字1つの形と、その置き場（data/figures.tsv）。

どの数字も、出典（PDF とページ）・読み方・確認の状態・検算の結果を持つ。文を自由に書ける欄は無く、
決めた言葉と数字だけを入れる。個人の名前や、言い切る言葉がまぎれ込まないようにするため。
"""

import csv
import io
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, fields
from enum import StrEnum
from pathlib import Path

from seiji_shikin.fetch import write_whole
from seiji_shikin.reading import EXPENSE_ITEMS, SUMMARY_ITEMS, Form

FIGURES_FILE = Path("data/figures.tsv")

BUSINESS_TOTAL = "事業収入の合計"
GRANT = "政党交付金"
# 員数（党費を払った人の数）は金額ではないので持たない
ITEMS: dict[Form, tuple[str, ...]] = {
    Form.SUMMARY: tuple(x for block in SUMMARY_ITEMS for x in block if x != "員数"),
    Form.EXPENSE: EXPENSE_ITEMS,
    # 行の名前と数は党ごとに違うので、数字として持つのは合計だけ
    Form.BUSINESS: (BUSINESS_TOTAL,),
    # 1年分の合計。ほかの行は、個人の名前が載りうるので持たない
    Form.INCOME: (GRANT,),
}


class FigureError(Exception):
    """出典や状態が欠けている、決めていない項目がある、同じ項目が2つある、など。"""


class State(StrEnum):
    """金額の欄に数字が無いわけ。0円は、これらと違い、数字の 0。"""

    BLANK = "空欄"  # 報告書の欄に何も書いていない
    STATED_UNKNOWN = "不明"  # 報告書に「不明」と書いてある
    UNREADABLE = "読めない"  # 書いてあるが、読み取れなかった
    NO_PAGE = "ページが無い"
    TO_CHECK = "要確認"  # 政党交付金の行の合計が、公表額と同じにならない
    UNSURE = "分からない"  # 様式の番号が分からないページがあり、有るとも無いとも言えない


Value = int | State


class Method(StrEnum):
    TALK = "会話で2回"
    THIRD_LOOK = "会話で3回目"  # 2回の読みが違い、拡大した画像で決めた
    ZERO_TOTAL = "総括表の支出が0円"  # 支出の総括表が無いが、総括表の支出が0円
    NO_BUSINESS = "事業収入のページが無い"  # 読んだ0円と区別する
    UNSURE_BUSINESS = "事業収入のページがあるか分からない"
    SOFT_GRANT = "ソフトで読み、公表額と比べた"
    NOT_LISTED = "交付先の一覧に無い"  # 読んだ0円と区別する
    PERSON = "人が報告書を見て入れた"


_BORROWED = frozenset(
    {Method.ZERO_TOTAL, Method.NO_BUSINESS, Method.UNSURE_BUSINESS, Method.NOT_LISTED}
)


class Status(StrEnum):
    UNCONFIRMED = "未確認"
    CONFIRMED = "確認済み"  # 人が報告書と見比べた
    FIXED = "直した"  # 人が報告書と見比べ、読みと違ったので直した


# 人が報告書を見た数字
SEEN = frozenset({Status.CONFIRMED, Status.FIXED})


class Checked(StrEnum):
    MATCH = "合う"
    MISMATCH = "合わない"
    UNKNOWN = "計算できない"
    NO_FORMULA = "式が無い"


@dataclass(frozen=True)
class Figure:
    """previous は、今の値と違った前の読み。more は、金額がまたがるほかのページ。"""

    year: str
    org: str
    form: Form
    item: str
    value: Value
    pdf: str
    page: int
    method: Method
    status: Status
    checked: Checked
    sha256: str  # 読んだときの PDF の中身の指紋
    previous: tuple[Value, ...] = ()
    more: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        where = f"{self.year} {self.org} その{self.form} {self.item}"
        if self.item not in ITEMS.get(self.form, ()):
            raise FigureError(f"決めていない項目: {where}")
        if not self.pdf.startswith(f"{self.year}/{self.org}/") or not self.pdf.endswith(".pdf"):
            raise FigureError(f"出典の PDF が、年と団体に合わない: {where}")
        if not all(page >= 1 for page in (self.page, *self.more)):
            raise FigureError(f"出典のページが無い: {where}")
        kinds = (Method, self.method), (Status, self.status), (Checked, self.checked)
        if not all(isinstance(value, kind) for kind, value in kinds):
            raise FigureError(f"読み方・確認の状態・検算の結果が無い: {where}")
        if not all(type(x) is int or isinstance(x, State) for x in (self.value, *self.previous)):
            raise FigureError(f"金額でも決めた言葉でもない: {where}")
        if any(type(x) is int and x < 0 for x in (self.value, *self.previous)):
            raise FigureError(f"金額が負の数: {where}")

    @property
    def borrowed(self) -> bool:
        """自分のページが無く、出典に総括表のページを借りている数字か。"""
        return self.method in _BORROWED or self.value is State.NO_PAGE

    @property
    def key(self) -> tuple[str, str, Form, str]:
        return self.year, self.org, self.form, self.item


def rows_in_order(path: Path, reader: csv.DictReader[str]) -> list[dict[str, str]]:
    """2行目から、1行ずつの表。途中に空の行があると、知らせる行の番号がずれるので止める。"""
    rows = []
    for number, row in enumerate(reader, start=2):
        if reader.line_num != number:
            raise FigureError(f"{path} の {number} 行目が空か、1つの行に収まっていない")
        rows.append(row)
    return rows


def parse_value(text: str) -> Value:
    if text.isascii() and text.isdigit():
        if text != str(int(text)):
            raise ValueError(f"0 で始まる数: {text}")
        return int(text)
    return State(text)


def _refuse_twice(figures: Iterable[Figure]) -> None:
    twice = [key for key, count in Counter(f.key for f in figures).items() if count > 1]
    if twice:
        raise FigureError(f"どちらか決まらない（同じ項目が2つある）: {twice[0]}")


_COLUMNS = tuple(field.name for field in fields(Figure))


def save_figures(figures: list[Figure], path: Path = FIGURES_FILE) -> None:
    _refuse_twice(figures)
    file = io.StringIO()
    writer = csv.writer(file, delimiter="\t", lineterminator="\n")
    writer.writerow(_COLUMNS)
    for f in figures:
        cells = [getattr(f, name) for name in _COLUMNS[:-2]]
        lists = [" ".join(map(str, x)) for x in (f.previous, f.more)]
        writer.writerow([*map(str, cells), *lists])
    write_whole(path, file.getvalue().encode())


def load_figures(path: Path = FIGURES_FILE) -> list[Figure]:
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, delimiter="\t")
        if tuple(reader.fieldnames or ()) != _COLUMNS:
            raise FigureError(f"{path} の列が違う")
        figures = [_figure(path, number, row) for number, row in enumerate(reader, start=2)]
    _refuse_twice(figures)
    return figures


def _figure(path: Path, number: int, row: dict[str, str]) -> Figure:
    if None in row or None in row.values():
        raise FigureError(f"{path} の {number} 行目：列の数が違う")
    try:
        return Figure(
            row["year"],
            row["org"],
            Form(row["form"]),
            row["item"],
            parse_value(row["value"]),
            row["pdf"],
            int(row["page"]),
            Method(row["method"]),
            Status(row["status"]),
            Checked(row["checked"]),
            row["sha256"],
            tuple(map(parse_value, row["previous"].split())),
            tuple(map(int, row["more"].split())),
        )
    except ValueError as error:
        raise FigureError(f"{path} の {number} 行目：{error}") from error
