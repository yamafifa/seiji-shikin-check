"""確認の画面の、報告書にページが無い数字。作り物の置き場で、本物のサーバーを立てて試す。"""

import json
import re
import threading
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from fakes import Browser
from seiji_shikin import confirm, confirm_html
from seiji_shikin.collect import LOCAL, MANIFEST_FILE, SOURCES_FILE, load_sources
from seiji_shikin.confirm import Look, Sheet, Work, find_absences, make_sheets
from seiji_shikin.confirm_server import Server
from seiji_shikin.fetch import one_writer
from seiji_shikin.figures import (
    FIGURES_FILE,
    SEEN,
    Figure,
    Method,
    State,
    Status,
    load_figures,
)
from seiji_shikin.grants import (
    GRANTS_FILE,
    READS_FILE,
    GrantView,
    PageRead,
    Reader,
    load_grants,
    load_reads,
    save_reads,
)
from seiji_shikin.pages import LayoutError, render_table_page
from seiji_shikin.reading import Form
from seiji_shikin.readings import TALKS, Mark, Reading, load_readings, save_readings
from seiji_shikin.reviews import REVIEWS_FILE, Basis, load_reviews, save_reviews
from seiji_shikin.screen import SCREEN_FILE
from seiji_shikin.sorting import FORMS_FILE, Page, Verdict, load_all, load_forms, save_records

FILES = (REVIEWS_FILE, READS_FILE, FIGURES_FILE, SCREEN_FILE)
ALL, UNDO = "all", "undo"
NOTHING = ("R7", "ためし党")  # 総括表のほかに、何も無い報告書
OTHERS = ("R6", "ためし党")  # その他の収入はあるが、交付先の一覧に無い
FORMS = (Form.EXPENSE, Form.BUSINESS, Form.INCOME)
Group = tuple[str, str]


def contents() -> list[bytes | None]:
    return [p.read_bytes() if p.exists() else None for p in FILES]


def sheet(form: Form, group: Group = NOTHING) -> Sheet:
    found = Work().now().sheets
    return next(s for s in found if s.absent and (s.form, s.year, s.org) == (form, *group))


def path(form: Form, group: Group = NOTHING) -> str:
    return f"/page/{confirm.address(*group, form, absent=True)}"


def numbers(form: Form, group: Group = NOTHING) -> list[Figure]:
    return [f for f in load_figures() if (f.form, f.year, f.org) == (form, *group)]


def summary(group: Group = NOTHING) -> str:
    return f"/page/{confirm.address(*group, Form.SUMMARY)}"


def pages_in(text: str) -> list[str]:
    return re.findall(r"#page=([0-9]+)", text)


# 見る


def test_one_reason_is_one_screen_at_the_end_of_the_list(browser: Browser) -> None:
    sheets = Work().now().sheets
    absent = [s for s in sheets if s.absent]
    assert sheets[-len(absent) :] == absent
    count = Counter(s.form for s in absent)
    assert count == {Form.EXPENSE: 3, Form.BUSINESS: 4, Form.INCOME: 2}
    assert all(len(s.figures) == (17 if s.form is Form.EXPENSE else 1) for s in absent)
    assert len({s.address for s in sheets}) == len(sheets)
    text = browser.get("/").text
    assert text.count("支出の表の17項目（報告書にページが無い）</a>") == 3
    assert "比べる数字が無い" in text


def test_each_screen_says_where_to_look_and_what_pressing_means(browser: Browser) -> None:
    for form, look, means, wrong in (
        (Form.EXPENSE, "「支出総額」が0円であること", "17個をまとめて", "総括表の画面</a>で直し"),
        (Form.BUSINESS, "様式の番号が「その3」", "事業収入の合計が0円であること", "番号を控えて"),
        (
            Form.INCOME,
            "「ためし党」の名前が無いこと",
            "政党交付金が0円であること",
            "「その6」のページ",
        ),
    ):
        text = browser.get(path(form)).text
        see, press = text.split("押すと、確かめたことになるもの")
        assert look in see
        assert means in press
        assert "押さないでください" in press
        assert wrong in press
        assert 'value="all"' in press
        assert 'type="text"' not in text
        assert 'name="v0"' not in text  # 金額は変えられない
        assert "確認を取り消す" not in text


