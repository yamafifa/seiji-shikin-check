"""総務省のサイトから、一覧に書いた PDF だけを取る。

サイトに負担をかけないため、1つずつ順番に、間をあけて取る。手元にあるものは取らない。
取った記録（元の URL・日・ハッシュ）は data/manifest.json に残す。
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import tomllib
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException, HTTPMessage, InvalidURL
from pathlib import Path
from typing import IO, Any
from urllib.parse import urljoin, urlsplit

import pypdfium2 as pdfium

ORIGIN = "https://www.soumu.go.jp"
REPORTS = "/senkyo/seiji_s/seijishikin/reports"
USER_AGENT = "Mozilla/5.0 (compatible; seiji-shikin-check)"
INTERVAL_SECONDS = 1.5
ATTEMPTS = 3
TIMEOUT_SECONDS = 60
MAX_BYTES = 200_000_000
JST = timezone(timedelta(hours=9))


class FetchError(Exception):
    """取れなかった、または取ったものがおかしい。"""


class NotFoundError(FetchError):
    """総務省のサイトに無い（公表から3年で消える）。"""


class RefusedError(FetchError):
    """サイトから断られた（403・429）。続けて取りに行かず、全部を止める。"""


class NetworkError(FetchError):
    """サイトにつながらないか、サイトの中の誤り（5xx など）で、やり直しても取れなかった。"""


# 「中身の説明」に出てよい言葉。人の名前などが混じったまま保存しないよう、ほかの言葉があれば止める
_CONTENTS = re.compile(
    r"(?:その|表紙|収支の総括表|支出の総括表|総括文書|本部及び支部分|収入|支出|資産|宣誓書|等"
    r"|支部政党交付金|政党交付金|政党基金|の内訳|経常経費|政治活動費|監査意見書|監査報告書"
    r"|[0-9()、・\s])*"
)


def check_contents(contents: str, where: str) -> None:
    if not _CONTENTS.fullmatch(unicodedata.normalize("NFKC", contents)):
        raise FetchError(f"PDF の中身の説明に、知らない言葉がある: {where}")


def public_name(name: str) -> str:
    """団体名のうち、かっこの前まで。かっこの中には人の名前があるので、画面にもデータにも出さない。"""
    before = re.split(r"[(\[{<〔【〈《「『]", unicodedata.normalize("NFKC", name))[0].strip()
    return "".join(char for char in before if char.isprintable())


def join(base: str, href: str) -> str:
    try:
        url = urljoin(base, href)
    except ValueError as error:
        raise FetchError(f"リンクの形がおかしい: {base} の中") from error
    if not url.isprintable():
        raise FetchError(f"リンクに、表示できない文字がある: {base} の中")
    return url


def is_pdf(href: str) -> bool:
    try:
        return urlsplit(href).path.lower().endswith(".pdf")
    except ValueError:
        return False


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.scheme, parts.netloc


class _SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        if _origin(newurl) != _origin(req.full_url):
            raise FetchError(f"別のサイトへ移されたので止めた: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Client:
    """決めたサイトだけに、間をあけて取りに行く。"""

    def __init__(
        self,
        origin: str = ORIGIN,
        interval: float = INTERVAL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.origin = origin
        self._interval = interval
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None
        self._opener = urllib.request.build_opener(_SameOriginRedirect)

    def get(self, path: str) -> bytes:
        url = join(self.origin, path)
        if _origin(url) != _origin(self.origin):
            raise FetchError(f"決めたサイトの外には取りに行かない: {url}")
        reason = ""
        for attempt in range(ATTEMPTS):
            self._wait(self._interval * 2**attempt)
            try:
                return self._get_once(url)
            except urllib.error.HTTPError as error:
                reason = f"HTTP {error.code}"
                error.close()
                if error.code in (404, 410):
                    raise NotFoundError(f"取れなかった: {url}（{reason}）") from error
                if error.code in (403, 429):
                    raise RefusedError(f"取れなかった: {url}（{reason}）") from error
                if error.code < 500:
                    break
            except (InvalidURL, ValueError) as error:  # 日本語や空白の入った URL など
                raise FetchError(f"取れない形の URL: {url!a}") from error
            except (OSError, HTTPException) as error:
                reason = str(error) or type(error).__name__
        raise NetworkError(f"取れなかった: {url}（{reason}）")

    def _wait(self, seconds: float) -> None:
        if self._last is not None:
            rest = self._last + seconds - self._clock()
            if rest > 0:
                self._sleep(rest)

    def _get_once(self, url: str) -> bytes:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                length = response.headers.get("Content-Length")
                if length is None:
                    body: bytes = response.read(MAX_BYTES + 1)
                elif int(length) <= MAX_BYTES:
                    # 途中で切れると IncompleteRead になる
                    body = response.read()
                if (len(body) if length is None else int(length)) > MAX_BYTES:
                    raise FetchError(f"大きすぎるので取らない: {url}")
                return body
        finally:
            self._last = self._clock()


@dataclass(frozen=True)
class Link:
    href: str
    org: str
    part: int
    total: int
    contents: str


class LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, "".join(self._text).strip()))
            self._href = None


_LABEL = re.compile(r"(?P<org>.+?)\((?P<part>\d+)/(?P<total>\d+)\)(?:〔(?P<contents>.*)〕)?")


def parse_links(page: bytes) -> list[Link]:
    """団体のページから PDF のリンクを取り出す。分かれていない団体は 1／1 とする。"""
    parser = LinkParser()
    parser.feed(page.decode("cp932", errors="replace"))
    parser.close()
    links: list[Link] = []
    for href, raw in parser.links:
        if not is_pdf(href):
            continue
        # 全角の「（１／１１）」を半角にそろえる
        text = unicodedata.normalize("NFKC", raw).strip()
        if match := _LABEL.fullmatch(text):
            part, total = int(match["part"]), int(match["total"])
            links.append(Link(href, match["org"], part, total, match["contents"] or ""))
        else:
            links.append(Link(href, text, 1, 1, ""))
    return links


@dataclass(frozen=True)
class Group:
    year: str
    publication: str
    kind: str
    org: str
    page: str
    parts: list[int]


def load_groups(path: Path) -> list[Group]:
    return [Group(**item) for item in tomllib.loads(path.read_text("utf-8"))["group"]]


@dataclass(frozen=True)
class Record:
    url: str
    contents: str
    fetched_on: str
    sha256: str
    size: int
    pages: int


def write_whole(path: Path, content: bytes) -> None:
    """途中で失敗しても、書きかけのファイルを完成品の名前で残さない。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    try:
        temporary.write_bytes(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def only_one(local: Path) -> Iterator[None]:
    """取る命令が2つ同時に動くと、記録を消し合い、サイトにも負担がかかるので、2つ目を止める。"""
    local.mkdir(parents=True, exist_ok=True)
    with (local / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise FetchError("ほかの取る命令が動いている。終わってから動かす") from error
        yield


@contextmanager
def one_writer(local: Path, wait: float = 10.0) -> Iterator[None]:
    """数字のファイルを読んでから書くまでを、1つずつにする。

    同時に書くと、片方の分が消えるため。wait 秒待っても空かなければ、書かずに止める。
    この中で、もう一度使わない（自分を待ってしまう）。
    """
    local.mkdir(parents=True, exist_ok=True)
    with (local / ".write.lock").open("w") as lock:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as error:
                if time.monotonic() >= end:
                    raise FetchError(
                        "ほかの命令か確認の画面が書いている。何も書いていないので、あとで動かす"
                    ) from error
                time.sleep(0.05)
        yield


class Store:
    """手元の PDF と、その記録。"""

    def __init__(self, local: Path, manifest: Path) -> None:
        self.local = local
        self._manifest = manifest
        self.records: dict[str, Record] = {}
        if manifest.exists():
            raw: dict[str, Any] = json.loads(manifest.read_text("utf-8"))
            self.records = {name: Record(**value) for name, value in raw.items()}

    def save(self) -> None:
        raw = {name: asdict(record) for name, record in sorted(self.records.items())}
        text = json.dumps(raw, ensure_ascii=False, indent=2) + "\n"
        write_whole(self._manifest, text.encode())


def _count_pages(content: bytes, url: str) -> int:
    """PDF として開けることを確かめ、ページの数を返す。"""
    if not content.startswith(b"%PDF-"):
        # メンテナンス中の画面が、成功の返事で返ることがある
        raise NetworkError(f"PDF ではないものが返ってきた: {url}")
    if b"%%EOF" not in content[-1024:]:
        raise FetchError(f"PDF として完成していない: {url}")
    try:
        document = pdfium.PdfDocument(content)
    except pdfium.PdfiumError as error:
        raise FetchError(f"PDF として開けない: {url}") from error
    try:
        pages = len(document)
    finally:
        document.close()
    if pages == 0:
        raise FetchError(f"PDF にページが無い: {url}")
    return pages


def _inside(store: Store, path: Path) -> Path:
    if not path.resolve().is_relative_to(store.local.resolve()):
        raise FetchError(f"保存先が {store.local}/ の外になる: {path}")
    return path


def _links(client: Client, store: Store, group: Group) -> dict[int, Link]:
    cached = _inside(store, store.local / "html" / group.publication / f"{group.page}.html")
    page = (
        cached.read_bytes()
        if cached.exists()
        else client.get(f"{REPORTS}/{group.publication}/{group.page}.html")
    )
    found = parse_links(page)
    links = {link.part: link for link in found}
    # メンテナンス中の画面などを手元に残すと、次からも使ってしまう
    if not links:
        raise FetchError(f"{group.org} のページに PDF のリンクが無い")
    if len(links) < len(found):
        raise FetchError(f"{group.org} のページに同じ番号の PDF が2つ以上ある")
    if not cached.exists():
        write_whole(cached, page)
    return links


def fetch_file(client: Client, store: Store, name: str, href: str, contents: str) -> bool:
    """1つの PDF を取って記録する。手元にあれば取らずに確かめる。新しく取ったら True。"""
    path = _inside(store, store.local / "pdf" / name)
    url = join(client.origin, href)
    check_contents(contents, name)
    known = store.records.get(name)
    if known is not None and known.url != url:
        raise FetchError(f"記録と URL が違う。差し替えられたかもしれない: {name}")

    # 記録の無いファイルは、どこから来たか分からないので、1回だけ取って比べる
    on_disk = path.read_bytes() if path.exists() else None
    content = on_disk if on_disk is not None and known is not None else client.get(href)
    digest = hashlib.sha256(content).hexdigest()
    if known is not None and known.sha256 != digest:
        raise FetchError(f"中身が記録と違う: {name}")
    if known is None:
        pages = _count_pages(content, url)
        if on_disk is not None and on_disk != content:
            raise FetchError(f"手元のファイルが、総務省のものと違う: {name}")
    if on_disk is None:
        write_whole(path, content)
    if known is None:
        today = datetime.now(JST).date().isoformat()
        store.records[name] = Record(url, contents, today, digest, len(content), pages)
        store.save()
    return on_disk is None


def fetch_group(client: Client, store: Store, group: Group) -> list[str]:
    """1団体の PDF を取り、新しく取ったものの名前を返す。"""
    links = _links(client, store, group)
    fetched: list[str] = []
    for part in group.parts:
        link = links.get(part)
        if link is None:
            raise FetchError(f"{group.org} の {part} 番目の PDF がページに無い")
        if link.org != unicodedata.normalize("NFKC", group.org):
            raise FetchError(f"団体の名前が違う: {group.org} のはずが {public_name(link.org)}")
        name = f"{group.year}/{group.org}/{group.kind}_{part:02d}-{link.total:02d}.pdf"
        if fetch_file(client, store, name, link.href, link.contents):
            fetched.append(name)
    return fetched


def main() -> int:
    parser = argparse.ArgumentParser(description="一覧に書いた PDF だけを総務省のサイトから取る")
    parser.add_argument("groups", type=Path, help="取るものの一覧（例: data/samples.toml）")
    args = parser.parse_args()
    client = Client()
    local = Path("local")
    try:
        with only_one(local):
            store = Store(local, Path("data/manifest.json"))
            for group in load_groups(args.groups):
                names = fetch_group(client, store, group)
                print(f"{group.org}: 新しく取った {len(names)} 件", flush=True)
    except FetchError as error:
        print(f"止めた: {error}", file=sys.stderr)
        print(
            f"総務省のページが変わったときは、手元に残したページ（{local}/html/）を"
            "消してからやり直す",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
