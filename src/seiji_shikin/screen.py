"""data/figures.tsv から、画面が読む web/src/screen.json を作る。

報告書の項目を画面のまとめ方に直す対応表は、下の USES と SOURCES だけに置く。画面には書かない。
数字1つずつに、総務省の PDF の URL・ページ・読み方・確認の状態・検算の結果を付ける。

python -m seiji_shikin.screen
"""

import argparse
import json
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from seiji_shikin.collect import (
    FUND,
    HEADQUARTERS,
    LOCAL,
    MANIFEST_FILE,
    SOURCES_FILE,
    load_sources,
)
from seiji_shikin.fetch import FetchError, one_writer, write_whole
from seiji_shikin.figures import (
    BUSINESS_TOTAL,
    GRANT,
    ITEMS,
    SEEN,
    Checked,
    Figure,
    FigureError,
    Method,
    State,
    Status,
    load_figures,
)
from seiji_shikin.grants import Grant, load_grants
from seiji_shikin.reading import Form

SCREEN_FILE = Path("web/src/screen.json")

# 支出の総括表の項目 → 画面の使い道。None は、ほかの項目に入っているので足さないもの
USES: dict[str, str | None] = {
    "人件費": None,
    "光熱水費": None,
    "備品・消耗品費": None,
    "事務所費": None,
    "経常経費小計": "人件費・事務所など",
    "組織活動費": "組織活動",
    "選挙関係費": "選挙",
    "機関紙誌の発行その他の事業費": "機関紙・事業",
    "機関紙誌の発行事業費": None,
    "宣伝事業費": None,
    "政治資金パーティー開催事業費": None,
    "その他の事業費": None,
    "調査研究費": "調査研究",
    "寄附・交付金": "支部などへの寄附・交付金",
    "その他の経費": "その他",
    "政治活動費小計": None,
    "合計": None,
}
# 報告書の項目 → 画面の収入の内訳。ここに無い収入は、引き算で REST にまとめる
SOURCES: dict[tuple[Form, str], str] = {
    (Form.SUMMARY, "個人からの寄附"): "個人の寄附",
    (Form.SUMMARY, "法人その他の団体からの寄附"): "会社・団体の寄附",
    (Form.SUMMARY, "政治団体からの寄附"): "政治団体からの寄附",
    (Form.SUMMARY, "党費・会費"): "党費・会費",
    (Form.BUSINESS, BUSINESS_TOTAL): "事業収入",
    (Form.INCOME, GRANT): "政党交付金",
}
REST = "その他"
# 画面に出す総額
TOTALS = {
    "income": "本年の収入額",
    "carried": "前年からの繰越額",
    "expense": "支出総額",
    "next": "翌年への繰越額",
}
NOTHING_BEFORE = "前の年の数字がこのアプリに無いので、比べていない"
NOT_CHECKED = "残りを引き算で出しているので、必ず合う。確かめたことにはならない"
NOT_LISTED = "総務省の交付先の一覧に無いので、比べていない"
NO_TABLE = "支出の表が無いので、確かめていない（総括表の支出は0円）"

Group = dict[tuple[Form, str], Figure]


def make_screen(
    figures: list[Figure],
    urls: Mapping[str, str],
    parties: Mapping[str, tuple[str, str]],
    grants: Mapping[tuple[str, str], Grant],
) -> dict[str, object]:
    """urls は PDF から URL、parties は団体の名前から、党の名前と団体の種類。

    grants は、年と党から、総務省が公表した政党交付金の額。
    """
    if set(USES) != set(ITEMS[Form.EXPENSE]):
        different = sorted(set(USES) ^ set(ITEMS[Form.EXPENSE]))
        raise FigureError(f"対応表に無い項目か、余分な項目がある: {different}")
    groups: dict[tuple[str, str], Group] = {}
    for f in figures:
        groups.setdefault((f.year, f.org), {})[f.form, f.item] = f
    everything = {(form, item) for form, items in ITEMS.items() for item in items}
    rows = []
    for (year, org), group in groups.items():
        if missing := everything - set(group):
            raise FigureError(f"数字が足りない: {year} {org} {sorted(missing)[0]}")
        if org not in parties:
            raise FigureError(f"どの党の団体か分からない: {org}")
        party, role = parties[org]
        before = groups.get((f"R{int(year[1:]) - 1}", org))
        # 政治資金団体は、政党ではないので、交付を受けない
        grant = grants.get((year, party)) if role == HEADQUARTERS else None
        # 公表額だけが変わったとき、内訳の表に前の「合う」を残さない
        paid = group[Form.INCOME, GRANT]
        if (now := _paid(paid, grant)) != NOT_LISTED:
            group[Form.INCOME, GRANT] = replace(paid, checked=Checked(now))
        rows.append(
            {
                "year": year,
                "org": org,
                "party": party,
                "role": role,
                **{key: _number(group[Form.SUMMARY, item], urls) for key, item in TOTALS.items()},
                "uses": [
                    {"name": name, **_number(group[Form.EXPENSE, item], urls)}
                    for item, name in USES.items()
                    if name
                ],
                "usesTotal": _number(group[Form.EXPENSE, "合計"], urls),
                "sources": [
                    {"name": name, **_number(group[key], urls)} for key, name in SOURCES.items()
                ],
                "rest": _rest(group, urls),
                "published": _published(grant) if grant else None,
                "checks": _checks(group, before, urls, grant),
            }
        )
    years = sorted({year for year, _ in groups}, reverse=True)
    return {
        "years": years,
        "uses": [n for n in USES.values() if n],
        "sources": [*SOURCES.values(), REST],
        "groups": rows,
    }


