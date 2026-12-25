"""元の報告書のリンクのデータ。団体の名前と URL は作り物。最後の3つだけ、本物の一覧を見る。"""

from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from seiji_shikin import reports, screen
from seiji_shikin.collect import FUND, GRANT, HEADQUARTERS, REPORT, File, Listing, Sources, Year
from seiji_shikin.fetch import FetchError, one_writer
from seiji_shikin.reports import REPORTS_FILE, make_from_files, make_reports
from seiji_shikin.sorting import Page, Verdict

BASE = "https://www.soumu.go.jp/a"


def listing(kind: str, role: str, org: str, count: int, year: str = "R7") -> Listing:
    names = [f"{year}/{org}/{kind}_{n:02d}-{count:02d}.pdf" for n in range(1, count + 1)]
    files = [
        File(name, f"{BASE}/{abs(hash(name))}.pdf", "" if count == 1 else "支出") for name in names
    ]
    return Listing(kind, role, org, files)


def pages(item: Listing, *forms: tuple[int | None, ...]) -> list[Page]:
    return [
        Page(file.name, number, form, Verdict.SKIP, "")
        for file, numbers in zip(item.files, forms, strict=True)
        for number, form in enumerate(numbers, 1)
    ]


class World:
    """自由民主党のように、収支報告書と使途等報告書で名前が違う党と、その政治資金団体。"""

    def __init__(self) -> None:
        self.main = listing(REPORT, HEADQUARTERS, "みほん党本部", 3)
        self.fund = listing(REPORT, FUND, "みほん協会", 1)
        self.grant = listing(GRANT, HEADQUARTERS, "みほん党", 2)
        self.sources = Sources(
            [Year("R7", "SS", "SK", 1, 1, 4, 2)],
            {"みほん党本部": "みほん党", "みほん党": "みほん党", "ほか党": "ほか党"},
            {"みほん協会": "みほん党"},
            set(),
        )
        self.years = {"R7": [self.main, self.fund, self.grant]}
        self.urls = {f.name: f.url for item in self.years["R7"] for f in item.files}
        self.pages = {
            ("R7", "みほん党本部"): pages(self.main, (1, 2, 15), (15, 16, 16), (16, 20)),
            ("R7", "みほん協会"): pages(self.fund, (1, 2, 15, 15)),
        }

    def make(self) -> list[dict[str, Any]]:
        made: Any = make_reports(self.sources, self.years, self.urls, self.pages)
        assert made["years"] == ["R7"]
        assert made["parties"] == ["みほん党", "ほか党"]
        rows: list[dict[str, Any]] = made["reports"]
        return rows

    def change(self, url: str, *, both: bool = True) -> None:
        """最初の PDF の URL を替える。both なら、取った記録も同じに替える。"""
        first = self.main.files[0]
        self.main.files[0] = replace(first, url=url)
        if both:
            self.urls[first.name] = url


def test_the_names_differ_but_the_party_is_the_same() -> None:
    main, fund, grant = World().make()
    assert [r["party"] for r in (main, fund, grant)] == ["みほん党"] * 3
    assert [r["kind"] for r in (main, fund, grant)] == [REPORT, REPORT, GRANT]
    assert [r["role"] for r in (main, fund, grant)] == [HEADQUARTERS, FUND, HEADQUARTERS]


def test_the_start_is_written_for_each_pdf() -> None:
    main, fund, grant = World().make()
    assert main["transfers"] == [{"part": 2, "page": 2}, {"part": 3, "page": 1}]
    assert main["activities"] == [{"part": 1, "page": 3}, {"part": 2, "page": 1}]
    assert fund["transfers"] == []
    assert fund["activities"] == [{"part": 1, "page": 3}]
    assert grant["transfers"] == grant["activities"] == []


def test_a_grant_report_does_not_borrow_the_pages_of_the_same_name() -> None:
    """公明党などは、2つの報告書の団体の名前が同じ。"""
    world = World()
    world.grant = listing(GRANT, HEADQUARTERS, "みほん党本部", 2)
    world.years["R7"][2] = world.grant
    world.urls |= {f.name: f.url for f in world.grant.files}
    assert world.make()[2]["transfers"] == []


def test_a_report_of_one_pdf_without_a_description_stays() -> None:
    fund = World().make()[1]
    assert [f["contents"] for f in fund["files"]] == [""]
    assert fund["files"][0]["url"].startswith(BASE)


@pytest.mark.parametrize(
    "url",
    [
        "http://www.soumu.go.jp/a/1.pdf",
        "https://wwwXsoumu.go.jp/1.pdf",
        "https://www.soumu.go.jp.example.com/a/1.pdf",
        "https://example.com/www.soumu.go.jp/1.pdf",
        "https://www.soumu.go.jp@example.com/1.pdf",
        "https://www.soumu.go.jp:8443/a/1.pdf",
        "https://www.soumu.go.jp/a/1.html",
        "https://www.soumu.go.jp/a/1.pdf?x=1",
        "https://www.soumu.go.jp/a.html#1.pdf",
        "https://www.soumu.go.jp\\@example.com/1.pdf",
        "https://www.soumu.go.jp/a/\n1.pdf",
        "https://www.soumu.go.jp/a/1.pdf\n",
        "https://www.soumu.go.jp/a/\\1.pdf",
        "https://www.soumu.go.jp/a/../1.pdf",
        "https://www.soumu.go.jp/a/%2e%2e/1.pdf",
        "https://www.soumu.go.jp/a/%E5%B1%B1.pdf",
        "https://www.soumu.go.jp/a/見本.pdf",
        "javascript:alert(1)//.pdf",
        "",
    ],
)
def test_only_pdfs_of_the_ministry_become_links(url: str) -> None:
    world = World()
    world.change(url)
    with pytest.raises(FetchError, match="総務省の PDF の URL ではない"):
        world.make()


