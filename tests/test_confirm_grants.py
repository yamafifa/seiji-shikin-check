"""確認の画面の、政党交付金。作り物の置き場で、本物のサーバーを立てて試す。"""

import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pypdfium2 as pdfium
import pytest

from fakes import Answer, Browser, page
from seiji_shikin import confirm
from seiji_shikin.collect import LOCAL
from seiji_shikin.confirm import Sheet, Work, make_sheets
from seiji_shikin.confirm_server import Server
from seiji_shikin.fetch import one_writer
from seiji_shikin.figures import (
    FIGURES_FILE,
    GRANT,
    Checked,
    Figure,
    Method,
    State,
    Status,
    load_figures,
)
from seiji_shikin.grants import GRANTS_FILE, READS_FILE, PageRead, Reader, load_reads, save_reads
from seiji_shikin.reading import Form
from seiji_shikin.reviews import REVIEWS_FILE
from seiji_shikin.screen import SCREEN_FILE

FILES = (READS_FILE, REVIEWS_FILE, FIGURES_FILE, SCREEN_FILE)
ALL, CHANGED, UNDO = "all", "changed", "undo"
MIHON, KARI, LATER = ("R6", "みほん党"), ("R6", "かり党"), ("R7", "みほん党")


def contents() -> list[bytes | None]:
    return [p.read_bytes() if p.exists() else None for p in FILES]


def sheet(group: tuple[str, str]) -> Sheet:
    return next(s for s in Work().now().sheets if s.grant and (s.year, s.org) == group)


def grant(group: tuple[str, str]) -> Figure:
    return next(f for f in load_figures() if f.item == GRANT and (f.year, f.org) == group)


def pages(f: Figure) -> tuple[int, ...]:
    return f.page, *f.more


def send(
    browser: Browser, group: tuple[str, str], what: str, amount: str = "", *boxes: int
) -> Answer:
    """画面の値を送る。amount か boxes（その6の中の位置）があれば、書き換えてから。"""
    path = f"/page/{sheet(group).address}"
    fields = browser.fields(path)
    if boxes:
        fields = {k: v for k, v in fields.items() if not re.fullmatch("p[0-9]+", k)}
        fields |= {f"p{i}": "on" for i in boxes}
    if amount:
        fields["v0"] = amount
    return browser.post(path, fields | {"do": what})


def chosen(text: str) -> list[str]:
    return re.findall(r'name="p([0-9]+)" value="on" checked', text)


# 見る


def test_every_grant_is_listed_after_the_pages_with_pictures(browser: Browser) -> None:
    sheets = Work().now().sheets
    before = make_sheets(load_figures())
    assert [(s.address, s.pdf, s.page) for s in sheets[: len(before)]] == [
        (s.address, s.pdf, s.page) for s in before
    ]
    sheets = [s for s in sheets if s.absent is None]
    assert [(s.year, s.org) for s in sheets[len(before) :]] == [LATER, MIHON, KARI]
    text = browser.get("/").text
    assert text.count(">政党交付金</a>") == 3
    assert "公表額と一致" in text


def test_the_page_shows_the_amounts_and_where_to_look(browser: Browser) -> None:
    text = browser.get(f"/page/{sheet(MIHON).address}").text
    assert 'value="300,000,000"' in text
    assert "<strong>300,000,000円</strong>" in text
    counted, other = text.split("<h2>ほかに見る所</h2>")
    assert re.findall(r"invalid/2\.pdf#page=([0-9]+)", counted) == ["4", "5"]
    other = other.split("</ul>")[0]
    assert re.findall(r"invalid/2\.pdf#page=([0-9]+)", other) == ["3"]
    assert "表の形が分からず" in other
    assert "ほかに見る所」に、政党交付金の行が無いことも" in text
    assert "ほかに見る所" not in browser.get(f"/page/{sheet(KARI).address}").text


