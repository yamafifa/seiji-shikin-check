"""政党交付金の公表額と、報告書の行の比べ。団体の名前と数字は作り物。最後だけ、本物の表を見る。"""

import io
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from seiji_shikin import grants
from seiji_shikin.collect import MANIFEST_FILE, SOURCES_FILE, Sources, Year, load_sources
from seiji_shikin.fetch import Client, FetchError, Record, RefusedError, Store
from seiji_shikin.figures import (
    GRANT,
    Checked,
    Figure,
    FigureError,
    Method,
    State,
    Status,
    Value,
    load_figures,
)
from seiji_shikin.grants import (
    SHAPE,
    Grant,
    IncomePage,
    PageRead,
    Reader,
    add_reads,
    grant_figures,
    load_grants,
    load_reads,
    parse_grants,
    save_grants,
    save_reads,
)
from seiji_shikin.lines import Kind, Line
from seiji_shikin.pages import LayoutError
from seiji_shikin.reading import Form

URL = "https://www.soumu.go.jp/main_content/a.pdf"
TEXT = """令和７年１２月１９日
令和７年分政党交付金の１２月分の請求及び交付額
交 付 総 額
み ほ ん 党
（ み ほ ん ） 9,000 令和7年12月1日 3,000 12,000
ほ か 党
（ ほ か ） - 令 和 7 年 12 月 20 日 1,500 1,500
合 計 9,000 4,500 13,500
"""
PARTIES = ("みほん党", "ほか党", "別党")


def test_the_table_is_read_and_added_up() -> None:
    assert parse_grants("R7", TEXT, PARTIES, URL) == [
        Grant("R7", "みほん党", 9000, 3000, 12000, URL),
        Grant("R7", "ほか党", 0, 1500, 1500, URL),
    ]


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("令和７年分", "令和６年分", "表ではない"),
        ("１２月分", "１０月分", "表ではない"),
        ("ほ か 党", "知 ら な い 党", "一覧に無い名前"),
        ("3,000 12,000", "3,000 12,001", "総額にならない"),
        ("合 計 9,000 4,500 13,500", "合 計 9,000 4,500 13,501", "合計にならない"),
        ("合 計", "", "合計にならない"),
        ("ほ か 党", "み ほ ん 党", "同じ党が2つ"),
        ("ほ か 党", "新 ほ か 党", "一覧に無い名前"),
        ("み ほ ん 党", "新 み ほ ん 党", "一覧に無い名前"),
    ],
)
def test_a_table_that_does_not_add_up_stops(old: str, new: str, message: str) -> None:
    assert old in TEXT
    with pytest.raises(FigureError, match=message):
        parse_grants("R7", TEXT.replace(old, new), PARTIES, URL)


def test_a_party_lost_from_the_table_is_noticed_by_the_total() -> None:
    lost = "\n".join(line for line in TEXT.splitlines() if "ほ か" not in line)
    with pytest.raises(FigureError, match="合計にならない"):
        parse_grants("R7", lost, PARTIES, URL)


def test_the_saved_table_comes_back_and_a_wrong_row_stops(tmp_path: Path) -> None:
    path = tmp_path / "g.tsv"
    found = parse_grants("R7", TEXT, PARTIES, URL)
    save_grants(found, path)
    assert load_grants(path) == {(g.year, g.party): g for g in found}
    save_grants([replace(found[0], total=1)], path)
    with pytest.raises(FigureError, match="行がおかしい"):
        load_grants(path)
    save_grants([found[0], found[0]], path)
    with pytest.raises(FigureError, match="行がおかしい"):
        load_grants(path)


# ---- 報告書の行と比べる

