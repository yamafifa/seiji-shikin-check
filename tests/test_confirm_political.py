"""政治団体からの寄附の名前と金額を確かめる画面。作り物の置き場で、本物のサーバーを立てて試す。

会社・団体と同じ仕組みの守りと動きは、番地を変えて、こちらでも確かめる。
"""

import itertools
import json
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from fakes import Browser
from seiji_shikin import (
    confirm,
    confirm_donations,
    confirm_donations_server,
    donations,
    political,
)
from seiji_shikin.collect import LOCAL, MANIFEST_FILE
from seiji_shikin.confirm_donations import (
    COMPANY_DESK,
    POLITICAL_DESK,
    Board,
    Desk,
    NameSheet,
    PairSheet,
    Sheet,
    SumSheet,
    make_board,
    parse_name,
)
from seiji_shikin.confirm_donations_html import _same_way
from seiji_shikin.confirm_server import Server, check_political
from seiji_shikin.donation_reviews import (
    COMPANY_RECORDS,
    NOT_ORGANIZATION,
    POLITICAL_RECORDS,
    PairReview,
    Records,
    Verdict,
    load_donation_reviews,
    save_pairs,
)
from seiji_shikin.donations import donation_bytes, load_reads, pair_basis, save_reads
from seiji_shikin.donors import TOTALS_FILE
from seiji_shikin.fetch import one_writer
from seiji_shikin.figures import FIGURES_FILE, SEEN
from seiji_shikin.lines import Kind, Line
from seiji_shikin.unsorted import AMOUNTS_FILE, ANSWERS_FILE, READS_FILE

MIHON, MURA = "みほん党", "むら党"
RIGHT, CUT = "一般財団法人みほん政治協会", "般財団法人みほん政治協会"
TARO, OTARO, OTARO_2 = "見本太郎後援会", "見本大郎後援会", "見本大朗後援会"
ELEVENTH = "かり政治連盟"


def paths_of(records: Records) -> tuple[Path, ...]:
    return records.names, records.pairs, records.sums


MINE = *paths_of(POLITICAL_RECORDS), political.SCREEN_FILE
THEIRS = *paths_of(COMPANY_RECORDS), donations.SCREEN_FILE


def contents(files: tuple[Path, ...] = MINE) -> list[bytes | None]:
    return [p.read_bytes() if p.exists() else None for p in files]


def board(desk: Desk = POLITICAL_DESK) -> Board:
    return make_board(desk.load(), desk)


def at(sheet: Sheet, desk: Desk = POLITICAL_DESK) -> str:
    return f"{desk.home}/{sheet.address}"


def names(page: int) -> str:
    found = (s for s in board().sheets if isinstance(s, NameSheet) and s.page == page)
    return at(next(found))


def pair_of(*pair: str) -> str:
    found = (s for s in board().sheets if isinstance(s, PairSheet))
    return at(next(s for s in found if (s.first, s.second) == tuple(sorted(pair))))


def sum_of(org: str = MIHON, desk: Desk = POLITICAL_DESK) -> str:
    found = (s for s in board(desk).sheets if isinstance(s, SumSheet) and s.org == org)
    return at(next(found), desk)


def org(name: str = MIHON, desk: Desk = POLITICAL_DESK) -> dict[str, Any]:
    data = json.loads(desk.screen.read_bytes())["orgs"]
    found: dict[str, Any] = next(x for x in data if x["org"] == name and x["pages"])
    return found


def sizes() -> list[tuple[str | None, int]]:
    """一覧に出る順の、名前と合計。"""
    return [(c["name"], sum(g["amount"] for g in c["gifts"])) for c in org()["companies"]]


def whole() -> int:
    return sum(size for _, size in sizes()) + sum(x["amount"] for x in org()["others"])


def change(page: int, do: Callable[[list[Line]], list[Line]]) -> None:
    """読みのファイルの、みほん党の1ページの行を変える。"""
    reads = load_reads(READS_FILE)
    (place,) = (p for p in reads if MIHON in p[0] and p[1] == page)
    lines = tuple(do([*reads[place].lines]))
    save_reads(READS_FILE, reads | {place: replace(reads[place], lines=lines)})


def see_everything(browser: Browser) -> None:
    for page in (10, 11):
        browser.press(names(page), "all")


def all_paths() -> list[str]:
    return ["/political", *(at(s) for s in board().sheets)]


# 見本