def test_the_places_to_look_at(browser: Browser) -> None:
    assert pages_in(browser.get(path(Form.EXPENSE)).text) == ["2"]
    assert pages_in(browser.get(path(Form.BUSINESS)).text) == ["2", "3"]
    # その6があれば、その全部。無ければ、番号が6を飛びこえる所の前後
    assert pages_in(browser.get(path(Form.INCOME, OTHERS)).text) == ["3"]
    assert "行が、どのページにも無い" in browser.get(path(Form.INCOME, OTHERS)).text
    text = browser.get(path(Form.INCOME)).text
    assert pages_in(text) == ["2", "3"]
    assert "見つかっていません" in text
    assert "見本なので開けません" in text


def test_the_published_table_can_be_opened_with_real_data(browser: Browser, server: Server) -> None:
    server.sample = False
    text = browser.get(path(Form.INCOME)).text
    assert 'href="https://www.soumu.go.jp/main_content/mihon.pdf#page=1"' in text


def test_only_the_summary_is_shown_as_a_picture(
    browser: Browser, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """支出の表が無い数字だけ、総括表の画像を出す。ほかは、人の名前が載りうるので作らない。"""
    asked: list[tuple[Any, ...]] = []
    real = render_table_page

    def note(*args: Any) -> Any:
        asked.append(args)
        return real(*args)

    monkeypatch.setattr(confirm, "render_table_page", note)
    for form, group in ((Form.BUSINESS, NOTHING), (Form.INCOME, NOTHING), (Form.INCOME, OTHERS)):
        assert browser.get(f"{path(form, group)}/image").code == 404
        text = browser.get(path(form, group)).text
        assert "<img" not in text
        assert "画像を出しません" in text
        assert server.work.pictures.get(sheet(form, group)).png == b""
    assert asked == []
    answer = browser.get(f"{path(Form.EXPENSE)}/image")
    assert (answer.code, answer.headers["Content-Type"]) == (200, "image/png")
    assert [page for _, page, _ in asked] == [2]
    assert "<img" in browser.get(path(Form.EXPENSE)).text


def test_a_summary_with_only_the_amounts_tells_which_row_to_see(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise LayoutError("x")

    monkeypatch.setattr(confirm, "render_table_page", refuse)
    text = browser.get(path(Form.EXPENSE)).text
    assert "上から4つ目が「支出総額」です" in text
    assert "右の表と同じ順" not in text


def test_the_summary_page_leads_to_these_screens(browser: Browser) -> None:
    text = browser.get(summary()).text.split("この確認に入りません")[1]
    assert re.findall(r'href="(/page/[^"]*)"', text) == [path(form) for form in FORMS]
    assert "この確認に入りません" not in browser.get(summary(("R7", "みほん党"))).text


# 確認済みにする・取り消す


@pytest.mark.parametrize("group", [NOTHING, OTHERS])
@pytest.mark.parametrize("form", FORMS)
def test_only_that_reason_changes_and_can_be_undone(
    browser: Browser, form: Form, group: Group
) -> None:
    empty, before = contents(), load_figures()
    assert browser.press(path(form, group), ALL).code == 303
    changed = [(a, b) for a, b in zip(before, load_figures(), strict=True) if a != b]
    assert [b for _, b in changed] == [
        replace(a, status=Status.CONFIRMED) for a in numbers_of(before, form, group)
    ]
    assert {r.basis for r in load_reviews().values()} == {Basis.BORROWED}
    assert contents()[1] == empty[1]  # 政党交付金の読みの表は変わらない
    assert Work().now().problems == []
    text = browser.get(path(form, group)).text
    assert 'value="all"' not in text
    assert browser.press(path(form, group), UNDO).code == 303
    assert contents()[1:] == empty[1:]
    assert load_reviews() == {}


def numbers_of(figures: list[Figure], form: Form, group: Group) -> list[Figure]:
    return [f for f in figures if (f.form, f.year, f.org) == (form, *group)]


def test_pressing_goes_to_the_next_one(browser: Browser) -> None:
    place = browser.press(path(Form.EXPENSE), ALL).headers["Location"]
    assert place.startswith(f"{path(Form.BUSINESS)}?note=saved")
    assert "保存しました" in browser.get(place).text


def test_an_old_window_cannot_save(browser: Browser) -> None:
    for form in FORMS:
        old = browser.fields(path(form))
        browser.press(path(form), ALL)
        before = contents()
        for what in (ALL, UNDO):
            answer = browser.post(path(form), old | {"do": what})
            assert answer.code == 409
            assert "保存していません" in answer.text
        assert contents() == before


def change_forms(group: Group, *forms: int | None) -> None:
    """様式の番号を読み直した形にする。"""
    records = load_forms(FORMS_FILE)
    name = f"{group[0]}/{group[1]}/収支報告書_01-01.pdf"
    records[name] = replace(records[name], forms=forms)
    save_records(records, FORMS_FILE)


def test_a_window_opened_before_the_places_changed_cannot_save(
    sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """数字も状態も同じで、見る所だけが変わったとき。前に見たことにならない。"""
    monkeypatch.chdir(sample)
    for form in (Form.BUSINESS, Form.INCOME):
        change_forms(NOTHING, 1, 2, 20)
        old = sheet(form)
        change_forms(NOTHING, 1, 2, 17)
        assert sheet(form).figures == old.figures
        assert sheet(form).stamp != old.stamp
        with pytest.raises(confirm.StaleError):
            Work().confirm(old.address, old.stamp, {}, everything=True)
    assert not REVIEWS_FILE.exists()


def test_amounts_and_single_numbers_are_not_accepted(browser: Browser) -> None:
    before = contents()
    for form in FORMS:
        fields = browser.fields(path(form))
        for bad in (
            {"do": "changed"},
            {"do": ALL, "item": numbers(form)[0].item},
            {"item": numbers(form)[0].item},
            {"do": ALL, "v0": "5"},
            {"do": ALL, "p0": "on"},
            {},
        ):
            assert browser.post(path(form), fields | bad).code in (400, 409), bad
    assert contents() == before


def test_no_other_site_can_save(browser: Browser) -> None:
    before = contents()
    fields = browser.fields(path(Form.EXPENSE)) | {"do": ALL}
    for headers in ({"Origin": "http://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
        assert browser.post(path(Form.EXPENSE), fields, headers).code == 403
    assert browser.post(path(Form.EXPENSE), fields | {"token": "x"}).code == 403
    assert contents() == before


def test_saving_waits_for_other_commands(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(confirm, "one_writer", lambda local: one_writer(local, wait=0.1))
    before = contents()
    fields = browser.fields(path(Form.INCOME)) | {"do": ALL}
    with one_writer(LOCAL):
        answer = browser.post(path(Form.INCOME), fields)
    assert answer.code == 500
    assert "保存していません" in answer.text
    assert contents() == before


# 前提が変わったら、未確認に戻る


def back(form: Form, group: Group = NOTHING) -> list[str]:
    """その理由の数字が「確認済み」ではなくなったことを見て、知らせを返す。"""
    now = Work().now()
    found = [f for s in now.sheets for f in s.figures if (f.form, f.year, f.org) == (form, *group)]
    assert found
    assert not {f.status for f in found} & SEEN
    return now.problems


def test_a_party_that_appears_in_the_table_is_unconfirmed_again(browser: Browser) -> None:
    browser.press(path(Form.INCOME, OTHERS), ALL)
    line = "R6\tためし党\t3000\t2000\t5000\thttps://www.soumu.go.jp/main_content/mihon.pdf\n"
    GRANTS_FILE.write_text(GRANTS_FILE.read_text("utf-8") + line, encoding="utf-8")
    assert any("使っていない" in p for p in back(Form.INCOME, OTHERS))
    # 政党交付金の画面で確かめれば、古い記録は消え、知らせも残らない
    grants = next(s for s in Work().now().sheets if s.grant and (s.year, s.org) == OTHERS)
    answer = browser.press(f"/page/{grants.address}", ALL, {"v0": "5000", "p0": "on"})
    assert answer.code == 303
    assert load_reviews() == {}
    assert Work().now().problems == []


def test_a_grant_found_in_the_report_is_unconfirmed_again(browser: Browser) -> None:
    browser.press(path(Form.INCOME, OTHERS), ALL)
    save_reads(
        replace(r, amounts=(700,)) if r.pdf.startswith("R6/ためし党/") else r for r in load_reads()
    )
    assert any("使っていない" in p for p in back(Form.INCOME, OTHERS))


def test_a_page_that_may_have_a_grant_is_unconfirmed_again(browser: Browser) -> None:
    """様式の番号を直してその6が増え、ソフトがまだ読んでいない。読んで行が無ければ、確認済みに戻る。"""
    browser.press(path(Form.INCOME), ALL)
    before = load_reviews()
    name = "R7/ためし党/収支報告書_01-01.pdf"
    change_forms(NOTHING, 1, 2, 6)
    assert any("行があるか分からないページが増えた" in p for p in back(Form.INCOME))
    sha256 = next(f.sha256 for f in load_figures() if f.pdf == name)
    old = load_reads()
    save_reads([*old, PageRead(name, 3, Reader.SOFT, (), "", sha256)])
    assert {f.status for f in sheet(Form.INCOME).figures} == {Status.CONFIRMED}
    assert Work().now().problems == []
    save_reads([*old, PageRead(name, 3, Reader.SOFT, (), "形が分からない", sha256)])
    assert any("行があるか分からないページが増えた" in p for p in back(Form.INCOME))
    # 人がそのページも見れば、確認済みになる
    found = sheet(Form.INCOME)
    assert found.absent
    assert [(look.page, look.unclear) for look in found.absent.looks] == [(3, True)]
    Work().confirm(found.address, found.stamp, {}, everything=True)
    assert load_reviews() != before
    assert {f.status for f in sheet(Form.INCOME).figures} == {Status.CONFIRMED}
    assert Work().now().problems == []


def test_a_page_without_a_number_may_have_a_grant(browser: Browser) -> None:
    browser.press(path(Form.INCOME), ALL)
    change_forms(NOTHING, 1, 2, None)
    assert any("行があるか分からないページが増えた" in p for p in back(Form.INCOME))
    found = sheet(Form.INCOME)
    Work().confirm(found.address, found.stamp, {}, everything=True)
    assert {f.status for f in sheet(Form.INCOME).figures} == {Status.CONFIRMED}
    # 残る知らせは、事業収入のことだけ
    assert not [x for x in Work().now().problems if "政党交付金" in x]


def test_a_record_that_is_not_used_now_can_be_deleted(browser: Browser) -> None:
    """人が行を見つけたあと、ソフトが見落としても、0円が「確認済み」に戻らない。"""
    old = load_reads()
    assert 'value="undo"' not in browser.get(path(Form.INCOME, OTHERS)).text
    browser.press(path(Form.INCOME, OTHERS), ALL)
    save_reads(r for r in old if not r.pdf.startswith("R6/ためし党/"))
    text = browser.get(path(Form.INCOME, OTHERS)).text
    assert "先に、下の「確認を取り消す」" in text
    assert browser.press(path(Form.INCOME, OTHERS), UNDO).code == 303
    assert load_reviews() == {}
    assert Work().now().problems == []
    save_reads(old)
    back(Form.INCOME, OTHERS)


def test_a_corrected_value_is_not_deleted_from_here(browser: Browser) -> None:
    """読んだページで人が直した値。ページの番号が分からなくなり、この画面に移っても消さない。"""
    group = ("R7", "みほん党")
    place = f"/page/{confirm.address(*group, Form.BUSINESS)}"
    assert browser.press(place, "changed", {"v0": "12345"}).code == 303
    old = load_reviews()
    forms = load_forms(FORMS_FILE)["R7/みほん党/収支報告書_01-01.pdf"].forms
    change_forms(group, *(None if form == int(Form.BUSINESS) else form for form in forms))
    found = sheet(Form.BUSINESS, group)
    assert found.undecided
    assert found.absent
    assert not found.absent.recorded  # 取り消しのボタンも、先に取り消すという案内も出ない
    assert Work().undo(found.address, found.stamp) == 0
    assert load_reviews() == old
    change_forms(group, *forms)
    assert [(f.value, f.status) for f in numbers(Form.BUSINESS, group)] == [(12345, Status.FIXED)]
    now = [f for s in Work().now().sheets for f in s.figures if f.key in old]
    assert [(f.value, f.status) for f in now] == [(12345, Status.FIXED)]


def test_a_read_that_got_lost_is_unconfirmed_again(browser: Browser) -> None:
    assert "目で見るだけが頼りです" not in browser.get(path(Form.INCOME, OTHERS)).text
    browser.press(path(Form.INCOME, OTHERS), ALL)
    save_reads(r for r in load_reads() if not r.pdf.startswith("R6/ためし党/"))
    assert any("行があるか分からないページが増えた" in p for p in back(Form.INCOME, OTHERS))
    assert "目で見るだけが頼りです" in browser.get(path(Form.INCOME, OTHERS)).text


@pytest.mark.parametrize("undo", [False, True])
def test_stopping_between_two_records_is_told(
    browser: Browser, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    """人が入れた合計は残り、取り消した0円は生き返らない。"""
    browser.press(path(Form.INCOME, OTHERS), ALL)
    line = "R6\tためし党\t3000\t2000\t5000\thttps://www.soumu.go.jp/main_content/mihon.pdf\n"
    GRANTS_FILE.write_text(GRANTS_FILE.read_text("utf-8") + line, encoding="utf-8")
    old = load_reviews()
    place = f"/page/{confirm.address(*OTHERS, Form.INCOME)}"
    entry = {"v0": "5000", "p0": "on"}
    if undo:
        assert browser.press(place, ALL, entry).code == 303
        save_reviews(old.values())

    def full(_: object) -> None:
        raise OSError

    monkeypatch.setattr(confirm, "save_reads" if undo else "save_reviews", full)
    answer = browser.press(place, UNDO if undo else ALL, None if undo else entry)
    assert "記録の一部だけを書きました" in answer.text
    assert any(r.reader is Reader.PERSON and r.pdf.startswith("R6/ためし党/") for r in load_reads())
    assert load_reviews() == ({} if undo else old)


def test_only_these_screens_can_be_listed(browser: Browser) -> None:
    rows = re.findall(r'<td><a href="/page/([^"]+)"', browser.get("/?show=none").text)
    assert rows == [s.address for s in Work().now().sheets if s.absent]


def test_an_expense_that_is_no_longer_zero_is_unconfirmed_again(browser: Browser) -> None:
    browser.press(path(Form.EXPENSE), ALL)
    assert browser.press(summary(), "changed", {"v3": "5"}).code == 303
    problems = back(Form.EXPENSE)
    assert sum("未確認に戻した" in p for p in problems) == 17
    text = browser.get(path(Form.EXPENSE)).text
    assert "確認済みにできません" in text
    assert "総括表の画面</a>で直し" in text
    assert "押さないでください" not in text
    assert 'value="all"' not in text
    fields, before = browser.fields(path(Form.EXPENSE)), contents()
    assert browser.post(path(Form.EXPENSE), fields | {"do": ALL}).code == 409
    assert contents() == before
    assert "0円と言えない" in browser.get("/?show=doubt").text
    # 0円に戻せば、前の確認がまた使える
    assert browser.press(summary(), "changed", {"v3": "0"}).code == 303
    assert {f.status for f in numbers(Form.EXPENSE)} == {Status.CONFIRMED}
    assert Work().now().problems == []


def test_a_total_that_a_person_set_to_zero_can_be_used(browser: Browser) -> None:
    """人が支出総額を0円に直したあとの、支出の表の0円も確かめられる。直しを消せば、戻る。"""
    for name in ("talk1", "talk2"):
        talk = Path(f"data/readings/{name}.tsv")
        text = talk.read_text("utf-8")
        assert text.count("7000000 不明 100000 0 ") == 1
        talk.write_text(text.replace("7000000 不明 100000 0 ", "7000000 不明 100000 8 "), "utf-8")
    assert {f.value for f in sheet(Form.EXPENSE).figures} == {State.NO_PAGE}
    assert browser.press(summary(), "changed", {"v3": "0"}).code == 303
    assert browser.press(path(Form.EXPENSE), ALL).code == 303
    assert {(f.value, f.status) for f in numbers(Form.EXPENSE)} == {(0, Status.CONFIRMED)}
    assert browser.press(summary(), UNDO).code == 303
    assert back(Form.EXPENSE)


def read_business(mark: Mark) -> None:
    """3ページ目が事業収入の表だと分かり、会話で読んだ形にする。"""
    change_forms(NOTHING, 1, 2, 3)
    pdf, sha256 = next((f.pdf, f.sha256) for f in load_figures() if (f.year, f.org) == NOTHING)
    values = (40, 2, 42, 42) if mark is Mark.LIVE else ()
    for name in TALKS:
        save_readings(name, {**load_readings(name), (pdf, 3): Reading(mark, values, "", sha256)})


@pytest.mark.parametrize("why", ["番号が分からない", "取り消したページだけ"])
def test_a_business_page_that_may_exist_is_unconfirmed_again(browser: Browser, why: str) -> None:
    browser.press(path(Form.BUSINESS), ALL)
    if why == "番号が分からない":
        change_forms(NOTHING, 1, 2, None)
    else:
        read_business(Mark.CANCELLED)
    assert any("未確認に戻した" in p for p in back(Form.BUSINESS))
    found = sheet(Form.BUSINESS)
    assert found.undecided
    assert not found.confirmable
    assert found.absent
    assert [look.page for look in found.absent.looks] == [3]


def test_a_business_page_that_was_found_takes_over(browser: Browser, server: Server) -> None:
    browser.press(path(Form.BUSINESS), ALL)
    read_business(Mark.LIVE)
    assert any("使っていない" in p for p in back(Form.BUSINESS))
    server.work._started = confirm._marks()  # 動かし直したのと同じ
    page_of = f"/page/{confirm.address(*NOTHING, Form.BUSINESS)}"
    assert browser.press(page_of, ALL).code == 303
    assert (numbers(Form.BUSINESS)[0].value, numbers(Form.BUSINESS)[0].status) == (
        42,
        Status.CONFIRMED,
    )
    assert Work().now().problems == []


def test_a_replaced_report_is_unconfirmed_again(browser: Browser) -> None:
    for form in FORMS:
        browser.press(path(form), ALL)
    name = "R7/ためし党/収支報告書_01-01.pdf"
    old = next(f.sha256 for f in load_figures() if f.pdf == name)
    for file in (MANIFEST_FILE, FORMS_FILE, Path("data/donors.json")):
        text = file.read_text("utf-8")
        assert old in text
        file.write_text(text.replace(old, "0" * 64), encoding="utf-8")
    for talk in ("talk1", "talk2"):
        file = Path(f"data/readings/{talk}.tsv")
        file.write_text(file.read_text("utf-8").replace(old, "0" * 64), encoding="utf-8")
    for form in FORMS:
        assert any("使っていない" in p for p in back(form))


def test_an_entered_total_is_used_and_the_other_record_is_told(browser: Browser) -> None:
    browser.press(path(Form.INCOME, OTHERS), ALL)
    pdf = "R6/ためし党/収支報告書_01-01.pdf"
    sha256 = next(r.sha256 for r in load_reads() if r.pdf == pdf)
    save_reads([*load_reads(), PageRead(pdf, 3, Reader.PERSON, (900,), "", sha256)])
    now = Work().now()
    found = next(s for s in now.sheets if s.grant and (s.year, s.org) == OTHERS)
    assert (found.figures[0].value, found.figures[0].method) == (900, Method.PERSON)
    assert any("使っていない" in p for p in now.problems)
    # 取り消すと、2つとも消えて、未確認の0円に戻る
    assert browser.press(f"/page/{found.address}", UNDO).code == 303
    assert load_reviews() == {}
    assert {f.status for f in numbers(Form.INCOME, OTHERS)} == {Status.UNCONFIRMED}


# 見る所を決められないとき


def page(number: int, form: int | None) -> Page:
    return Page("R7/ためし党/収支報告書_01-01.pdf", number, form, Verdict.SKIP, "")


def views() -> dict[Group, GrantView]:
    return {(f.year, f.org): GrantView(f, None, (), (), ()) for f in load_figures()}


def looks(form: Form, *forms: int | None) -> tuple[Look, ...]:
    """総括表は2ページ目。"""
    figures = [f for f in load_figures() if (f.year, f.org) == NOTHING]
    pages = {NOTHING: [page(i, x) for i, x in enumerate(forms, start=1)]}
    found = find_absences(figures, pages, load_sources(SOURCES_FILE), load_grants(), views())
    return found[*NOTHING, form].looks


@pytest.mark.parametrize(
    ("form", "forms", "expected"),
    [
        (Form.BUSINESS, (1, 2, 4, 7), (3,)),
        (Form.BUSINESS, (1, 2, 2, 7, 13), (3, 4)),  # 取り消した総括表が残っている
        (Form.BUSINESS, (1, 2, None, 7, None), (3, 4, 5)),
        (Form.BUSINESS, (1, 2), ()),
        (Form.INCOME, (1, 2, 4, 6, 6, 7), (4, 5)),
        (Form.INCOME, (1, 2, 6, None, 7), (3, 4)),
        (Form.INCOME, (1, 2, 5, 7, 13), (3, 4)),
        (Form.INCOME, (1, 2, None, 13), (2, 3, 4)),
        (Form.INCOME, (1, 2, 7, 13, 1, 2, 7), (2, 3, 6, 7)),  # 訂正で、番号が始めに戻る
        (Form.INCOME, (1, 2), ()),
    ],
)
def test_which_pages_are_to_be_seen(
    sample: Path,
    monkeypatch: pytest.MonkeyPatch,
    form: Form,
    forms: tuple[int | None, ...],
    expected: tuple[int, ...],
) -> None:
    monkeypatch.chdir(sample)
    assert tuple(look.page for look in looks(form, *forms)) == expected


def test_nothing_to_see_is_not_confirmable(sample: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(sample)
    for form in (Form.BUSINESS, Form.INCOME):
        found = sheet(form)
        assert found.absent
        assert found.confirmable
        empty = replace(found, absent=replace(found.absent, looks=()))
        assert not empty.confirmable
        assert "見る所が見つかりません" in confirm_html._not_sure(empty)


def test_a_fund_is_told_from_a_party(sample: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """政治資金団体は、同じ党の名前が表にある。その党の名前が無いことを見させない。"""
    monkeypatch.chdir(sample)
    sources = load_sources(SOURCES_FILE)
    fund = replace(sources, parties={"みほん党": "みほん党"}, funds={"ためし党": "みほん党"})
    found = find_absences(load_figures(), load_all(), fund, load_grants(), views())
    absent = found[*OTHERS, Form.INCOME]
    assert (absent.fund, absent.name) == ("みほん党", "ためし党")
    assert "みほん党の政治資金団体です" in confirm_html._see_unlisted(absent, "", sample=True)
    party = find_absences(load_figures(), load_all(), sources, load_grants(), views())
    text = confirm_html._see_unlisted(party[*OTHERS, Form.INCOME], "", sample=True)
    assert "政治資金団体" not in text


# リンクの行き先


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/a.pdf",
        "https://www.soumu.go.jp.evil.example/a.pdf",
        "https://www.soumu.go.jp@evil.example/a.pdf",
        "http://www.soumu.go.jp/a.pdf",
        "javascript:alert(1)",
        "https://www.soumu.go.jp/a b.pdf",
        "https://www.soumu.go.jp",
        "",
    ],
)
def test_a_link_to_another_site_cannot_be_pressed(
    sample: Path, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.chdir(sample)
    assert "href" not in confirm_html.open_link(url, 2, "総務省の PDF")
    assert "総務省のサイトではない" in confirm_html.open_link(url, 2, "総務省の PDF")
    manifest = json.loads(MANIFEST_FILE.read_text("utf-8"))
    for record in manifest.values():
        record["url"] = url
    MANIFEST_FILE.write_text(json.dumps(manifest), encoding="utf-8")
    with Server(0) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        browser = Browser(server.server_port)
        grants = next(s for s in Work().now().sheets if s.grant)
        for place in (summary(), path(Form.BUSINESS), f"/page/{grants.address}"):
            text = browser.get(place).text
            assert "行き先が総務省のサイトではない" in text
            assert re.findall(r'href="(?!/)[^"]*"', text) == []
        server.shutdown()
        thread.join()


def test_every_real_report_can_be_opened() -> None:
    urls = confirm.pdf_urls().values()
    assert len(urls) == 504
    assert all("href" in confirm_html.open_link(url, 1, "x") for url in urls)


# 残り0まで


def left() -> int:
    return sum(f.status is Status.UNCONFIRMED for f in load_figures())


def test_the_count_is_always_the_unconfirmed_numbers_until_none_is_left(browser: Browser) -> None:
    """どの1つを押した後でも、一覧の「残り」が、数字の表の「未確認」の数と同じ。"""
    while following := Work().now().next_left():
        told = re.search(r"残りは ([0-9]+)件・([0-9]+)個", browser.get("/").text)
        assert told
        assert int(told[2]) == left() == sum(s.left for s in Work().now().sheets)
        assert "見終わりました" not in browser.get("/").text
        assert browser.press(f"/page/{following.address}", ALL).code == 303
        assert left() < int(told[2])
    assert left() == 0
    screen = json.loads(SCREEN_FILE.read_text("utf-8"))
    shown = [
        n
        for g in screen["groups"]
        for n in (
            *(g[key] for key in ("income", "carried", "expense", "next", "usesTotal", "rest")),
            *g["uses"],
            *g["sources"],
        )
    ]
    assert len(shown) == 5 * 19
    assert {n["status"] for n in shown} <= {"確認済み", "直した"}
    # 取り消すと、また残りになる
    assert browser.press(path(Form.INCOME), UNDO).code == 303
    assert left() == 1
    assert "残りは 1件・1個" in browser.get("/").text


def test_the_end_is_told_only_without_doubts(browser: Browser) -> None:
    # 作り物にある、合わない数と「不明」を、合う数にする
    fixes = {
        f"/page/{confirm.address('R7', 'みほん党', Form.EXPENSE)}": {"v11": "5000000"},
        summary(): {"v1": "6900000"},
    }
    for s in Work().now().sheets:
        place = f"/page/{s.address}"
        browser.press(place, ALL, fixes.get(place))
    assert "全部見終わりました" in browser.get("/").text
    # 見たあとに、公表額が変わった
    text = GRANTS_FILE.read_text("utf-8")
    new = text.replace("30000000\t10000000\t40000000", "30000000\t10000001\t40000001")
    assert new != text
    GRANTS_FILE.write_text(new, encoding="utf-8")
    text = browser.get("/").text
    assert "残りは 0件・0個" in text
    assert "見終わりました" not in text
    assert "残りは0ですが、「要確認」が" in text


# 本物の数字（画像は作らない）


def test_the_real_numbers_without_a_page_have_32_screens() -> None:
    now = Work().now()
    absent = [s for s in now.sheets if s.absent]
    count = Counter(s.form for s in absent)
    assert count == {Form.EXPENSE: 4, Form.BUSINESS: 13, Form.INCOME: 15}
    assert sum(len(s.figures) for s in absent) == 96
    assert all(s.confirmable for s in absent)
    assert len({s.address for s in now.sheets}) == len(now.sheets)
    assert sum(s.left for s in now.sheets) == left()
    # 事業収入は、総括表のすぐ次のページがその4以降
    business = [s.absent.looks for s in absent if s.absent and s.form is Form.BUSINESS]
    assert all(len(looks) == 1 and (looks[0].form or 0) >= 4 for looks in business)
    income = [s.absent for s in absent if s.absent and s.form is Form.INCOME]
    assert sum(len(a.looks) for a in income if a.has_pages) == 19
    assert [len(a.looks) for a in income if not a.has_pages] == [2] * 4
    assert make_sheets(load_figures()) == now.sheets[:112]