PDF = "R7/みほん党/報告書.pdf"
PAGES = [IncomePage("R7", "みほん党", PDF, page, "a1") for page in (4, 5, 6)]
BASE = Figure(
    "R7",
    "みほん党",
    Form.SUMMARY,
    "本年の収入額",
    99999,
    PDF,
    2,
    Method.TALK,
    Status.CONFIRMED,
    Checked.MATCH,
    "a1",
    (5,),
)
PUBLISHED = {("R7", "みほん党"): Grant("R7", "みほん党", 9000, 3000, 12000, URL)}
SOURCES = Sources(
    [], {"みほん党": "みほん党", "ほか党": "ほか党"}, {"みほん協会": "みほん党"}, set()
)


def soft(page: int, *amounts: Value, stopped: str = "", sha256: str = "a1") -> PageRead:
    return PageRead(PDF, page, Reader.SOFT, amounts, stopped, sha256)


def talk(page: int, *amounts: Value) -> list[PageRead]:
    return [PageRead(PDF, page, r, amounts, "", "a1") for r in (Reader.TALK1, Reader.TALK2)]


def person(page: int, amount: Value) -> PageRead:
    return PageRead(PDF, page, Reader.PERSON, (amount,), "", "a1")


def decide(*reads: PageRead, base: Figure = BASE) -> tuple[Figure, list[str]]:
    found, problems = grant_figures([base], PAGES, list(reads), PUBLISHED, SOURCES)
    assert len(found) == 1
    assert (found[0].form, found[0].item) == (Form.INCOME, GRANT)
    return found[0], problems


def test_rows_equal_to_the_published_amount_are_used_with_all_their_pages() -> None:
    figure, problems = decide(soft(4), soft(5, 9000), soft(6, 1000, 2000))
    assert (figure.value, figure.method, figure.checked) == (
        12000,
        Method.SOFT_GRANT,
        Checked.MATCH,
    )
    assert (figure.page, figure.more, figure.status) == (5, (6,), Status.UNCONFIRMED)
    assert problems == []


def test_an_unknown_page_does_not_matter_when_the_rows_are_enough() -> None:
    figure, _ = decide(soft(4, stopped=SHAPE), soft(5, 12000), soft(6))
    assert (figure.value, figure.page, figure.more) == (12000, 5, ())


@pytest.mark.parametrize(
    "reads",
    [
        pytest.param([soft(4, 11999), soft(5), soft(6)], id="1円少ない"),
        pytest.param([soft(4, 12000), soft(5, 12000), soft(6)], id="取り消しのページと重なる"),
        pytest.param([soft(4, 9000, State.UNREADABLE), soft(5), soft(6)], id="読めない行がある"),
        pytest.param(
            [soft(4, 12000, State.UNREADABLE), soft(5), soft(6)], id="読めた行だけなら同じ"
        ),
        pytest.param([soft(4, 9000), soft(5, stopped=SHAPE), soft(6)], id="形が分からず足りない"),
        pytest.param([soft(4), soft(5), soft(6)], id="行が1つも無い"),
        pytest.param([], id="読んでいない"),
        pytest.param([soft(4, 12000, sha256="old"), soft(5), soft(6)], id="PDF が替わった"),
    ],
)
def test_rows_that_differ_become_no_number(reads: list[PageRead]) -> None:
    figure, problems = decide(*reads)
    assert (figure.value, figure.checked) == (State.TO_CHECK, Checked.UNKNOWN)
    assert any("決まらない" in p for p in problems)
    # 一番見てほしいページを出典にする
    assert figure.page in (4, 5, 6)


def test_two_equal_talks_fill_a_row_the_software_could_not_read() -> None:
    rest = soft(5), soft(6)
    figure, _ = decide(soft(4, 9000, State.UNREADABLE), *talk(4, 9000, 3000), *rest)
    assert (figure.value, figure.method, figure.checked) == (12000, Method.TALK, Checked.MATCH)
    # 公表額と違えば、数字にしない
    figure, problems = decide(soft(4, 9000, State.UNREADABLE), *talk(4, 9000, 3001), *rest)
    assert (figure.value, figure.checked) == (State.TO_CHECK, Checked.UNKNOWN)
    assert len(problems) == 1


