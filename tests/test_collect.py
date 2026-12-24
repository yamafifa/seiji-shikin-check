"""手元の偽のサーバーだけを使う。総務省のサイトにはつながない。"""

import json
import re
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from fakes import FakeSite, make_pdf, quick, serve
from seiji_shikin import collect
from seiji_shikin.collect import (
    FUND,
    GRANT,
    HEADQUARTERS,
    INDEX,
    REPORT,
    SOURCES_FILE,
    Year,
    differences,
    find_notices,
    list_year,
    load_files,
    load_sources,
    parse_columns,
)
from seiji_shikin.fetch import REPORTS, FetchError, Store

SOURCES = """
[[year]]
year = "R7"
reports = "SS20261127"
grants = "SK20260925/TK"
headquarters = 2
funds = 1
report_files = 5
grant_files = 5

[[party]]
name = "甲党"
names = ["甲党本部", "甲党"]
former = ["旧甲党"]

[[party]]
name = "乙党"
names = ["乙党"]

[[party]]
name = "丙の会"
names = ["丙の会"]

[[fund]]
name = "甲協会"
party = "甲党"
"""
YEAR = Year("R7", "SS20261127", "SK20260925/TK", 2, 1, 5, 5)
SS = f"{REPORTS}/SS20261127/"
TK = f"{REPORTS}/SK20260925/TK/"
SD = f"{REPORTS}/SD20260930.html"


def links(items: list[tuple[str, str]]) -> str:
    return "".join(
        f'<a href="{href}">{name}<img src="p.gif" alt="PDF"></a><br />' for href, name in items
    )


def table(columns: dict[str, list[tuple[str, str]]]) -> bytes:
    """総務省のページと同じ、見出しの行と中身の行の表。外側の飾りの表と、ほかの表もある。"""
    head = "".join(f"<th>{title}</th>" for title in columns)
    body = "".join(f"<td>{links(items)}</td>" for items in columns.values())
    return (
        f"<html><body><table><tr><td><table><tr>{head}</tr><!-- <th>x</th> -->"
        f"<tr>{body}</tr></table>"
        "<table><tr><th>議員別</th></tr><tr><td><a href='SC/01.html'>ア</a></td></tr></table>"
        "</td></tr></table></body></html>"
    ).encode("cp932")


def page(items: list[tuple[str, str]]) -> bytes:
    return f"<html><body><a href='/top.html'>戻る</a>{links(items)}</body></html>".encode("cp932")


def fill(site: FakeSite, head: str = "SF/000010.html", fund: str = "SF/007210.html") -> None:
    """本部2・政治資金団体1、収支報告書5・使途等報告書5ファイルの、小さな総務省のサイト。"""
    site.pages = {
        SS: table(
            {
                "政党本部": [(SS + head, "甲党本部"), (SS + "SF/000020.html", "乙党")],
                "政党の支部": [(SS + "SL/000010.html", "甲党")],
                "政治資金団体": [(SS + fund, "甲協会")],
            }
        ),
        SS + head: page(
            [
                ("/c/12.pdf", "甲党本部（２／２）〔支出(1)〕"),
                ("/c/11.pdf", "甲党本部（１／２）〔表紙〕"),
            ]
        ),
        SS + "SF/000020.html": page([("/c/21.pdf", "乙党")]),
        SS + fund: page([("/c/31.pdf", "甲協会（１／２）"), ("/c/32.pdf", "甲協会（２／２）")]),
        TK: table(
            {
                "政党本部": [("SH01.html", "丙の会"), ("SH02.html", "甲党")],
                "政党支部": [("SS02.html", "甲党")],
                "総括文書<br />（支部分）": [("SBS02.html", "甲党")],
                "総括文書<br />（本部及び支部分）": [
                    ("/c/s1.pdf", "丙の会"),
                    ("/c/s2.pdf", "甲党"),
                ],
            }
        ),
        TK + "SH01.html": page([("/c/41.pdf", "丙の会（表紙）")]),
        TK + "SH02.html": page(
            [("/c/51.pdf", "甲党（表紙、収支の総括表）"), ("/c/52.pdf", "甲党（その４　支出(1)）")]
        ),
    }
    for number, name in enumerate(["11", "12", "21", "31", "32", "41", "51", "52", "s1", "s2"], 1):
        site.pages[f"/c/{name}.pdf"] = make_pdf(number)