def test_the_sample_has_what_is_hard_about_political_groups(sample: Path) -> None:
    data = {x["org"]: x for x in json.loads((sample / political.SCREEN_FILE).read_bytes())["orgs"]}
    assert (data[MIHON]["total"], data[MIHON]["result"]) == (30_000_000, "合う")
    assert (data[MURA]["total"], data[MURA]["result"]) == (100_000, "合う")
    assert data[MURA]["companies"] == []
    assert [x["amount"] for x in data[MURA]["others"]] == [100_000]
    listed = [c["name"] for c in data[MIHON]["companies"]]
    assert {RIGHT, CUT, None, TARO, OTARO, OTARO_2, "甲山会", "乙山会"} <= {*listed}
    # 会社・団体の額と取り違えていない
    others = json.loads((sample / donations.SCREEN_FILE).read_bytes())["orgs"]
    assert {x["org"]: x["total"] for x in others}[MIHON] == 20_000_000


def test_the_sample_does_not_agree_when_the_totals_are_swapped(browser: Browser) -> None:
    text = TOTALS_FILE.read_text("utf-8")
    assert text.count("20000000\t30000000") == 1
    TOTALS_FILE.write_text(text.replace("20000000\t30000000", "30000000\t20000000"), "utf-8")
    assert "検算済み」にできない団体が 1つ" in browser.get("/political").text
    assert "検算済み」にできない団体が 1つ" in browser.get("/donations").text


# 守り


def test_the_political_pages_have_the_same_guards(browser: Browser) -> None:
    before = contents(MINE + THEIRS)
    pair = pair_of(TARO, OTARO)
    for path in ("/political", names(10), pair, sum_of()):
        answer = browser.get(path)
        assert answer.code == 200
        assert answer.headers["Cache-Control"] == "no-store"
        assert "script-src" not in answer.headers["Content-Security-Policy"]
        assert browser.get(path, Host="evil.example").code == 403
        assert browser.get(path, Sec_Fetch_Site="cross-site").code == 403
    for path, what in ((names(10), "all"), (pair, "different"), (sum_of(), "all")):
        fields = browser.fields(path) | {"do": what}
        for headers in ({"Origin": "http://evil.example"}, {"Content-Type": "text/plain"}):
            assert browser.post(path, fields, headers).code in (403, 415)
        assert browser.post(path, fields | {"token": "x"}).code == 403
        assert browser.post(path, fields | {"stamp": "x"}).code == 409
        assert browser.post(path, fields | {"do": "x"}).code in (400, 422)
        assert browser.post(path, fields | {"x": "1"}).code in (400, 409)
        assert browser.get(f"{path}?{urlencode(fields)}").code == 200  # 見るだけ
    assert contents(MINE + THEIRS) == before


@pytest.mark.parametrize(
    "path",
    ["/political/", "/political/1", "/political/x/image", "/politicalx", "/political/../data"],
)
def test_only_listed_places_can_be_opened(browser: Browser, path: str) -> None:
    assert browser.get(path).code == 404


def test_the_places_of_the_two_kinds_are_not_mixed(browser: Browser) -> None:
    """同じ団体の、同じ PDF でも、片方の目印でもう片方は開けない。"""
    before = contents(MINE + THEIRS)
    for desk, other in ((COMPANY_DESK, POLITICAL_DESK), (POLITICAL_DESK, COMPANY_DESK)):
        sheets = board(desk).sheets
        assert {type(s) for s in sheets} == {NameSheet, PairSheet, SumSheet}
        for sheet in sheets:
            wrong = f"{other.home}/{sheet.address}"
            assert browser.get(wrong).code == 404
            assert browser.get(f"{wrong}/image").code == 404
            fields = browser.fields(at(sheet, desk)) | {"do": "all"}
            assert browser.post(wrong, fields).code == 409
    assert contents(MINE + THEIRS) == before


@pytest.mark.parametrize("path", [ANSWERS_FILE, AMOUNTS_FILE, MANIFEST_FILE])
def test_a_changed_list_stops_until_restarted(browser: Browser, path: Path) -> None:
    """「不明」のページを政治団体と決めた一覧が替わると、見る所も変わる。"""
    place = names(10)
    fields = browser.fields(place) | {"do": "all"}
    path.write_bytes((path.read_bytes() if path.exists() else b"") + b"\n")
    before = contents()
    answers = [browser.get("/political"), browser.post(place, fields)]
    assert [a.code for a in answers] == [409, 409]
    assert all("動かし直してください" in a.text for a in answers)
    assert contents() == before


# 画像を出さない


