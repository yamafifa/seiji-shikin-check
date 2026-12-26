"""政治団体の寄附の読み。名前は作り物。最後の2つだけ、本物のファイルを見る。"""

import io
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from seiji_shikin import donations, pages, political, sorting
from seiji_shikin.check import Result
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
        "見本太郎後援会長野支部",
        "見本医師会長崎県支部",
        "見本労働組合長野支部",
        "見本研究所長崎支部",
        "日本教職員政治連盟",
        "見本市職員組合",
        "見本公認会計士政治連盟",
        "見本太郎後援会見本支部",
        "見本太郎後援会連合会",
        "見本太郎後援会「みほん会",
        "見本太郎(みほん会)後援会",
        "見本太郎の会青年部会",
        "見本太郎後援会女性の会",
        "見本の会全国連盟",
        "見本を守る会全国ネットワーク",
        "見本太郎後援会長野県連合会",
        "見本太郎後援会事務所",
        "見本太郎後援会総連合会",
        "見本県教職員組合政治連盟",
        "見本県教職員の会",
        "見本県職員団体連合会",
        "見本連盟研究会",
        "見本労働組合政治活動委員会",
        "見本太郎後援会クラブ",
        "二〇二〇の会",
        "みすゞ会",
        "見本～未来の会",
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
        "見本一二三",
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
        "見本協会長見本次郎の会",
        "見本太郎後援会長長野次郎の会",
        "見本太郎後援会長野次郎の会",
        "事務局長見本次郎みほん会",
        "会計見本次郎みほん会",
        "会計担当見本次郎みほん会",
        "議長見本次郎みほん会",
        "世話人見本次郎みほん会",
        "発起人見本次郎みほん会",
        "見本市職員見本次郎の会",
        "見本太郎(見本次郎)後援会",
        "見本太郎後援会 見本次郎事務所",
        "見本太郎を育てる会見本次郎後援会",
        "見本次郎、みほん会",
        "見本党長野県支部長見本次郎支部",
        "見本会長野県代表見本次郎連合会",
        "見本党長崎県会長見本次郎本部",
        "見本市教職員見本次郎の会",
        "見本県職員連盟見本次郎の会",
        "見本県職員協会見本次郎の会",
        "見本県職員団体見本次郎の会",
        "見本県職員連合見本次郎の会",
        "見本県職員協議会見本次郎の会",
        "見本県教職員協会見本次郎後援会",
        "みほん連盟見本次郎の会",
        "見本太郎(見本次郎後援会",
        "見本太郎見本次郎)後援会",
        "見本太郎後援会見本次郎後援会事務所",
        "見本太郎後援会見本次郎後援会連合会",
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
    monkeypatch.setattr(political, "_stated", lambda *_: {})  # 総括表は、ここでは作らない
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


def test_a_file_in_another_encoding_stops_without_the_text(
    desk: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = io.BytesIO(f"page\t{A}\t5\nrow\t見本次郎\t300\t7-2-2\n".encode("cp932"))
    monkeypatch.setattr("sys.argv", ["political", "enter"])
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(raw, encoding="utf-8"))
    assert political.main() == 1
    shown = "".join(capsys.readouterr())
    assert "止めた" in shown and "見本次郎" not in shown
    assert not (desk / "local/political").exists()


def test_a_half_width_unreadable_mark_is_not_a_name() -> None:
    """「（読めない）」を半角のかっこや空白入りで打っても、別々の寄附を1つの団体にまとめない。"""
    section = Section(*KEY, ((A, 5),))
    rows = [f"row\t{name}\t100\t7-2-2" for name in ("(読めない)", "（読めない）", "( 読めない )")]
    read = add_talk(
        [f"page\t{A}\t5", *rows], [section], {A: "a"}, {}, donor=Donor.POLITICAL, way=Way.PERSON
    )
    assert [x.name for x in read[A, 5].lines] == ["", "", ""]


