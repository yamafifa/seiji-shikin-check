"""総務省のサイトから、一覧に書いた PDF だけを取る。

サイトに負担をかけないため、1つずつ順番に、間をあけて取る。手元にあるものは取らない。
取った記録（元の URL・日・ハッシュ）は data/manifest.json に残す。
"""

import argparse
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
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException, HTTPMessage
from pathlib import Path
from typing import IO, Any
from urllib.parse import urljoin, urlsplit

ORIGIN = "https://www.soumu.go.jp"
REPORTS = "/senkyo/seiji_s/seijishikin/reports"
USER_AGENT = "Mozilla/5.0 (compatible; seiji-shikin-check)"
INTERVAL_SECONDS = 1.5
ATTEMPTS = 3
TIMEOUT_SECONDS = 60
JST = timezone(timedelta(hours=9))


class FetchError(Exception):
    """取れなかった、または取ったものがおかしい。"""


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
        url = urljoin(self.origin, path)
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
                if error.code < 500 and error.code != 429:
                    break
            except (OSError, HTTPException) as error:
                reason = str(error) or type(error).__name__
        raise FetchError(f"取れなかった: {url}（{reason}）")

    def _wait(self, seconds: float) -> None:
        if self._last is not None:
            rest = self._last + seconds - self._clock()
            if rest > 0:
                self._sleep(rest)

    def _get_once(self, url: str) -> bytes:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                # 途中で切れると、Content-Length があれば IncompleteRead になる
                body: bytes = response.read()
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


class _LinkParser(HTMLParser):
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
    parser = _LinkParser()
    parser.feed(page.decode("cp932", errors="replace"))
    parser.close()
    links: list[Link] = []
    for href, raw in parser.links:
        if not urlsplit(href).path.lower().endswith(".pdf"):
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


def _write(path: Path, content: bytes) -> None:
    """途中で失敗しても、書きかけのファイルを完成品の名前で残さない。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    try:
        temporary.write_bytes(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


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
        _write(self._manifest, text.encode())


def _check_pdf(content: bytes, url: str) -> None:
    if not content.startswith(b"%PDF-") or b"%%EOF" not in content[-1024:]:
        raise FetchError(f"PDF として完成していない: {url}")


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
        _write(cached, page)
    return links


def fetch_group(client: Client, store: Store, group: Group) -> list[str]:
    """1団体の PDF を取り、新しく取ったものの名前を返す。"""
    links = _links(client, store, group)
    fetched: list[str] = []
    for part in group.parts:
        link = links.get(part)
        if link is None:
            raise FetchError(f"{group.org} の {part} 番目の PDF がページに無い")
        if link.org != unicodedata.normalize("NFKC", group.org):
            raise FetchError(f"団体の名前が違う: {group.org} のはずが {link.org}")
        name = f"{group.year}/{group.org}/{group.kind}_{part:02d}-{link.total:02d}.pdf"
        path = _inside(store, store.local / "pdf" / name)
        url = urljoin(client.origin, link.href)
        known = store.records.get(name)
        if known is not None and known.url != url:
            raise FetchError(f"記録と URL が違う。差し替えられたかもしれない: {name}")

        # 記録の無いファイルは、どこから来たか分からないので、1回だけ取って比べる
        if path.exists() and known is not None:
            content = path.read_bytes()
        else:
            content = client.get(link.href)
            _check_pdf(content, url)
        digest = hashlib.sha256(content).hexdigest()
        if known is not None and known.sha256 != digest:
            raise FetchError(f"中身が記録と違う: {name}")
        if path.exists() and path.read_bytes() != content:
            raise FetchError(f"手元のファイルが、総務省のものと違う: {name}")
        if not path.exists():
            _write(path, content)
            fetched.append(name)
        if known is None:
            today = datetime.now(JST).date().isoformat()
            store.records[name] = Record(url, link.contents, today, digest, len(content))
            store.save()
    return fetched


def main() -> int:
    parser = argparse.ArgumentParser(description="一覧に書いた PDF だけを総務省のサイトから取る")
    parser.add_argument("groups", type=Path, help="取るものの一覧（例: data/samples.toml）")
    args = parser.parse_args()
    client = Client()
    store = Store(Path("local"), Path("data/manifest.json"))
    try:
        for group in load_groups(args.groups):
            names = fetch_group(client, store, group)
            print(f"{group.org}: 新しく取った {len(names)} 件", flush=True)
    except FetchError as error:
        print(f"止めた: {error}", file=sys.stderr)
        print(
            f"総務省のページが変わったときは、手元に残したページ（{store.local}/html/）を"
            "消してからやり直す",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