def test_no_page_with_an_address_is_ever_made_into_a_picture(
    browser: Browser, monkeypatch: pytest.MonkeyPatch, sample: Path
) -> None:
    def never(*_: object) -> None:
        raise AssertionError("画像を作った")

    for name in ("donation_picture", "render_donation_page", "render_left", "require_company"):
        monkeypatch.setattr(confirm_donations, name, never)
    for name in ("render_amount_page", "render_table_page"):
        monkeypatch.setattr(confirm, name, never)
    monkeypatch.setattr(confirm.Pictures, "take", never)
    paths = all_paths()
    assert len(paths) == 1 + 2 + 3 + 2
    for path in paths:
        answer = browser.get(path)
        assert answer.code == 200
        assert "<img" not in answer.text
        assert "/image" not in answer.text
        assert browser.get(f"{path}/image").code == 404
    text = browser.get(names(10)).text
    assert "画像は出しません" in text
    assert "理由：報告書のページに、団体の住所と代表者の名前が写るため" in text
    assert "https://mihon.invalid/0.pdf#page=10" in text
    assert "総務省の PDF で全部見た" in text
    assert browser.press(names(10), "all").code == 303
    assert not [p for p in sample.rglob("*.png")]


# 言葉


def test_nothing_calls_a_political_group_a_company(browser: Browser) -> None:
    texts = [*confirm_donations_server._NOTES.values(), _same_way(POLITICAL_DESK)]
    texts += [browser.get(path).text for path in all_paths()]
    see_everything(browser)
    wrong = browser.press(names(10), "all", {"n1": "見本太郎", "h4": "on"})
    assert wrong.code == 422
    texts += [wrong.text]
    pair = pair_of(TARO, OTARO)
    texts += [browser.get(pair).text, browser.press(pair, "x").text]
    browser.press(pair, "first")
    texts += [browser.get(p).text for p in (pair, "/political")]
    texts += [browser.press(pair, "different").text]  # もう決めてある
    change(11, lambda lines: [replace(lines[0], date="7-6-9"), *lines[1:]])
    texts += [browser.get(p).text for p in (pair, "/political")]
    assert "要確認" in texts[-1]
    browser.press(sum_of(), "all")
    texts += [browser.get(p).text for p in all_paths()]
    assert [t for t in texts if "社" in t] == []


def test_the_page_tells_how_to_write_a_name(browser: Browser) -> None:
    text = browser.get(names(10)).text
    assert "党の詳しい画面の「政治団体からの寄附」の一覧に出ている団体なら、同じ書き方で" in text
    assert text.count("入れた名前は、一覧と git に入るファイルに出ます") == 1  # 伏せた行だけ
    assert "git に入る" not in browser.get(names(11)).text
    assert "総務省の PDF のリンクだけを出します" in browser.get("/political").text
    # 出ている名前を書き換えて断られ、「確かめた」の印が出たときも、知らせる
    typed = browser.press(names(11), "changed", {"n1": "見本太郎"})
    assert typed.code == 422
    assert typed.text.count("団体の名前だと確かめた</label>") == 1
    assert typed.text.count("入れた名前は、一覧と git に入るファイルに出ます") == 1


# 名前


@pytest.mark.parametrize(
    "text",
    ["見本太郎", "みほん後援会代表見本太郎", "みほん後援会見本太郎", "みほん連盟会長", "〃", ""],
)
def test_what_may_be_a_person_is_refused(browser: Browser, text: str) -> None:
    before = contents()
    answer = browser.press(names(10), "all", {"n1": text})
    assert answer.code == 422
    assert "aria-invalid" in answer.text
    assert contents() == before


def test_the_rule_of_names_is_the_one_of_each_kind(browser: Browser) -> None:
    support = "見本花子後援会"
    assert browser.press(names(10), "changed", {"n1": support}).code == 303
    assert (support, 10_000_000) in sizes()
    with pytest.raises(ValueError):  # 会社・団体の側は、今までどおり
        parse_name(support, organization=False)
    assert parse_name(support, organization=False, allowed=political.is_political) == support


