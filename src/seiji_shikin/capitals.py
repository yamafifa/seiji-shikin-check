"""会社の資本金の記録 data/capitals.tsv を確かめ、画面が読む web/src/capitals.json を作る。

資本金は、会社の寄附の上限を決めるのに使う。調べるのは人か AI で、この命令はどこにもつながない。
分からない会社は、額を空にして、わけを note に書く。画面では「判定できない」になる。

python -m seiji_shikin.capitals
"""

import argparse
import csv
import json
import re
import sys
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from seiji_shikin.collect import LOCAL
from seiji_shikin.donations import SCREEN_FILE as DONATIONS_SCREEN
from seiji_shikin.donations import plain
from seiji_shikin.fetch import one_writer, write_whole

CAPITALS_FILE = Path("data/capitals.tsv")
SCREEN_FILE = Path("web/src/capitals.json")

COLUMNS = ("year", "name", "capital", "day", "document", "source", "checked", "status", "note")
# その年の1月1日の額と言えるか。上限は、その日の資本金で決まる
SURE = "1月1日の額"
UNDATED = "いつの額か書かれていない"
STATUSES = ("未確認", "確認済み")
_COMPANY = re.compile("(株式|有限|合同|合資|合名)会社")
_URL = re.compile(r"https://([a-z0-9.-]+)/[A-Za-z0-9._~/-]*(#page=[1-9]\d*)?")
# 出典に使ってよいサイト。足すときは、公式のサイトだと確かめてから足す
HOSTS = {
    "disclosure2dl.edinet-fsa.go.jp",
    "group.ntt",
    "ir.tokyu.co.jp",
    "www.asahi-kasei.com",
    "www.dai-ichi-life.co.jp",
    "www.daihatsu.com",
    "www.ihi.co.jp",
    "www.isuzu.co.jp",
    "www.itochu.co.jp",
    "www.jfe-steel.co.jp",
    "www.nissan-global.com",
    "www.penta-ocean.co.jp",
    "www.sumitomo-chem.co.jp",
}


class CapitalError(Exception):
    """資本金の記録の形が違う。"""


def load(path: Path = CAPITALS_FILE) -> list[dict[str, object]]:
    """1行ずつ確かめて、画面に出す形にする。1つでも違えば、どこも使わない。"""
    with path.open(encoding="utf-8", newline="") as file:
        rows = csv.reader(file, delimiter="\t", quoting=csv.QUOTE_NONE)
        if tuple(next(rows, ())) != COLUMNS:
            raise CapitalError(f"{path} の見出しが違う")
        found = [_entry(row, number) for number, row in enumerate(rows, 2)]
    keys = [(str(row["year"]), plain(str(row["name"]))) for row in found]
    if len(set(keys)) != len(keys):
        raise CapitalError("同じ年の同じ会社が2行ある")
    return found


def _entry(cells: list[str], number: int) -> dict[str, object]:
    def stop(why: str) -> CapitalError:
        return CapitalError(f"{number}行目：{why}")

    if len(cells) != len(COLUMNS):
        raise stop("欄の数が違う")
    if any(cell != cell.strip() for cell in cells):
        raise stop("欄の前か後ろに空白がある")
    row = dict(zip(COLUMNS, cells, strict=True))
    if not re.fullmatch(r"R[1-9]\d?", row["year"]):
        raise stop("年の形が違う")
    # 相互会社には資本金が無い。会社でない団体は、資本金では決まらない
    if not _COMPANY.search(row["name"]):
        raise stop("資本金のある会社の名前ではない")
    if row["status"] not in STATUSES:
        raise stop("status の言葉が違う")
    try:
        date.fromisoformat(row["checked"])
    except ValueError:
        raise stop("調べた日の形が違う") from None
    if row["source"]:
        url = _URL.fullmatch(row["source"])
        if not url:
            raise stop("出典の URL の形が違う")
        if url[1] not in HOSTS:
            raise stop("出典のサイトが、使ってよい一覧に無い")
    if row["capital"] == "":
        if row["day"] or row["status"] != STATUSES[0]:
            raise stop("額が無いのに、日付か確認の状態がある")
        if not row["note"]:
            raise stop("額が無いわけが、note に書かれていない")
        return {**row, "capital": None}
    if not re.fullmatch(r"[1-9]\d{0,14}", row["capital"]):
        raise stop("資本金の額の形が違う")
    if row["day"] not in (SURE, UNDATED):
        raise stop("day の言葉が違う")
    if not row["document"] or not row["source"]:
        raise stop("出典が無い")
    return {**row, "capital": int(row["capital"])}


def capital_bytes(rows: Iterable[dict[str, object]]) -> bytes:
    """1社1行。直した所が差分で分かるようにする。"""
    lines = [json.dumps(row, ensure_ascii=False) for row in rows]
    return ("[\n" + ",\n".join(lines) + "\n]\n" if lines else "[]\n").encode()


def unmatched(rows: Iterable[dict[str, object]], path: Path = DONATIONS_SCREEN) -> int:
    """寄附の一覧に無い会社の数。名前を直したときに、使われなくなった記録に気づくため。"""
    screen = json.loads(path.read_text(encoding="utf-8"))
    names = {
        (org["year"], plain(company["name"]))
        for org in screen["orgs"]
        for company in org["companies"]
        if company["name"] is not None
    }
    return sum((row["year"], plain(str(row["name"]))) not in names for row in rows)


def main() -> int:
    argparse.ArgumentParser(description="会社の資本金のデータを作る").parse_args()
    try:
        rows = load()
        lost = unmatched(rows)
        with one_writer(LOCAL):
            write_whole(SCREEN_FILE, capital_bytes(rows))
    except (CapitalError, OSError, KeyError, TypeError, ValueError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1
    known = sum(row["capital"] is not None for row in rows)
    print(f"{SCREEN_FILE} を書いた：{len(rows)}社（資本金が分かる {known}社）")
    if lost:
        print(f"要確認：寄附の一覧に同じ名前が無い会社が{lost}社ある。名前を直したなら、記録も直す")
    return 0


if __name__ == "__main__":
    sys.exit(main())
