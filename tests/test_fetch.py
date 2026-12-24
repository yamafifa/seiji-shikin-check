"""手元の偽のサーバーだけを使う。総務省のサイトにはつながない。"""

import json
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from fakes import FakeSite, make_pdf, quick, serve
from seiji_shikin import fetch
from seiji_shikin.fetch import (
    Client,
    FetchError,
    Group,
    NetworkError,
    NotFoundError,
    RefusedError,
    Store,
    fetch_group,
    parse_links,
)

PDF = make_pdf(2)
PAGE_PATH = "/senkyo/seiji_s/seijishikin/reports/SS1/SF/000050.html"
PAGE = """<html><head><meta charset="Shift_JIS"></head><body>
<a href="/top.html">戻る</a>
<a href="/c/1.pdf">自由民主党本部（１／１１）〔表紙、収入(1)〕<img src="x.gif" alt="PDF"></a>
<a href="/c/5.pdf">自由民主党本部（５／１１）〔支出(1)〕 </a>
</body></html>""".encode("cp932")
GROUP = Group("R7", "SS1", "収支報告書", "自由民主党本部", "SF/000050", [1, 5])


def page_bytes(name: str) -> bytes:
    return f'<a href="/c/1.pdf">{name}</a>'.encode("cp932")


@pytest.fixture
def site() -> Iterator[FakeSite]:
    with serve() as fake:
        fake.pages = {PAGE_PATH: PAGE, "/c/1.pdf": PDF, "/c/5.pdf": PDF + b"5"}
        yield fake


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "local", tmp_path / "manifest.json")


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
    assert record["pages"] == 2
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


def test_unreadable_pdf_is_not_saved(site: FakeSite, store: Store) -> None:
    site.pages["/c/1.pdf"] = PDF[:9] + b"broken\n%%EOF\n"
    with pytest.raises(FetchError, match="開けない"):
        fetch_group(quick(site), store, GROUP)
    assert pdfs(store) == []
    assert store.records == {}


def test_pdf_without_pages_is_not_saved(site: FakeSite, store: Store) -> None:
    site.pages["/c/1.pdf"] = make_pdf(0)
    with pytest.raises(FetchError, match=r"ページが無い|開けない"):
        fetch_group(quick(site), store, GROUP)
    assert pdfs(store) == []


@pytest.mark.parametrize("code", [404, 410])
def test_gone_page_is_told_apart(site: FakeSite, code: int) -> None:
    site.statuses["/c/1.pdf"] = [code]
    with pytest.raises(NotFoundError):
        quick(site).get("/c/1.pdf")


def test_changed_content_is_not_accepted(site: FakeSite, store: Store) -> None:
    (name, *_) = fetch_group(quick(site), store, GROUP)
    (store.local / "pdf" / name).unlink()
    site.pages["/c/1.pdf"] = PDF + b"diff"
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


@pytest.mark.parametrize("code", [403, 429])
def test_refusal_is_not_retried(site: FakeSite, code: int) -> None:
    site.statuses["/c/1.pdf"] = [code]
    with pytest.raises(RefusedError):
        quick(site).get("/c/1.pdf")
    assert len(site.requests) == 1


def test_too_large_file_is_not_read(site: FakeSite, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "MAX_BYTES", len(PDF) - 1)
    with pytest.raises(FetchError, match="大きすぎる"):
        quick(site).get("/c/1.pdf")


def test_too_large_file_without_length_is_not_kept(
    site: FakeSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.no_length.add("/c/1.pdf")
    assert quick(site).get("/c/1.pdf") == PDF
    monkeypatch.setattr(fetch, "MAX_BYTES", len(PDF) - 1)
    with pytest.raises(FetchError, match="大きすぎる"):
        quick(site).get("/c/1.pdf")


@pytest.mark.parametrize(
    "url", ["/c/日本語.pdf", "/c/a b.pdf", "http://[broken/a.pdf", "/c/\x1b[31m.pdf"]
)
def test_strange_url_stops(site: FakeSite, url: str) -> None:
    with pytest.raises(FetchError) as error:
        quick(site).get(url)
    assert not isinstance(error.value, NetworkError)
    assert site.requests == []


@pytest.mark.parametrize("contents", ["山田　太郎", "支出(1)、山田", "表紙(YAMADA)"])
def test_person_name_in_contents_is_not_saved(site: FakeSite, store: Store, contents: str) -> None:
    with pytest.raises(FetchError, match="知らない言葉") as error:
        fetch.fetch_file(quick(site), store, "R7/a.pdf", "/c/1.pdf", contents)
    assert "山田" not in str(error.value)
    assert store.records == {}


def test_real_contents_are_known() -> None:
    raw = json.loads((Path(__file__).parents[1] / "data/files.json").read_text("utf-8"))
    contents = {f["contents"] for year in raw.values() for item in year for f in item["files"]}
    assert contents
    for text in contents:
        fetch.check_contents(text, "")


def test_person_name_is_not_shown_in_errors(site: FakeSite, store: Store) -> None:
    site.pages[PAGE_PATH] = page_bytes("公明党（山田　太郎）")
    with pytest.raises(FetchError, match=r"公明党$"):
        fetch_group(quick(site), store, replace(GROUP, parts=[1]))


def test_second_command_is_stopped(tmp_path: Path) -> None:
    with (
        fetch.only_one(tmp_path),
        pytest.raises(FetchError, match="ほかの取る命令"),
        fetch.only_one(tmp_path),
    ):
        pass
    with fetch.only_one(tmp_path):
        pass


def test_retries_lost_connection(site: FakeSite) -> None:
    site.truncated.add("/c/5.pdf")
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
