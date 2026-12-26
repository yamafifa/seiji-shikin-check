"""会社・団体の寄附の名前と金額を確かめる画面。作り物の置き場で、本物のサーバーを立てて試す。"""

import io
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from PIL import Image

from fakes import Answer, Browser
from seiji_shikin import confirm_donations, donations, sorting
from seiji_shikin.collect import LOCAL, MANIFEST_FILE
from seiji_shikin.confirm_donations import (
    Board,
    NameSheet,
    PairSheet,
    Sheet,
    SumSheet,
    make_board,
    parse_name,
)
from seiji_shikin.confirm_server import Server, check_donation_pictures
from seiji_shikin.donation_reviews import (
    NAMES_FILE,
    NOT_ORGANIZATION,
    PAIRS_FILE,
    SUMS_FILE,
    PairReview,
    Verdict,
    load_donation_reviews,
    save_pairs,
)
from seiji_shikin.donations import (
    DONATIONS_FILE,
    SCREEN_FILE,
    SUMMARY_ITEM,
    donation_bytes,
    make_from_files,
    pair_basis,
)
from seiji_shikin.donors import TOTALS_FILE
from seiji_shikin.fetch import one_writer
from seiji_shikin.figures import FIGURES_FILE, load_figures
from seiji_shikin.pages import LayoutError
from seiji_shikin.reviews import REVIEWS_FILE
from seiji_shikin.screen import SCREEN_FILE as OLD_SCREEN
from seiji_shikin.sorting import DONORS_FILE, Donor, NotConfirmedError

RECORDS = NAMES_FILE, PAIRS_FILE, SUMS_FILE
FILES = *RECORDS, SCREEN_FILE
OLD = REVIEWS_FILE, FIGURES_FILE, OLD_SCREEN
FIRST, MADE, TRADE = "みほん第一株式会社", "株式会社見本製作所", "みほん商事株式会社"
TRADE_TWO, LEAGUE = "みほん商亊株式会社", "見本連盟"


def contents(files: tuple[Path, ...] = FILES) -> list[bytes | None]:
    return [p.read_bytes() if p.exists() else None for p in files]


def board() -> Board:
    return make_board(load_donation_reviews())


def names(page: int) -> str:
    found = (s for s in board().sheets if isinstance(s, NameSheet) and s.page == page)
    return at(next(found))


def only(kind: type[Sheet]) -> str:
    (sheet,) = (s for s in board().sheets if isinstance(s, kind))
    return at(sheet)


def at(sheet: Sheet) -> str:
    return f"/donations/{sheet.address}"


def companies() -> dict[str | None, dict[str, Any]]:
    (main,) = (x for x in json.loads(SCREEN_FILE.read_bytes())["orgs"] if x["pages"])
    return {c["name"]: c for c in main["companies"]}


def org() -> dict[str, Any]:
    found: dict[str, Any] = next(
        x for x in json.loads(SCREEN_FILE.read_bytes())["orgs"] if x["pages"]
    )
    return found


def whole() -> int:
    data = org()
    return sum(g["amount"] for c in data["companies"] for g in c["gifts"]) + sum(
        x["amount"] for x in data["others"]
    )


def see_everything(browser: Browser) -> None:
    for page in (7, 8, 9):
        browser.press(names(page), "all")


# 守り


def test_the_new_pages_have_the_same_guards(browser: Browser) -> None:
    before = contents()
    paths = ["/donations", names(7), f"{names(7)}/image", only(PairSheet), only(SumSheet)]
    for path in paths:
        answer = browser.get(path)
        assert answer.code == 200
        assert answer.headers["Cache-Control"] == "no-store"
        assert "script-src" not in answer.headers["Content-Security-Policy"]
        assert browser.get(path, Host="evil.example").code == 403
        assert browser.get(path, Sec_Fetch_Site="cross-site").code == 403
    for path, what in ((names(7), "all"), (only(PairSheet), "different"), (only(SumSheet), "all")):
        fields = browser.fields(path) | {"do": what}
        for headers in ({"Origin": "http://evil.example"}, {"Content-Type": "text/plain"}):
            assert browser.post(path, fields, headers).code in (403, 415)
        assert browser.post(path, fields | {"token": "x"}).code == 403
        assert browser.post(path, fields | {"stamp": "x"}).code == 409
        assert browser.post(path, fields | {"do": "x"}).code in (400, 422)
        assert browser.post(path, fields | {"x": "1"}).code in (400, 409)
        assert browser.get(f"{path}?{urlencode(fields)}").code == 200  # 見るだけ
    assert contents() == before


