"""確認の画面。作り物の置き場で、本物のサーバーを立てて試す。"""

import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from html import unescape
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import cv2
import pypdfium2 as pdfium
import pytest
from PIL import Image

from seiji_shikin import confirm, confirm_html, confirm_server, ocr
from seiji_shikin.collect import LOCAL, MANIFEST_FILE
from seiji_shikin.confirm import make_sheets, parse_entry
from seiji_shikin.confirm_server import Server
from seiji_shikin.fetch import one_writer
from seiji_shikin.figures import (
    FIGURES_FILE,
    SEEN,
    Checked,
    Figure,
    Method,
    State,
    Status,
    Value,
    load_figures,
)
from seiji_shikin.ocr import OcrError
from seiji_shikin.pages import LayoutError
from seiji_shikin.reading import Form
from seiji_shikin.readings import make_figures
from seiji_shikin.reviews import REVIEWS_FILE, load_reviews
from seiji_shikin.screen import SCREEN_FILE

FILES = (REVIEWS_FILE, FIGURES_FILE, SCREEN_FILE)
SMALL = Image.new("L", (30, 20), 0)
ALL, CHANGED = "all", "changed"


@dataclass
class Answer:
    code: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode()


@dataclass
class Browser:
    """自分の画面から送る、ふつうのブラウザの代わり。"""

    port: int
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def ask(self, method: str, path: str, body: str | None, headers: dict[str, str]) -> Answer:
        connection = HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            connection.request(method, path, body, headers)
            got = connection.getresponse()
            return Answer(got.status, dict(got.getheaders()), got.read())
        finally:
            connection.close()

    def get(self, path: str, **headers: str) -> Answer:
        named = {k.replace("_", "-"): v for k, v in headers.items()}
        return self.ask("GET", path, None, named)

    def fields(self, path: str) -> dict[str, str]:
        """画面の入力欄と、隠した欄の中身。"""
        text = self.get(path).text
        form = text.split('<form method="post"', 2)[1]
        found = {}
        for tag in re.findall(r"<input[^>]*>", form):
            name, value = (re.search(rf'{x}="([^"]*)"', tag) for x in (" name", " value"))
            assert name
            assert value
            found[name[1]] = unescape(value[1])
        return found

    def post(
        self, path: str, fields: dict[str, str], headers: dict[str, str] | None = None
    ) -> Answer:
        named = {"Origin": self.origin, "Content-Type": "application/x-www-form-urlencoded"}
        return self.ask("POST", path, urlencode(fields), named | (headers or {}))

    def press(self, number: int, what: str, new: dict[str, str] | None = None) -> Answer:
        path = f"/page/{number}"
        return self.post(path, self.fields(path) | (new or {}) | {"do": what})