def test_joining_the_hidden_and_the_broken_names_in_any_order(browser: Browser) -> None:
    """国民政治協会のような形。伏せた行と頭の1字が欠けた行を直すと、1つの行にまとまる。"""
    start, total = contents(), whole()
    assert sizes()[:3] == [(RIGHT, 10_000_000), (CUT, 4_000_000), (None, 3_000_000)]
    asked = {
        r.gift.name for s in board().sheets if isinstance(s, NameSheet) for r in s.rows if r.gift
    }
    assert ELEVENTH not in asked
    fixes = {"5": {"n5": RIGHT, "o5": "on"}, "4": {"n4": RIGHT}}
    ends = []
    for order, back in itertools.product(itertools.permutations(fixes), repeat=2):
        for line in order:
            assert browser.press(names(10), "changed", fixes[line]).code == 303
        assert sizes()[0] == (RIGHT, 17_000_000)
        assert not {CUT, None} & {name for name, _ in sizes()}
        assert whole() == total
        assert ELEVENTH in browser.get(names(11)).text  # 11番目が上がり、見る所に増えた
        ends.append(contents())
        for line in back:
            fields = browser.fields(names(10)) | {"item": line}
            assert browser.post(names(10), fields).code == 303
        assert contents()[-1] == start[-1]
        assert not POLITICAL_DESK.load().names
    assert len(ends) == 4
    assert ends.count(ends[0]) == 4


def test_a_name_written_another_way_stays_apart(browser: Browser) -> None:
    short = RIGHT.removeprefix("一般財団法人")
    browser.press(names(10), "changed", {"n4": short})
    assert {(RIGHT, 10_000_000), (short, 4_000_000)} <= {*sizes()}


def test_a_hidden_name_needs_a_name_or_a_mark(browser: Browser) -> None:
    before = contents()
    typed = browser.press(names(10), "changed", {"n5": "見本太郎"})
    assert typed.code == 422
    assert "団体の名前だと確かめた" in typed.text
    assert contents() == before
    assert browser.press(names(10), "all", {"h5": "on"}).code == 303
    (hidden,) = (c for c in org()["companies"] if c["name"] is None)
    assert hidden["status"] == "確認済み"
    (record,) = (r for r in POLITICAL_DESK.load().names.values() if r.line == 5)
    assert record.name == NOT_ORGANIZATION


def test_two_windows_do_not_lose_each_other(browser: Browser) -> None:
    """会社・団体の窓と、政治団体の窓を、開いたまま交互に保存する。"""
    company = next(at(s, COMPANY_DESK) for s in board(COMPANY_DESK).sheets)
    places = [company, names(10), sum_of(desk=COMPANY_DESK), names(11), sum_of()]
    windows = [(p, browser.fields(p) | {"do": "all"}) for p in places]
    for i, (path, fields) in enumerate(windows):
        mine = path.startswith("/political")
        other = THEIRS if mine else MINE
        before = contents(other)
        assert browser.post(path, fields).code == 303, i
        assert contents(other) == before
    for desk, pages in ((COMPANY_DESK, 1), (POLITICAL_DESK, 2)):
        reviews = desk.load()
        assert len({r.page for r in reviews.names.values()}) == pages
        assert org(desk=desk)["sum"] == "検算済み"
    before = contents(MINE + THEIRS)
    for path, fields in windows:  # 古い窓
        assert browser.post(path, fields).code == 409
    assert contents(MINE + THEIRS) == before


