"""政治団体の寄附の読み。名前は作り物。最後の2つだけ、本物のファイルを見る。"""

import io
from pathlib import Path

import pytest
from PIL import Image

from seiji_shikin import donations, pages, political, sorting
from seiji_shikin.donations import (
    PageRead,
    Section,
    Way,
    add_talk,
    is_pending,
    load_reads,
    save_reads,
    sections_for,
    sections_of,
)
from seiji_shikin.figures import FigureError
from seiji_shikin.lines import DITTO, Kind, Line
from seiji_shikin.political import is_political
from seiji_shikin.sorting import Donor, NotConfirmedError, Page, Verdict, require_donor
from seiji_shikin.unsorted import READS_FILE

A = "R7/みほん党/a.pdf"
KEY = ("R7", "みほん党")


def sheet(number: int, donor: Donor | None) -> Page:
    read = donor in (Donor.COMPANY, Donor.POLITICAL)
    verdict = Verdict.READ if read else Verdict.SKIP if donor else Verdict.UNKNOWN
    return Page(A, number, 7, verdict, f"寄附の内訳：{donor}" if donor else "")


PAGES = [
    sheet(1, Donor.PERSON),
    sheet(2, Donor.COMPANY),
    sheet(3, None),
    sheet(4, Donor.POLITICAL),
    sheet(5, Donor.POLITICAL),
]


def test_each_way_opens_only_its_own_pages() -> None:
    (company,), (group,) = sections_of({KEY: PAGES}), sections_for({KEY: PAGES}, Donor.POLITICAL)
    assert company.places == ((A, 2),) and group.places == ((A, 4), (A, 5))
    # 間の不明は、どちらかもしれない
    assert company.unknown == group.unknown == 1
    with pytest.raises(NotConfirmedError):
        sections_for({KEY: PAGES}, Donor.PERSON)
    with pytest.raises(TypeError):
        sections_for({KEY: PAGES})  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("pages", "company", "group"),
    [
        ([None, Donor.PERSON], 0, 0),
        ([Donor.PERSON, None, Donor.COMPANY], 1, 0),
        ([Donor.COMPANY, None], 1, 1),
        ([Donor.POLITICAL, None, Donor.POLITICAL], 0, 1),
    ],
)
def test_an_unsorted_page_is_counted_where_it_may_belong(
    pages: list[Donor | None], company: int, group: int
) -> None:
    listed = {KEY: [sheet(n, d) for n, d in enumerate(pages, start=1)]}
    assert sections_of(listed)[0].unknown == company
    assert sections_for(listed, Donor.POLITICAL)[0].unknown == group


def test_the_gate_of_donors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sorting, "_readable", lambda: ({(p.pdf, p.page): p for p in PAGES}, {}))
    require_donor(A, 4, Donor.POLITICAL)
    for page in (1, 2, 3, 99):
        with pytest.raises(NotConfirmedError):
            require_donor(A, page, Donor.POLITICAL)


@pytest.mark.parametrize(
    "name",
    [
        "見本太郎後援会",
        "見本太郎を応援する会",
        "見本県議会議員見本太郎後援会",
        "みほん連盟",
        "見本政治連盟長野県支部",
        "見本協会長崎支部",
        "みほん党見本県第一選挙区支部",
        "見本太郎事務所",
        "新時代みほんフォーラム",
        "(一財)見本政治協会",
        "Ito後援会",
        "髙﨑・佐々木の会",
    ],
)
def test_a_name_that_ends_as_an_organization_is_shown(name: str) -> None:
    assert is_political(name)


@pytest.mark.parametrize(
    "name",
    [
        "見本太郎",
        "佐々木",
        "山﨑髙志",
        "服部",
        "阿部一二三",
        "Ito",
        "見本太郎後援会会長見本次郎",
        "見本太郎後援会見本次郎",
        "見本会代表見本次郎",
        "代表見本次郎見本会",
        "会計責任者見本次郎みほん会",
        "見本次郎見本会会長",
        "見本太郎後援会(見本次郎)",
        "見□太郎?後援会",
        "見本|太郎会",
        "会",
        "党",
        "",
    ],
)
def test_a_name_that_may_be_a_person_or_broken_is_hidden(name: str) -> None:
    assert not is_political(name)


def test_the_page_with_an_address_is_not_made_into_a_picture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """代表者の欄を塗るだけの画像には、政治団体の所在地が残る。"""
    monkeypatch.chdir(tmp_path)
    pdf = sorting.PDFS / A
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"x")
    monkeypatch.setattr(
        sorting, "_readable", lambda: ({(p.pdf, p.page): p for p in PAGES}, {A: ""})
    )
    monkeypatch.setattr(sorting, "check_same", lambda *_: None)
    monkeypatch.setattr(pages, "render_donation_page", lambda *_: Image.new("L", (9, 9), 255))
    for page, made in ((1, False), (2, True), (3, False), (4, False)):
        words = ["pages", str(pdf), str(page), "local/a.png", "--kind", "donation"]
        monkeypatch.setattr("sys.argv", words)
        assert pages.main() == (0 if made else 1)
        assert Path("local/a.png").exists() == made
    assert "会社・団体" in capsys.readouterr().err


# ---- 命令