def _number(f: Figure, urls: Mapping[str, str]) -> dict[str, object]:
    if f.pdf not in urls:
        raise FigureError(f"PDF の URL が分からない: {f.pdf}")
    return {
        "value": None if isinstance(f.value, State) else f.value,
        "state": str(f.value) if isinstance(f.value, State) else "",
        "source": f"{urls[f.pdf]}#page={f.page}",
        "page": f.page,
        "more": [{"source": f"{urls[f.pdf]}#page={p}", "page": p} for p in f.more],
        "method": f.method,
        "status": f.status,
        "checked": f.checked,
    }


def _published(grant: Grant) -> dict[str, object]:
    """総務省が公表した、1年分の交付総額。"""
    return {
        "value": grant.total,
        "state": "",
        "source": f"{grant.url}#page=1",
        "page": 1,
        "more": [],
        "method": "総務省の公表額",
        "status": Status.UNCONFIRMED,
        "checked": Checked.NO_FORMULA,
    }


def _parts(group: Group) -> tuple[Figure, list[Figure]]:
    return group[Form.SUMMARY, "本年の収入額"], [group[key] for key in SOURCES]


def _left_over(group: Group) -> int | None:
    income, parts = _parts(group)
    if group[Form.BUSINESS, BUSINESS_TOTAL].value is State.BLANK:
        return None  # 表があるのに合計が空欄なら、0円とは言えない
    whole, known = _amount(income), _sum(parts)
    return None if whole is None or known is None else whole - known


def _rest(group: Group, urls: Mapping[str, str]) -> dict[str, object]:
    """本年の収入額から、分かっている内訳を引いた残り。報告書に書いてある数字ではない。"""
    income, parts = _parts(group)
    value = _left_over(group)
    used = [income, *parts]
    confirmed = all(f.status in SEEN for f in used)
    return {
        "name": REST,
        **_number(income, urls),
        "value": None if value is None or value < 0 else value,
        "state": "計算できない" if value is None else "数字の食い違い" if value < 0 else "",
        "method": "引き算",
        "status": Status.CONFIRMED if confirmed else Status.UNCONFIRMED,
        "checked": "確かめていない（引き算）",
        "from": [{"item": f.item, **_number(f, urls)} for f in used],
    }


def _breakdown(group: Group) -> tuple[str, str, list[Figure]]:
    income, parts = _parts(group)
    value = _left_over(group)
    if value is None:
        result: str = Checked.UNKNOWN
    else:
        result = Checked.MISMATCH if value < 0 else NOT_CHECKED
    return "収入の内訳と本年の収入額", result, [income, *parts]