def test_a_cancelled_page_read_twice_is_not_added_up() -> None:
    """訂正で取り消したページにも、同じ行が残っている。足した額を画面に出さない。"""
    both = [soft(p, State.UNREADABLE) for p in (4, 5)], [*talk(4, 12000), *talk(5, 12000)]
    figure, _ = decide(*both[0], *both[1], soft(6))
    assert (figure.value, figure.page, figure.more) == (State.TO_CHECK, 4, (5,))


def test_unread_pages_are_shown_with_the_read_ones() -> None:
    """読めなかったページに残りの行があるかもしれない。行の無いページは出さない。"""
    figure, problems = decide(soft(4, stopped=SHAPE), soft(5, 9000), soft(6))
    assert (figure.value, figure.page, figure.more) == (State.TO_CHECK, 4, (5,))
    assert "4・5 ページ" in problems[0]


def test_rows_in_two_pdfs_stop_only_that_group() -> None:
    other = "R7/みほん党/報告書2.pdf"
    pages = [PAGES[0], IncomePage("R7", "みほん党", other, 1, "a1")]
    reads = [soft(4, 9000), PageRead(other, 1, Reader.SOFT, (3000,), "", "a1")]
    found, problems = grant_figures([BASE], pages, reads, PUBLISHED, SOURCES)
    assert (found[0].value, len(problems)) == (State.TO_CHECK, 1)
    # 始めの PDF が読めなくても、行のあるページを出典にし、残りも知らせる
    reads = [soft(4, stopped=SHAPE), PageRead(other, 1, Reader.SOFT, (3000,), "", "a1")]
    found, problems = grant_figures([BASE], pages, reads, PUBLISHED, SOURCES)
    assert (found[0].pdf, found[0].page) == (other, 1)
    assert f"{other} の 1 ページ、{PDF} の 4 ページ" in problems[0]


@pytest.mark.parametrize(
    "reads",
    [
        pytest.param([soft(4, 9000, State.UNREADABLE), talk(4, 9000, 3000)[0]], id="1回だけ"),
        pytest.param(
            [soft(4, 9000, State.UNREADABLE), talk(4, 9000, 3000)[0], talk(4, 9000, 3001)[1]],
            id="2回が違う",
        ),
        pytest.param([soft(4, 9001, State.UNREADABLE), *talk(4, 9000, 3000)], id="ソフトと違う"),
        pytest.param([soft(4, 12000), *talk(4, 9000, 3000)], id="行の数が違う"),
        pytest.param([soft(4, stopped=SHAPE), *talk(4, 9000, 3000)], id="どの行か分からない"),
        pytest.param(
            [soft(4, 9000, State.UNREADABLE), *talk(4, 9000, State.UNREADABLE)], id="不明"
        ),
    ],
)
def test_talks_that_do_not_settle_a_row_are_not_used(reads: list[PageRead]) -> None:
    assert decide(*reads, soft(5), soft(6))[0].value is State.TO_CHECK


def test_a_person_decides_and_is_still_compared() -> None:
    unknown = soft(4, stopped=SHAPE), soft(5), soft(6)
    figure, problems = decide(*unknown, person(4, 12000))
    assert (figure.value, figure.method, figure.status, figure.checked, problems) == (
        12000,
        Method.PERSON,
        Status.CONFIRMED,
        Checked.MATCH,
        [],
    )
    figure, problems = decide(*unknown, person(4, 12001))
    assert (figure.value, figure.checked) == (12001, Checked.MISMATCH)
    assert problems
    with pytest.raises(FigureError, match="1つではない"):
        decide(*unknown, person(4, 12000), person(5, 1))


def test_a_person_who_agrees_with_the_reading_only_adds_the_mark() -> None:
    reads = soft(4), soft(5, 9000), soft(6, 1000, 2000)
    plain, _ = decide(*reads)
    assert plain.previous == ()
    for page in (4, 5):  # 人が別のページを書いていても、出典は読んだページ
        found, problems = decide(*reads, person(page, 12000))
        assert found == replace(plain, status=Status.CONFIRMED)
        assert problems == []