@pytest.fixture
def server(sample: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    monkeypatch.chdir(sample)
    # 事業収入の画像は読み取りソフトで名前を確かめるので、遅い。その道だけの試しは別にある
    monkeypatch.setattr(confirm, "render_amount_page", lambda *_: SMALL)
    with Server(0) as made:
        thread = threading.Thread(target=made.serve_forever, args=(0.01,))
        thread.start()
        yield made
        made.shutdown()
        thread.join()


@pytest.fixture
def browser(server: Server) -> Browser:
    return Browser(server.server_port)


def contents() -> list[bytes | None]:
    return [p.read_bytes() if p.exists() else None for p in FILES]


def number(form: Form, year: str = "R7", org: str = "みほん党") -> int:
    sheets = make_sheets(load_figures())
    return next(s.number for s in sheets if (s.form, s.year, s.org) == (form, year, org))


def figures(form: Form, year: str = "R7", org: str = "みほん党") -> list[Figure]:
    return [f for f in load_figures() if (f.form, f.year, f.org) == (form, year, org)]


# 守り


def test_only_this_computer_can_connect(server: Server) -> None:
    assert server.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize(
    "host", ["evil.example", "evil.example:5180", "127.0.0.1", "", "0.0.0.0:1"]
)
@pytest.mark.parametrize("path", ["/", "/page/1", "/page/1/image", "/style.css"])
def test_another_host_name_sees_nothing(browser: Browser, host: str, path: str) -> None:
    answer = browser.get(path, Host=host)
    assert answer.code == 403
    assert "みほん党" not in answer.text


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_another_site_cannot_show_the_pages(browser: Browser, site: str) -> None:
    for path in ("/", "/page/1", "/page/1/image"):
        assert browser.get(path, Sec_Fetch_Site=site).code == 403


def test_every_answer_forbids_keeping_and_framing(browser: Browser) -> None:
    for path in ("/", "/page/1", "/page/1/image", "/style.css", "/nothing"):
        headers = browser.get(path).headers
        assert headers["Cache-Control"] == "no-store"
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert "script-src" not in headers["Content-Security-Policy"]


def test_writing_from_elsewhere_is_refused(browser: Browser) -> None:
    before = contents()
    fields = browser.fields("/page/1") | {"do": ALL}
    for headers in (
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
        {"Origin": f"http://localhost:{browser.port}"},  # 開いた番地と違う
        {"Origin": "http://127.0.0.1:5173"},  # グラフの画面
        {"Origin": ""},
        {"Host": "evil.example"},
        {"Sec-Fetch-Site": "same-site"},
        {"Content-Type": "text/plain"},
        {"Content-Length": "99999"},
        {"Content-Length": "x"},
    ):
        assert browser.post("/page/1", fields, headers).code in (400, 403, 411, 413, 415), headers
    named = {"Content-Type": "application/x-www-form-urlencoded"}
    assert browser.ask("POST", "/page/1", urlencode(fields), named).code == 403  # Origin が無い
    for token in ("", "x", fields["token"][:-1], "あ"):
        assert browser.post("/page/1", fields | {"token": token}).code == 403
    without = {k: v for k, v in fields.items() if k != "token"}
    assert browser.post("/page/1", without).code == 403
    assert browser.get("/page/1?" + urlencode(fields)).code == 200  # 見るだけ
    for method in ("PUT", "DELETE", "HEAD", "OPTIONS", "PATCH"):
        assert browser.ask(method, "/page/1", None, {}).code == 501
    assert contents() == before


@pytest.mark.parametrize(
    "path",
    [
        "/page/0",
        "/page/999",
        "/page/-1",
        "/page/１",
        "/page/1/image/x",
        "/page/1/../../local/pdf/R7",
        "/../data/figures.tsv",
        "/%2e%2e/data/figures.tsv",
        "/local/pdf/R7/%E3%81%BF%E3%81%BB%E3%82%93%E5%85%9A/%E5%8F%8E%E6%94%AF%E5%A0%B1%E5%91%8A%E6%9B%B8_01-01.pdf",
        "/page/R7/image",
        "//evil.example/page/1",
        "/?show=x",
    ],
)
def test_only_listed_pages_can_be_opened(browser: Browser, path: str) -> None:
    try:
        answer = browser.get(path)
    except UnicodeEncodeError:
        return
    if path.startswith("//"):  # 先頭の名前は番地として捨てられ、一覧にあるページだけが出る
        assert answer.code in (200, 404)
        return
    assert answer.code == 404
    assert b"PDF" not in answer.body
    assert "収入総額" not in answer.text


def test_a_silent_connection_does_not_stop_the_others(browser: Browser) -> None:
    with socket.create_connection(("127.0.0.1", browser.port)):
        start = time.monotonic()
        assert browser.get("/").code == 200
        assert time.monotonic() - start < 5


def test_a_changed_list_stops_everything_until_restarted(browser: Browser) -> None:
    fields = browser.fields("/page/1") | {"do": ALL}
    before = contents()
    MANIFEST_FILE.write_bytes(MANIFEST_FILE.read_bytes() + b"\n")
    for path in ("/", "/page/1", "/page/1/image"):
        answer = browser.get(path)
        assert answer.code == 409
        assert "動かし直して" in answer.text
    assert browser.post("/page/1", fields).code == 409
    assert contents() == before


def raw(browser: Browser, request: str) -> str:
    with socket.create_connection(("127.0.0.1", browser.port), timeout=10) as line:
        line.sendall(request.encode())
        line.shutdown(socket.SHUT_WR)
        return b"".join(iter(lambda: line.recv(65536), b"")).decode()


def test_odd_requests_are_refused_without_repeating_them(
    browser: Browser, capfd: pytest.CaptureFixture[str]
) -> None:
    host = f"Host: 127.0.0.1:{browser.port}\r\n"
    for request, code in (
        (f"GET / HTTP/1.1\r\n{host}{host}\r\n", " 400 "),
        ("GET / HTTP/1.1\r\n\r\n", " 400 "),
        (f"YAMADA / HTTP/1.1\r\n{host}\r\n", " 501 "),
        (f"GET /YAMADA HTTP/1.1\r\n{host}\r\n", " 404 "),
        (f"GET http://[YAMADA]/ HTTP/1.1\r\n{host}\r\n", " 404 "),
        ("GET /YAMADA\r\n", ""),
    ):
        answer = raw(browser, request)
        assert code in answer.split("\r\n")[0]
        assert "YAMADA" not in answer
        assert "みほん党" not in answer
    assert capfd.readouterr().err == ""


# 一覧


def test_the_list_shows_what_is_left_and_can_be_narrowed(browser: Browser) -> None:
    text = browser.get("/").text
    assert "見本：" in text
    summary = "令和7年分", "みほん党", "支出の表", "17個", "数字の食い違い"
    rows = [re.findall(r"<td[^>]*>(.*?)</td>", row) for row in text.split("<tr>")]
    assert summary in [tuple(re.sub("<[^>]*>", "", cell) for cell in row) for row in rows]
    assert text.count("<tr>") - 1 == len(make_sheets(load_figures())) == 7
    assert "残りは 7ページ" in text
    browser.press(number(Form.BUSINESS), ALL)
    assert "済み" in browser.get("/").text
    assert browser.get("/?show=left").text.count("<tr>") - 1 == 6
    doubt = browser.get("/?show=doubt").text
    assert doubt.count("<tr>") - 1 == 2
    assert "足し算が合う" not in doubt


def test_grants_are_never_opened_here(browser: Browser) -> None:
    assert all(s.form is not Form.INCOME for s in make_sheets(load_figures()))
    assert "この画面にはまだ出ません" in browser.get("/").text


# 画像


def test_the_page_is_shown_from_memory_only(browser: Browser, sample: Path) -> None:
    def files() -> set[Path]:
        return {p for p in sample.rglob("*") if p.name != ".write.lock"}

    before = files()
    text = browser.get(f"/page/{number(Form.SUMMARY)}").text
    assert "金額の欄だけを" not in text
    assert files() == before
    for name in ("z1", "z2", "z3"):  # 画像の大きさ
        assert f'id="{name}"' in text
    answer = browser.get(f"/page/{number(Form.SUMMARY)}/image")
    assert (answer.code, answer.headers["Content-Type"]) == (200, "image/png")
    assert answer.body.startswith(b"\x89PNG")
    assert files() == before


def refuse(error: Exception) -> Callable[..., Image.Image]:
    def render(*_: object) -> Image.Image:
        raise error

    return render


def test_a_refused_page_falls_back_and_then_shows_only_the_link(
    browser: Browser, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = number(Form.EXPENSE, "R6")
    assert browser.get(f"/page/{refused}/image").code == 200
    assert "金額の欄だけを" in browser.get(f"/page/{refused}").text
    for error in (LayoutError("x"), OcrError("x"), OSError("x")):
        monkeypatch.setattr(confirm, "render_amount_page", refuse(error))
        server.work.pictures._kept.clear()
        assert browser.get(f"/page/{refused}/image").code == 404
        text = browser.get(f"/page/{refused}").text
        assert "画像を出せません" in text
        assert "https://mihon.invalid/2.pdf#page=6" in text
        assert "<img" not in text
        assert 'name="v16"' in text
    assert browser.press(refused, ALL).code == 303  # 画像が無くても、リンクで見て進められる


def test_business_pages_never_use_the_whole_page(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(confirm, "render_table_page", refuse(AssertionError("ページ全体を作った")))
    business = number(Form.BUSINESS)
    assert browser.get(f"/page/{business}/image").code == 200
    assert "「合計」の1つだけ" in browser.get(f"/page/{business}").text


@pytest.mark.parametrize("program", ["raise SystemExit(1)", "pass"])
def test_a_failed_check_of_names_shows_nothing_and_leaves_nothing(
    sample: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, program: str
) -> None:
    """事業収入：読み取りソフトが失敗しても、何も読めなくても、画像は出さず、置き忘れない。"""
    monkeypatch.chdir(sample)
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    seen = tmp_path / "seen"
    write = f"import pathlib, sys; pathlib.Path({str(seen)!r}).touch(); {program}"
    monkeypatch.setattr(ocr, "_COMMAND", [sys.executable, "-c", write])
    sheet = next(s for s in make_sheets(load_figures()) if s.form is Form.BUSINESS)
    shown = confirm.Pictures().get(sheet)
    assert shown.png == b""
    assert shown.text
    assert seen.exists()  # 名前の確かめまでは進んでいる
    assert list(temporary.iterdir()) == []


def test_a_replaced_pdf_is_not_shown_even_if_remembered(browser: Browser) -> None:
    summary = number(Form.SUMMARY)
    assert browser.get(f"/page/{summary}/image").code == 200
    path = LOCAL / "pdf" / figures(Form.SUMMARY)[0].pdf
    path.write_bytes(path.read_bytes() + b"\n")
    assert browser.get(f"/page/{summary}/image").code == 404


def test_the_check_command_only_counts(
    sample: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(sample)
    monkeypatch.setattr(sys, "argv", ["confirm_server", "check"])
    for name in ("stop_cleanly", "stop_running"):
        monkeypatch.setattr(confirm_server, name, lambda: None)
    monkeypatch.setattr(Server, "serve_forever", refuse(AssertionError("サーバーを動かした")))
    before = {p for p in sample.rglob("*") if p.name != ".write.lock"}
    counts = []
    for render in (lambda *_: SMALL, refuse(LayoutError("x"))):
        monkeypatch.setattr(confirm, "render_amount_page", render)
        assert confirm_server.main() == 0
        lines = [line.split("\t") for line in capsys.readouterr().out.splitlines()]
        assert sum("平均" in line[1] for line in lines) == 3
        counts.append({tuple(line) for line in lines if "平均" not in line[1]})
    whole = ("総括表（収入と支出のまとめ）", "ページ全体", "4 ページ")
    names = (("支出の表", "2 ページ"), ("事業収入", "1 ページ"))
    assert counts == [
        {whole, *((name, how, n) for name, n in names)}
        for how in (
            "金額の欄だけ",
            "画像を出せない：人の名前が写るかもしれない形か、金額の欄が分からない形",
        )
    ]
    assert {p for p in sample.rglob("*") if p.name != ".write.lock"} == before


def test_broken_parts_do_not_stop_the_page(
    browser: Browser, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """PDF の部品の失敗でもリンクで進め、知らない失敗でも、中身を出さずに決まった文を返す。"""
    summary = number(Form.SUMMARY)
    for error in (pdfium.PdfiumError("YAMADA"), cv2.error("YAMADA")):
        monkeypatch.setattr(confirm, "render_table_page", refuse(error))
        answer = browser.get(f"/page/{summary}")
        assert answer.code == 200
        assert "PDF を画像にできない" in answer.text
        assert "総務省の PDF で全部見た" in answer.text
    monkeypatch.setattr(confirm, "render_table_page", refuse(KeyError("YAMADA")))
    answer = browser.get(f"/page/{summary}")
    assert answer.code == 500
    assert "YAMADA" not in answer.text
    assert "YAMADA" not in capfd.readouterr().err


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
def test_stopping_the_server_stops_the_reader_too(
    sample: Path, tmp_path: Path, stop: signal.Signals
) -> None:
    temporary, begun, late = tmp_path / "temporary", tmp_path / "begun", tmp_path / "late"
    temporary.mkdir()
    slow = (
        f"import pathlib, time; pathlib.Path({str(begun)!r}).touch(); time.sleep(4);"
        f" pathlib.Path({str(late)!r}).touch()"
    )
    program = (
        "import signal, sys\nfrom seiji_shikin import confirm_server, ocr\n"
        # 検査を裏（&）で動かすと、SIGINT を無視する設定が引き継がれる
        "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
        f"ocr._COMMAND = [sys.executable, '-c', {slow!r}]\n"
        "sys.argv = ['x', '--port', '0']\nsys.exit(confirm_server.main())\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", program],
        cwd=sample,
        env={**os.environ, "TMPDIR": str(temporary)},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdout
    port = re.search(r":([0-9]+)/", process.stdout.readline())
    assert port
    with socket.create_connection(("127.0.0.1", int(port[1]))) as line:
        line.sendall(f"GET /page/3 HTTP/1.1\r\nHost: 127.0.0.1:{port[1]}\r\n\r\n".encode())
        deadline = time.monotonic() + 20
        while not begun.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        process.send_signal(stop)
        _, told = process.communicate(timeout=10)
    assert begun.exists()
    assert "Traceback" not in told
    assert list(temporary.iterdir()) == []
    time.sleep(4)
    assert not late.exists()


# 確認と取り消し


def test_one_page_is_confirmed_at_once_and_can_be_undone(browser: Browser) -> None:
    empty = contents()
    first = number(Form.SUMMARY, "R7", "ためし党")
    answer = browser.press(first, ALL)
    assert answer.code == 303
    assert {f.status for f in figures(Form.SUMMARY, "R7", "ためし党")} == {Status.CONFIRMED}
    # 同じページを出典に借りている数字は、見たことにならない
    others = [f for f in load_figures() if f.key not in load_reviews()]
    assert {f.status for f in others} == {Status.UNCONFIRMED}
    text = browser.get(f"/page/{first}").text
    assert "この確認に入りません" in text
    assert "支出の表の17項目" in text
    assert answer.headers["Location"] != f"/page/{first}?note=saved"

    one = figures(Form.SUMMARY, "R7", "ためし党")[0].item
    fields = browser.fields(f"/page/{first}")
    assert browser.post(f"/page/{first}", fields | {"item": one}).code == 303
    left = [f.item for f in figures(Form.SUMMARY, "R7", "ためし党") if f.status not in SEEN]
    assert left == [one]
    fields = browser.fields(f"/page/{first}")
    assert browser.post(f"/page/{first}", fields | {"do": "undo"}).code == 303
    assert contents()[1:] == empty[1:]
    assert load_reviews() == {}


def test_all_pages_can_be_finished_one_after_another(browser: Browser) -> None:
    path = "/page/1"
    seen = []
    for _ in range(7):
        seen.append(path)
        place = browser.press(int(path.split("/")[2]), ALL).headers["Location"]
        if "mismatch" in place:  # 食い違いがあれば同じページに残り、リンクで進む
            assert place.startswith(f"{path}?")
            answer = browser.get(place)
            assert "このページに、数字の食い違いがあります" in answer.text
            following = re.search(r'href="(/page/[0-9]+)[^"]*">次の未確認', answer.text)
            assert following
            place = following[1]
        path = place.split("?")[0]
    assert len(set(seen)) == 7
    assert "全部見終わりました" in browser.get("/").text


def test_the_rest_can_be_continued_after_a_restart(browser: Browser) -> None:
    browser.press(1, ALL)
    with Server(0) as again:
        now = again.work.now()
        following = now.next_left()
        assert following
        assert following.number == 2


def test_nothing_is_saved_over_a_change_made_meanwhile(browser: Browser) -> None:
    """2つの窓で同じページを開いた場合と、開いている間に読みが変わった場合。"""
    summary = number(Form.SUMMARY)
    path = f"/page/{summary}"
    old = browser.fields(path)
    dues = "v5"
    assert browser.post(path, old | {dues: "50000000", "do": CHANGED}).code == 303
    saved = contents()
    late = browser.post(path, old | {dues: "7", "do": ALL})
    assert late.code == 409
    assert "保存していません" in late.text
    assert 'value="50,000,000"' in late.text  # 今の内容
    assert contents() == saved

    fresh = browser.fields(path)
    for name in ("talk1", "talk2"):
        talk = Path(f"data/readings/{name}.tsv")
        talk.write_text(talk.read_text("utf-8").replace("20000000 30000000", "20000001 30000000"))
    assert browser.post(path, fresh | {"do": ALL}).code == 409
    assert contents() == saved


@pytest.mark.parametrize("first", [ALL, "undo"])
def test_nothing_is_saved_when_only_the_state_changed(browser: Browser, first: str) -> None:
    """数字は同じで、確認の状態だけが変わったときも、古い窓からは保存しない。"""
    path = f"/page/{number(Form.SUMMARY)}"
    if first == "undo":
        browser.press(number(Form.SUMMARY), ALL)
    old = browser.fields(path)
    assert browser.post(path, old | {"do": first}).code == 303
    saved = contents()
    for late in (old | {"do": ALL}, old | {"v5": "7", "do": CHANGED}, old | {"do": "undo"}):
        assert browser.post(path, late).code == 409
    assert contents() == saved


def test_an_unreadable_number_stays_unconfirmed(browser: Browser) -> None:
    talk = Path("data/readings/talk2.tsv")
    talk.write_text(talk.read_text("utf-8").replace("56000000", "57000000", 1), encoding="utf-8")
    summary = number(Form.SUMMARY)
    assert browser.fields(f"/page/{summary}")["v5"] == ""
    assert "読めない" in browser.get(f"/page/{summary}").text
    assert browser.press(summary, ALL).code == 303
    left = [f for f in figures(Form.SUMMARY) if f.status is Status.UNCONFIRMED]
    assert [f.value for f in left] == [State.UNREADABLE]
    # ほかを全部見ても、残っているとはっきり出る
    for n in range(1, 8):
        place = browser.press(n, ALL).headers["Location"]
        assert ("note=rest" in place) == (n == summary)
    text = browser.get(f"/page/{summary}?note=rest").text
    assert "読めない数字が残っています" in text
    assert "見終わりました" not in browser.get("/").text
    assert browser.press(summary, CHANGED, {"v5": "50,000,000"}).code == 303
    assert figures(Form.SUMMARY)[5].status is Status.FIXED


def test_nothing_recorded_is_not_called_saved(browser: Browser) -> None:
    talk = Path("data/readings/talk2.tsv")
    text = talk.read_text("utf-8")
    assert text.count("75000000 75000000") == 1
    talk.write_text(text.replace("75000000 75000000", "75000000 75000001"), encoding="utf-8")
    place = browser.press(number(Form.BUSINESS), ALL).headers["Location"]
    text = browser.get(place).text
    assert "読めない数字が残っています" in text
    assert "保存しました" not in text


def test_saving_waits_for_other_commands(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    browser.press(1, ALL)
    fields = browser.fields("/page/1") | {"v3": "123"}
    before = contents()
    monkeypatch.setattr(confirm, "one_writer", lambda local: one_writer(local, wait=0.1))
    for what in (ALL, "undo"):
        with one_writer(LOCAL):
            answer = browser.post("/page/1", fields | {"do": what})
        assert answer.code == 500
        assert "何も書いていない" in answer.text
        assert "保存していません" in answer.text
        assert 'value="123"' in answer.text  # 打った金額は残る
        assert contents() == before


def test_waiting_does_not_turn_an_old_window_into_a_new_one(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """古い窓の保存が、ほかの命令を待てずに止まっても、別の窓で直した値を次の保存で消さない。"""
    old = browser.fields("/page/1")
    browser.press(1, CHANGED, {"v5": "50000000"})
    saved = contents()
    monkeypatch.setattr(confirm, "one_writer", lambda local: one_writer(local, wait=0.1))
    for what in (ALL, CHANGED, "undo"):
        with one_writer(LOCAL):
            answer = browser.post("/page/1", old | {"do": what})
        assert answer.code == 409
        assert 'value="50,000,000"' in answer.text
    assert contents() == saved


def test_a_finished_undo_is_not_called_unsaved(
    browser: Browser, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser.press(1, ALL)
    fields = browser.fields("/page/1") | {"do": "undo"}
    real, now = server.work.undo, server.work.now

    def undo(*args: Any) -> int:
        count = real(*args)
        monkeypatch.setattr(server.work, "now", once)
        return count

    def once() -> confirm.Now:
        monkeypatch.setattr(server.work, "now", now)
        raise OSError("x")

    monkeypatch.setattr(server.work, "undo", undo)
    answer = browser.post("/page/1", fields)
    assert load_reviews() == {}
    assert "保存していません" not in answer.text


def test_a_page_with_a_mismatch_is_shown_once_more(browser: Browser) -> None:
    """直していなくても、食い違いがあれば、次へ進む前に同じページを見せる。"""
    expense = number(Form.EXPENSE)
    place = browser.press(expense, ALL).headers["Location"]
    assert place.startswith(f"/page/{expense}?note=mismatch")


def test_a_business_page_without_a_picture_still_says_only_the_total(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(confirm, "render_amount_page", refuse(OcrError("x")))
    text = browser.get(f"/page/{number(Form.BUSINESS)}").text
    assert "画像を出せません" in text
    assert "「合計」の1つだけ" in text


def test_a_corrected_page_is_shown_once_more(browser: Browser) -> None:
    """式の無い項目の打ち間違いは、検算では見つからない。直したときは、もう一度見てもらう。"""
    place = browser.press(1, ALL, {"v5": "50000000"}).headers["Location"]
    assert place.startswith("/page/1?")
    text = browser.get(place).text
    assert "直した所を、報告書ともう一度見比べて" in text
    assert "次の未確認のページへ" in text
    assert browser.press(1, ALL).headers["Location"].startswith("/page/2?")


def test_the_last_page_with_a_mismatch_says_it_is_the_last(browser: Browser) -> None:
    for n in (1, 3, 4, 5, 6, 7, 2):
        place = browser.press(n, ALL).headers["Location"]
    text = browser.get(place).text
    assert "数字の食い違いがあります" in text
    assert "これで全部見終わりました" in text
    assert "次の未確認のページへ" not in text


def test_check_does_not_print_what_is_in_the_tables(
    sample: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(sample)
    monkeypatch.setattr(sys, "argv", ["confirm_server", "check"])
    for name in ("stop_cleanly", "stop_running"):
        monkeypatch.setattr(confirm_server, name, lambda: None)
    monkeypatch.setattr(confirm_server, "check_pictures", refuse(ValueError("YAMADA")))
    assert confirm_server.main() == 1
    assert "YAMADA" not in capsys.readouterr().err


def test_undoing_one_number_keeps_what_was_typed_elsewhere(browser: Browser) -> None:
    summary = number(Form.SUMMARY)
    browser.press(summary, ALL)
    path = f"/page/{summary}"
    names = [f.item for f in figures(Form.SUMMARY)]
    typed = {"v5": "50000000", "v3": "やまだ", "item": names[0]}
    answer = browser.post(path, browser.fields(path) | typed)
    assert answer.code == 200
    assert "まだ保存していません" in answer.text
    assert 'value="50000000"' in answer.text
    assert "やまだ" not in answer.text
    assert figures(Form.SUMMARY)[0].status is Status.UNCONFIRMED
    assert figures(Form.SUMMARY)[5].value == 56_000_000
    # 欄で Enter を押したときに働く始めのボタンは、取り消しではない
    form = answer.text.split('<form method="post"')[1]
    first = re.search(r"<button[^>]*>", form)
    assert first
    assert 'value="changed"' in first[0]


def test_the_size_of_the_picture_stays(browser: Browser) -> None:
    place = browser.press(1, ALL, {"zoom": "2"}).headers["Location"]
    assert re.search(r'value="2" id="z2" checked', browser.get(place).text)
    assert browser.press(2, ALL, {"zoom": "9"}).code == 400


def test_the_size_stays_past_a_page_without_a_picture(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(confirm, "render_table_page", refuse(OcrError("x")))
    text = browser.get(f"/page/{number(Form.SUMMARY)}?zoom=3").text
    assert "画像を出せません" in text
    assert re.search(r'type="hidden" form="save" name="zoom" value="3"', text)


def test_an_empty_list_is_not_called_finished(browser: Browser) -> None:
    for name in ("talk1", "talk2"):
        talk = Path(f"data/readings/{name}.tsv")
        talk.write_text(talk.read_text("utf-8").splitlines()[0] + "\n", encoding="utf-8")
    text = browser.get("/").text
    assert "見るページがありません" in text
    assert "見終わりました" not in text


def test_why_borrowed_numbers_are_left_out(sample: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(sample)
    sheet = next(s for s in make_sheets(load_figures()) if s.org == "ためし党")
    assert "総務省の交付先の一覧に無い" in confirm_html._not_included(sheet)
    assert "報告書にそのページが無い" in confirm_html._not_included(sheet)
    unsure = tuple(replace(f, method=Method.UNSURE_BUSINESS) for f in sheet.borrowed)
    assert "あるか分からない" in confirm_html._not_included(replace(sheet, borrowed=unsure))


def test_two_windows_on_different_pages_both_stay(browser: Browser) -> None:
    numbers = [s.number for s in make_sheets(load_figures())]
    ready = {n: browser.fields(f"/page/{n}") | {"do": ALL} for n in numbers}
    with ThreadPoolExecutor(4) as pool:
        codes = pool.map(lambda n: browser.post(f"/page/{n}", ready[n]).code, numbers)
        assert set(codes) == {303}
    assert all(s.left == 0 for s in make_sheets(load_figures()))


# 直す


def test_a_fixed_number_is_added_up_again_and_reaches_the_graph(browser: Browser) -> None:
    expense = number(Form.EXPENSE)
    assert figures(Form.EXPENSE)[11].checked is Checked.MISMATCH
    assert browser.press(expense, CHANGED, {"v11": "5,000,000"}).code == 303
    fixed = figures(Form.EXPENSE)[11]
    assert "前の読み 6,000,000" in browser.get(f"/page/{expense}").text
    assert (fixed.value, fixed.previous) == (5_000_000, (6_000_000,))
    assert (fixed.status, fixed.checked) == (Status.FIXED, Checked.MATCH)
    assert [f.status for f in figures(Form.EXPENSE)].count(Status.UNCONFIRMED) == 16
    # 残りも見た。直した印は消えない
    assert browser.press(expense, ALL).code == 303
    assert [f.status for f in figures(Form.EXPENSE)].count(Status.CONFIRMED) == 16
    assert figures(Form.EXPENSE)[11].status is Status.FIXED
    assert '"status": "直した"' in browser_screen_of("前年からの繰越額", browser)


def browser_screen_of(item: str, browser: Browser) -> str:
    summary = number(Form.SUMMARY)
    index = next(i for i, f in enumerate(figures(Form.SUMMARY)) if f.item == item)
    assert browser.press(summary, CHANGED, {f"v{index}": "300000001"}).code == 303
    text = SCREEN_FILE.read_text("utf-8")
    assert "300000001" in text
    return text


def test_a_number_that_does_not_add_up_is_still_saved(browser: Browser) -> None:
    summary = number(Form.SUMMARY)
    assert browser.press(summary, ALL, {"v3": "1", "v7": "不明", "v11": "空欄"}).code == 303
    found = figures(Form.SUMMARY)
    assert [found[i].value for i in (3, 7, 11)] == [1, State.STATED_UNKNOWN, State.BLANK]
    assert found[3].checked is Checked.MISMATCH
    assert "数字の食い違い" in browser.get(f"/page/{summary}").text


def test_putting_the_reading_back_is_a_plain_confirmation(browser: Browser) -> None:
    summary = number(Form.SUMMARY)
    browser.press(summary, CHANGED, {"v3": "1"})
    browser.press(summary, CHANGED, {"v3": "500000000"})
    assert figures(Form.SUMMARY)[3].status is Status.CONFIRMED


def test_a_wrong_entry_saves_nothing_and_is_not_repeated(browser: Browser) -> None:
    summary = number(Form.SUMMARY)
    before = contents()
    new = {"v3": "やまだ<b>", "v4": "412345001", "v5": ""}
    answer = browser.press(summary, ALL, new)
    assert answer.code == 422
    assert contents() == before
    assert "やまだ" not in answer.text
    assert "保存していない" in answer.text
    assert 'value="412345001"' in answer.text  # 正しく打った所は残る
    assert answer.text.count('aria-invalid="true"') == 2


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("0", 0),
        ("1234", 1234),
        ("1,234", 1234),
        (" 12,345,678 ", 12_345_678),
        ("空欄", State.BLANK),
        ("不明", State.STATED_UNKNOWN),
    ],
)
def test_entries_that_are_read(text: str, value: Value) -> None:
    assert parse_entry(text) == value


@pytest.mark.parametrize(
    "text",
    [
        "-1",
        "１２３",
        "1.5",
        "1,23",
        "12,34,567",
        ",123",
        "0,123",
        "007",
        "1e3",
        "+5",
        "1 234",
        "",
        "読めない",
        "要確認",
        "約3億",
        "1234\n",
        "9" * 16,
        "٣",
    ],
)
def test_entries_that_are_refused(text: str) -> None:
    with pytest.raises(ValueError) as error:
        parse_entry(text)
    assert len(text) < 2 or text not in str(error.value) or text in ("空欄", "不明")


def test_items_must_match_the_page(browser: Browser) -> None:
    before = contents()
    fields = browser.fields("/page/1") | {"do": ALL}
    for bad in (
        {k: v for k, v in fields.items() if k != "v3"},
        fields | {"v99": "1"},
        fields | {"do": "delete"},
        {k: v for k, v in fields.items() if k != "do"},
        fields | {"stamp": "x"},
    ):
        assert browser.post("/page/1", bad).code in (400, 409)
    assert browser.press(1, CHANGED).code == 200  # 変えた所が無い
    assert contents() == before


def test_nothing_is_saved_when_a_group_has_no_numbers(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    fields = browser.fields("/page/1") | {"do": ALL}
    before = contents()
    monkeypatch.setattr(
        confirm, "make_figures", lambda *x: (*make_figures(*x)[:2], ["R7 みほん党"])
    )
    assert browser.post("/page/1", fields).code == 500
    assert contents() == before


# 途中で止まる


@pytest.mark.parametrize("stop", ["make_from_files", "save_reviews", "save_figures", "write_whole"])
def test_a_save_that_stops_halfway_can_be_finished(
    browser: Browser, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    """計算で止まれば何も変わらない。書く途中で止まっても、作り直せばそろう。"""
    before = contents()
    fields = browser.fields("/page/1") | {"v3": "1", "do": ALL}
    real = getattr(confirm, stop)
    monkeypatch.setattr(confirm, stop, refuse(OSError("止まった")))
    stopped = browser.post("/page/1", fields)
    assert stopped.code == 500
    assert "止まった" not in stopped.text
    monkeypatch.setattr(confirm, stop, real)
    if stop in ("make_from_files", "save_reviews"):
        assert contents() == before
        return
    assert "記録は書き終わりました" in stopped.text
    assert "readings build" in stopped.text
    assert contents() != before
    from test_reviews import in_sample

    here = Path.cwd()
    assert in_sample(here, "readings", "build").returncode == 0
    assert in_sample(here, "screen").returncode == 0
    halfway = contents()
    first = make_sheets(load_figures())[0]
    assert (first.figures[3].value, first.left) == (1, 0)
    # 途中で止まらずに保存した場合と、同じ中身になる
    now = browser.fields("/page/1")
    assert browser.post("/page/1", now | {"do": ALL}).code == 303
    assert contents() == halfway


def test_borrowed_numbers_are_told_from_read_ones() -> None:
    plain = next(f for f in load_figures() if f.form is Form.SUMMARY)
    assert not plain.borrowed
    assert replace(plain, value=State.NO_PAGE).borrowed