@pytest.mark.parametrize(("way", "names"), [(Way.PERSON, 3), (Way.TALK, 3), (Way.SOFT, 2)])
def test_a_page_with_only_a_total_is_put_together_as_it_is_checked(way: Way, names: int) -> None:
    """検算が「合う」なら、一覧でも「〃」を続きとして足す。ソフトの読みは、どちらもしない。"""
    section = Section(*KEY, ((A, 4),))
    lines = (row("みほん会", 100), row(DITTO, 100), row("みほん会", 100))
    ends = (Line(Kind.SUBTOTAL, "", 300), Line(Kind.TOTAL, "", 300))
    reads = {(A, 4): PageRead("a", way, (*lines, *ends))}
    gifts = donations.gifts_of(section, reads)
    assert [g.name for g in gifts].count("みほん会") == names
    matched = donations.check(section, reads, 300).result is Result.MATCH
    assert matched is (names == 3) and (len({g.chain for g in gifts}) == 1) is matched


def checked_empty(
    way: Way, *ends: tuple[Kind, int | None], total: int = 500, unknown: int = 0
) -> Result:
    """寄附の行が1つも無い、1ページだけの団体の検算。"""
    section = Section(*KEY, ((A, 4),), unknown=unknown)
    lines = tuple(Line(kind, "", amount) for kind, amount in ends)
    return donations.check(section, {(A, 4): PageRead("a", way, lines)}, total).result


EMPTY = ((Kind.PAGE_TOTAL, 0), (Kind.OTHER, 500), (Kind.TOTAL, 500))


def test_a_page_a_person_saw_without_gifts_can_match() -> None:
    """全額が「その他の寄附」のページ。行が無いと言えるのは、人が見て入れたときだけ。"""
    assert checked_empty(Way.PERSON, *EMPTY) is Result.MATCH
    for way in (Way.SOFT, Way.TALK):
        assert checked_empty(way, *EMPTY) is Result.UNKNOWN


@pytest.mark.parametrize(
    ("ends", "total", "expected"),
    [
        (EMPTY, 501, Result.MISMATCH),  # 総括表と違う
        ((EMPTY[0], (Kind.OTHER, 400), EMPTY[2]), 500, Result.MISMATCH),
        ((EMPTY[0], (Kind.OTHER, None), EMPTY[2]), 500, Result.UNKNOWN),
        ((EMPTY[0], EMPTY[2]), 500, Result.MISMATCH),  # その他の寄附を書き忘れた
        (((Kind.PAGE_TOTAL, None), *EMPTY[1:]), 500, Result.UNKNOWN),
        # 小計があるのに、行を書き忘れた
        (((Kind.PAGE_TOTAL, 100), (Kind.OTHER, 400), EMPTY[2]), 500, Result.UNKNOWN),
        (EMPTY[:2], 500, Result.UNKNOWN),  # 合計が無い
        (((Kind.ROW, 100), *EMPTY), 500, Result.MISMATCH),  # 行があるのに、小計が0
        (((Kind.ROW, None), *EMPTY), 500, Result.UNKNOWN),
        (((Kind.SUBTOTAL, 100), *EMPTY), 500, Result.UNKNOWN),
    ],
)
def test_a_page_without_gifts_does_not_match_with_anything_missing(
    ends: tuple[tuple[Kind, int | None], ...], total: int, expected: Result
) -> None:
    assert checked_empty(Way.PERSON, *ends, total=total) is expected


def test_a_page_without_gifts_nor_a_page_total() -> None:
    """行と小計を両方書き忘れたのかもしれない。計算で埋めた小計では「合う」にしない。"""
    for way in Way:
        assert checked_empty(way, *EMPTY[1:]) is Result.UNKNOWN
        assert checked_empty(way, (Kind.TOTAL, 0), total=0) is Result.UNKNOWN
    assert checked_empty(Way.PERSON, EMPTY[2]) is not Result.MATCH


def test_a_page_without_gifts_after_a_closed_page() -> None:
    first = (row("みほん会", 3), Line(Kind.SUBTOTAL, "", 3), Line(Kind.PAGE_TOTAL, "", 3))
    last = tuple(
        Line(kind, "", n) for kind, n in zip((k for k, _ in EMPTY), (0, 497, 500), strict=True)
    )
    reads = {(A, 4): PageRead("a", Way.SOFT, first), (A, 5): PageRead("a", Way.PERSON, last)}
    section = Section(*KEY, ((A, 4), (A, 5)))
    assert donations.check(section, reads, 500).result is Result.MATCH
    skipped = replace(section, gaps=frozenset({(A, 5)}))
    assert donations.check(skipped, reads, 500).result is Result.UNKNOWN