def test_the_other_places_are_quiet_when_nothing_is_in_doubt(browser: Browser) -> None:
    text = browser.get(f"/page/{sheet(KARI).address}").text
    assert "行が無いと読んだページ" in text
    assert "<details>" in text  # 合計が公表額と合うので、閉じておく
    send(browser, MIHON, ALL, "200000000", 1)
    path, note = f"/page/{sheet(MIHON).address}", "行が無いことも見てください"
    assert note in browser.get(path).text
    save_reads(  # 形の分からなかったページが読め、行のあるページだけが残る
        replace(r, stopped="") if (r.pdf, r.page) == (grant(MIHON).pdf, 3) else r
        for r in load_reads()
    )
    text = browser.get(path).text
    assert "<h2>ほかに見る所</h2>" in text
    assert note not in text


def test_every_page_that_can_be_chosen_has_a_link(browser: Browser) -> None:
    """ソフトが行を見落とすと、足りない合計を入れさせてしまう。読んだ行が無いページも出す。"""
    path = f"/page/{sheet(MIHON).address}"
    assert "行が無いと読んだページ" not in browser.get(path).text
    save_reads(
        replace(r, amounts=()) if (r.pdf, r.page) == (grant(MIHON).pdf, 5) else r
        for r in load_reads()
    )
    text = browser.get(path).text.split("行が無いと読んだページ")[1]
    assert re.findall(r"invalid/2\.pdf#page=([0-9]+)", text.split("</ul>")[0]) == ["5"]
    assert "<details open>" in browser.get(path).text  # 合計が決まらないので、開いておく


def test_rows_that_were_not_added_are_shown_as_another_place(browser: Browser) -> None:
    send(browser, MIHON, ALL, "200000000", 1)
    text = browser.get(f"/page/{sheet(MIHON).address}").text.split("<h2>ほかに見る所</h2>")[1]
    assert re.findall(r"#page=([0-9]+)", text.split("</ul>")[0]) == ["3", "5"]
    assert "合計に足していません" in text


def test_the_link_to_the_published_table(browser: Browser, server: Server) -> None:
    """見本では、押せない文字にする。本物では、公表額の表が開く。"""
    path = f"/page/{sheet(MIHON).address}"
    text = browser.get(path).text
    assert "soumu.go.jp" not in text
    assert "見本なので開けません" in text
    server.sample = False
    assert 'href="https://www.soumu.go.jp/main_content/mihon.pdf#page=1"' in browser.get(path).text