@pytest.fixture
def site() -> Iterator[FakeSite]:
    with serve() as fake:
        fill(fake)
        yield fake


@pytest.fixture
def home(site: FakeSite, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """命令を動かす、空のフォルダ。"""
    (tmp_path / "data").mkdir()
    (tmp_path / "data/sources.toml").write_text(SOURCES, "utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(collect, "Client", lambda: quick(site))
    return tmp_path


@pytest.fixture
def sources(home: Path) -> collect.Sources:
    return load_sources(home / "data/sources.toml")


def run(monkeypatch: pytest.MonkeyPatch, command: str) -> int:
    monkeypatch.setattr(sys, "argv", ["collect", command])
    return collect.main()


# ---- 党と団体の一覧（課題8）


def test_role_comes_from_the_heading_not_the_number(
    site: FakeSite, sources: collect.Sources
) -> None:
    before = list_year(quick(site), sources, YEAR)
    # 番号を入れ替えても、本部と政治資金団体を取り違えない
    fill(site, head="SF/007210.html", fund="SF/000010.html")
    after = list_year(quick(site), sources, YEAR)
    assert before == after
    assert [(x.kind, x.role, x.org, collect.party_of(sources, x.role, x.org)) for x in after] == [
        (REPORT, HEADQUARTERS, "甲党本部", "甲党"),
        (REPORT, HEADQUARTERS, "乙党", "乙党"),
        (REPORT, FUND, "甲協会", "甲党"),
        (GRANT, HEADQUARTERS, "丙の会", "丙の会"),
        (GRANT, HEADQUARTERS, "甲党", "甲党"),
    ]


def test_unknown_name_stops(site: FakeSite, sources: collect.Sources) -> None:
    del sources.parties["乙党"]
    with pytest.raises(FetchError, match=r"どの党のものか.*乙党"):
        list_year(quick(site), sources, YEAR)


def test_fund_of_unknown_party_stops(tmp_path: Path) -> None:
    path = tmp_path / "sources.toml"
    path.write_text(SOURCES.replace('party = "甲党"', 'party = "丁党"'), "utf-8")
    with pytest.raises(FetchError, match="丁党"):
        load_sources(path)


def test_fund_of_undecided_party_can_be_written(tmp_path: Path) -> None:
    path = tmp_path / "sources.toml"
    path.write_text(SOURCES.replace('party = "甲党"', 'party = "不明"'), "utf-8")
    assert load_sources(path).funds == {"甲協会": "不明"}


def test_same_name_in_two_parties_stops(tmp_path: Path) -> None:
    path = tmp_path / "sources.toml"
    path.write_text(SOURCES.replace('names = ["乙党"]', 'names = ["乙党", "甲党"]'), "utf-8")
    with pytest.raises(FetchError, match="同じ名前が2回"):
        load_sources(path)


def test_same_name_twice_in_a_column_stops(site: FakeSite, sources: collect.Sources) -> None:
    site.pages[SS] = table(
        {
            "政党本部": [(SS + "SF/000010.html", "乙党"), (SS + "SF/000020.html", "乙党")],
            "政治資金団体": [(SS + "SF/007210.html", "甲協会")],
        }
    )
    with pytest.raises(FetchError, match="同じ名前が2つ以上"):
        list_year(quick(site), sources, YEAR)


@pytest.mark.parametrize(
    ("summaries", "message"),
    [
        ([("/c/s2.pdf", "甲党")], "丙の会 の使途等報告書の総括文書が無い"),
        (
            [("/c/s1.pdf", "丙の会"), ("/c/s2.pdf", "甲党"), ("/c/s3.pdf", "乙党")],
            "総括文書だけに名前がある: 乙党",
        ),
    ],
)
def test_summaries_must_match_headquarters(
    site: FakeSite, sources: collect.Sources, summaries: list[tuple[str, str]], message: str
) -> None:
    site.pages[TK] = table(
        {
            "政党本部": [("SH01.html", "丙の会"), ("SH02.html", "甲党")],
            "総括文書（本部及び支部分）": summaries,
        }
    )
    with pytest.raises(FetchError, match=message):
        list_year(quick(site), sources, YEAR)


def test_real_sources_cover_three_years() -> None:
    sources = load_sources(Path(__file__).parents[1] / SOURCES_FILE)
    assert [(y.year, y.headquarters, y.funds, y.report_files) for y in sources.years] == [
        ("R7", 12, 3, 88),
        ("R6", 11, 3, 69),
        ("R5", 11, 3, 62),
    ]


@pytest.mark.parametrize(
    "broken",
    [
        b"<html>maintenance</html>",
        table({"政党本部": [("a.html", "甲党")]}) * 2,
        "<table><tr><th>政党本部</th><th>政党の支部</th></tr><tr><td></td></tr></table>".encode(
            "cp932"
        ),
        "<table><tr><th>政党本部</th><th>政党本部</th></tr></table>".encode("cp932"),
    ],
)
def test_unknown_table_stops(broken: bytes) -> None:
    with pytest.raises(FetchError, match="政党本部"):
        parse_columns(broken)


def test_empty_column_stops(site: FakeSite, sources: collect.Sources) -> None:
    site.pages[SS] = table({"政党本部": [(SS + "SF/000010.html", "甲党本部")], "政治資金団体": []})
    with pytest.raises(FetchError, match="政治資金団体"):
        list_year(quick(site), sources, YEAR)


# ---- 取るファイルの一覧（課題9・11）


def test_list_does_not_fetch_pdfs_or_branches(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "list") == 0
    assert (
        "政党本部 2・政治資金団体 1、収支報告書 5・使途等報告書 5 ファイル"
        in capsys.readouterr().out
    )
    assert not [p for p in site.requests if p.endswith(".pdf")]
    assert not [p for p in site.requests if "/SL/" in p or "SS02" in p or "SBS02" in p]


def test_file_names_and_order(site: FakeSite, sources: collect.Sources) -> None:
    listings = list_year(quick(site), sources, YEAR)
    assert [(f.name, f.url.removeprefix(site.origin), f.contents) for f in listings[0].files] == [
        ("R7/甲党本部/収支報告書_01-02.pdf", "/c/11.pdf", "表紙"),
        ("R7/甲党本部/収支報告書_02-02.pdf", "/c/12.pdf", "支出(1)"),
    ]
    assert [(f.name, f.url.removeprefix(site.origin), f.contents) for f in listings[4].files] == [
        ("R7/甲党/使途等報告書_01-02.pdf", "/c/51.pdf", "表紙、収支の総括表"),
        ("R7/甲党/使途等報告書_02-02.pdf", "/c/52.pdf", "その4支出(1)"),
        ("R7/甲党/使途等報告書_総括文書.pdf", "/c/s2.pdf", "総括文書(本部及び支部分)"),
    ]


@pytest.mark.parametrize(
    ("path", "items", "message"),
    [
        ("SF/000010.html", [("/c/11.pdf", "甲党本部（１／２）")], "全部そろっていない"),
        (
            "SF/000010.html",
            [("/c/11.pdf", "甲党本部（１／２）"), ("/c/12.pdf", "甲党本部（１／２）")],
            "全部そろっていない",
        ),
        (
            "SF/000010.html",
            [("/c/11.pdf", "甲党本部（１／２）"), ("/c/12.pdf", "甲党本部（２／３）")],
            "全部そろっていない",
        ),
        ("SF/000020.html", [("/c/21.pdf", "甲党")], "ほかの名前"),
        ("SF/000020.html", [], "リンクが無い"),
        ("SF/000020.html", [("/c/11.pdf", "乙党")], "同じURL"),
    ],
)
def test_wrong_report_page_stops(
    site: FakeSite,
    sources: collect.Sources,
    path: str,
    items: list[tuple[str, str]],
    message: str,
) -> None:
    site.pages[SS + path] = page(items)
    with pytest.raises(FetchError, match=message):
        list_year(quick(site), sources, YEAR)


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ([], "リンクが無い"),
        ([("/c/41.pdf", "丙の会東京支部（表紙）")], "ほかの形の名前"),
        ([("/c/41.pdf", "丙の会")], "ほかの形の名前"),
    ],
)
def test_wrong_grant_page_stops(
    site: FakeSite, sources: collect.Sources, items: list[tuple[str, str]], message: str
) -> None:
    site.pages[TK + "SH01.html"] = page(items)
    with pytest.raises(FetchError, match=message):
        list_year(quick(site), sources, YEAR)