def test_a_person_who_differs_from_the_reading_keeps_the_reading_beside() -> None:
    reads = soft(4), soft(5, 9000), soft(6, 1000, 2000)
    found, problems = decide(*reads, person(4, 11999))
    assert (found.value, found.previous, found.page, found.more) == (11999, (12000,), 4, ())
    assert (found.status, found.method) == (Status.FIXED, Method.PERSON)
    assert found.checked is Checked.MISMATCH
    assert "公表額と違う" in problems[0]


def test_a_person_s_total_of_another_pdf_is_not_used_but_told() -> None:
    reads = soft(4, 12000), soft(5), soft(6)
    plain, _ = decide(*reads)
    found, problems = decide(*reads, replace(person(4, 1), sha256="old"))
    assert found == plain
    assert len(problems) == 1


def test_words_written_by_hand_in_the_reads_are_not_told(tmp_path: Path) -> None:
    path = tmp_path / "g.tsv"
    save_reads([person(4, 12000)], path)
    good = path.read_text("utf-8")
    for old in ("person", "12000", "\t4\t"):
        path.write_text(good.replace(old, old.replace(old.strip(), "甲野乙郎")), encoding="utf-8")
        with pytest.raises(FigureError, match="2 行目") as error:
            load_reads(path)
        assert "甲野" not in str(error.value)
    _, problems = decide(soft(4, 12000), soft(5), soft(6), replace(person(4, 1), pdf="甲野乙郎"))
    assert "5 行目" in problems[0]
    assert "甲野" not in problems[0]


def test_a_group_that_is_not_listed_has_a_zero_that_was_not_read() -> None:
    for org in ("ほか党", "みほん協会"):
        base = replace(BASE, org=org, pdf=f"R7/{org}/報告書.pdf")
        page = IncomePage("R7", org, base.pdf, 4, "a1")
        blank = PageRead(base.pdf, 4, Reader.SOFT, (), "", "a1")
        for read in (blank, replace(blank, stopped=SHAPE)):
            found, problems = grant_figures([base], [page], [read], PUBLISHED, SOURCES)
            figure = found[0]
            assert (figure.value, figure.method) == (0, Method.NOT_LISTED)
            assert (figure.checked, figure.status) == (Checked.NO_FORMULA, Status.UNCONFIRMED)
            assert (figure.page, problems) == (2, [])
        # 一覧に無いのに、報告書に行があれば、0円とは言わない
        row = replace(blank, amounts=(5,))
        found, problems = grant_figures([base], [page], [row], PUBLISHED, SOURCES)
        assert (found[0].value, found[0].page) == (State.TO_CHECK, 4)
        assert problems


def test_a_year_without_a_published_table_stops() -> None:
    with pytest.raises(FigureError, match="公表額が無い年"):
        decide(base=replace(BASE, year="R6", pdf="R6/みほん党/報告書.pdf"))


def test_a_read_of_another_page_or_an_old_pdf_is_told() -> None:
    _, problems = decide(soft(4, 12000), soft(5), soft(6), soft(9), person(6, 1))
    assert len([p for p in problems if "今のページと合わない" in p]) == 1


# ---- 読みを残す


def test_only_the_rows_with_the_fixed_word_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = {
        "0": [
            Line(Kind.ITEM, GRANT, 9000),
            Line(Kind.ITEM, "その他", 70000),
            Line(Kind.ITEM, GRANT, None),
            Line(Kind.PAGE_TOTAL, "この頁の小計", 82000),
        ],
        "1": LayoutError("形"),
        "2": [Line(Kind.ITEM, "その他", 1)],
    }
    monkeypatch.setattr(grants, "read_pages", lambda ids, _: {k: lines[k] for k in ids})
    monkeypatch.setattr(grants, "_AT_ONCE", 2)
    assert grants.read_soft(PAGES) == [
        soft(4, 9000, State.UNREADABLE),
        soft(5, stopped=SHAPE),
        soft(6),
    ]


