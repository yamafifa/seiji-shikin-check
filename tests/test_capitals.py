"""資本金の記録。会社の名前と額は作り物。最後の2つだけ、本物の記録を見る。"""

import json
from pathlib import Path

import pytest

from seiji_shikin import capitals
from seiji_shikin.capitals import (
    CAPITALS_FILE,
    COLUMNS,
    SCREEN_FILE,
    SURE,
    UNDATED,
    CapitalError,
    capital_bytes,
    load,
    unmatched,
)

GOOD = {
    "year": "R7",
    "name": "株式会社みほん",
    "capital": "1000000000",
    "day": SURE,
    "document": "有価証券報告書（作り物）",
    "source": "https://example.co.jp/ir/a_1.pdf#page=3",
    "checked": "2026-12-26",
    "status": "未確認",
    "note": "",
}


@pytest.fixture(autouse=True)
def _host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capitals, "HOSTS", {*capitals.HOSTS, "example.co.jp"})


UNKNOWN = {"capital": "", "day": "", "document": "", "source": "", "note": "資料が見つからない"}


def write(folder: Path, *rows: dict[str, str], header: str = "\t".join(COLUMNS)) -> Path:
    path = folder / "capitals.tsv"
    lines = [header, *("\t".join(row.values()) for row in rows)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_額のある行と分からない行を読む(tmp_path: Path) -> None:
    path = write(tmp_path, GOOD, {**GOOD, **UNKNOWN, "name": "見本有限会社"})
    first, second = load(path)
    assert first == {**GOOD, "capital": 1_000_000_000}
    assert (second["capital"], second["note"]) == (None, "資料が見つからない")
    assert load(write(tmp_path, {**GOOD, "day": UNDATED}))[0]["day"] == UNDATED
    assert json.loads(capital_bytes([first, second])) == [first, second]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"year": "2025"}, "年の形"),
        ({"name": "みほん相互会社"}, "資本金のある会社"),
        ({"name": "みほん協会"}, "資本金のある会社"),
        ({"name": ""}, "資本金のある会社"),
        ({"name": "株式会社みほん "}, "空白"),
        ({"capital": "0"}, "額の形"),
        ({"capital": "-1"}, "額の形"),
        ({"capital": "10億円"}, "額の形"),
        ({"capital": "1,000"}, "額の形"),
        ({"capital": "１０００"}, "額の形"),
        ({"capital": ""}, "額が無いのに"),
        ({"day": ""}, "day の言葉"),
        ({"day": "たぶん1月1日の額"}, "day の言葉"),
        ({"source": ""}, "出典が無い"),
        ({"document": ""}, "出典が無い"),
        ({"source": "http://example.co.jp/a"}, "URL"),
        ({"source": "javascript:alert(1)"}, "URL"),
        ({"source": 'https://example.co.jp/"onclick'}, "URL"),
        ({"source": "https://example.co.jp@evil.example/a"}, "URL"),
        ({"source": "https://example.co.jp/a?url=https%3A%2F%2Fevil.example"}, "URL"),
        ({"source": "https://evil.example/a.pdf"}, "使ってよい一覧"),
        ({"source": "https://127.0.0.1/a.pdf"}, "使ってよい一覧"),
        ({"source": "https://www.example.co.jp/a.pdf"}, "使ってよい一覧"),
        ({"checked": ""}, "調べた日"),
        ({"checked": "2026-02-30"}, "調べた日"),
        ({"status": "済み"}, "status"),
        ({**UNKNOWN, "note": ""}, "わけ"),
        ({**UNKNOWN, "status": "確認済み"}, "額が無いのに"),
        ({**UNKNOWN, "day": UNDATED}, "額が無いのに"),
    ],
)
def test_欠けた所や形の違う所があれば止まる(
    tmp_path: Path, change: dict[str, str], why: str
) -> None:
    with pytest.raises(CapitalError, match=f"3行目：.*{why}"):
        load(write(tmp_path, {**GOOD, "name": "ほか株式会社"}, {**GOOD, **change}))


def test_同じ会社が2行あれば止まる(tmp_path: Path) -> None:
    same = {**GOOD, "name": "株式会社　みほん"}
    with pytest.raises(CapitalError, match="2行"):
        load(write(tmp_path, GOOD, same))
    assert len(load(write(tmp_path, GOOD, {**same, "year": "R6"}))) == 2


def test_見出しか欄の数が違えば止まる(tmp_path: Path) -> None:
    with pytest.raises(CapitalError, match="見出し"):
        load(write(tmp_path, GOOD, header="year\tname"))
    with pytest.raises(CapitalError, match="欄の数"):
        load(write(tmp_path, {**GOOD, "more": "x"}))
    empty = tmp_path / "empty.tsv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(CapitalError, match="見出し"):
        load(empty)


def test_寄附の一覧に無い会社を数える(tmp_path: Path) -> None:
    screen = tmp_path / "donations.json"
    company = [{"name": "株式会社みほん"}, {"name": None}]
    screen.write_text(json.dumps({"orgs": [{"year": "R7", "companies": company}]}), "utf-8")
    rows = load(write(tmp_path, GOOD, {**GOOD, "year": "R6"}, {**GOOD, "name": "みほ株式会社"}))
    assert unmatched(rows, screen) == 2


def test_止まったときは画面のデータを書きかえない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = tmp_path / "capitals.json"
    made.write_text("前のまま", encoding="utf-8")
    monkeypatch.setattr(capitals, "SCREEN_FILE", made)
    monkeypatch.setattr(capitals, "LOCAL", tmp_path / "local")
    monkeypatch.setattr("sys.argv", ["capitals"])
    bad = write(tmp_path, {**GOOD, "capital": "x"})
    monkeypatch.setattr(capitals, "load", lambda: load(bad))
    assert capitals.main() == 1
    assert made.read_text(encoding="utf-8") == "前のまま"
    good = load(write(tmp_path, GOOD))
    monkeypatch.setattr(capitals, "load", lambda: good)
    assert capitals.main() == 0
    assert json.loads(made.read_text(encoding="utf-8")) == good


def test_画面のデータは記録から作り直したものと同じ() -> None:
    assert SCREEN_FILE.read_bytes() == capital_bytes(load(CAPITALS_FILE))


def test_本物の記録は空ではない() -> None:
    assert len(load(CAPITALS_FILE)) >= 63