@pytest.mark.parametrize("field", ["headquarters", "funds", "report_files", "grant_files"])
@pytest.mark.parametrize("count", [0, 9])
def test_different_count_is_told_and_not_saved(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    field: str,
    count: int,
) -> None:
    path = home / "data/sources.toml"
    path.write_text(re.sub(rf"{field} = \d+", f"{field} = {count}", SOURCES), "utf-8")
    assert run(monkeypatch, "list") == 1
    assert f"と違う: {count} のはずが" in capsys.readouterr().out
    assert not (home / "data/files.json").exists()


def test_huge_part_number_stops(site: FakeSite, sources: collect.Sources) -> None:
    site.pages[SS + "SF/000020.html"] = page(
        [("/c/21.pdf", "乙党（１／９９９９９９９９９９９９）")]
    )
    with pytest.raises(FetchError, match="全部そろっていない"):
        list_year(quick(site), sources, YEAR)


def test_person_name_is_not_shown_in_errors(site: FakeSite, sources: collect.Sources) -> None:
    pages = dict(site.pages)
    for path, items in (
        (SS + "SF/000020.html", [("/c/21.pdf", "乙党（山田　太郎）")]),
        (TK + "SH01.html", [("/c/41.pdf", "丙の会（山田　太郎）")]),
        (TK + "SH01.html", [("/c/41.pdf", "山田　太郎")]),
        (TK + "SH01.html", [("/c/41.pdf", "丙の会（支出、山田　太郎）")]),
    ):
        site.pages = {**pages, path: page(items)}
        with pytest.raises(FetchError) as error:
            list_year(quick(site), sources, YEAR)
        assert "山田" not in str(error.value)