def test_reads_come_back_as_saved(tmp_path: Path) -> None:
    path = tmp_path / "r.tsv"
    assert load_reads(path) == []
    reads = [person(5, 7), soft(4, 9000, State.UNREADABLE), soft(5, stopped=SHAPE)]
    save_reads(reads, path)
    assert sorted(load_reads(path), key=str) == sorted(reads, key=str)
    save_reads([*reads, soft(4)], path)
    with pytest.raises(FigureError, match="同じページ"):
        load_reads(path)
    save_reads([soft(4, stopped="甲野乙郎")], path)
    with pytest.raises(FigureError, match="決めていない言葉"):
        load_reads(path)


def test_added_reads_are_all_or_nothing() -> None:
    old = [soft(4)]
    new = add_reads(Reader.TALK1, [f"{PDF}\t4\t9000 3000\n", "\n"], PAGES, old)
    assert new == [*old, talk(4, 9000, 3000)[0]]
    bad = {
        "ページではない": f"{PDF}\t9\t1",
        "もう読んである": f"{PDF}\t4\t1",
        "金額の数が違う": f"{PDF}\t5\t",
    }
    for message, line in bad.items():
        with pytest.raises(FigureError, match=message):
            add_reads(Reader.TALK1, [line], PAGES, new)
    with pytest.raises(FigureError, match="金額の数が違う"):
        add_reads(Reader.PERSON, [f"{PDF}\t5\t1 2"], PAGES, new)


@pytest.mark.parametrize(
    "line",
    [
        f"{PDF}\t5\t甲野乙郎",
        f"{PDF}\t甲野乙郎\t5",
        "甲野乙郎\t5\t5",
        "甲野乙郎",
        f"{PDF}\t5\t12,000",
        f"{PDF}\t5,4\t1",
        f"{PDF}\t5,5\t1",
        f"{PDF}\t0\t1",
    ],
)
def test_a_wrong_line_is_told_by_its_number_and_not_by_its_words(line: str) -> None:
    with pytest.raises(FigureError, match="2 行目") as error:
        add_reads(Reader.PERSON, ["\n", line], PAGES, [])
    assert "甲野" not in str(error.value)


def test_a_total_over_some_pages_keeps_them_all_as_sources() -> None:
    new = add_reads(Reader.PERSON, [f"{PDF}\t4,6\t12000"], PAGES, [])
    assert [(r.page, r.amounts) for r in new] == [(4, (12000,)), (6, ())]
    figure, problems = decide(soft(4), soft(5), soft(6), *new)
    assert (figure.value, figure.page, figure.more) == (12000, 4, (6,))
    assert (figure.checked, problems) == (Checked.MATCH, [])
    with pytest.raises(FigureError, match="書き方"):
        add_reads(Reader.TALK1, [f"{PDF}\t4,6\t12000"], PAGES, [])


@pytest.mark.parametrize("word", list(State))
def test_a_person_can_only_give_an_amount(word: State) -> None:
    with pytest.raises(FigureError, match="金額だけ"):
        add_reads(Reader.PERSON, [f"{PDF}\t5\t{word}"], PAGES, [])


def test_a_person_gives_one_total_for_a_year() -> None:
    lines = [f"{PDF}\t4\t1", f"{PDF}\t5\t2"]
    first = add_reads(Reader.PERSON, lines[:1], PAGES, [])
    for old, new in (([], lines), (first, lines[1:])):
        with pytest.raises(FigureError, match="もう入れてある"):
            add_reads(Reader.PERSON, new, PAGES, old)
    # 会話の読みは、ページごとに足せる
    assert len(add_reads(Reader.TALK1, lines, PAGES, first)) == 3


def test_a_zero_seen_in_a_group_that_is_not_listed_is_not_compared() -> None:
    base = replace(BASE, org="ほか党", pdf="R7/ほか党/報告書.pdf")
    page = IncomePage("R7", "ほか党", base.pdf, 4, "a1")
    for amount, checked in ((0, Checked.NO_FORMULA), (5, Checked.MISMATCH)):
        read = PageRead(base.pdf, 4, Reader.PERSON, (amount,), "", "a1")
        found, _ = grant_figures([base], [page], [read], PUBLISHED, SOURCES)
        assert (found[0].value, found[0].checked) == (amount, checked)