def test_no_picture_is_ever_made_of_these_pages(
    browser: Browser, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[str] = []

    def note(name: str) -> Callable[..., Any]:
        def render(*_: object, **__: object) -> Any:
            made.append(name)
            raise ValueError(name)

        return render

    monkeypatch.setattr(pdfium.PdfPage, "render", note("render"))
    for name in ("picture", "render_table_page", "render_amount_page"):
        monkeypatch.setattr(confirm, name, note(name))
    for group in (MIHON, KARI, LATER):
        found = sheet(group)
        assert browser.get(f"/page/{found.address}/image").code == 404
        text = browser.get(f"/page/{found.address}").text
        assert "<img" not in text
        assert "/image" not in text
        assert server.work.pictures.get(found).png == b""
    assert send(browser, MIHON, ALL).code == 303
    assert made == []
    browser.get(f"{page(1)}/image")  # ほかのページでは、この見張りが働く
    assert made


# 確認済みにする・取り消す


def test_confirming_adds_only_the_person_rows(browser: Browser) -> None:
    empty, before, was = contents(), load_reads(), grant(MIHON)
    assert send(browser, MIHON, ALL).code == 303
    now = grant(MIHON)
    assert now == replace(was, status=Status.CONFIRMED)
    assert pages(now) == (4, 5)
    reads = load_reads()
    assert [r for r in reads if r not in before] == [
        PageRead(was.pdf, 4, Reader.PERSON, (300_000_000,), "", was.sha256),
        PageRead(was.pdf, 5, Reader.PERSON, (), "", was.sha256),
    ]
    assert len(reads) == len(before) + 2
    assert not REVIEWS_FILE.exists()
    assert send(browser, MIHON, ALL).code == 303  # もう一度押しても、増えない
    assert len(load_reads()) == len(before) + 2
    assert send(browser, MIHON, UNDO).code == 303
    assert contents() == empty


def test_undoing_an_entered_total_says_that_the_amount_goes_away(browser: Browser) -> None:
    path = f"/page/{sheet(KARI).address}"
    assert "金額が消えて「要確認」に戻ります" in browser.get(path).text
    assert send(browser, KARI, UNDO).code == 303
    now = grant(KARI)
    assert (now.value, now.status) == (State.TO_CHECK, Status.UNCONFIRMED)
    assert all(r.reader is not Reader.PERSON for r in load_reads())
    text = browser.get(path).text
    assert "見るページ" in text
    assert chosen(text) == []  # 足したページを、選んだことにしない
    assert 'value="undo"' not in text
    assert "要確認" in browser.get("/").text


@pytest.mark.parametrize("at", [(3,), (3, 4, 5, 6)])
def test_an_undone_total_can_be_entered_again_as_it_was(
    browser: Browser, at: tuple[int, ...]
) -> None:
    f = grant(KARI)
    others = [r for r in load_reads() if r.reader is not Reader.PERSON]
    first = PageRead(f.pdf, at[0], Reader.PERSON, (40_000_000,), "", f.sha256)
    more = [PageRead(f.pdf, page, Reader.PERSON, (), "", f.sha256) for page in at[1:]]
    save_reads([*others, first, *more])
    send(browser, KARI, ALL)  # 数字と画面のデータを、この形で作る
    before = contents()
    assert pages(grant(KARI)) == at
    send(browser, KARI, UNDO)
    assert contents() != before
    place = send(browser, KARI, ALL, "40,000,000", *(page - 3 for page in at)).headers["Location"]
    assert "直した所を" in browser.get(place).text
    assert contents() == before


@pytest.mark.parametrize("what", [ALL, CHANGED, UNDO])
@pytest.mark.parametrize("change", ["window", "published", "reading", "pages", "method"])
def test_nothing_is_saved_over_a_change_made_meanwhile(
    browser: Browser, what: str, change: str
) -> None:
    send(browser, MIHON, ALL)
    path = f"/page/{sheet(MIHON).address}"
    old = browser.fields(path) | {"v0": "5", "do": what}
    reads, f = load_reads(), grant(MIHON)

    def put(page: int, *amounts: int) -> None:
        """ソフトの読みを1ページだけ入れ替える。"""
        at = f.pdf, page, Reader.SOFT
        save_reads(
            replace(r, amounts=amounts, stopped="") if (r.pdf, r.page, r.reader) == at else r
            for r in reads
        )

    if change == "window":
        send(browser, MIHON, UNDO)
    elif change == "published":  # 合計は同じで、内訳だけが変わる
        text = GRANTS_FILE.read_text("utf-8")
        new = text.replace("200000000\t100000000", "200000001\t99999999")
        assert new != text
        GRANTS_FILE.write_text(new, encoding="utf-8")
    elif change == "reading":  # 公表額と合わなくなる
        put(4, 120_000_000)
    elif change == "pages":  # 形の分からなかったページが、読めた
        put(3)
    else:  # 会話の読みが足され、読み方だけが変わる
        talks = Reader.TALK1, Reader.TALK2
        save_reads([*reads, *(PageRead(f.pdf, 5, r, (100_000_000,), "", f.sha256) for r in talks)])
    before = contents()
    answer = browser.post(path, old)
    assert answer.code == 409
    assert "保存していません" in answer.text
    assert contents() == before


def test_pages_changed_in_another_window_are_not_put_back(browser: Browser) -> None:
    """金額も状態も同じで、続きのページだけが変わったとき。"""
    path = f"/page/{sheet(KARI).address}"
    old = browser.fields(path)
    assert send(browser, KARI, CHANGED, "", 0, 1).code == 303
    before = contents()
    for what in (ALL, CHANGED, UNDO):
        assert browser.post(path, old | {"do": what}).code == 409
    assert contents() == before


def test_another_window_s_work_is_not_lost_while_waiting(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """順番を待っている間に、別の窓が、別の団体か同じ団体を書いた場合。"""
    real = one_writer
    path = f"/page/{sheet(MIHON).address}"

    def after(group: tuple[str, str]) -> Callable[[Path], Any]:
        def wait(local: Path) -> Any:
            monkeypatch.setattr(confirm, "one_writer", real)
            assert send(browser, group, ALL).code == 303
            return real(local)

        return wait

    old = browser.fields(path) | {"do": ALL, "v0": "7"}
    monkeypatch.setattr(confirm, "one_writer", after(LATER))
    assert browser.post(path, old).code == 303
    assert grant(LATER).status is Status.CONFIRMED
    assert grant(MIHON).value == 7

    send(browser, MIHON, UNDO)
    old = browser.fields(path) | {"do": ALL, "v0": "7"}
    monkeypatch.setattr(confirm, "one_writer", after(MIHON))
    assert browser.post(path, old).code == 409
    assert (grant(MIHON).value, grant(MIHON).status) == (300_000_000, Status.CONFIRMED)


def test_saving_uses_the_same_turn_as_the_commands(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(confirm, "one_writer", lambda local: one_writer(local, wait=0.1))
    before = contents()
    for what, group in ((ALL, MIHON), (UNDO, KARI)):
        path = f"/page/{sheet(group).address}"
        fields = browser.fields(path) | {"do": what, "v0": "123", "p0": "on"}
        with one_writer(LOCAL):
            answer = browser.post(path, fields)
        assert answer.code == 500
        assert "保存していません" in answer.text
        assert 'value="123"' in answer.text  # 打った金額と、選んだページは残る
        assert "0" in chosen(answer.text)
    assert contents() == before


@pytest.mark.parametrize("stop", ["make_from_files", "save_reads", "save_figures", "write_whole"])
def test_a_save_that_stops_halfway_can_be_finished(
    browser: Browser, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    before = contents()

    def broken(*_: object) -> None:
        raise OSError("止まった")

    real = getattr(confirm, stop)
    monkeypatch.setattr(confirm, stop, broken)
    stopped = send(browser, MIHON, ALL, "7")
    assert stopped.code == 500
    assert "止まった" not in stopped.text
    monkeypatch.setattr(confirm, stop, real)
    if stop in ("make_from_files", "save_reads"):
        assert contents() == before
        return
    assert "記録は書き終わりました" in stopped.text
    assert contents()[0] != before[0]
    from test_reviews import in_sample

    in_sample(Path.cwd(), "readings", "build")  # 公表額と違うので、要確認と知らせて終わる
    assert in_sample(Path.cwd(), "screen").returncode == 0
    halfway = contents()
    assert grant(MIHON).value == 7
    assert send(browser, MIHON, ALL).code == 303
    assert contents() == halfway


# 直す


def test_a_fixed_amount_is_kept_even_if_it_differs_from_the_published_one(
    browser: Browser,
) -> None:
    place = send(browser, MIHON, ALL, "299,999,999", 1).headers["Location"]
    now = grant(MIHON)
    assert (now.value, now.previous, pages(now)) == (299_999_999, (300_000_000,), (4,))
    assert now.status is Status.FIXED
    assert now.checked is Checked.MISMATCH
    assert now.method is Method.PERSON
    text = browser.get(place).text
    assert "数字の食い違い" in text
    assert "前の読み 300,000,000" in text
    assert "直した値が消えて" in text
    assert "299999999" in SCREEN_FILE.read_text("utf-8")
    before = contents()
    send(browser, MIHON, ALL)  # もう一度見て同じなら、変わらない
    assert contents() == before


@pytest.mark.parametrize("text", ["空欄", "不明", "-1", "１２", "やまだ", "1.5", "要確認", " "])
def test_only_an_amount_can_be_entered(browser: Browser, text: str) -> None:
    before = contents()
    answer = send(browser, MIHON, ALL, text, 0, 1)
    assert answer.code == 422
    assert "半角の数字" in answer.text
    assert contents() == before
    assert f'value="{text}"' not in answer.text
    assert chosen(answer.text) == ["0", "1"]


def test_the_smallest_and_largest_amounts(browser: Browser) -> None:
    for text, amount in (("0", 0), ("9" * 15, 10**15 - 1)):
        assert send(browser, MIHON, ALL, text).code == 303
        now = grant(MIHON)
        assert (now.value, now.status, now.checked) == (amount, Status.FIXED, Checked.MISMATCH)
    before = contents()
    assert send(browser, MIHON, ALL, "9" * 16).code == 422
    assert contents() == before


def test_the_same_box_twice_or_too_many_boxes_are_refused(browser: Browser) -> None:
    before = contents()
    path = f"/page/{sheet(MIHON).address}"
    body = urlencode(browser.fields(path) | {"do": ALL, "v0": "5"})
    headers = {"Origin": browser.origin, "Content-Type": "application/x-www-form-urlencoded"}
    for more in ("&p1=on", "".join(f"&x{i}=on" for i in range(100))):
        assert browser.ask("POST", path, body + more, headers).code == 400
    assert contents() == before


def test_pages_that_cannot_be_the_source_are_refused(browser: Browser) -> None:
    before = contents()
    path = f"/page/{sheet(MIHON).address}"
    fields = browser.fields(path) | {"do": ALL, "v0": "5"}
    answer = browser.post(path, {k: v for k, v in fields.items() if k not in ("p1", "p2")})
    assert answer.code == 422
    assert "1つ以上選んで" in answer.text
    assert 'value="5"' in answer.text
    # この団体・年のその6は3ページだけ。ほかの団体のページや、別の形の名前では送れない
    for bad in ("p3", "p99", "p-1", "p", "p１", "R7/みほん党/収支報告書_01-01.pdf"):
        assert browser.post(path, fields | {bad: "on"}).code == 409
    assert contents() == before


def test_pages_in_two_pdfs_are_refused(sample: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(sample)
    found = sheet(MIHON)
    assert found.grant
    first, *rest = found.grant.pages
    view = replace(found.grant, pages=(replace(first, pdf="R6/みほん党/2.pdf"), *rest))
    with pytest.raises(confirm.EntryError) as error:
        confirm._person(found, view, {GRANT: "5"}, {0, 1}, load_reads(), everything=True)
    assert "2つの PDF" in error.value.why[confirm.ADDED]


def test_other_pages_with_the_same_amount_are_told_to_be_put_back(browser: Browser) -> None:
    """金額が読みと同じなら、出典は読んだページのまま。だまって捨てずに、そう出す。"""
    before = contents()
    answer = send(browser, MIHON, CHANGED, "", 0)
    assert answer.code == 200
    assert "変えた所がありません" in answer.text
    assert "読みのまま" in answer.text
    assert contents() == before
    place = send(browser, MIHON, ALL, "", 0).headers["Location"]
    text = browser.get(place).text
    assert "確認済みにしました" in text
    assert "選んだページは記録していません" in text
    assert "確認を取り消して" in text
    assert "次の未確認のページへ」で進みます" in text
    assert (pages(grant(MIHON)), grant(MIHON).status) == ((4, 5), Status.CONFIRMED)


def test_the_rule_about_pages_is_shown_only_where_it_holds(browser: Browser) -> None:
    rule = "ページの選び方を変えても"
    assert f"ソフトなどが読んだ金額（300,000,000円）と同じなら、{rule}" in (
        browser.get(f"/page/{sheet(MIHON).address}").text
    )
    assert rule not in browser.get(f"/page/{sheet(KARI).address}").text


def test_only_the_pages_of_an_entered_total_can_be_changed(browser: Browser) -> None:
    assert send(browser, KARI, CHANGED).code == 200
    assert send(browser, KARI, CHANGED, "", 1, 2).code == 303
    assert (grant(KARI).value, pages(grant(KARI))) == (40_000_000, (4, 5))


def test_what_was_typed_stays_after_undoing(browser: Browser) -> None:
    answer = send(browser, KARI, UNDO, "123", 2)
    assert answer.code == 200
    assert "まだ保存していません" in answer.text
    assert 'value="123"' in answer.text
    assert chosen(answer.text) == ["2"]
    assert grant(KARI).value is State.TO_CHECK


def put_unlisted() -> tuple[str, str]:
    """一覧に無い団体に、命令で0円を入れた形にする。取り消すと、この画面は一覧から消える。"""
    pdf = "R6/ためし党/収支報告書_01-01.pdf"
    sha256 = next(r.sha256 for r in load_reads() if r.pdf == pdf)
    save_reads([*load_reads(), PageRead(pdf, 3, Reader.PERSON, (0,), "", sha256)])
    return "R6", "ためし党"


def test_a_zero_that_leaves_the_list_goes_back_to_the_list(browser: Browser) -> None:
    """一覧に無い団体に、人が命令で0円を入れていた場合。取り消すと、ページが無い数字の画面に移る。"""
    group = put_unlisted()
    text = browser.get(f"/page/{sheet(group).address}").text
    assert "交付先の一覧に、この団体はありません" in text
    assert "ページが無い数字として一覧の最後に出ます" in text
    assert "ページの選び方を変えても" not in text  # 0円は、読んだ金額ではない
    answer = send(browser, group, UNDO)
    assert (answer.code, answer.headers["Location"]) == (303, "/")
    assert grant(group).method is Method.NOT_LISTED


@pytest.mark.parametrize("what", [ALL, CHANGED, UNDO])
def test_an_old_window_of_a_group_that_left_the_list_is_refused(
    browser: Browser, what: str
) -> None:
    """一覧から消えた団体の古い窓に、別の団体の画面を返さない。"""
    path = f"/page/{sheet(put_unlisted()).address}"
    old = browser.fields(path)
    assert browser.post(path, old | {"do": UNDO}).code == 303
    before = contents()
    answer = browser.post(path, old | {"do": what})
    assert answer.code == 409
    assert "一覧から開き直して" in answer.text
    assert "かり党" not in answer.text
    assert contents() == before


def test_no_other_site_can_save_a_grant(browser: Browser) -> None:
    before = contents()
    path = f"/page/{sheet(MIHON).address}"
    fields = browser.fields(path) | {"do": ALL}
    assert browser.post(path, fields, {"Origin": "http://evil.example"}).code == 403
    assert browser.post(path, fields | {"token": "x"}).code == 403
    assert contents() == before


# 本物の数字（画像は作らない）


def test_every_real_group_that_got_a_grant_is_listed_after_the_same_112_pages() -> None:
    sheets = Work().now().sheets
    before = make_sheets(load_figures())
    assert len(before) == 112
    assert [(s.address, s.pdf, s.page, s.form) for s in sheets[:112]] == [
        (s.address, s.pdf, s.page, s.form) for s in before
    ]
    grants = [s for s in sheets if s.grant]
    assert sheets[112 : 112 + len(grants)] == grants
    assert all(s.absent for s in sheets[112 + len(grants) :])
    assert len([s for s in grants if s.grant and s.grant.published]) == 28
    assert all(s.form is Form.INCOME for s in grants)


def test_an_address_stays_when_another_group_leaves_the_list(browser: Browser) -> None:
    """ほかの団体が一覧から消えても、同じ番地は同じ団体のまま。知らせも、別の団体の画面に出ない。"""
    group = put_unlisted()
    before = {(s.year, s.org, s.form): s.address for s in Work().now().sheets if not s.absent}
    path = f"/page/{sheet(KARI).address}"
    old = browser.fields(path) | {"do": CHANGED, "v0": "123"}
    gone = f"/page/{sheet(group).address}"
    send(browser, group, UNDO)
    after = {(s.year, s.org, s.form): s.address for s in Work().now().sheets if not s.absent}
    assert after == {key: value for key, value in before.items() if key != (*group, Form.INCOME)}
    assert browser.get(f"{gone}?note=saved").code == 404  # 後ろの団体の画面にならない
    place = browser.post(path, old).headers["Location"]
    assert place.startswith(path)
    assert grant(KARI).value == 123
    assert "かり党" in browser.get(place).text


def test_a_number_that_moves_while_waiting_or_right_after_saving(
    browser: Browser, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = put_unlisted()
    path = f"/page/{sheet(group).address}"
    fields = browser.fields(path) | {"do": ALL}

    def wait(local: Path) -> Any:
        monkeypatch.setattr(confirm, "one_writer", one_writer)
        assert send(browser, group, UNDO).code == 303
        return one_writer(local)

    monkeypatch.setattr(confirm, "one_writer", wait)
    answer = browser.post(path, fields)
    assert answer.code == 409
    assert "一覧から開き直して" in answer.text
    assert "かり党" not in answer.text

    put_unlisted()
    real = server.work.confirm

    def moved(*args: Any, **more: Any) -> int:
        count = real(*args, **more)
        monkeypatch.setattr(server.work, "confirm", real)
        assert send(browser, group, UNDO).code == 303
        return count

    monkeypatch.setattr(server.work, "confirm", moved)
    answer = browser.post(path, browser.fields(path) | {"do": ALL})
    assert (answer.code, answer.headers["Location"]) == (303, "/")