@pytest.mark.parametrize(
    "path",
    [
        "*",
        "?a",
        "/donations/",
        "/donations/1",
        "/donations/x/image",
        "/donationsx",
        "/donations/../data",
    ],
)
def test_only_listed_places_can_be_opened(browser: Browser, path: str) -> None:
    assert browser.get(path).code == 404
    assert browser.get(f"{only(SumSheet)}/image").code == 404
    assert browser.get(f"{names(7)}/image/x").code == 404


def test_a_changed_list_stops_until_restarted(browser: Browser) -> None:
    path = names(7)
    fields = browser.fields(path) | {"do": "all"}
    MANIFEST_FILE.write_bytes(MANIFEST_FILE.read_bytes() + b"\n")
    before = contents()
    assert browser.get("/donations").code == browser.post(path, fields).code == 409
    assert contents() == before


# 画像


def test_the_representative_is_hidden_or_only_the_link_is_shown(
    browser: Browser, sample: Path
) -> None:
    text = browser.get(names(7)).text
    assert "塗りつぶしています" in text
    assert f'src="{names(7)}/image"' in text
    answer = browser.get(f"{names(7)}/image")
    assert answer.headers["Content-Type"] == "image/png"
    image = Image.open(io.BytesIO(answer.body))
    width, height = image.size
    column = image.crop((round(width * 0.79), 0, round(width * 0.89), height))
    assert column.getextrema() == (0, 0)  # 代表者の欄は、上から下まで真っ黒
    assert image.getextrema() == (0, 255)
    unknown = browser.get(names(9)).text  # 代表者の欄が、知らない所にある様式
    assert "<img" not in unknown
    assert "https://mihon.invalid/0.pdf#page=9" in unknown
    assert "総務省の PDF で全部見た" in unknown
    assert browser.get(f"{names(9)}/image").code == 404
    assert not [p for p in sample.rglob("*.png")]


def test_the_left_part_is_used_when_the_column_cannot_be_painted(
    monkeypatch: pytest.MonkeyPatch, sample: Path
) -> None:
    def refuse(*_: object) -> None:
        raise LayoutError("知らない形")

    asked = []

    def left(places: list[tuple[str, int]]) -> dict[tuple[str, int], object]:
        asked.extend(places)
        return {place: LayoutError("止めた") for place in places}

    monkeypatch.chdir(sample)
    monkeypatch.setattr(confirm_donations, "render_donation_page", refuse)
    monkeypatch.setattr(confirm_donations, "render_left", left)
    with pytest.raises(LayoutError, match="止めた"):
        confirm_donations.donation_picture("R7/a.pdf", 3)
    assert asked == [("R7/a.pdf", 3)]


def test_a_page_with_only_the_left_part_says_so(
    monkeypatch: pytest.MonkeyPatch, browser: Browser
) -> None:
    small = Image.new("L", (30, 20), 7)
    monkeypatch.setattr(confirm_donations, "render_left", lambda places: {places[0]: small})
    text = browser.get(names(9)).text
    assert "名前・金額・日付の欄だけを写しています" in text
    assert "塗りつぶしています" not in text
    image = Image.open(io.BytesIO(browser.get(f"{names(9)}/image").body))
    assert (image.size, image.getextrema()) == ((30, 20), (7, 7))