def broken_count(world: World) -> None:
    del world.main.files[1]


def broken_organization(world: World) -> None:
    world.years["R7"].remove(world.fund)


def broken_year(world: World) -> None:
    world.years["R6"] = []


def broken_name(world: World) -> None:
    del world.sources.parties["みほん党"]


def broken_party(world: World) -> None:
    world.sources.funds["みほん協会"] = "不明"


def broken_twice(world: World) -> None:
    half = len(world.grant.files) // 2
    world.years["R7"][2:] = [
        replace(world.grant, files=world.grant.files[:half]),
        replace(world.grant, org="みほん党本部", files=world.grant.files[half:]),
    ]


def broken_record(world: World) -> None:
    del world.urls[world.grant.files[0].name]


def broken_url(world: World) -> None:
    world.change(f"{BASE}/other.pdf", both=False)


def broken_pages(world: World) -> None:
    del world.pages["R7", "みほん協会"]


def broken_form(world: World) -> None:
    """その16の始まりかもしれないページの番号が読めない。"""
    world.pages["R7", "みほん党本部"] = pages(world.main, (1, 2, 15), (15, None, 16), (16, 20))


def broken_contents(world: World) -> None:
    world.main.files[0] = replace(world.main.files[0], contents="見本太郎")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (broken_count, "PDF の数が"),
        (broken_organization, "の数が"),
        (broken_year, "年が違う"),
        (broken_name, "に無い名前"),
        (broken_party, "どの党の団体か分からない"),
        (broken_twice, "同じ報告書が2つある"),
        (broken_record, "取った記録に無い"),
        (broken_url, "URL が違う"),
        (broken_pages, "仕分けの団体が違う"),
        (broken_contents, "知らない言葉"),
        (broken_form, r"_02-03.pdf の 2 ページ"),
    ],
)
def test_it_stops_on_a_list_that_does_not_add_up(
    change: Callable[[World], None], message: str
) -> None:
    world = World()
    world.make()
    change(world)
    with pytest.raises(FetchError, match=message):
        world.make()


def test_nothing_is_written_when_it_stops(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail() -> dict[str, object]:
        raise FetchError("数が違う")

    path = tmp_path / "reports.json"
    path.write_text("前のまま", encoding="utf-8")
    monkeypatch.setattr(reports, "REPORTS_FILE", path)
    monkeypatch.setattr(reports, "LOCAL", tmp_path / "local")
    monkeypatch.setattr(reports, "make_from_files", fail)
    monkeypatch.setattr("sys.argv", ["reports"])
    assert reports.main() == 1
    assert path.read_text(encoding="utf-8") == "前のまま"
    assert "数が違う" in capsys.readouterr().err


def test_it_writes_and_says_so_with_the_writer_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "reports.json"
    monkeypatch.setattr(reports, "REPORTS_FILE", path)
    monkeypatch.setattr(reports, "LOCAL", tmp_path / "local")
    monkeypatch.setattr(reports, "make_from_files", lambda: {"years": ["R7"]})
    monkeypatch.setattr("sys.argv", ["reports"])
    assert reports.main() == 0
    assert path.read_bytes() == screen.screen_bytes({"years": ["R7"]})
    # ほかの命令が書いている間は、書かずに止まる
    path.unlink()
    monkeypatch.setattr(reports, "one_writer", lambda local: one_writer(local, wait=0))
    with one_writer(tmp_path / "local"):
        assert reports.main() == 1
    assert not path.exists()


def test_the_saved_file_is_the_same_as_the_real_list() -> None:
    """一覧・様式の番号・党の対応を変えて、作り直すのを忘れていないか。"""
    assert REPORTS_FILE.read_bytes() == screen.screen_bytes(make_from_files())


def test_the_real_list_has_all_504_pdfs() -> None:
    made: Any = make_from_files()
    count = Counter[tuple[str, str]]()
    for row in made["reports"]:
        count[row["year"], row["kind"]] += len(row["files"])
    assert count == {
        **{("R7", REPORT): 88, ("R6", REPORT): 69, ("R5", REPORT): 62},
        **{("R7", GRANT): 100, ("R6", GRANT): 99, ("R5", GRANT): 86},
    }
    names = {(r["kind"], r["org"]) for r in made["reports"] if r["party"] == "自由民主党"}
    assert {(REPORT, "自由民主党本部"), (GRANT, "自由民主党")} <= names


def test_the_real_transfers_are_known_for_29_of_43() -> None:
    made: Any = make_from_files()
    rows = [r for r in made["reports"] if r["kind"] == REPORT]
    assert [len(rows), sum(bool(r["transfers"]) for r in rows)] == [43, 29]
    ldp = next(r for r in rows if (r["year"], r["org"]) == ("R7", "自由民主党本部"))
    assert [start["part"] for start in ldp["transfers"]] == [9, 10, 11]
