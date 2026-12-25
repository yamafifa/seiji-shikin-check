"""総務省のサイトの代わりに使う、手元の偽のサーバーと、中身の無い PDF と、ブラウザの代わり。"""

import io
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from html import unescape
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode

import pypdfium2 as pdfium

from seiji_shikin.confirm import Work
from seiji_shikin.fetch import Client


def make_pdf(pages: int = 1) -> bytes:
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(100, 100)
    buffer = io.BytesIO()
    document.save(buffer)
    document.close()
    return buffer.getvalue()


class FakeSite:
    def __init__(self) -> None:
        self.pages: dict[str, bytes] = {}
        self.statuses: dict[str, list[int]] = {}
        self.redirects: dict[str, str] = {}
        self.truncated: set[str] = set()
        self.no_length: set[str] = set()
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
                if self.path not in site.no_length:
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:-3] if self.path in site.truncated else body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"


@contextmanager
def serve() -> Iterator[FakeSite]:
    fake = FakeSite()
    thread = threading.Thread(target=fake.server.serve_forever, args=(0.01,))
    thread.start()
    try:
        yield fake
    finally:
        fake.server.shutdown()
        thread.join()
        fake.server.server_close()


def quick(site: FakeSite) -> Client:
    return Client(site.origin, sleep=lambda _: None)


# ---- ふつうのブラウザの代わり


def page(number: int) -> str:
    """一覧の number 番目の、画面の番地。"""
    return f"/page/{Work().now().sheets[number - 1].address}"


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
            if 'type="checkbox"' in tag and " checked" not in tag:
                continue  # 選んでいないものは、送られない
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

    def press(self, number: int | str, what: str, new: dict[str, str] | None = None) -> Answer:
        """number は、一覧の中の順番か、画面の番地。"""
        path = page(number) if isinstance(number, int) else number
        return self.post(path, self.fields(path) | (new or {}) | {"do": what})