def test_counting_pictures_shows_no_names(
    monkeypatch: pytest.MonkeyPatch, sample: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(sample)
    assert check_donation_pictures() == 0
    told = capsys.readouterr().out
    assert "塗りつぶしたページ\t2 ページ" in told
    assert re.search(r"の 9 ページ：出せない", told)
    assert re.search(r"画像を出せない：.*\t1 ページ", told)
    for name in (FIRST, MADE, TRADE, LEAGUE, "みほん協同組合"):
        assert name not in told


def test_a_page_of_persons_is_never_opened(
    monkeypatch: pytest.MonkeyPatch, sample: Path, request: pytest.FixtureRequest
) -> None:
    sorting._readable.cache_clear()
    request.addfinalizer(sorting._readable.cache_clear)  # 変えた区分を、次の試しに残さない
    monkeypatch.chdir(sample)
    pdf = next(s.pdf for s in board().sheets if isinstance(s, NameSheet))
    confirm_donations.require_company(pdf, 7)
    for page in (2, 6, 10):  # 総括表、個人の寄附、支出の表
        with pytest.raises(NotConfirmedError):
            confirm_donations.require_company(pdf, page)
    text = DONORS_FILE.read_text("utf-8")
    assert text.count(f'"7": "{Donor.COMPANY}"') == 1
    DONORS_FILE.write_text(
        text.replace(f'"7": "{Donor.COMPANY}"', f'"7": "{Donor.POLITICAL}"'), "utf-8"
    )
    sorting._readable.cache_clear()
    with pytest.raises(NotConfirmedError):  # 塗れる様式でも、会社・団体のほかは開かない
        confirm_donations.require_company(pdf, 7)


# 名前


def test_seeing_a_page_confirms_only_its_names(browser: Browser) -> None:
    old = contents(OLD)
    text = browser.get(names(7)).text
    assert "見本太郎" not in text
    assert "確かめ中" not in text  # 番号も出さない
    assert text.count("下の「〃」1件（1,000,000円）も同じ名前") == 1
    answer = browser.press(names(7), "all")
    assert "note=rest" in answer.headers["Location"]  # 伏せた名前が、まだ残る
    states = {name: c["status"] for name, c in companies().items()}
    assert states[MADE] == states[TRADE] == "確認済み"
    assert states[FIRST] == states[None] == states[LEAGUE] == "未確認"  # 8ページにもある
    browser.press(names(8), "all")
    assert companies()[FIRST]["status"] == "確認済み"
    assert org()["sum"] == "未確認"
    assert {g["status"] for c in org()["companies"] for g in c["gifts"]} == {"未確認"}
    assert contents(OLD) == old


def test_a_name_can_be_fixed_and_put_back(browser: Browser) -> None:
    before, total = SCREEN_FILE.read_bytes(), whole()
    answer = browser.press(names(8), "changed", {"n3": "みほん協同組合"})
    assert answer.code == 303
    found = companies()
    assert LEAGUE not in found
    assert sum(g["amount"] for g in found["みほん協同組合"]["gifts"]) == 3_500_000
    assert list(found)[1] == "みほん協同組合"  # 順位が上がる
    assert whole() == total
    assert LEAGUE not in NAMES_FILE.read_text("utf-8")  # 個人の名前が混じった読みを、写さない
    page = browser.get(names(8)).text
    assert f"前の読み {LEAGUE}" in page
    assert "直した" in page
    path = names(8)
    assert browser.post(path, browser.fields(path) | {"item": "3"}).code == 303
    assert SCREEN_FILE.read_bytes() == before
    assert not load_donation_reviews().names


def test_a_page_can_be_put_back_at_once(browser: Browser) -> None:
    before = SCREEN_FILE.read_bytes()
    browser.press(names(7), "all", {"n4": "株式会社みほん製作所"})
    assert SCREEN_FILE.read_bytes() != before
    browser.press(names(7), "undo")
    assert SCREEN_FILE.read_bytes() == before


def test_undoing_one_name_keeps_what_was_typed_elsewhere(browser: Browser) -> None:
    browser.press(names(7), "all")
    path = names(7)
    typed = browser.fields(path) | {"n4": "株式会社みほん製作所", "item": "5"}
    answer = browser.post(path, typed)
    assert answer.code == 200
    assert "まだ保存していません" in answer.text
    assert "株式会社みほん製作所" in answer.text
    assert "株式会社みほん製作所" not in NAMES_FILE.read_text("utf-8")


def test_writing_the_name_another_way_is_the_same_name(browser: Browser) -> None:
    browser.press(names(7), "all", {"n4": " （株） 見本製作所"})
    assert companies()[MADE]["status"] == "確認済み"


def test_a_hidden_name_needs_a_name_or_a_mark(browser: Browser) -> None:
    path = names(7)
    typed = browser.press(path, "changed", {"n6": "見本商店"})
    assert typed.code == 422
    assert "団体の名前だと確かめた" in typed.text
    assert 'value="見本商店"' in typed.text  # 打ち直さなくてよい
    assert not NAMES_FILE.exists()
    both = browser.press(path, "changed", {"n6": "見本商店", "h6": "on"})
    assert both.code == 422
    assert not NAMES_FILE.exists()
    assert browser.press(path, "changed", {"n6": "見本商店", "o6": "on"}).code == 303
    assert companies()["見本商店"]["status"] == "直した"
    # もう一度「全部見た」を押すとき、印は要らない
    assert browser.press(names(7), "all").code == 303


def test_a_person_is_seen_but_never_written(browser: Browser) -> None:
    assert browser.press(names(7), "all", {"h6": "on"}).code == 303
    assert companies()[None]["status"] == "確認済み"
    (record,) = (r for r in load_donation_reviews().names.values() if r.line == 6)
    assert record.name == NOT_ORGANIZATION
    assert "団体ではない" not in SCREEN_FILE.read_text("utf-8")
    assert "団体の名前ではない）" in browser.get(names(7)).text
    assert browser.press(names(7), "all").code == 303  # そのままもう一度押せる
    assert companies()[None]["status"] == "確認済み"


def test_the_mark_for_a_person_is_refused_on_a_shown_name(browser: Browser) -> None:
    before = contents()
    assert browser.press(names(7), "all", {"h4": "on"}).code == 422
    assert browser.press(names(7), "all", {"h4": "on", "n4": ""}).code == 422
    assert contents() == before


@pytest.mark.parametrize(
    "text",
    [
        "",
        "  ",
        "見本太郎",
        "株式会社みほん代表取締役見本太郎",
        "（読めない）",
        "（確かめ中1）",
        "〃",
        "株式会社\u200bみほん",
        "株式会社" + "あ" * 100,
    ],
)
def test_what_is_not_the_name_of_an_organization_is_refused(browser: Browser, text: str) -> None:
    before = contents()
    answer = browser.press(names(7), "all", {"n4": text})
    assert answer.code == 422
    assert "aria-invalid" in answer.text
    assert contents() == before


def test_marks_in_a_name_are_shown_as_letters(browser: Browser) -> None:
    name = '<b>"&組合'
    assert browser.press(names(7), "changed", {"n4": name}).code == 303
    text = browser.get(names(7)).text + browser.get("/donations").text
    assert "<b>" not in text
    assert "&lt;b&gt;&quot;&amp;組合" in text


def test_only_a_person_can_allow_a_name_without_the_words() -> None:
    with pytest.raises(ValueError):
        parse_name("見本商店", organization=False)
    assert parse_name("見本 商店", organization=True) == "見本商店"
    for text in ("", "団体ではない", "・、"):
        with pytest.raises(ValueError):
            parse_name(text, organization=True)


def test_an_old_window_cannot_overwrite(browser: Browser) -> None:
    path = names(8)
    old = browser.fields(path)
    browser.press(path, "changed", {"n3": "みほん協同組合"})
    before = contents()
    answer = browser.post(path, old | {"do": "all"})
    assert answer.code == 409
    assert "みほん協同組合" in answer.text
    assert contents() == before


def test_a_failed_write_changes_nothing(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    before = contents()

    def fail(*_: object) -> None:
        raise OSError("/secret/path")

    monkeypatch.setattr(confirm_donations, "save_names", fail)
    answer = browser.press(names(7), "changed", {"n4": "見本連合会"})
    assert answer.code == 500
    assert "保存していません" in answer.text
    assert "見本連合会" in answer.text
    assert "secret" not in answer.text
    assert contents() == before


def test_a_half_write_is_told_and_can_be_made_whole(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise OSError

    monkeypatch.setattr(confirm_donations, "write_whole", fail)
    answer = browser.press(names(7), "changed", {"n4": "見本連合会"})
    assert answer.code == 500
    assert "donations build" in answer.text
    assert NAMES_FILE.exists()
    assert "見本連合会" in donation_bytes(make_from_files()).decode()


# 取り消しと、出し直し


def ticked(text: str, name: str) -> bool:
    (tag,) = re.findall(rf'<input type="checkbox" name="{name}"[^>]*>', text)
    return " checked" in tag


def test_an_undone_mark_is_not_left_on_the_page(browser: Browser) -> None:
    """ほかの行に打った名前を残して出し直しても、取り消した印は付いていない。"""
    path = names(7)
    browser.press(path, "all", {"h6": "on"})
    answer = browser.post(path, browser.fields(path) | {"n4": "みほん協同組合", "item": "6"})
    assert answer.code == 200
    assert "まだ保存していません" in answer.text
    assert 'value="みほん協同組合"' in answer.text
    assert not ticked(answer.text, "h6")
    assert not [r for r in load_donation_reviews().names.values() if r.line == 6]
    # 全部の取り消しでも同じ
    browser.press(path, "all", {"h6": "on"})
    assert browser.press(path, "undo").code == 303
    assert not ticked(browser.get(path).text, "h6")


def test_marks_not_saved_yet_are_kept_and_told(browser: Browser) -> None:
    path = names(7)
    browser.press(path, "changed", {"n5": "みほん協同組合"})
    answer = browser.post(path, browser.fields(path) | {"h6": "on", "item": "5"})
    assert answer.code == 200
    assert "まだ保存していません" in answer.text
    assert ticked(answer.text, "h6")
    # 記録のある印を外した所も、付け直さない
    browser.press(path, "all", {"h6": "on"})
    fields = browser.fields(path) | {"n6": "みほん協会", "item": "5"}
    del fields["h6"]
    answer = browser.post(path, fields)
    assert answer.code == 200
    assert not ticked(answer.text, "h6")
    assert 'value="みほん協会"' in answer.text


def test_a_name_typed_in_a_row_that_leaves_the_page_is_told(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """取り消すと、直した先の会社が上位から外れ、その行も見る所から外れる。"""
    monkeypatch.setattr(donations, "TOP", 2)
    path = names(8)
    assert "n3" not in browser.fields(path)
    browser.press(path, "changed", {"n1": LEAGUE})
    answer = browser.post(path, browser.fields(path) | {"n3": "見本連合会", "item": "1"})
    assert answer.code == 200
    assert "3行目は見る所から外れた" in answer.text
    assert "まだ保存していません" not in answer.text
    assert "見本連合会" not in answer.text


def busy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(confirm_donations, "one_writer", lambda local: one_writer(local, wait=0.1))


def test_a_failed_undo_keeps_what_was_typed(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = names(7)
    browser.press(path, "all")
    before = contents()
    busy(monkeypatch)
    fields = browser.fields(path) | {"n4": "みほん協同組合", "h6": "on", "item": "5"}
    with one_writer(LOCAL):
        answer = browser.post(path, fields)
    assert answer.code == 500
    assert "取り消していません" in answer.text
    assert 'value="みほん協同組合"' in answer.text
    assert ticked(answer.text, "h6")
    assert contents() == before


def test_an_old_window_is_refused_before_waiting(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """待ってから断ると、古い値と新しい指紋の組で出し直し、別の窓の直しが消える。"""
    path = names(7)
    old = browser.fields(path)
    browser.press(path, "changed", {"n5": "みほん協同組合"})
    busy(monkeypatch)
    with one_writer(LOCAL):
        answer = browser.post(path, old | {"do": "all"})
    assert answer.code == 409
    assert 'value="みほん協同組合"' in answer.text


@pytest.mark.parametrize("what", ["all", "undo"])
def test_a_failure_after_saving_does_not_say_it_was_not_saved(
    browser: Browser, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    path = only(SumSheet)
    if what == "undo":
        browser.press(path, "all")
    fields = browser.fields(path) | {"do": what}
    before = contents()
    real = confirm_donations.DonationWork.now
    calls = []

    def now(work: confirm_donations.DonationWork) -> Board:
        calls.append(1)
        if len(calls) > 1:  # 保存の後の、読み直し
            raise OSError
        return real(work)

    monkeypatch.setattr(confirm_donations.DonationWork, "now", now)
    answer = browser.post(path, fields)
    assert answer.code == 500
    assert "していません" not in answer.text
    assert contents() != before


# 似た名前の組


def test_a_pair_waits_until_both_names_are_seen(browser: Browser) -> None:
    path = only(PairSheet)
    text = browser.get(path).text
    assert "先に" in text
    assert 'value="different"' not in text
    for what in ("different", "first"):
        assert browser.press(path, what).code == 409
    assert not PAIRS_FILE.exists()
    see_everything(browser)
    assert 'value="different"' in browser.get(path).text


@pytest.mark.parametrize("what", ["first", "second"])
def test_the_same_company_is_joined_and_put_back(browser: Browser, what: str) -> None:
    see_everything(browser)
    before, total = SCREEN_FILE.read_bytes(), whole()
    path = only(PairSheet)
    assert browser.press(path, what).code == 303
    first, second = sorted((TRADE, TRADE_TWO))
    keep, other = (first, second) if what == "first" else (second, first)
    found = companies()
    assert other not in found
    assert found[keep]["names"] == [other]
    assert sum(g["amount"] for g in found[keep]["gifts"]) == 4_000_000
    assert found[keep]["status"] == "確認済み"
    assert list(found).index(keep) == 1
    assert whole() == total
    assert "同じ会社" in browser.get(path).text
    assert browser.press(path, "undo").code == 303
    assert SCREEN_FILE.read_bytes() == before


def test_a_different_company_stays_apart(browser: Browser) -> None:
    see_everything(browser)
    path = only(PairSheet)
    assert browser.press(path, "different").code == 303
    found = companies()
    assert found[TRADE]["similar"] == found[TRADE_TWO]["similar"] == []
    assert "別の会社" in browser.get(path).text


def test_a_pair_whose_name_was_fixed_is_told_and_can_be_removed(browser: Browser) -> None:
    see_everything(browser)
    path = only(PairSheet)
    browser.press(path, "different")
    browser.press(names(8), "changed", {"n1": TRADE})  # 読み違いだった
    assert "未確認に戻した" in browser.get("/donations").text
    assert "そろっていません" in browser.get(path).text
    assert browser.press(path, "undo").code == 303
    assert "未確認に戻した" not in browser.get("/donations").text
    assert browser.get(path).code == 404


THIRD, FOURTH, OTHER = "みほん商時株式会社", "みほん商特株式会社", "ほん商事株式会社"


def pair_of(*pair: str) -> str:
    found = (s for s in board().sheets if isinstance(s, PairSheet))
    return at(next(s for s in found if (s.first, s.second) == tuple(sorted(pair))))


def rename(old: str, new: str) -> None:
    text = DONATIONS_FILE.read_text("utf-8")
    assert old in text
    DONATIONS_FILE.write_text(text.replace(old, new), "utf-8")


@pytest.mark.parametrize("second", ["first", "second"])
@pytest.mark.parametrize("first", ["first", "second"])
def test_the_name_on_the_button_is_the_name_that_stays(
    browser: Browser, first: str, second: str
) -> None:
    """1字違いが3つつながるとき。1つ目と3つ目は、2字違う。"""
    rename(MADE, OTHER)
    see_everything(browser)
    total = whole()
    path = pair_of(TRADE_TWO, TRADE)
    assert browser.press(path, first).code == 303
    kept = {"first": TRADE_TWO, "second": TRADE}[first]
    (asked,) = (s for s in board().sheets if isinstance(s, PairSheet) and s.left)
    assert {asked.first, asked.second} == {OTHER, kept}  # もうまとめた名前では聞かない
    text = browser.get(at(asked)).text
    assert "もうまとめた" in text
    assert "合計 4,000,000円" in text
    wanted = {"first": asked.first, "second": asked.second}[second]
    assert f'value="{second}">同じ会社（「{wanted}」の名前で出す）' in text
    assert browser.press(at(asked), second).code == 303
    names = {OTHER, TRADE, TRADE_TWO}
    assert companies()[wanted]["names"] == sorted(names - {wanted})
    assert not (names - {wanted}) & companies().keys()
    assert whole() == total
    # どちらの組の画面も、いま出ている名前を言い、決めた組には選ぶボタンが無い
    for decided in (path, at(asked)):
        text = browser.get(decided).text
        assert f"（「{wanted}」の名前で出しています）" in text
        assert "の名前で出す）" not in text
        before = contents()
        for what in ("first", "second", "different"):
            assert browser.press(decided, what).code == 409
        assert contents() == before
    # 1つ目を取り消しても、2つ目はそのまま
    assert browser.press(path, "undo").code == 303
    assert companies()[wanted]["names"] == sorted({asked.first, asked.second} - {wanted})
    assert "要確認" not in browser.get("/donations").text


def test_an_old_record_of_a_joined_name_can_only_be_removed(browser: Browser) -> None:
    see_everything(browser)
    path = only(PairSheet)
    browser.press(path, "different")
    text = PAIRS_FILE.read_text("utf-8")
    PAIRS_FILE.write_text(text.rsplit("\t", 1)[0] + "\t古い指紋\n", "utf-8")
    assert pair_of(TRADE, TRADE_TWO) == path
    assert 'value="different"' in browser.get(path).text  # 今の指紋で決め直せる
    rename(MADE, OTHER)
    see_everything(browser)
    new = next(s for s in board().sheets if isinstance(s, PairSheet) and OTHER in s.key)
    assert browser.press(at(new), "first").code == 303  # 「みほん商事」が、ほかの名前になる
    text = browser.get(path).text
    assert "記録を取り消してください" in text
    assert 'value="different"' not in text
    assert browser.press(path, "different").code == 409
    assert browser.press(path, "undo").code == 303
    assert "要確認" not in browser.get("/donations").text


def test_joining_to_records_that_disagree_is_refused(browser: Browser) -> None:
    """手で書いた、残す名前が2つになる記録があるとき。"""
    rename(MADE, THIRD)
    rename(LEAGUE, FOURTH)
    see_everything(browser)
    now = board()
    (view,) = (v for v in now.views if v.gifts)
    records = []
    for first, second, keep in ((TRADE_TWO, TRADE, TRADE_TWO), (TRADE, THIRD, THIRD)):
        basis = pair_basis(view.gifts, now.reads, (first, second))
        records.append(PairReview(*view.key, first, second, Verdict.SAME, keep, basis))
    save_pairs(records)
    assert "食い違う" in browser.get("/donations").text
    before = contents()
    answer = browser.press(pair_of(TRADE, FOURTH), "first")
    assert answer.code == 422
    assert "食い違います" in answer.text
    assert contents() == before


# 金額


def test_amounts_are_agreed_with_one_press_and_put_back(browser: Browser) -> None:
    before = SCREEN_FILE.read_bytes()
    path = only(SumSheet)
    assert browser.press(path, "all").code == 303
    data = org()
    assert data["sum"] == "検算済み"
    rows = [*data["others"], *(g for c in data["companies"] for g in c["gifts"])]
    assert {x["status"] for x in rows} == {"検算済み"}
    assert {c["status"] for c in data["companies"]} == {"未確認"}
    assert not NAMES_FILE.exists()
    assert browser.press(path, "undo").code == 303
    assert SCREEN_FILE.read_bytes() == before


def lose_a_digit() -> None:
    text = DONATIONS_FILE.read_text("utf-8")
    assert text.count("\t1500000\t7-9-1") == 1
    DONATIONS_FILE.write_text(text.replace("\t1500000\t7-9-1", "\t読めない\t7-9-1"), "utf-8")


def another_total() -> None:
    text = TOTALS_FILE.read_text("utf-8")
    assert text.count("12000000\t20000000") == 1
    TOTALS_FILE.write_text(text.replace("12000000\t20000000", "11000000\t21000000"), "utf-8")


@pytest.mark.parametrize("change", [lose_a_digit, another_total])
def test_amounts_go_back_and_are_told(browser: Browser, change: Callable[[], None]) -> None:
    path = only(SumSheet)
    browser.press(path, "all")
    old = browser.fields(path)
    change()
    assert "金額を未確認に戻した" in browser.get("/donations").text
    text = browser.get(path).text
    assert "できません" in text
    assert 'value="all"' not in text
    assert make_from_files()["orgs"][0]["sum"] == "未確認"
    assert browser.post(path, old | {"do": "all"}).code == 409
    assert browser.press(path, "all").code == 409  # 今の指紋でも、押せない
    assert browser.press(path, "undo").code == 303
    assert "金額を未確認に戻した" not in browser.get("/donations").text


def test_a_group_whose_pages_are_missing_is_shown(browser: Browser) -> None:
    """総括表に額があるのに、明細のページが無い。だまって、見る所から消さない。"""
    assert "ためし党" not in browser.get("/donations").text  # 0円なら、確かめるものが無い
    text = TOTALS_FILE.read_text("utf-8")
    assert text.count("ためし党\t100000\t0\t0\t100000") == 1
    TOTALS_FILE.write_text(
        text.replace("ためし党\t100000\t0\t0\t100000", "ためし党\t0\t100000\t0\t100000"), "utf-8"
    )
    listed = browser.get("/donations").text
    assert "ためし党" in listed
    assert "にできない団体が 1つあります" in listed


def test_a_group_whose_summary_was_fixed_is_shown_without_pages(browser: Browser) -> None:
    """読んだ額は0円でも、確認の画面で直した総括表の額があれば、だまって消さない。"""
    key = "R7", "ためし党"
    assert key[1] not in browser.get("/donations").text
    lines = FIGURES_FILE.read_text("utf-8").splitlines(keepends=True)
    for i, line in enumerate(lines):
        cells = line.split("\t")
        if (cells[0], cells[1], cells[3]) == (*key, SUMMARY_ITEM):
            cells[4] = "500000"
            lines[i] = "\t".join(cells)
    FIGURES_FILE.write_text("".join(lines), "utf-8")
    assert "ためし党" in browser.get("/donations").text


def test_fixing_the_summary_in_the_other_page_takes_the_mark_away(browser: Browser) -> None:
    browser.press(only(SumSheet), "all")
    listed = browser.get("/").text
    summary = re.search(r'/page/R7-2-[0-9a-f]+(?=">総括表)', listed)
    assert summary
    fields = browser.fields(summary[0])
    field = next(k for k, v in fields.items() if v == "20,000,000")
    browser.press(summary[0], "changed", {field: "20000001"})
    assert "金額を未確認に戻した" in browser.get("/donations").text
    assert make_from_files()["orgs"][0]["sum"] == "未確認"


def test_another_summary_pdf_takes_the_mark_away(browser: Browser) -> None:
    """額が同じでも、総括表の PDF が替わったら、もう一度見る。"""
    browser.press(only(SumSheet), "all")
    assert make_from_files()["orgs"][0]["sum"] == "検算済み"
    key = SUMMARY_ITEM, org()["year"], org()["org"]
    (summary,) = (f for f in load_figures() if (f.item, f.year, f.org) == key)
    lines = FIGURES_FILE.read_text("utf-8").splitlines(keepends=True)
    (at_line,) = (
        i for i, line in enumerate(lines) if all(x in line for x in (*key, summary.sha256))
    )
    new = "0" * len(summary.sha256)
    before = donations._stated({summary.pdf: summary.sha256})[key[1:]]
    # PDF だけが替わり、総括表の額をまだ読み直していない間も、前の額を使わない
    assert not before.moved
    assert donations._stated({summary.pdf: new})[key[1:]].moved
    lines[at_line] = lines[at_line].replace(summary.sha256, new)
    FIGURES_FILE.write_text("".join(lines), "utf-8")
    after = donations._stated({summary.pdf: new})[key[1:]]
    assert not after.moved
    assert after.source != before.source
    assert make_from_files()["orgs"][0]["sum"] == "未確認"
    assert "金額を未確認に戻した" in browser.get("/donations").text


@pytest.mark.parametrize("what", ["all", "undo"])
def test_a_failed_sum_says_what_was_not_done(
    browser: Browser, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    path = only(SumSheet)
    if what == "undo":
        browser.press(path, "all")
    before = contents()
    busy(monkeypatch)
    fields = browser.fields(path) | {"do": what}
    with one_writer(LOCAL):
        answer = browser.post(path, fields)
    assert answer.code == 500
    told = {"all": "保存していません", "undo": "取り消していません"}
    assert [x for x in told.values() if x in answer.text] == [told[what]]
    assert contents() == before


# 終わりまで


def test_the_reading_changed_after_it_was_seen(browser: Browser) -> None:
    browser.press(names(8), "all")
    text = DONATIONS_FILE.read_text("utf-8")
    DONATIONS_FILE.write_text(text.replace(LEAGUE, "見本連合会"), "utf-8")
    assert "名前を確認したあとに" in browser.get("/donations").text
    assert make_from_files()["orgs"][0]["companies"][-2]["status"] == "未確認"
    browser.press(names(8), "all")  # 見直せば、知らせは消える
    assert "名前を確認したあとに" not in browser.get("/donations").text


def test_going_on_until_nothing_is_left(browser: Browser, server: Server) -> None:
    assert '<a href="/donations">' in browser.get("/").text
    seen = 0
    answer: Answer | None = None
    while following := board().next_left():
        told = re.search(r"残りは ([0-9]+)件", browser.get("/donations").text)
        assert told
        assert int(told[1]) == sum(1 for s in board().sheets if s.left)
        assert "全部見終わりました" not in browser.get("/donations").text
        what = "different" if isinstance(following, PairSheet) else "all"
        new = {"h6": "on"} if isinstance(following, NameSheet) and following.page == 7 else {}
        answer = browser.press(at(following), what, new)
        assert answer.code == 303
        seen += 1
        assert seen < 10
    assert seen == 5
    assert answer
    assert "note=last" in answer.headers["Location"]
    assert "全部見終わりました" in browser.get("/donations").text
    assert {c["status"] for c in org()["companies"]} == {"確認済み"}
    assert donation_bytes(make_from_files()) == SCREEN_FILE.read_bytes()