def test_unknown_pages_in_two_pdfs_do_not_stop_everything() -> None:
    other = "R7/みほん党/報告書2.pdf"
    pages = [PAGES[0], IncomePage("R7", "みほん党", other, 1, "a1")]
    reads = [soft(4, stopped=SHAPE), PageRead(other, 1, Reader.SOFT, (), SHAPE, "a1")]
    found, _ = grant_figures([BASE], pages, reads, PUBLISHED, SOURCES)
    assert (found[0].value, found[0].pdf, found[0].more) == (State.TO_CHECK, PDF, ())


def command(monkeypatch: pytest.MonkeyPatch, *words: str, given: str = "") -> int:
    monkeypatch.setattr(grants, "income_pages", lambda: PAGES)
    monkeypatch.setattr("sys.argv", ["grants", *words])
    monkeypatch.setattr("sys.stdin", io.StringIO(given))
    return grants.main()


def test_the_commands_keep_the_other_reads_and_write_nothing_when_wrong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    good = f"{PDF}\t4\t12000\n"
    assert command(monkeypatch, "add", "person", given=good) == 0
    assert command(monkeypatch, "add", "talk1", given=good) == 0

    def read(_: list[IncomePage]) -> list[PageRead]:
        if not any(r.reader is Reader.TALK2 for r in load_reads()):  # 読んでいる間に足す
            save_reads([*load_reads(), talk(4, 12000)[1]])
        return [soft(4), soft(5), soft(6)]

    monkeypatch.setattr(grants, "read_soft", read)
    for _ in range(2):  # 読み直しても、ソフトの読みだけが入れ替わる
        assert command(monkeypatch, "soft") == 0
        assert Counter(r.reader for r in load_reads()) == {
            Reader.SOFT: 3,
            Reader.PERSON: 1,
            Reader.TALK1: 1,
            Reader.TALK2: 1,
        }
    before = grants.READS_FILE.read_bytes()
    assert command(monkeypatch, "add", "talk1", given=f"{PDF}\t5\t1\n{PDF}\t6\tメモ\n") == 1
    assert grants.READS_FILE.read_bytes() == before


def test_only_the_published_pdf_is_opened() -> None:
    with pytest.raises(FigureError, match="公表額の PDF ではない"):
        grants._text(Path("local/pdf/R7/みほん党/報告書.pdf"))
    # 名前が同じだけの、別の場所のフォルダも開かない
    with pytest.raises(FigureError, match="公表額の PDF ではない"):
        grants._text(Path("local/pdf/R7/交付額/報告書.pdf"))
    # 開く所は _text の1か所だけ
    assert Path(grants.__file__).read_text("utf-8").count("pdfium.") == 1


def test_one_failed_year_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    years = [
        Year("R7", "", "", 0, 0, 0, 0, "/main_content/7.pdf"),
        Year("R6", "", "", 0, 0, 0, 0, "/main_content/../senkyo/houkoku.pdf"),
        Year("R5", "", "", 0, 0, 0, 0, "/main_content/5.pdf"),
    ]
    asked = []

    def fetch(_client: object, _store: object, name: str, href: str, _: str) -> bool:
        asked.append(href)
        raise FetchError(f"取れない: {name}")

    monkeypatch.setattr(grants, "fetch_file", fetch)
    store = Store(tmp_path, tmp_path / "m.json")
    sources = Sources(years, {}, {}, set())
    with pytest.raises(FigureError, match=r"表は前のまま.*R7.*R6.*場所ではない.*R5"):
        grants.fetch_grants(Client(), store, sources)
    # 公表額の場所でない PDF は、取りにも行かない
    assert asked == ["/main_content/7.pdf", "/main_content/5.pdf"]