def test_a_page_without_gifts_after_an_open_page_is_unknown() -> None:
    """前のページの寄附者の続きかもしれないとき、区分の分からないページがあるときは決めない。"""
    assert checked_empty(Way.PERSON, *EMPTY, unknown=1) is Result.UNKNOWN
    ends = tuple(Line(kind, "", amount) for kind, amount in EMPTY)
    for before in (PageRead("a", Way.SOFT, (), donations.STOPPED), None):
        section = Section(*KEY, ((A, 4), (A, 5)))
        reads = {(A, 5): PageRead("a", Way.PERSON, ends)}
        if before:
            reads[A, 4] = before
        assert donations.check(section, reads, 500).result is Result.UNKNOWN
    first = (row("みほん会", 1), row(DITTO, 2), Line(Kind.PAGE_TOTAL, "", 3))
    last = (ends[0], Line(Kind.OTHER, "", 497), ends[2])
    reads = {(A, 4): PageRead("a", Way.SOFT, first), (A, 5): PageRead("a", Way.PERSON, last)}
    checked = donations.check(Section(*KEY, ((A, 4), (A, 5))), reads, 500).pages[A, 5]
    assert checked and checked.result is Result.UNKNOWN


def person_read(sha256: str) -> dict[tuple[str, int], PageRead]:
    return {(A, 4): PageRead(sha256, Way.PERSON, (row("みほん会", 100),))}


def test_what_a_person_typed_is_never_lost_in_silence() -> None:
    section = Section(*KEY, ((A, 4),))
    other = {(A, 4): PageRead("a", Way.TALK, (row("みほん連盟", 900),))}
    soft = {(A, 4): PageRead("a", Way.SOFT, (row("みほん連盟", 900),))}

    def settle(
        sections: list[Section], old: donations.Reads, talk: donations.Reads
    ) -> tuple[donations.Reads, list[str]]:
        return donations.settle(sections, {A: "a"}, old, soft, (talk, talk), shown=is_political)

    # 手元に entered.tsv が無くても、git にある人の行が、会話の読みに勝つ
    assert settle([section], person_read("a"), other) == (person_read("a"), [])
    # PDF が替われば使わず、知らせる
    for talk, way in ((other, Way.TALK), ({}, Way.SOFT)):
        reads, notes = settle([section], person_read("古い"), talk)
        assert reads[A, 4].way is way and len(notes) == 1 and "人が入れたあと" in notes[0]
    # 対象から外れても捨てず、知らせる
    reads, notes = settle([], person_read("a"), {})
    assert reads == person_read("a") and len(notes) == 1 and "対象でない" in notes[0]
    # 打ち直した行が手元だけにあっても、古い行でなく、そちらを残す
    again = {(A, 4): PageRead("a", Way.PERSON, (row("みほん会", 200),))}
    for old in ({}, person_read("a")):
        reads, notes = donations.settle([], {A: "a"}, old, {}, ({}, {}), entered=again)
        assert reads[A, 4].lines[0].amount == 200 and len(notes) == 1
    # 手元に残った古い PDF の行で、git にある今の行を消さない
    reads, _ = donations.settle(
        [],
        {A: "a"},
        person_read("a"),
        {},
        ({}, {}),
        entered=person_read("古い"),
        shown=is_political,
    )
    assert reads == person_read("a")
    # 代わりの読みが無くても、人の行を使わないことを知らせる
    reads, notes = donations.settle([section], {A: "a"}, person_read("古い"), {}, (other, {}))
    assert reads == {} and any("人が入れたあと" in note for note in notes)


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
    desk: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    others = [donations.DONATIONS_FILE, donations.SCREEN_FILE]
    for path in others:
        path.write_text("会社", "utf-8")
    run(monkeypatch, "read")
    before = READS_FILE.read_bytes()
    capsys.readouterr()
    assert run(monkeypatch, "check") == 1
    told = capsys.readouterr()
    assert "読めていない" in told.out and told.err == ""  # 途中で止まったのではない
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