def test_a_half_write_is_told_and_can_be_made_whole(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise OSError("/secret/path")

    before = contents(THEIRS)
    with monkeypatch.context() as patch:
        patch.setattr(confirm_donations, "write_whole", fail)
        answer = browser.press(names(10), "changed", {"n4": RIGHT})
    assert answer.code == 500
    assert "political build" in answer.text
    assert "donations build" not in answer.text and "secret" not in answer.text
    assert POLITICAL_RECORDS.names.exists()
    assert (CUT, 4_000_000) in sizes()
    monkeypatch.setattr("sys.argv", ["political", "build"])
    assert political.main() == 0
    assert (RIGHT, 14_000_000) in sizes()
    assert contents(THEIRS) == before


def test_a_failed_write_changes_nothing(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    before = contents()
    waiting = lambda local: one_writer(local, wait=0.1)  # noqa: E731
    monkeypatch.setattr(confirm_donations, "one_writer", waiting)
    fields = browser.fields(names(10)) | {"do": "changed", "n4": RIGHT}
    with one_writer(LOCAL):
        answer = browser.post(names(10), fields)
    assert answer.code == 500
    assert "保存していません" in answer.text
    assert contents() == before


# 読みが変わったあとの、記録


def add_above(lines: list[Line]) -> list[Line]:
    return [Line(Kind.ROW, "増えた連盟", 1, "7-1-1"), *lines]


def swap(lines: list[Line]) -> list[Line]:
    lines[5], lines[6] = lines[6], lines[5]
    return lines


@pytest.mark.parametrize(
    "do",
    [
        add_above,
        lambda lines: [*lines[:5], *lines[6:]],
        swap,
        lambda lines: [replace(x, amount=(x.amount or 0) + 1) for x in lines],
    ],
    ids=["増える", "減る", "入れ替わる", "金額が変わる"],
)
def test_a_record_never_moves_to_another_line(
    browser: Browser, do: Callable[[list[Line]], list[Line]]
) -> None:
    """同じページの読みが変わったら、どの行の記録も使わない。ほかの行には当たらない。"""
    see_everything(browser)
    browser.press(names(10), "all", {"h5": "on"})
    count = 6
    assert len([s for s in POLITICAL_DESK.load().names if s[1] == 10]) == count
    change(10, do)
    now = board()
    (view,) = (v for v in now.views if len(v.gifts) > 1)
    assert not [g for g in view.gifts if g.status in SEEN and g.place[1] == 10]
    assert [g for g in view.gifts if g.status in SEEN and g.place[1] == 11]  # ほかのページは残る
    told = [p for p in now.problems if "未確認に戻した" in p]
    assert len(told) == count
    assert all(str(POLITICAL_RECORDS.names) in p for p in told)
    assert not [p for p in told if RIGHT in p or "山会" in p]
    text = browser.get("/political").text
    assert all(p in text for p in told)


def test_a_replaced_pdf_takes_the_records_away(browser: Browser) -> None:
    see_everything(browser)
    browser.press(sum_of(), "all")
    reads = load_reads(READS_FILE)
    new = {p: replace(r, sha256="0" * 64) if MIHON in p[0] else r for p, r in reads.items()}
    save_reads(READS_FILE, new)
    now = board()
    assert not [g for v in now.views for g in v.gifts if g.status in SEEN]
    assert not [v for v in now.views if v.summed]


def test_the_command_tells_records_not_used_with_the_political_files(
    browser: Browser, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["political", "check"])
    see_everything(browser)
    browser.press(pair_of(TARO, OTARO), "different")
    browser.press(sum_of(), "all")
    capsys.readouterr()
    before = contents(MINE + THEIRS)
    assert political.main() == 0
    assert "要確認" not in capsys.readouterr().out
    change(11, lambda lines: [replace(lines[0], name="見本次郎後援会"), *lines[1:]])
    assert political.main() == 1
    told = capsys.readouterr().out
    for path in paths_of(POLITICAL_RECORDS):
        assert str(path) in told
    assert "donation_" not in told and TARO not in told
    assert contents(MINE + THEIRS) == before


# 似た名前の組


def test_a_pair_waits_until_both_names_are_seen(browser: Browser) -> None:
    path = pair_of(RIGHT, CUT)
    assert "先に" in browser.get(path).text
    for what in ("different", "first"):
        assert browser.press(path, what).code == 409
    assert not POLITICAL_RECORDS.pairs.exists()
    browser.press(names(10), "all")
    text = browser.get(path).text
    assert "同じ団体ですか" in text and 'value="different">別の団体' in text


def test_two_short_names_are_counted_but_not_asked(browser: Browser) -> None:
    short = {"甲山会", "乙山会"}
    assert not [
        s for s in board().sheets if isinstance(s, PairSheet) and {s.first, s.second} == short
    ]
    assert "聞いていません（いまは 1組）" in browser.get("/political").text
    listed = {c["name"]: c["similar"] for c in org()["companies"]}
    assert (listed["甲山会"], listed["乙山会"]) == (["乙山会"], ["甲山会"])


CHAIN = (TARO, OTARO), (OTARO, OTARO_2)


@pytest.mark.parametrize("start", [0, 1])
@pytest.mark.parametrize("buttons", [*itertools.product(["first", "second"], repeat=2)])
def test_three_names_in_a_row_become_the_name_on_the_button(
    browser: Browser, start: int, buttons: tuple[str, str]
) -> None:
    """1字違いが3つつながるとき。押す順、残す名前、取り消す順を変える。"""
    see_everything(browser)
    before, total = contents()[-1], whole()
    one = pair_of(*CHAIN[start])
    assert browser.press(one, buttons[0]).code == 303
    left = [s for s in board().sheets if isinstance(s, PairSheet) and s.left]
    (asked,) = (s for s in left if RIGHT not in s.key)
    two = at(asked)
    wanted = {"first": asked.first, "second": asked.second}[buttons[1]]
    assert f'value="{buttons[1]}">同じ団体（「{wanted}」の名前で出す）' in browser.get(two).text
    assert browser.press(two, buttons[1]).code == 303
    assert (wanted, 3_300_000) in sizes()
    assert {n for n, _ in sizes()} & {TARO, OTARO, OTARO_2} == {wanted}
    assert whole() == total
    joined = POLITICAL_RECORDS.pairs.read_bytes()
    for order in ((one, two), (two, one)):
        assert browser.press(order[0], "undo").code == 303
        # 取り消した記録は、ほかの保存をしても戻らない
        assert len(POLITICAL_DESK.load().pairs) == 1
        browser.press(sum_of(), "all")
        browser.press(sum_of(), "undo")
        assert len(POLITICAL_DESK.load().pairs) == 1
        assert browser.press(order[1], "undo").code == 303
        assert contents()[-1] == before
        assert not POLITICAL_DESK.load().pairs
        POLITICAL_RECORDS.pairs.write_bytes(joined)


def write_pairs(*records: tuple[str, str, str]) -> None:
    now = board()
    (view,) = (v for v in now.views if v.gifts)
    made = []
    for one, other, keep in records:
        first, second = sorted((one, other))
        basis = pair_basis(view.gifts, now.reads, (first, second))
        verdict = Verdict.SAME if keep else Verdict.DIFFERENT
        made.append(PairReview(*view.key, first, second, verdict, keep, basis))
    save_pairs(made, POLITICAL_RECORDS)


@pytest.mark.parametrize(
    "records",
    [
        [(TARO, OTARO, TARO), (OTARO, OTARO_2, OTARO_2)],
        [(TARO, OTARO, TARO), (OTARO, OTARO_2, OTARO), (TARO, OTARO_2, OTARO_2)],
        [(TARO, OTARO, TARO), (OTARO, OTARO_2, OTARO), (TARO, OTARO_2, "")],
    ],
    ids=["残す名前が2つ", "輪", "中に別の団体"],
)
def test_records_that_disagree_are_not_used_and_told(
    browser: Browser, records: list[tuple[str, str, str]]
) -> None:
    see_everything(browser)
    before = sizes()
    write_pairs(*records)
    made = political.make_from_files()
    listed = [c["name"] for x in made["orgs"] for c in x["companies"]]
    assert listed == [name for name, _ in before]
    text = browser.get("/political").text
    assert "「同じ団体」の記録が、ほかの記録と食い違う" in text
    assert str(POLITICAL_RECORDS.pairs) in text


def test_a_press_that_would_disagree_is_refused(browser: Browser) -> None:
    see_everything(browser)
    browser.press(pair_of(*CHAIN[0]), "second")
    left = [s for s in board().sheets if isinstance(s, PairSheet) and s.left and RIGHT not in s.key]
    old = [(at(s), browser.fields(at(s))) for s in left]
    write_pairs((TARO, OTARO, TARO), (OTARO, OTARO_2, OTARO_2))
    before = contents()
    for path, fields in old:  # 記録を手で替えたあとの、古い窓
        assert browser.post(path, fields | {"do": "first"}).code == 409
    assert contents() == before


def test_joining_to_records_that_disagree_is_refused(browser: Browser) -> None:
    """手で書いた、残す名前が2つになる記録に、4つ目の名前をつなごうとしたとき。"""
    fourth = "見本六郎後援会"
    change(11, lambda lines: [*lines[:3], replace(lines[3], name=fourth), *lines[4:]])
    see_everything(browser)
    write_pairs((TARO, OTARO, TARO), (OTARO, OTARO_2, OTARO_2))
    before = contents(MINE + THEIRS)
    answer = browser.press(pair_of(fourth, OTARO), "first")
    assert answer.code == 422
    for words in ("食い違います", "同じ団体にした組", "「別の団体」の組"):
        assert words in answer.text
    assert contents(MINE + THEIRS) == before


def test_a_pair_whose_name_was_fixed_is_told_and_can_be_removed(browser: Browser) -> None:
    see_everything(browser)
    path = pair_of(RIGHT, CUT)
    browser.press(path, "different")
    browser.press(names(10), "changed", {"n4": RIGHT})
    assert "未確認に戻した" in browser.get("/political").text
    assert "そろっていません" in browser.get(path).text
    assert browser.press(path, "undo").code == 303
    assert "未確認に戻した" not in browser.get("/political").text
    assert browser.get(path).code == 404


def test_a_company_pair_of_the_same_names_has_no_effect(browser: Browser) -> None:
    """同じ団体の、同じ2つの名前の組が、会社・団体の記録にあるとき。"""
    see_everything(browser)
    before = contents()
    now = board()
    (view,) = (v for v in now.views if v.gifts)
    first, second = sorted((RIGHT, CUT))
    basis = pair_basis(view.gifts, now.reads, (first, second))
    save_pairs([PairReview(*view.key, first, second, Verdict.SAME, RIGHT, basis)])
    assert donation_bytes(political.make_from_files()) == before[-1]
    assert pair_of(RIGHT, CUT)
    assert browser.press(pair_of(RIGHT, CUT), "different").code == 303
    (company,) = load_donation_reviews().pairs.values()
    assert company.verdict is Verdict.SAME


# 金額


def test_amounts_are_agreed_apart_from_the_companies(browser: Browser) -> None:
    before = contents(MINE + THEIRS)
    for desk, other in ((POLITICAL_DESK, COMPANY_DESK), (COMPANY_DESK, POLITICAL_DESK)):
        assert browser.press(sum_of(desk=desk), "all").code == 303
        assert org(desk=desk)["sum"] == "検算済み"
        assert org(desk=other)["sum"] == "未確認"
        assert {c["status"] for c in org(desk=desk)["companies"]} == {"未確認"}
        assert browser.press(sum_of(desk=desk), "undo").code == 303
    after = contents(MINE + THEIRS)
    assert (after[3], after[7]) == (before[3], before[7])


def lose(field: str) -> Callable[[], None]:
    def do() -> None:
        empty: Any = None if field == "amount" else ""
        change(11, lambda lines: [replace(lines[0], **{field: empty}), *lines[1:]])

    return do


def stop_a_page() -> None:
    reads = load_reads(READS_FILE)
    (place,) = (p for p in reads if MIHON in p[0] and p[1] == 11)
    save_reads(
        READS_FILE, reads | {place: replace(reads[place], lines=(), stopped=donations.STOPPED)}
    )


def another_total() -> None:
    text = TOTALS_FILE.read_text("utf-8")
    assert text.count("\t20000000\t30000000") == 1
    TOTALS_FILE.write_text(text.replace("\t20000000\t30000000", "\t19999999\t30000001"), "utf-8")


@pytest.mark.parametrize(
    "do",
    [lose("amount"), lose("name"), lose("date"), stop_a_page, another_total],
    ids=["金額", "名前", "日付", "ページ", "1円の差"],
)
def test_amounts_cannot_be_agreed_with_anything_missing(
    browser: Browser, do: Callable[[], None]
) -> None:
    browser.press(sum_of(), "all")
    old = browser.fields(sum_of())
    do()
    assert "金額を未確認に戻した" in browser.get("/political").text
    text = browser.get(sum_of()).text
    assert "できません" in text and "<li>" in text
    assert 'value="all"' not in text
    assert browser.post(sum_of(), old | {"do": "all"}).code == 409
    assert browser.press(sum_of(), "all").code == 409  # 今の指紋でも、押せない
    assert browser.press(sum_of(), "undo").code == 303
    assert "金額を未確認に戻した" not in browser.get("/political").text


@pytest.mark.parametrize(
    ("old", "gone", "kept"),
    [("30,000,000", POLITICAL_DESK, COMPANY_DESK), ("20,000,000", COMPANY_DESK, POLITICAL_DESK)],
)
def test_fixing_the_summary_takes_away_only_the_mark_of_its_kind(
    browser: Browser, old: str, gone: Desk, kept: Desk
) -> None:
    """総括表の画面で、その区分の額だけを直す。本物の保存の道で試す。"""
    for desk in (gone, kept):
        browser.press(sum_of(desk=desk), "all")
    listed = browser.get("/").text
    (summary,) = {
        found
        for found in re.findall(r'/page/R7-2-[0-9a-f]+(?=">総括表)', listed)
        if "20,000,000" in browser.get(found).text
    }
    (field,) = (k for k, v in browser.fields(summary).items() if v == old)
    browser.press(summary, "changed", {field: old.replace(",", "")[:-1] + "1"})
    assert "金額を未確認に戻した" in browser.get(gone.home).text
    assert "要確認" not in browser.get(kept.home).text
    assert [v.summed for v in board(kept).views if v.section.org == MIHON] == [True]
    assert [v.summed for v in board(gone).views if v.section.org == MIHON] == [False]


def test_another_summary_pdf_takes_the_mark_away(browser: Browser) -> None:
    browser.press(sum_of(), "all")
    lines = FIGURES_FILE.read_text("utf-8").splitlines(keepends=True)
    (line,) = (
        i
        for i, x in enumerate(lines)
        if x.startswith(f"R7\t{MIHON}\t") and political.SUMMARY_ITEM in x
    )
    (digest,) = {x for x in re.findall(r"[0-9a-f]{64}", lines[line])}
    lines[line] = lines[line].replace(digest, "0" * 64)
    FIGURES_FILE.write_text("".join(lines), "utf-8")
    assert "金額を未確認に戻した" in browser.get("/political").text
    refused(browser)


def refused(browser: Browser) -> None:
    text = browser.get(sum_of()).text
    assert "できません" in text and "<li>" in text
    assert 'value="all"' not in text
    assert browser.press(sum_of(), "all").code == 409


def test_a_page_of_an_unknown_kind_stops_the_mark(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """政治団体の明細かもしれない、区分の分からないページがあるとき。"""
    real = political.sections_of_political()
    assert browser.press(sum_of(), "all").code == 303
    doubt = [replace(s, unknown=1) if s.org == MIHON else s for s in real]
    monkeypatch.setattr(political, "sections_of_political", lambda: doubt)
    assert "金額を未確認に戻した" in browser.get("/political").text
    refused(browser)
    assert "種類の分からない明細のページがある" in browser.get(sum_of()).text


def test_a_group_with_only_other_gifts_says_so(browser: Browser) -> None:
    text = browser.get(sum_of(MURA)).text
    assert "全額が「その他の寄附」" in text
    assert "0件の金額を" not in text
    assert browser.press(sum_of(MURA), "all").code == 303
    assert org(MURA)["sum"] == "検算済み"
    assert org()["sum"] == "未確認"


# 数だけの命令と、終わりまで


def test_the_command_only_counts(browser: Browser, capsys: pytest.CaptureFixture[str]) -> None:
    before = contents(MINE + THEIRS)
    capsys.readouterr()
    assert check_political() == 0
    told = capsys.readouterr().out
    assert (
        "R7 みほん党：見る名前 10（うち伏せ字 1）、行 10（まだ見ていない 10）、ページ 2、似た組 3"
        "（決めていない 3、短くて聞かない 1）、「団体だと確かめた」印で出した名前 0、"
        "金額 まだ押していない"
    ) in told
    assert "むら党：見る名前 0" in told
    assert "残り 7件（全部で 7件）" in told
    assert contents(MINE + THEIRS) == before
    browser.press(names(10), "all", {"n5": "見本商店", "o5": "on"})
    browser.press(sum_of(), "all")
    assert check_political() == 0
    told = capsys.readouterr().out
    assert "印で出した名前 1、金額 検算済み" in told
    for line in load_reads(READS_FILE).values():
        assert not [x.name for x in line.lines if x.name and x.name in told]
    assert "見本商店" not in told
    lose("name")()
    assert check_political() == 1
    told = capsys.readouterr().out
    assert "要確認" in told and "金額 検算済みにできない" in told


def test_going_on_until_nothing_is_left_and_back(browser: Browser, server: Server) -> None:
    assert '<a href="/political">' in browser.get("/").text
    start, others = contents(), contents(THEIRS)
    seen = []
    while following := board().next_left():
        told = re.search(r"残りは ([0-9]+)件", browser.get("/political").text)
        assert told
        assert int(told[1]) == sum(1 for s in board().sheets if s.left)
        assert "全部見終わりました" not in browser.get("/political").text
        what = "different" if isinstance(following, PairSheet) else "all"
        new = {"h5": "on"} if at(following) == names(10) else {}
        answer = browser.press(at(following), what, new)
        assert answer.code == 303
        place = answer.headers["Location"]  # 次の所も、政治団体の画面の中
        assert place.startswith("/political/")
        assert browser.get(place).code == 200
        seen.append(at(following))
        assert len(seen) < 10
    assert len(seen) == 7
    assert "note=last" in answer.headers["Location"]
    assert "全部見終わりました" in browser.get("/political").text
    data = org()
    states = [c["status"] for c in data["companies"]]
    assert states == ["確認済み"] * 10 + ["未確認"] * 2  # 上位10の外は、見ていない
    assert donation_bytes(political.make_from_files()) == political.SCREEN_FILE.read_bytes()
    for path in seen:
        assert browser.press(path, "undo").code == 303
    assert contents()[-1] == start[-1]
    assert contents(THEIRS) == others