def _checks(
    group: Group, before: Group | None, urls: Mapping[str, str], grant: Grant | None
) -> list[dict[str, object]]:
    """団体・年の検算。result は、3つの結果か、比べる相手が無いときの言葉。"""
    uses = [group[Form.EXPENSE, item] for item, name in USES.items() if name]
    expense = group[Form.SUMMARY, "支出総額"]
    total = group[Form.EXPENSE, "合計"]
    carried = group[Form.SUMMARY, "前年からの繰越額"]
    business = group[Form.BUSINESS, BUSINESS_TOTAL]
    paid = group[Form.INCOME, GRANT]
    left = before[Form.SUMMARY, "翌年への繰越額"] if before else None
    rows: list[tuple[str, str, list[Figure]]] = [
        _page("総括表の中の足し算", [f for f in group.values() if f.form is Form.SUMMARY]),
        _page("支出の表の中の足し算", [f for f in group.values() if f.form is Form.EXPENSE]),
        ("事業収入の表の中の足し算", Method.NO_BUSINESS, [])
        if business.method is Method.NO_BUSINESS
        else _page("事業収入の表の中の足し算", [business]),
        ("政党交付金と総務省の公表額", _paid(paid, grant), [paid]),
        _breakdown(group),
        ("使い道の合計と支出総額", _same([_sum(uses), _amount(expense)]), [expense, *uses]),
        ("2つの表の支出の額", _same([_amount(expense), _amount(total)]), [expense, total]),
        ("前の年からの繰越し", _same([_amount(left), _amount(carried)]), [left, carried])
        if left
        else ("前の年からの繰越し", NOTHING_BEFORE, []),
    ]
    if total.method is Method.ZERO_TOTAL:
        # 0円で埋めた数字を、もとの0円と比べても、確かめたことにならない
        no_table = {"支出の表の中の足し算", "使い道の合計と支出総額", "2つの表の支出の額"}
        rows = [(row[0], NO_TABLE, []) if row[0] in no_table else row for row in rows]
    return [
        {
            "name": name,
            "result": str(result),
            "numbers": [
                *({"year": f.year, "item": f.item, **_number(f, urls)} for f in shown),
                *(
                    [{"year": grant.year, "item": "総務省の公表額", **_published(grant)}]
                    if grant and shown == [paid]
                    else []
                ),
            ],
        }
        for name, result, shown in rows
    ]


def _paid(paid: Figure, grant: Grant | None) -> str:
    """公表額との比べ。数字を作ったときの結果を写さず、今の公表額ともう一度比べる。"""
    if paid.method is Method.NOT_LISTED:
        return NOT_LISTED if grant is None else Checked.UNKNOWN
    if paid.value is State.TO_CHECK:
        return Checked.UNKNOWN
    if grant is None and paid.value == 0:
        return NOT_LISTED
    return _same([_amount(paid), grant.total if grant else 0])


def _page(name: str, figures: list[Figure]) -> tuple[str, Checked, list[Figure]]:
    """1つの表の中の式の、いちばん悪い結果と、その項目。"""
    for bad in (Checked.MISMATCH, Checked.UNKNOWN):
        if found := [f for f in figures if f.checked is bad]:
            return name, bad, found
    if any(f.checked is Checked.MATCH for f in figures):
        return name, Checked.MATCH, []
    return name, Checked.UNKNOWN, figures


def _same(amounts: list[int | None]) -> Checked:
    if None in amounts:
        return Checked.UNKNOWN
    return Checked.MATCH if len(set(amounts)) == 1 else Checked.MISMATCH


def _amount(f: Figure) -> int | None:
    return None if isinstance(f.value, State) else f.value


def _sum(figures: list[Figure]) -> int | None:
    """空欄は、何も無かったものとして足す。「不明」や「読めない」が1つでもあれば、足せない。"""
    amounts = [0 if f.value is State.BLANK else _amount(f) for f in figures]
    known = [a for a in amounts if a is not None]
    return sum(known) if len(known) == len(amounts) else None


def screen_bytes(screen: dict[str, object]) -> bytes:
    return (json.dumps(screen, ensure_ascii=False, indent=1) + "\n").encode()


def make_from_files(figures: list[Figure] | None = None) -> dict[str, object]:
    """figures が無ければ、保存してある data/figures.tsv を使う。"""
    sources = load_sources(SOURCES_FILE)
    parties = {name: (party, HEADQUARTERS) for name, party in sources.parties.items()}
    parties |= {name: (party, FUND) for name, party in sources.funds.items()}
    manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    figures = load_figures() if figures is None else figures
    for f in figures:
        if f.pdf not in manifest or f.sha256 != manifest[f.pdf]["sha256"]:
            raise FigureError(f"読んだあとに PDF が替わっている（読み直して build）: {f.pdf}")
    urls = {pdf: x["url"] for pdf, x in manifest.items()}
    return make_screen(figures, urls, parties, load_grants())


def main() -> int:
    argparse.ArgumentParser(description="画面が読むデータを作る").parse_args()
    try:
        with one_writer(LOCAL):
            write_whole(SCREEN_FILE, screen_bytes(make_from_files()))
    except (FetchError, FigureError, OSError, KeyError, ValueError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1
    print(f"{SCREEN_FILE} を書いた")
    return 0


if __name__ == "__main__":
    sys.exit(main())
