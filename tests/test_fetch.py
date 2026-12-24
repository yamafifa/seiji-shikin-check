"""手元の偽のサーバーだけを使う。総務省のサイトにはつながない。"""

import json
import sys
import threading
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from seiji_shikin import fetch
from seiji_shikin.fetch import Client, FetchError, Group, Store, fetch_group, parse_links

PDF = b"%PD" + b"F-1.4\nbody\n%%EOF\n"
PAGE_PATH = "/senkyo/seiji_s/seijishikin/reports/SS1/SF/000050.html"
PAGE = """<html><head><meta charset="Shift_JIS"></head><body>
<a href="/top.html">戻る</a>
<a href="/c/1.pdf">自由民主党本部（１／１１）〔表紙、収入(1)〕<img src="x.gif" alt="PDF"></a>
<a href="/c/5.pdf">自由民主党本部（５／１１）〔支出(1)〕 </a>
</body></html>""".encode("cp932")
GROUP = Group("R7", "SS1", "収支報告書", "自由民主党本部", "SF/000050", [1, 5])


class FakeSite:
    def __init__(self) -> None:
        self.pages: dict[str, bytes] = {PAGE_PATH: PAGE, "/c/1.pdf": PDF, "/c/5.pdf": PDF + b"5"}
        self.statuses: dict[str, list[int]] = {}
        self.redirects: dict[str, str] = {}
        self.truncated: set[str] = set()
        self.requests: list[str] = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                site.requests.append(self.path)
                planned = site.statuses.get(self.path)
                if planned:
                    self.send_error(planned.pop(0))
                    return
                if self.path in site.redirects:
                    self.send_response(302)
                    self.send_header("Location", site.redirects[self.path])
                    self.end_headers()
                    return
                body = site.pages.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:-3] if self.path in site.truncated else body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def site() -> Iterator[FakeSite]:
    fake = FakeSite()
    thread = threading.Thread(target=fake.server.serve_forever, args=(0.01,))
    thread.start()
    yield fake
    fake.server.shutdown()
    thread.join()
    fake.server.server_close()


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "local", tmp_path / "manifest.json")


def quick(site: FakeSite) -> Client:
    return Client(site.origin, sleep=lambda _: None)


def pdfs(store: Store) -> list[str]:
    return sorted(p.name for p in store.local.rglob("*") if p.is_file() and p.suffix != ".html")


def test_parse_links_reads_shift_jis_and_full_width_numbers() -> None:
    first, second = parse_links(PAGE)
    assert (first.org, first.part, first.total) == ("自由民主党本部", 1, 11)
    assert first.contents == "表紙、収入(1)"
    assert (second.part, second.contents) == (5, "支出(1)")


def test_parse_links_without_part_number() -> None:
    (link,) = parse_links('<a href="/a.pdf">公明党</a>'.encode("cp932"))
    assert (link.org, link.part, link.total) == ("公明党", 1, 1)


def test_fetch_saves_file_and_record(site: FakeSite, store: Store, tmp_path: Path) -> None:
    names = fetch_group(quick(site), store, GROUP)
    assert names == [
        "R7/自由民主党本部/収支報告書_01-11.pdf",
        "R7/自由民主党本部/収支報告書_05-11.pdf",
    ]
    assert (store.local / "pdf" / names[0]).read_bytes() == PDF
    record = json.loads((tmp_path / "manifest.json").read_text("utf-8"))[names[0]]
    assert record["url"] == f"{site.origin}/c/1.pdf"
    assert record["size"] == len(PDF)
    assert len(record["sha256"]) == 64
    assert len(record["fetched_on"]) == 10


def test_second_run_does_not_connect(site: FakeSite, store: Store, tmp_path: Path) -> None:
    fetch_group(quick(site), store, GROUP)
    site.requests.clear()
    again = Store(store.local, tmp_path / "manifest.json")
    assert fetch_group(quick(site), again, GROUP) == []
    assert site.requests == []


def test_existing_file_without_record_is_compared_once(site: FakeSite, store: Store) -> None:
    path = store.local / "pdf/R7/自由民主党本部/収支報告書_01-11.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(PDF)
    assert fetch_group(quick(site), store, GROUP) == ["R7/自由民主党本部/収支報告書_05-11.pdf"]
    assert site.requests.count("/c/1.pdf") == 1
    assert len(store.records) == 2


def test_different_file_without_record_stops(site: FakeSite, store: Store) -> None:
    path = store.local / "pdf/R7/自由民主党本部/収支報告書_01-11.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(PDF + b"other")
    with pytest.raises(FetchError, match="総務省のものと違う"):
        fetch_group(quick(site), store, GROUP)
    assert path.read_bytes() == PDF + b"other"
    assert store.records == {}


def test_same_number_twice_stops(site: FakeSite, store: Store) -> None:
    site.pages[PAGE_PATH] = PAGE + PAGE
    with pytest.raises(FetchError, match="同じ番号"):
        fetch_group(quick(site), store, GROUP)


def test_does_not_write_outside_local(site: FakeSite, store: Store) -> None:
    with pytest.raises(FetchError, match="外になる"):
        fetch_group(quick(site), store, replace(GROUP, year="../../.."))


def test_waits_between_requests(site: FakeSite) -> None:
    now = 100.0
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        waits.append(seconds)
        now += seconds

    client = Client(site.origin, sleep=sleep, clock=lambda: now)
    client.get("/c/1.pdf")
    client.get("/c/5.pdf")
    now += 60
    client.get("/c/1.pdf")
    assert waits == [1.5]