def test_a_refusal_stops_every_year(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    years = [Year(y, "", "", 0, 0, 0, 0, f"/main_content/{y}.pdf") for y in ("R7", "R6")]
    asked = []

    def fetch(_client: object, _store: object, name: str, _href: str, _: str) -> bool:
        asked.append(name)
        raise RefusedError("断られた")

    monkeypatch.setattr(grants, "fetch_file", fetch)
    with pytest.raises(RefusedError):
        grants.fetch_grants(
            Client(), Store(tmp_path, tmp_path / "m.json"), Sources(years, {}, {}, set())
        )
    assert len(asked) == 1


@pytest.mark.parametrize("broken", [False, True])
def test_the_table_is_made_only_when_every_year_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: bool
) -> None:
    years = [Year(y, "", "", 0, 0, 0, 0, f"/main_content/{y}.pdf") for y in ("R7", "R6")]
    store = Store(tmp_path, tmp_path / "m.json")

    def fetch(_client: object, _store: object, name: str, href: str, _: str) -> bool:
        if broken and "R7" in name:
            raise FetchError("取れない")
        url = f"https://www.soumu.go.jp{href}"
        store.records[name] = Record(url, "", "2026-12-25", "a1", 1, 1)
        return True

    texts = {"R7.pdf": TEXT, "R6.pdf": TEXT.replace("令和７年", "令和６年")}
    monkeypatch.setattr(grants, "fetch_file", fetch)
    monkeypatch.setattr(grants, "_text", lambda pdf: texts[pdf.name])
    sources = Sources(years, {name: name for name in PARTIES}, {}, set())
    if broken:
        with pytest.raises(FigureError, match="前のまま") as error:
            grants.fetch_grants(Client(), store, sources)
        assert "R7" in str(error.value)
        assert "R6" not in str(error.value)
        return
    found = grants.fetch_grants(Client(), store, sources)
    assert [(g.year, g.party, g.total) for g in found] == [
        ("R7", "みほん党", 12000),
        ("R7", "ほか党", 1500),
        ("R6", "みほん党", 12000),
        ("R6", "ほか党", 1500),
    ]
    assert found[2].url == "https://www.soumu.go.jp/main_content/R6.pdf"


def test_a_link_to_another_site_is_not_loaded(tmp_path: Path) -> None:
    path = tmp_path / "g.tsv"
    save_grants([replace(PUBLISHED["R7", "みほん党"], url="https://example.com/a.pdf")], path)
    with pytest.raises(FigureError, match="URL"):
        load_grants(path)


# ---- 本物の表


def test_the_real_reads_are_of_the_pdf_we_have_now() -> None:
    manifest = json.loads(MANIFEST_FILE.read_text("utf-8"))
    reads = load_reads()
    assert Counter(r.reader for r in reads)[Reader.SOFT] == 131
    assert all(r.sha256 == manifest[r.pdf]["sha256"] for r in reads)


def test_the_real_table_adds_up_to_the_totals_on_the_published_pages() -> None:
    real = load_grants()
    assert Counter(year for year, _ in real) == {"R7": 10, "R6": 9, "R5": 9}
    totals = {y: sum(g.total for (year, _), g in real.items() if year == y) for y in ("R7", "R6")}
    assert totals == {"R7": 31536522000, "R6": 31437872000}
    assert sum(g.total for (year, _), g in real.items() if year == "R5") == 31536519000


def test_every_real_match_is_equal_to_the_published_amount() -> None:
    real, parties = load_grants(), load_sources(SOURCES_FILE).parties
    found = [f for f in load_figures() if f.item == GRANT]
    listed = 0
    for f in found:
        grant = real.get((f.year, parties.get(f.org, "")))
        listed += grant is not None
        assert (grant is None) == (f.method is Method.NOT_LISTED), (f.year, f.org)
        if f.checked is Checked.MATCH:
            assert grant is not None
            assert f.value == grant.total, (f.year, f.org)
    assert listed == len(real) == 28