def test_person_name_in_summary_is_not_shown(site: FakeSite, sources: collect.Sources) -> None:
    site.pages[TK] = table(
        {
            "政党本部": [("SH02.html", "甲党")],
            "総括文書（本部及び支部分）": [
                ("/c/s2.pdf", "甲党"),
                ("/c/s3.pdf", "丁党（山田　太郎）"),
            ],
        }
    )
    with pytest.raises(FetchError, match=r"総括文書だけに名前がある: 丁党$"):
        list_year(quick(site), sources, YEAR)


def test_list_goes_on_when_one_year_is_gone(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gone = """
[[year]]
year = "R4"
reports = "SS20231124"
grants = "SK20230929/TK"
headquarters = 2
funds = 1
report_files = 5
grant_files = 5
"""
    (home / "data/sources.toml").write_text(gone + SOURCES, "utf-8")
    assert run(monkeypatch, "list") == 1
    assert "要確認 R4: 収支報告書のページが無い" in capsys.readouterr().out
    assert list(load_files(home / "data/files.json")) == ["R7"]


def test_list_does_not_overwrite_old_list(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    before = (home / "data/files.json").read_bytes()
    site.pages[SS + "SF/000020.html"] = page([("/c/29.pdf", "乙党")])
    assert run(monkeypatch, "list") == 1
    assert "URL が変わった（差し替えかもしれない）: R7/乙党/" in capsys.readouterr().out
    assert (home / "data/files.json").read_bytes() == before


def test_differences(site: FakeSite, sources: collect.Sources) -> None:
    old = list_year(quick(site), sources, YEAR)
    assert differences(old, old) == []
    assert len(differences(old, old[1:])) == 2
    assert all("無くなった" in line for line in differences(old, old[1:]))
    assert all("増えた" in line and "http" in line for line in differences(old[1:], old))
    first = old[0].files[0]
    new = [replace(old[0], files=[replace(first, contents="別"), *old[0].files[1:]]), *old[1:]]
    assert differences(old, new) == [f"中身の説明が変わった: {first.name}"]


# ---- 取る・そろっているかを見る（課題10）


def test_fetch_all_then_nothing_new(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    assert run(monkeypatch, "status") == 1
    assert "足りない 5" in capsys.readouterr().out
    assert run(monkeypatch, "fetch") == 0
    assert "新しく取った 10 件" in capsys.readouterr().out

    site.requests.clear()
    assert run(monkeypatch, "fetch") == 0
    assert "新しく取った 0 件" in capsys.readouterr().out
    assert run(monkeypatch, "status") == 0
    assert site.requests == []
    out = capsys.readouterr().out
    assert "合計 10 ファイル、55 ページ" in out
    rows = [line.split() for line in out.splitlines()]
    assert rows[1][:7] == ["R7", "甲党本部", "甲党", "2/2", "3", "3/3", "25"]
    assert rows[2][:7] == ["R7", "乙党", "乙党", "1/1", "3", "一覧に無し", "-"]
    assert rows[4][:7] == ["R7", "丙の会", "丙の会", "一覧に無し", "-", "2/2", "15"]


def test_fetch_goes_on_and_tells_what_is_missing(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    kept = site.pages.pop("/c/21.pdf")
    assert run(monkeypatch, "fetch") == 1
    out = capsys.readouterr().out
    assert "要確認 R7: 取れなかった" in out
    assert "新しく取った 9 件、取れなかった 1 件" in out
    assert run(monkeypatch, "status") == 1
    site.pages["/c/21.pdf"] = kept
    site.requests.clear()
    assert run(monkeypatch, "fetch") == 0
    assert "新しく取った 1 件" in capsys.readouterr().out
    assert site.requests == ["/c/21.pdf"]


def test_fetch_stops_when_everything_fails(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    for path in site.pages:
        site.statuses[path] = [503] * 99
    site.requests.clear()
    assert run(monkeypatch, "fetch") == 1
    assert "続けて 5 件つながらない" in capsys.readouterr().err
    assert len(site.requests) == 5 * 3


def test_gone_files_do_not_block_the_others(
    site: FakeSite, home: Path, sources: collect.Sources, capsys: pytest.CaptureFixture[str]
) -> None:
    # 総務省から消えたものが続いても、サイトの不調とはみなさない
    gone = [
        collect.File(f"R5/乙党/{n}.pdf", f"{site.origin}/gone/{n}.pdf", "表紙") for n in range(9)
    ]
    alive = list_year(quick(site), sources, YEAR)[0]
    store = Store(home / "local", home / "data/manifest.json")
    years = {"R5": [replace(alive, org="乙党", files=gone)], "R7": [alive]}
    assert collect.fetch_all(quick(site), store, years) == 1
    assert "新しく取った 2 件、取れなかった 9 件" in capsys.readouterr().out


def test_fetch_stops_when_maintenance_pages_come_back(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    for path in site.pages:
        site.pages[path] = b"<html>maintenance</html>"
    site.requests.clear()
    assert run(monkeypatch, "fetch") == 1
    assert "続けて 5 件" in capsys.readouterr().err
    assert len(site.requests) == 5


def test_file_on_disk_is_not_a_sign_that_the_site_works(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    kept = {"/c/12.pdf", "/c/31.pdf"}
    broken = [p for p in site.pages if p.startswith("/c/") and p not in kept]
    for path in broken:
        site.statuses[path] = [503] * 99
    run(monkeypatch, "fetch")  # 続けて5件つながらないところまでに、2つが手元に入る
    capsys.readouterr()
    site.requests.clear()
    for path in kept:
        site.statuses[path] = [503] * 99
    assert run(monkeypatch, "fetch") == 1
    assert "続けて 5 件" in capsys.readouterr().err
    assert len(site.requests) == 5 * 3


def test_fetch_stops_at_once_when_refused(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    site.statuses["/c/11.pdf"] = [429]
    site.requests.clear()
    assert run(monkeypatch, "fetch") == 1
    assert "429" in capsys.readouterr().err
    assert site.requests == ["/c/11.pdf"]


def test_fetch_starts_from_the_oldest_year(
    site: FakeSite, home: Path, sources: collect.Sources
) -> None:
    first, second, *_ = list_year(quick(site), sources, YEAR)
    site.requests.clear()
    store = Store(home / "local", home / "data/manifest.json")
    collect.fetch_all(quick(site), store, {"R10": [first], "R9": [second]})
    assert site.requests == ["/c/21.pdf", "/c/11.pdf", "/c/12.pdf"]


def test_files_stay_when_the_site_is_gone(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    run(monkeypatch, "fetch")
    manifest = (home / "data/manifest.json").read_bytes()
    site.pages = {INDEX: page([(SS, "定期公表")])}
    capsys.readouterr()
    assert run(monkeypatch, "watch") == 1
    assert "手元の分は残す" in capsys.readouterr().out
    assert run(monkeypatch, "fetch") == 0
    assert run(monkeypatch, "status") == 0
    assert (home / "data/manifest.json").read_bytes() == manifest


def test_status_finds_missing_and_changed_files(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    run(monkeypatch, "fetch")
    pdf = home / "local/pdf/R7"
    (pdf / "乙党/収支報告書_01-01.pdf").unlink()
    changed = pdf / "甲協会/収支報告書_01-02.pdf"
    changed.write_bytes(changed.read_bytes()[:-1] + b"x")
    capsys.readouterr()
    assert run(monkeypatch, "status") == 1
    out = capsys.readouterr().out
    assert "足りない 1" in out
    assert "記録と違う 1" in out
    assert "合計 8 ファイル" in out


def test_status_finds_record_of_another_url(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    run(monkeypatch, "fetch")
    path = home / "data/files.json"
    path.write_text(path.read_text("utf-8").replace("/c/21.pdf", "/c/29.pdf"), "utf-8")
    capsys.readouterr()
    assert run(monkeypatch, "status") == 1
    assert "記録と違う 1" in capsys.readouterr().out


def test_status_does_not_hide_one_of_two_reports(
    site: FakeSite, home: Path, sources: collect.Sources
) -> None:
    first, *others = list_year(quick(site), sources, YEAR)
    years = {"R7": [first, replace(first, org="甲党"), *others]}
    with pytest.raises(FetchError, match="2つある"):
        collect.status(Store(home / "local", home / "data/manifest.json"), sources, years)


@pytest.mark.parametrize("missing", [("乙党", REPORT), ("甲党", GRANT)])
def test_status_tells_when_the_list_is_incomplete(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    missing: tuple[str, str],
) -> None:
    run(monkeypatch, "list")
    run(monkeypatch, "fetch")
    path = home / "data/files.json"
    years = load_files(path)
    years["R7"] = [x for x in years["R7"] if (x.org, x.kind) != missing]
    collect.save_files(path, years)
    capsys.readouterr()
    assert run(monkeypatch, "status") == 1
    assert "一覧が欠けているかもしれない" in capsys.readouterr().out


def test_status_without_list_is_not_complete(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "status") == 1
    assert "一覧がまだ無い" in capsys.readouterr().out
    assert run(monkeypatch, "fetch") == 1
    assert "先に list" in capsys.readouterr().err


# ---- 出し直しを知らせる（課題12）


def amendments(section: str, *names: str) -> bytes:
    items = links([(f"../contents/SD20260930/{i:02}.pdf", n) for i, n in enumerate(names, 1)])
    return (
        '<span class="list-item">令和6年分</span><hr /><div class="list">'
        f"<strong>[{section}]</strong><br />{items}</div>"
    ).encode("cp932")


OTHER = "その他の政治団体"


@pytest.mark.parametrize(
    ("section", "name", "reason"),
    [
        (OTHER, "甲党本部", "出し直しかもしれない"),
        (OTHER, "甲協会", "出し直しかもしれない"),
        (OTHER, "甲党　（山田　太郎）", "似た名前"),
        (OTHER, "旧甲党", "似た名前"),
        (OTHER, "乙党本部", "似た名前"),
        (OTHER, "一般財団法人甲協会", "似た名前"),
        (OTHER, "甲党を応援する会", None),
        ("政党の支部", "甲党東京都支部", None),
        ("国会議員関係政治団体（政党の支部を除く。）", "後援会", None),
        # 名前が変わっていても、政党本部の区分にあれば知らせる
        ("政党本部", "知らない党", "出し直しかもしれない"),
        ("知らない区分", "知らない党", "出し直しかもしれない"),
    ],
)
def test_find_notices(
    sources: collect.Sources, section: str, name: str, reason: str | None
) -> None:
    found = find_notices(sources, "SD20260930.html", amendments(section, name))
    assert [n.reason for n in found] == ([reason] if reason else [])


@pytest.mark.parametrize(
    ("section", "name", "reason"),
    [
        ("政党本部", "知らない党", "出し直しかもしれない"),
        (OTHER, "甲党本部", "出し直しかもしれない"),
        (OTHER, "甲党（山田　太郎）", "似た名前"),
        (OTHER, "サイトマップ", None),
    ],
)
def test_link_that_is_not_a_pdf_is_not_overlooked(
    sources: collect.Sources, section: str, name: str, reason: str | None
) -> None:
    content = amendments(OTHER, "後援会") + amendments(section, name).replace(b".pdf", b".html")
    found = find_notices(sources, "SD20260930.html", content)
    assert [n.reason for n in found] == ([reason] if reason else [])
    assert "山田" not in str(found)


def test_other_brackets_are_cut_too(sources: collect.Sources) -> None:
    content = amendments("政党本部", "知らない党〔山田　太郎〕", "知らない党「山田　太郎」")
    found = find_notices(sources, "SD20260930.html", content)
    assert [n.name for n in found] == ["知らない党", "知らない党"]


def test_section_does_not_carry_over_to_the_next_year(sources: collect.Sources) -> None:
    content = amendments(OTHER, "後援会") + (
        '<span class="list-item">令和7年分</span><a href="9.pdf">知らない党</a>'.encode("cp932")
    )
    (notice,) = find_notices(sources, "SD20260930.html", content)
    assert (notice.year, notice.section, notice.name) == ("令和7年分", "", "知らない党")


def test_watch_reads_each_page_once_and_drops_person_names(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    site.pages[INDEX] = page(
        [
            (SS, "定期公表"),
            (TK, "定期公表"),
            (SD, "解散分"),
            (f"{REPORTS}/SK20270326/KSS-r08/", "解散支部分"),
            (f"{REPORTS}/SK20230929/TK/", "前の年"),
            (f"{REPORTS}/SS20271126/", "新しい年"),
        ]
    )
    site.pages[SD] = amendments(OTHER, "甲党（山田　太郎）")
    capsys.readouterr()
    assert run(monkeypatch, "watch") == 1
    out = capsys.readouterr().out
    assert "似た名前 SD20260930.html 令和6年分 その他の政治団体 甲党 " in out
    assert f"{site.origin}/senkyo/seiji_s/seijishikin/contents/SD20260930/01.pdf" in out
    assert "新しい公表のページ SS20271126/" in out
    assert "新しい知らせ 2 件" in out
    saved = (home / "data/watch.json").read_text("utf-8")
    assert "山田" not in saved + out
    assert len(json.loads(saved)["notices"]) == 2

    site.requests.clear()
    assert run(monkeypatch, "watch") == 0
    assert SD not in site.requests
    assert INDEX in site.requests
    assert json.loads((home / "data/watch.json").read_text("utf-8")) == json.loads(saved)


def test_watch_tells_about_changed_regular_page(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    site.pages[INDEX] = page([(SS, "定期公表")])
    site.pages[SS + "SF/000020.html"] = page([("/c/29.pdf", "乙党")])
    assert run(monkeypatch, "watch") == 1
    assert "URL が変わった" in capsys.readouterr().out


def test_watch_tells_every_change_of_the_year(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    site.pages[INDEX] = page([(SS, "定期公表")])
    site.pages[SS + "SF/000020.html"] = page([("/c/29.pdf", "乙党")])
    site.pages[TK + "SH01.html"] = page(
        [("/c/41.pdf", "丙の会（表紙）"), ("/c/42.pdf", "丙の会（資産）")]
    )
    capsys.readouterr()
    assert run(monkeypatch, "watch") == 1
    out = capsys.readouterr().out
    assert "URL が変わった（差し替えかもしれない）: R7/乙党/" in out
    assert "ページに増えた: R7/丙の会/使途等報告書_02-02.pdf" in out
    assert "使途等報告書の PDF の数が" in out
    assert f"{site.origin}/c/29.pdf" in out


@pytest.mark.parametrize("broken", [None, "知らない党"])
def test_one_unread_organisation_does_not_hide_the_others(
    site: FakeSite,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    broken: str | None,
) -> None:
    run(monkeypatch, "list")
    site.pages[INDEX] = page([(SS, "定期公表")])
    site.pages[SS + "SF/000020.html"] = page([("/c/29.pdf", "乙党")])
    if broken is None:
        del site.pages[TK + "SH01.html"]
    else:
        site.pages[TK + "SH01.html"] = page([("/c/41.pdf", broken)])
    capsys.readouterr()
    assert run(monkeypatch, "watch") == 1
    out = capsys.readouterr().out
    assert "読めなかったところがある" in out
    assert "URL が変わった（差し替えかもしれない）: R7/乙党/" in out
    assert "無くなった" not in out
    assert "3年で消える" not in out


def test_grants_index_disappears_first(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    # 目次に、形のおかしい関係の無いリンクがあっても見る
    site.pages[INDEX] = page([("/a\u3000b.html", "ほか"), (SS, "定期公表")])
    del site.pages[TK]
    site.pages[SS + "SF/000020.html"] = page([("/c/29.pdf", "乙党")])
    capsys.readouterr()
    assert run(monkeypatch, "watch") == 1
    out = capsys.readouterr().out
    assert "使途等報告書のページが無い（公表から3年で消える）" in out
    assert "URL が変わった（差し替えかもしれない）: R7/乙党/" in out
    assert "新しい知らせ 2 件" in out


def test_many_unreadable_pages_do_not_hide_the_others(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    broken = [f"{REPORTS}/SA2026070{n}.html" for n in range(1, 8)]
    site.pages[INDEX] = page([(p, "追加分") for p in [*broken, SD]])
    for path in broken:
        site.pages[path] = b"<html></html>"
    site.pages[SD] = amendments(OTHER, "甲党本部")
    capsys.readouterr()
    assert run(monkeypatch, "watch") == 1
    out = capsys.readouterr().out
    assert out.count("読めなかったページ") == 7
    assert "出し直しかもしれない SD20260930.html" in out


def test_watch_checks_regular_pages_even_if_amendments_fail(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    paths = [f"{REPORTS}/SA2026070{n}.html" for n in range(1, 8)]
    site.pages[INDEX] = page([(p, "追加分") for p in paths])
    for path in paths:
        site.statuses[path] = [503] * 3
    site.pages[SS + "SF/000020.html"] = page([("/c/29.pdf", "乙党")])
    capsys.readouterr()
    assert run(monkeypatch, "watch") == 1
    out = capsys.readouterr().out
    assert "追加分・解散分を最後まで見ていない: 続けて 5 件" in out
    assert "URL が変わった" in out


def test_watch_stops_at_once_when_refused(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, "list")
    site.pages[INDEX] = page([(SS, "定期公表")])
    for path in (INDEX, SS, SS + "SF/000020.html"):
        site.requests.clear()
        site.statuses = {path: [429]}
        assert run(monkeypatch, "watch") == 1
        assert "429" in capsys.readouterr().err
        assert site.requests[-1] == path


@pytest.mark.parametrize("broken", ["<html>メンテナンス中</html>".encode("cp932"), None, 503])
def test_unreadable_page_is_told_and_seen_again(
    site: FakeSite,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    broken: bytes | int | None,
) -> None:
    run(monkeypatch, "list")
    last = f"{REPORTS}/SA20260731.html"
    site.pages[INDEX] = page([(SD, "解散分"), (last, "追加分")])
    if isinstance(broken, bytes):
        site.pages[SD] = broken
    elif broken is not None:
        site.statuses[SD] = [broken] * 3
    site.pages[last] = amendments(OTHER, "甲党本部")
    site.pages[SS + "SF/000020.html"] = page([("/c/29.pdf", "乙党")])
    capsys.readouterr()
    assert run(monkeypatch, "watch") == 1
    out = capsys.readouterr().out
    assert "読めなかったページ SD20260930.html" in out
    # 1つ読めなくても、ほかのページと定期公表は見る
    assert "出し直しかもしれない SA20260731.html" in out
    assert "URL が変わった" in out
    assert json.loads((home / "data/watch.json").read_text("utf-8"))["pages"] == [last]
    site.pages[SD] = amendments(OTHER, "甲協会")
    run(monkeypatch, "watch")
    assert "出し直しかもしれない SD20260930.html" in capsys.readouterr().out


def test_notice_comes_again_when_it_was_not_received(
    site: FakeSite, home: Path, sources: collect.Sources
) -> None:
    site.pages[INDEX] = page([(SD, "解散分")])
    site.pages[SD] = amendments(OTHER, "甲党本部")
    path = home / "data/watch.json"
    first = next(collect.watch_amendments(quick(site), sources, path))
    assert not path.exists()
    assert list(collect.watch_amendments(quick(site), sources, path)) == [first]
    assert list(collect.watch_amendments(quick(site), sources, path)) == []


def test_empty_index_stops(
    site: FakeSite, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site.pages[INDEX] = "<html>メンテナンス中</html>".encode("cp932")
    assert run(monkeypatch, "watch") == 1
    assert "1つも無い" in capsys.readouterr().out


def test_saved_list_can_be_read_back(site: FakeSite, home: Path, sources: collect.Sources) -> None:
    listings = {"R7": list_year(quick(site), sources, YEAR)}
    collect.save_files(home / "data/files.json", listings)
    assert load_files(home / "data/files.json") == listings
    assert Store(home / "local", home / "data/manifest.json").records == {}