def test_retries_server_errors_then_succeeds(site: FakeSite) -> None:
    site.statuses["/c/1.pdf"] = [503, 503]
    assert quick(site).get("/c/1.pdf") == PDF
    assert len(site.requests) == 3


def test_gives_up_after_fixed_attempts(site: FakeSite) -> None:
    site.statuses["/c/1.pdf"] = [503] * 10
    with pytest.raises(FetchError, match="503"):
        quick(site).get("/c/1.pdf")
    assert len(site.requests) == 3


def test_does_not_retry_not_found(site: FakeSite) -> None:
    with pytest.raises(FetchError, match="404"):
        quick(site).get("/none.pdf")
    assert len(site.requests) == 1


def test_truncated_download_leaves_no_file(site: FakeSite, store: Store) -> None:
    site.truncated.add("/c/1.pdf")
    with pytest.raises(FetchError):
        fetch_group(quick(site), store, GROUP)
    assert pdfs(store) == []
    assert store.records == {}


def test_error_page_is_not_saved_as_pdf(site: FakeSite, store: Store) -> None:
    site.pages["/c/1.pdf"] = b"<html>maintenance</html>"
    with pytest.raises(FetchError, match="PDF"):
        fetch_group(quick(site), store, GROUP)
    assert pdfs(store) == []


def test_changed_content_is_not_accepted(site: FakeSite, store: Store) -> None:
    (name, *_) = fetch_group(quick(site), store, GROUP)
    (store.local / "pdf" / name).unlink()
    site.pages["/c/1.pdf"] = PDF.replace(b"body", b"diff")
    with pytest.raises(FetchError, match="記録と違う"):
        fetch_group(quick(site), store, GROUP)
    assert not (store.local / "pdf" / name).exists()


@pytest.mark.parametrize("url", ["https://example.com/a.pdf", "//example.com/a.pdf"])
def test_refuses_other_sites(site: FakeSite, url: str) -> None:
    with pytest.raises(FetchError, match="外には"):
        quick(site).get(url)
    assert site.requests == []


def test_refuses_redirect_to_other_site(site: FakeSite) -> None:
    site.redirects["/c/1.pdf"] = "http://example.invalid/a.pdf"
    with pytest.raises(FetchError, match="別のサイト"):
        quick(site).get("/c/1.pdf")
    assert len(site.requests) == 1


def test_wrong_organisation_name_stops(site: FakeSite, store: Store) -> None:
    site.pages[PAGE_PATH] = PAGE.replace("自由民主党本部".encode("cp932"), "公明党".encode("cp932"))
    with pytest.raises(FetchError, match="名前が違う"):
        fetch_group(quick(site), store, GROUP)


def test_missing_part_stops(site: FakeSite, store: Store) -> None:
    group = Group("R7", "SS1", "収支報告書", "自由民主党本部", "SF/000050", [9])
    with pytest.raises(FetchError, match="9 番目"):
        fetch_group(quick(site), store, group)


def test_changed_url_stops(site: FakeSite, store: Store) -> None:
    (name, *_) = fetch_group(quick(site), store, GROUP)
    store.records[name] = replace(store.records[name], url=f"{site.origin}/old.pdf")
    store.save()
    before = dict(store.records)
    with pytest.raises(FetchError, match="URL が違う"):
        fetch_group(quick(site), store, GROUP)
    assert (store.local / "pdf" / name).read_bytes() == PDF
    assert store.records == before


def test_changed_local_file_stops(site: FakeSite, store: Store) -> None:
    (name, *_) = fetch_group(quick(site), store, GROUP)
    path = store.local / "pdf" / name
    path.write_bytes(PDF + b"edited")
    before = dict(store.records)
    site.requests.clear()
    with pytest.raises(FetchError, match="記録と違う"):
        fetch_group(quick(site), store, GROUP)
    assert path.read_bytes() == PDF + b"edited"
    assert store.records == before
    assert site.requests == []


def test_maintenance_page_is_not_kept(site: FakeSite, store: Store) -> None:
    site.pages[PAGE_PATH] = "<html>メンテナンス中</html>".encode()
    with pytest.raises(FetchError, match="リンクが無い"):
        fetch_group(quick(site), store, GROUP)
    site.pages[PAGE_PATH] = PAGE
    assert len(fetch_group(quick(site), store, GROUP)) == 2


def test_retries_too_many_requests_and_lost_connection(site: FakeSite) -> None:
    site.statuses["/c/1.pdf"] = [429]
    assert quick(site).get("/c/1.pdf") == PDF
    site.truncated.add("/c/5.pdf")
    site.requests.clear()
    with pytest.raises(FetchError):
        quick(site).get("/c/5.pdf")
    assert len(site.requests) == 3


def test_command_reports_failure(
    site: FakeSite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "data").mkdir()
    listing = tmp_path / "list.toml"
    listing.write_text(
        '[[group]]\nyear="R7"\npublication="SS1"\nkind="収支報告書"\n'
        'org="自由民主党本部"\npage="SF/000050"\nparts=[1]\n',
        "utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fetch, "Client", lambda: quick(site))
    monkeypatch.setattr(sys, "argv", ["fetch", str(listing)])
    assert fetch.main() == 0
    assert (tmp_path / "local/pdf/R7/自由民主党本部/収支報告書_01-11.pdf").exists()
    listing.write_text(listing.read_text("utf-8").replace("[1]", "[9]"), "utf-8")
    assert fetch.main() == 1
    assert "止めた" in capsys.readouterr().err
