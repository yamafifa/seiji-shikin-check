"""報告書の1ページから読み取る行と、読み取った行のファイル。"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

DITTO = "〃"
PAGE_TOTAL = "この頁の小計"


class Kind(StrEnum):
    ROW = "row"  # 寄附1件
    SUBTOTAL = "subtotal"  # 同じ寄附者の小計
    ITEM = "item"  # 集計表の項目
    PAGE_TOTAL = "page_total"  # この頁の小計
    OTHER = "other"  # その他の寄附
    TOTAL = "total"  # 合計


@dataclass(frozen=True)
class Line:
    """amount の None は「読めない」。0 円とは違う。"""

    kind: Kind
    name: str
    amount: int | None
    date: str = ""


def load_lines(path: Path) -> list[Line]:
    """タブ区切りの 種類・名前・金額・日付（・所在地）を読む。金額の ? は「読めない」。"""
    lines = []
    for text in path.read_text("utf-8").splitlines():
        kind, name, amount, date, *_ = [*text.split("\t"), "", ""]
        lines.append(Line(Kind(kind), name, None if amount == "?" else int(amount), date))
    return lines
