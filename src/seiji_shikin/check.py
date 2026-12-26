"""読み取った金額の検算。小計や合計の式が成り立つかを見る。

「合わない」は数字の食い違いで、読み取りの誤りか、報告書そのものの食い違い。どちらかは決めない。

検算では見つけられない誤り：
- 打ち消し合う2つ以上の誤り（1つの行が増え、同じ小計の中の別の行が同じだけ減ったとき）
- 式の無い金額の誤り（党費・会費、うち特定寄附、寄附の明細の最後の「その他の寄附」と「合計」、
  何ページかある事業収入の「合計」。小さすぎるときだけは分かる。
  PageCheck.unchecked に名前が出る。ほかのページや表と比べて確かめる）
- 0円の行の抜けと、行と小計が同じだけずれた誤り。たとえば、全部の行のいちばん左のけたが、
  跡を残さず白く消えたとき（線やインクの跡が残っていれば「読めない」になる）
- 寄附の明細の最後のページで「その他の寄附」と「合計」の両方が、数字を1つも拾えずに抜けたもの
- 同じ寄附者の小計の行が、数字を1つも拾えずに丸ごと抜けたもの
- 名前・日付・所在地の誤り、金額が正しくて行の順だけが違うもの
- 報告書そのものの誤りで、式としては成り立っているもの
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from seiji_shikin.lines import DITTO, PAGE_TOTAL, Kind, Line


class Result(StrEnum):
    MATCH = "合う"
    MISMATCH = "合わない"
    UNKNOWN = "計算できない"


@dataclass(frozen=True)
class Check:
    label: str
    result: Result


@dataclass(frozen=True)
class PageCheck:
    checks: tuple[Check, ...]
    unchecked: tuple[str, ...] = ()  # このページだけでは確かめる式が無い金額

    @property
    def result(self) -> Result:
        """1つでも合わなければ「合わない」。確かめた式が無ければ「計算できない」。"""
        results = {check.result for check in self.checks}
        if Result.MISMATCH in results:
            return Result.MISMATCH
        if Result.UNKNOWN in results or not results:
            return Result.UNKNOWN
        return Result.MATCH


def _page(checks: list[Check], unchecked: list[Line]) -> PageCheck:
    """確かめる式が無い金額も、読めていなければ「計算できない」にする。"""
    labels = {Kind.OTHER: "その他の寄附", Kind.TOTAL: "合計"}
    names = [line.name or labels.get(line.kind, "") for line in unchecked]
    unread = [
        Check(name, Result.UNKNOWN)
        for name, line in zip(names, unchecked, strict=True)
        if line.amount is None
    ]
    return PageCheck((*checks, *unread), tuple(names))


def compare(label: str, parts: Sequence[int | None], whole: int | None) -> Check:
    if whole is None or not parts or any(part is None for part in parts):
        return Check(label, Result.UNKNOWN)
    total = sum(part for part in parts if part is not None)
    return Check(label, Result.MATCH if total == whole else Result.MISMATCH)


# (左辺, 右辺の項目)。左辺 = 右辺の合計
SUMMARY_FORMULAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("収入総額", ("前年からの繰越額", "本年の収入額")),
    ("収入総額", ("支出総額", "翌年への繰越額")),
    ("寄附小計", ("個人からの寄附", "法人その他の団体からの寄附", "政治団体からの寄附")),
    ("寄附合計", ("寄附小計", "あっせん", "政党匿名寄附")),
)
EXPENSE_FORMULAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("経常経費小計", ("人件費", "光熱水費", "備品・消耗品費", "事務所費")),
    (
        "機関紙誌の発行その他の事業費",
        (
            "機関紙誌の発行事業費",
            "宣伝事業費",
            "政治資金パーティー開催事業費",
            "その他の事業費",
        ),
    ),
    (
        "政治活動費小計",
        (
            "組織活動費",
            "選挙関係費",
            "機関紙誌の発行その他の事業費",
            "調査研究費",
            "寄附・交付金",
            "その他の経費",
        ),
    ),
    ("合計", ("経常経費小計", "政治活動費小計")),
)


def check_table(lines: list[Line], formulas: tuple[tuple[str, tuple[str, ...]], ...]) -> PageCheck:
    """項目名と式で、集計表を検算する。項目が欠けている・重なっているときは計算できない。"""
    names = [line.name for line in lines]
    amounts = {line.name: line.amount for line in lines if names.count(line.name) == 1}
    checks = [
        compare(
            f"{whole} = {' + '.join(parts)}", [amounts.get(p) for p in parts], amounts.get(whole)
        )
        for whole, parts in formulas
    ]
    used = {name for whole, parts in formulas for name in (whole, *parts)}
    return _page(checks, [line for line in lines if line.name not in used])


def check_business(lines: list[Line]) -> PageCheck:
    """事業収入の表。項目の合計 = この頁の小計。合計は、ほかのページの分も含むことがある。"""
    if len(lines) < 2 or (lines[-2].name, lines[-1].name) != ("この頁の小計", "合計"):
        return PageCheck((Check("この頁の小計", Result.UNKNOWN),))
    page_total, total = lines[-2].amount, lines[-1]
    check = compare("この頁の小計", [line.amount for line in lines[:-2]], page_total)
    if total.amount is None or page_total is None or total.amount > page_total:
        return _page([check], [total])
    return _page([check, compare("合計", [page_total], total.amount)], [])


def check_income(lines: list[Line]) -> PageCheck:
    """その他の収入の表。項目の合計 = この頁の小計。小計＋1件10万円未満のもの = 合計。

    途中の「小計」は、直前の小計からの項目の合計。何ページかあるときの「合計」は、このページ
    だけでは確かめられない。
    """
    checks = []
    group: list[int | None] = []
    items: list[int | None] = []
    for line in lines:
        if line.kind is Kind.ITEM:
            group.append(line.amount)
            items.append(line.amount)
        elif line.kind is Kind.SUBTOTAL:
            check = compare("小計", group, line.amount)
            # ページの始めの項目は、前のページから続いているかもしれない
            carried = check.result is Result.MISMATCH and len(group) == len(items)
            checks.append(Check(check.label, Result.UNKNOWN) if carried else check)
            group = []
    page_totals = [line.amount for line in lines if line.kind is Kind.PAGE_TOTAL]
    page_total = page_totals[0] if len(page_totals) == 1 else None
    checks.append(compare(PAGE_TOTAL, items, page_total))
    ends = [line for line in lines if line.kind in (Kind.OTHER, Kind.TOTAL)]
    if not ends:
        return _page(checks, [])
    under = [line.amount for line in ends if line.kind is Kind.OTHER]
    totals = [line.amount for line in ends if line.kind is Kind.TOTAL]
    total = totals[0] if len(totals) == 1 else None
    if len(under) != 1:
        return _page([*checks, Check("合計", Result.UNKNOWN)], [])
    whole = compare("合計", [page_total, *under], total)
    # 計算より大きい合計だけは、前のページの分が入っているのかもしれない
    if whole.result is Result.MISMATCH and (total or 0) > (page_total or 0) + (under[0] or 0):
        return _page(checks, ends)
    return _page([*checks, whole], [])


def check_donations(
    lines: list[Line], carried: list[Line] | None = None, *, seen: bool = False
) -> PageCheck:
    """寄附の明細の1ページ。

    carried は、前のページの終わりにある、まだ小計の出ていない同じ寄附者の行（open_rows）。
    前のページが分からなければ None。このとき、前から続くかもしれない小計は「計算できない」。
    seen は、人が PDF を見て小計まで入れたページか。寄附の行が無いことは、このときだけ信じる。
    """
    checks = _walk(lines, carried)[0]
    rows = [line.amount for line in lines if line.kind is Kind.ROW]
    totals = [line.amount for line in lines if line.kind is Kind.PAGE_TOTAL]
    whole_page = totals[0] if len(totals) == 1 else None
    if not rows and whole_page == 0 and [c.result for c in checks] == [Result.MATCH]:
        # 前のページから続く寄附者の小計だけがあり、その小計が前のページの行と合うページ
        rows = [0]
    if seen and not rows and carried == [] and whole_page == 0:
        # 全額が「その他の寄附」のページ
        rows = [0]
    checks.append(compare("この頁の小計", rows, whole_page))
    ends = [line for line in lines if line.kind in (Kind.OTHER, Kind.TOTAL)]
    # 合計は前のページの分も含むので、このページの分より小さいことだけは無い
    here = [x.amount for x in lines if x.kind in (Kind.PAGE_TOTAL, Kind.OTHER)]
    whole = [x.amount for x in ends if x.kind is Kind.TOTAL]
    if whole and whole[0] is not None and whole[0] < sum(x for x in here if x is not None):
        checks.append(Check("合計", Result.MISMATCH))
    return _page(checks, ends)


def open_rows(lines: list[Line], carried: list[Line] | None = None) -> list[Line] | None:
    """ページの終わりで、まだ小計の出ていない、同じ寄附者の行。分からなければ None。"""
    return _walk(lines, carried)[1]


def _walk(lines: list[Line], carried: list[Line] | None) -> tuple[list[Check], list[Line] | None]:
    checks: list[Check] = []
    group = carried or []
    # いまの寄附者の始めの行が、このページか、つながった前のページにあると分かっている
    known = carried is not None
    maybe_carried = carried is None  # ページの最初の寄附者は、前から続いているかもしれない
    for line in lines:
        if line.kind is Kind.ROW:
            # 続きの行は「〃」。ページの頭では、名前をもう一度書くこともある
            if line.name == DITTO or (group and line.name and line.name == group[0].name):
                group = [*group, line]
                continue
            maybe_carried = maybe_carried and not group
            # 名前が読めない行は、続きの行かもしれない
            known = bool(line.name)
            group = [line]
        elif line.kind is Kind.SUBTOTAL:
            check = compare("同じ寄附者の小計", [row.amount for row in group], line.amount)
            unsure = maybe_carried and check.result is Result.MISMATCH
            checks.append(Check(check.label, Result.UNKNOWN) if unsure or not known else check)
            group, known, maybe_carried = [], True, False
    # 始めの寄附者のままページが終わったら、前のページにも行があるかもしれない
    return checks, group if known and not (group and maybe_carried) else None


def check_section(pages: list[list[Line]]) -> Check:
    """寄附の明細のひとまとまり。全ページの「この頁の小計」＋「その他の寄附」＝「合計」。"""
    lines = [line for page in pages for line in page]
    parts = [x.amount for x in lines if x.kind in (Kind.PAGE_TOTAL, Kind.OTHER)]
    totals = [x.amount for x in lines if x.kind is Kind.TOTAL]
    count = sum(x.kind is Kind.PAGE_TOTAL for x in lines)
    if count != len(pages) or len(totals) != 1:
        return Check("合計", Result.UNKNOWN)
    return compare("合計", parts, totals[0])