def row(name: str, amount: int, date: str = "7-1-1") -> Line:
    return Line(Kind.ROW, name, amount, date)


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "local").mkdir()
    (tmp_path / "data/readings").mkdir(parents=True)
    (tmp_path / "web/src").mkdir(parents=True)
    section = Section(*KEY, ((A, 4), (A, 5)))
    monkeypatch.setattr(political, "sections_of_political", lambda: [section])
    monkeypatch.setattr(political, "_digests", lambda: {A: "a"})
    monkeypatch.setattr(political, "_expected", lambda: {KEY: 600})
    found = {(p.pdf, p.page): p for p in PAGES}
    monkeypatch.setattr(sorting, "_readable", lambda: (found, {A: "a"}))

    def soft(_sections: object, _digests: object, path: Path) -> list[str]:
        save_reads(
            path,
            {
                (A, 4): PageRead(
                    "a",
                    Way.SOFT,
                    (
                        row("見本太郎後援会", 100),
                        row("見本次郎", 200),
                        Line(Kind.PAGE_TOTAL, "", 300),
                    ),
                ),
                (A, 5): PageRead("a", Way.SOFT, (), donations.STOPPED),
            },
        )
        return []

    monkeypatch.setattr(political, "read_soft", soft)
    return tmp_path


def run(monkeypatch: pytest.MonkeyPatch, *words: str, text: str = "") -> int:
    monkeypatch.setattr("sys.argv", ["political", *words])
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    return political.main()


PAGE_5 = (
    f"page\t{A}\t5\nrow\tみほん連盟\t300\t7-2-2\n"
    "page_total\t\t300\t\nother\t\t0\t\ntotal\t\t600\t\n"
)


def test_a_person_fills_the_page_that_stopped(
    desk: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "read") == 1
    assert "読めていない" in capsys.readouterr().out
    assert run(monkeypatch, "enter", text=PAGE_5) == 0
    reads = load_reads(READS_FILE)
    assert (reads[A, 4].way, reads[A, 5].way) == (Way.SOFT, Way.PERSON)
    # 名前は git に入るファイルに出し、個人の名前かもしれないものは伏せる
    names = [x.name for x in reads[A, 4].lines]
    assert names[0] == "見本太郎後援会" and is_pending(names[1])
    # 読み直しても、人が入れたものは残る。local/ が消えても同じ
    (desk / "local/political/entered.tsv").unlink()
    assert run(monkeypatch, "read") == 0
    assert load_reads(READS_FILE) == reads
    assert "見本" not in capsys.readouterr().out.replace("みほん", "")
    # 会社・団体のファイルには、何も書かない
    made = sorted(p.relative_to(desk).as_posix() for p in desk.rglob("*.tsv"))
    assert made == ["data/readings/political.tsv", "local/political/soft.tsv"]


def test_a_wrong_line_shows_no_text(
    desk: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "enter", text=f"page\t{A}\t5\nrow\t見本次郎\t三百\t7-2-2\n") == 1
    assert run(monkeypatch, "enter", text=f"page\t{A}\t2\nrow\t見本次郎\t300\t7-2-2\n") == 1
    shown = "".join(capsys.readouterr())
    assert "見本次郎" not in shown and "三百" not in shown and "政治団体" in shown
    assert not (desk / "data/readings/political.tsv").exists()


def test_the_way_is_kept_in_the_line_adder() -> None:
    section = Section(*KEY, ((A, 5),))
    read = add_talk(
        PAGE_5.splitlines(), [section], {A: "a"}, {}, donor=Donor.POLITICAL, way=Way.PERSON
    )
    assert read[A, 5].way is Way.PERSON
    with pytest.raises(FigureError, match="もう読んである"):
        add_talk(PAGE_5.splitlines(), [section], {A: "a"}, read, donor=Donor.POLITICAL)


@pytest.mark.parametrize("page", [1, 2, 3])
def test_read_stops_before_a_page_of_another_kind(
    desk: Path, monkeypatch: pytest.MonkeyPatch, page: int
) -> None:
    """ページの選び方が間違っていても、個人・会社や団体・不明のページは読まない。"""
    section = Section(*KEY, ((A, 4), (A, page)))
    monkeypatch.setattr(political, "sections_of_political", lambda: [section])
    monkeypatch.setattr(political, "read_soft", lambda *_: pytest.fail("読んだ"))
    assert run(monkeypatch, "read") == 1
    assert not (desk / "local/political").exists() and not (desk / READS_FILE).exists()


def test_check_and_build_write_nothing_of_the_companies(
    desk: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    others = [donations.DONATIONS_FILE, donations.SCREEN_FILE]
    for path in others:
        path.write_text("会社", "utf-8")
    run(monkeypatch, "read")
    before = READS_FILE.read_bytes()
    assert run(monkeypatch, "check") == 1
    assert not political.SCREEN_FILE.exists()
    monkeypatch.setattr(political, "make_from_files", lambda: {"years": [], "orgs": []})
    assert run(monkeypatch, "build") == 0
    assert political.SCREEN_FILE.exists() and READS_FILE.read_bytes() == before
    assert [path.read_text("utf-8") for path in others] == ["会社", "会社"]


def test_ditto_is_never_hidden() -> None:
    lines = (row("みほん連盟", 1), row(DITTO, 2))
    hidden = donations.hide_names({(A, 4): PageRead("a", Way.SOFT, lines)}, is_political)
    assert hidden[A, 4].lines == lines


def test_the_saved_screen_file_is_up_to_date() -> None:
    made = donations.donation_bytes(political.make_from_files())
    assert (political.SCREEN_FILE.read_bytes() == made) is True


def test_no_name_that_may_be_a_person_is_in_git() -> None:
    names = [
        x.name
        for read in load_reads(READS_FILE).values()
        for x in read.lines
        if x.kind is Kind.ROW and x.name not in ("", DITTO)
    ]
    assert names
    assert sum(not (is_political(n) or is_pending(n)) for n in names) == 0
