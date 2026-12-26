"""読み取りを確認して直す画面。このパソコンの中だけで動く、手元のサーバー。

python -m seiji_shikin.confirm_server          http://127.0.0.1:5180/ で開く。止めるときは Ctrl+C
python -m seiji_shikin.confirm_server check    全部のページが画像になるかを数える（画像は残さない）
python -m seiji_shikin.confirm_server check-donations    寄附の名前を見るページだけを数える
python -m seiji_shikin.confirm_server check-political    政治団体の、人が見る所の数だけを出す

報告書の画像には人の名前が写ることがあるので、ほかのサイトからは、見ることも書くこともできなくする。
記録には、開いた所も、打った文字も残さない。
"""

import argparse
import secrets
import sys
import time
from collections import Counter
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from seiji_shikin.confirm import (
    STALE,
    EntryError,
    HalfSavedError,
    Now,
    Pictures,
    RestartError,
    Sheet,
    StaleError,
    Work,
    make_sheets,
    parse_entry,
    pdf_urls,
    show_entry,
)
from seiji_shikin.confirm_donations import (
    DESKS,
    POLITICAL_DESK,
    DonationWork,
    NameSheet,
    PairSheet,
    SumSheet,
    make_board,
)
from seiji_shikin.confirm_donations_server import DonationPages
from seiji_shikin.confirm_html import (
    FORM_NAMES,
    SHOWS,
    STYLE,
    ZOOMS,
    absent_page,
    grant_page,
    list_page,
    message_page,
    sheet_page,
)
from seiji_shikin.confirm_reply import MOVED, Refused, Reply, tell
from seiji_shikin.donation_reviews import NOT_ORGANIZATION, SUMMED, load_donation_reviews
from seiji_shikin.fetch import FetchError
from seiji_shikin.figures import Checked, FigureError
from seiji_shikin.ocr import stop_cleanly, stop_running, sweep
from seiji_shikin.readings import make_figures
from seiji_shikin.sample import MARKER

PORT = 5180
_MOST_BYTES = 20_000
_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; img-src 'self'; style-src 'self'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    # no-referrer にすると、保存のときの送り元（Origin）が null になり、自分の保存まで断ってしまう
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int = PORT) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.work = Work()
        self.token = secrets.token_urlsafe(32)
        self.sample = MARKER.exists()
        self.desks = {
            desk.home: DonationPages(
                DonationWork(self.work.pictures, self.work.check_lists, desk),
                self.token,
                sample=self.sample,
            )
            for desk in DESKS
        }
        self.hosts = {f"{name}:{self.server_port}" for name in ("127.0.0.1", "localhost")}

    def handle_error(self, request: object, client_address: object) -> None:
        """始めから付いている形は、コードの置き場を端末に出すので、種類の名前だけにする。"""
        error = sys.exc_info()[0]
        if error and not issubclass(error, ConnectionError | TimeoutError):  # 途中で閉じただけ
            print(f"画面を返せなかった（{error.__name__}）", file=sys.stderr)


class _Handler(BaseHTTPRequestHandler):
    server: Server
    timeout = 10  # つないだまま何も送らない相手を、待ち続けない
    server_version = "confirm"
    sys_version = ""

    def log_message(self, format: str, *args: object) -> None:
        """開いた所や打った文字を、どこにも残さない。"""

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """始めから付いている形は、送られた文字を返すので使わない。"""
        self.close_connection = True
        self._send(self._message(code, "できません", "この操作は受け付けていません"))

    def do_GET(self) -> None:
        self._answer(self._get)

    def do_POST(self) -> None:
        self._answer(self._post)

    def _answer(self, work: Callable[[], Reply]) -> None:
        try:
            self._require_own_page()
            reply = work()
        except Refused as error:
            reply = self._message(error.code, "できません", str(error))
        except RestartError as error:
            reply = self._message(409, "動かし直してください", str(error))
        except Exception as error:  # どの失敗でも、決まった文で返す
            reply = self._message(500, "止めました", tell(error))
        self._send(reply)

    def _message(self, code: int, title: str, text: str) -> Reply:
        return Reply(code, message_page(title, text, sample=self.server.sample).encode())

    def _send(self, reply: Reply) -> None:
        self.send_response(reply.code)
        for name, value in _HEADERS.items():
            self.send_header(name, value)
        if reply.location:
            self.send_header("Location", reply.location)
        self.send_header("Content-Type", reply.kind)
        self.send_header("Content-Length", str(len(reply.body)))
        self.end_headers()
        self.wfile.write(reply.body)

    # ---- 守り

    def _require_own_page(self) -> None:
        """自分の画面からの要求だけを通す。見るだけの要求でも同じ。"""
        if self.request_version == "HTTP/0.9":  # 見出しの行を持たない、昔の形
            raise Refused(400, "この形では受け取れません")
        # 行き先の名前を偽って、ほかのサイトがこのサーバーを自分の一部に見せる手口を断る
        if len(self.headers.get_all("Host", [])) != 1:
            raise Refused(400, "行き先の名前が1つではありません")
        if self.headers["Host"] not in self.server.hosts:
            raise Refused(403, "この画面の番地ではありません")
        if self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin"):
            raise Refused(403, "ほかのサイトからは開けません。番地を打って開いてください")

    def _form(self) -> dict[str, str]:
        """自分の画面から送られた、小さな本文だけを読む。"""
        if self.headers.get("Origin") != f"http://{self.headers['Host']}":
            raise Refused(403, "ほかのサイトからは保存できません")
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            raise Refused(415, "この形では受け取れません")
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()):
            raise Refused(411, "大きさが分かりません")
        if int(length) > _MOST_BYTES:
            self.close_connection = True
            raise Refused(413, "大きすぎます")
        try:
            raw = self.rfile.read(int(length)).decode("ascii")
            parsed = parse_qs(raw, keep_blank_values=True, max_num_fields=100, errors="strict")
        except ValueError:
            raise Refused(400, "読めない形です") from None
        if any(len(values) != 1 for values in parsed.values()):
            raise Refused(400, "同じ欄が2つあります")
        fields = {name: values[0] for name, values in parsed.items()}
        given = fields.pop("token", "").encode()
        if not secrets.compare_digest(given, self.server.token.encode()):
            raise Refused(403, "合言葉が違います。画面を開き直してください")
        return fields

    # ---- 画面

    def _get(self) -> Reply:
        path, query = self._place()
        if path == "/style.css":
            return Reply(200, STYLE.encode(), "text/css; charset=utf-8")
        if path == "/":
            show = query.get("show", ["all"])[0]
            if show not in SHOWS:
                raise Refused(404, "そのページはありません")
            page = list_page(self.server.work.now(), show, sample=self.server.sample)
            return Reply(200, page.encode())
        if desk := self._desk(path):
            return desk.get(path, query)
        sheet, rest = self._sheet(path)
        if rest == "image":
            png = self.server.work.pictures.get(sheet).png
            if not png:
                raise Refused(404, "このページは、画像を出せません")
            return Reply(200, png, "image/png")
        notes = {
            "saved": "保存しました。次のページです",
            "mismatch": "保存しました。このページに、数字の食い違いがあります。"
            "報告書ともう一度見比べてください。",
            "look": "保存しました。直した所を、報告書ともう一度見比べてください。",
            "unread": "読めない数字が残っています。報告書を見て、金額を入れてください",
            "rest": "ほかの数字は保存しました。"
            "読めない数字が残っています。報告書を見て、金額を入れてください",
            "undone": "取り消しました",
            "last": "保存しました。残りは0です。一覧で「要確認」が無いかを見てください",
            "changed": "保存しました",
            "pages": "確認済みにしました。金額が読みと同じなので、足したページは読みのままで、"
            "選んだページは記録していません。読みのページが違うときは、確認を取り消してください。",
        }
        zoom = query.get("zoom", ["1"])[0]
        key = query.get("note", [""])[0]
        note = notes.get(key, "")
        if key in ("mismatch", "look", "pages"):
            note += (
                "よければ、上の「次の未確認のページへ」で進みます"
                if self.server.work.now().next_left(sheet.address)
                else "よければ、一覧に戻ります。残りはこれで0です"
                if not sheet.left
                else ""
            )
        return self._page(200, sheet, note, zoom=zoom if zoom in ZOOMS else "1")

    def _desk(self, path: str) -> DonationPages | None:
        """寄附の名前と金額の画面なら、その区分の受け付け。"""
        return self.server.desks.get("/".join(path.split("/")[:2]))

    def _post(self) -> Reply:
        fields = self._form()
        path, _ = self._place()
        if desk := self._desk(path):
            return desk.post(path, fields)
        try:
            sheet, rest = self._sheet(path)
        except Refused:
            # 自分の画面から来たのに目印が無いのは、一覧から消えたから
            raise Refused(409, MOVED) from None
        if rest:
            raise Refused(404, "そのページはありません")
        work, stamp = self.server.work, fields.pop("stamp", "")
        what, item = fields.pop("do", ""), fields.pop("item", None)
        zoom = fields.pop("zoom", "1")
        if zoom not in ZOOMS:
            raise Refused(400, "読めない形です")
        entries: dict[str, str] = {}
        # 政党交付金の、足したページ。選んだものだけが送られる
        boxes = {f"p{i}": i for i in range(len(sheet.grant.pages))} if sheet.grant else {}
        added = frozenset(boxes[name] for name in fields if name in boxes)
        fields = {name: text for name, text in fields.items() if name not in boxes}
        count = 0
        try:
            undo = what == "undo" or item is not None
            # ページが無い数字は、金額を変えることも、1つだけ取り消すこともできない
            if (not undo and what not in ("all", "changed")) or (
                sheet.absent and (what == "changed" or item is not None)
            ):
                raise Refused(400, "どのボタンか分かりません")
            # 保存を待つ間に止まると、今の指紋で画面を出し直す。古い窓なら、その前に断る
            if sheet.stamp != stamp:
                raise StaleError(STALE)
            names = {f"v{i}": f.item for i, f in enumerate(sheet.figures) if not sheet.absent}
            if set(names) != set(fields):
                raise StaleError("画面の項目が今と違うので、保存していません")
            entries = {names[name]: text for name, text in fields.items()}
            if undo:
                work.undo(sheet.address, stamp, item)
            else:
                everything = what == "all"
                count = work.confirm(
                    sheet.address, stamp, entries, everything=everything, added=added
                )
        except StaleError as error:
            now = work.now().sheet(sheet.address)
            if now is None:
                raise Refused(409, MOVED) from error
            return self._page(409, now, str(error), zoom=zoom)
        except (FetchError, FigureError, OSError) as error:
            # 打った金額を残して、同じページをもう一度出す
            told = f"保存していません。{tell(error)}"
            return self._page(500, sheet, told, _whole(entries), zoom=zoom, added=added)
        except HalfSavedError as error:
            return self._message(500, "途中で止まりました", str(error))
        except EntryError as error:
            # 直してほしい欄は空にして返す。打った文字を、画面にも残さない
            kept = {name: text for name, text in entries.items() if name not in error.why}
            kept |= dict.fromkeys(error.why, "")
            return self._page(422, sheet, str(error), kept, error.why, zoom=zoom, added=added)
        if undo:
            return self._undone(sheet, entries, item, zoom, added)
        if what == "changed" and not count:
            told = "変えた所がありません"
            if sheet.grant and added != sheet.added:
                told += "。金額が読みと同じときは、足したページは読みのままです"
            return self._page(200, sheet, told, zoom=zoom)
        after = work.now()
        saved = after.sheet(sheet.address)
        if saved is None:
            return Reply(303, location="/")  # 保存の直後に、別の窓が一覧から消した
        if sheet.absent:
            return _on(after, sheet, zoom)
        put_back = saved.grant and saved.figures[0].value == saved.grant.read.value
        if put_back and saved.added != added:
            return _go(sheet.address, "pages", zoom)
        if what == "changed":
            return _go(sheet.address, "changed", zoom)
        if saved.left:
            return _go(sheet.address, "rest" if count else "unread", zoom)
        if saved.checked is Checked.MISMATCH:
            return _go(sheet.address, "mismatch", zoom)
        # 空のままの欄は「読めない」数字で、記録していない。別の窓が埋めていることもある
        typed = [(f, entries[f.item]) for f in sheet.figures if entries[f.item].strip(" ")]
        if added != sheet.added or any(parse_entry(text) != f.value for f, text in typed):
            return _go(sheet.address, "look", zoom)
        return _on(after, sheet, zoom)

    def _undone(
        self,
        before: Sheet,
        entries: dict[str, str],
        item: str | None,
        zoom: str,
        added: frozenset[int],
    ) -> Reply:
        """取り消したあとの画面。ほかの欄に打って、まだ保存していない金額は残す。"""
        sheet = self.server.work.now().sheet(before.address)
        shown = {f.item: show_entry(f.value) for f in before.figures}
        typed = {k: v for k, v in entries.items() if k != item and v != shown[k]}
        if sheet is None:
            return Reply(303, location="/")  # 交付先の一覧に無い0円に戻り、一覧から消えた
        if before.grant and (typed or added != before.added):
            notice = "取り消しました。打った金額と選んだページは、まだ保存していません"
            return self._page(200, sheet, notice, _whole(typed), zoom=zoom, added=added)
        if not typed:
            return _go(before.address, "undone", zoom)
        notice = "取り消しました。ほかの欄に打った金額は、まだ保存していません"
        return self._page(200, sheet, notice, _whole(typed), zoom=zoom)

    def _place(self) -> tuple[str, dict[str, list[str]]]:
        try:
            parts = urlsplit(self.path)
        except ValueError:
            raise Refused(404, "そのページはありません") from None
        return parts.path, parse_qs(parts.query)

    def _sheet(self, path: str) -> tuple[Sheet, str]:
        """/page/目印 か /page/目印/image。目印は、今の一覧にあるものだけ。"""
        match path.split("/"):
            case ["", "page", address, *rest] if rest in ([], ["image"]):
                sheet = self.server.work.now().sheet(address)
                if sheet:
                    return sheet, "".join(rest)
        raise Refused(404, "そのページはありません")

    def _page(
        self,
        code: int,
        sheet: Sheet,
        notice: str = "",
        entries: dict[str, str] | None = None,
        why: dict[str, str] | None = None,
        *,
        zoom: str = "1",
        added: frozenset[int] | None = None,
    ) -> Reply:
        following = self.server.work.now().next_left(sheet.address)
        if sheet.absent:
            page = absent_page(
                sheet,
                sheet.absent,
                urls=pdf_urls(),
                token=self.server.token,
                shown=self.server.work.pictures.get(sheet),
                following=following,
                zoom=zoom,
                sample=self.server.sample,
                notice=notice,
            )
            return Reply(code, page.encode())
        if sheet.grant:
            page = grant_page(
                sheet,
                sheet.grant,
                urls=pdf_urls(),
                token=self.server.token,
                following=following,
                zoom=zoom,
                sample=self.server.sample,
                notice=notice,
                entries=entries,
                why=why,
                added=added,
            )
            return Reply(code, page.encode())
        page = sheet_page(
            sheet,
            url=pdf_urls()[sheet.pdf],
            token=self.server.token,
            shown=self.server.work.pictures.get(sheet),
            following=following,
            zoom=zoom,
            sample=self.server.sample,
            notice=notice,
            entries=entries,
            why=why,
        )
        return Reply(code, page.encode())


def _go(address: str, note: str, zoom: str = "1") -> Reply:
    return Reply(303, location=f"/page/{address}?note={note}&zoom={zoom}")


def _on(now: Now, sheet: Sheet, zoom: str) -> Reply:
    """保存が済んだので、次の未確認のページへ。"""
    following = now.next_left(sheet.address)
    if following is None:
        return _go(sheet.address, "last", zoom)
    return _go(following.address, "saved", zoom)


def _whole(entries: dict[str, str]) -> dict[str, str]:
    """もう一度出してよい入力。金額でも決めた言葉でもないものは、空にする。"""
    kept = {}
    for name, text in entries.items():
        try:
            parse_entry(text)
        except ValueError:
            text = ""
        kept[name] = text
    return kept


def check_pictures() -> int:
    """全部のページを1回ずつ画像にし、できた数とかかった時間だけを出す。"""
    sheets = make_sheets(make_figures()[0])
    count: Counter[tuple[str, str]] = Counter()
    seconds: Counter[str] = Counter()
    pictures = Pictures()
    for sheet in sheets:
        name = FORM_NAMES[sheet.form]
        start = time.monotonic()
        made = pictures.get(sheet)
        seconds[name] += round(1000 * (time.monotonic() - start))
        count[name, made.text if made.png else f"画像を出せない：{made.text}"] += 1
    for (name, result), number in sorted(count.items()):
        print(f"{name}\t{result}\t{number} ページ")
    for name, total in seconds.items():
        pages = sum(n for (x, _), n in count.items() if x == name)
        print(f"{name}\t1ページ平均 {total / pages / 1000:.1f} 秒")
    return 0


def check_donation_pictures() -> int:
    """名前を見るページの全部を1回ずつ画像にし、できた数・ページの番号・時間だけを出す。"""
    pictures = Pictures()
    work = DonationWork(pictures, lambda: None)
    count: Counter[str] = Counter()
    for sheet in make_board(load_donation_reviews()).sheets:
        if not isinstance(sheet, NameSheet):
            continue
        start = time.monotonic()
        made = work.picture(sheet)
        seconds = time.monotonic() - start
        count[made.text if made.png else f"画像を出せない：{made.text}"] += 1
        if not made.png or seconds > 3:
            result = "できた" if made.png else "出せない"
            print(f"{sheet.pdf} の {sheet.page} ページ：{result}（{seconds:.1f} 秒）")
    for name, number in sorted(count.items()):
        print(f"{name}\t{number} ページ")
    return 0


def check_political() -> int:
    """政治団体の、人が見る所の数だけを、団体ごとに出す。ページは開かず、名前も出さない。"""
    desk = POLITICAL_DESK
    reviews = desk.load()
    board = make_board(reviews, desk)
    for problem in board.problems:
        print(f"要確認 {problem}")
    for view in board.views:
        mine = [s for s in board.sheets if (s.year, s.org) == view.key]
        if not mine:
            continue
        names = [s for s in mine if isinstance(s, NameSheet)]
        pairs = [s for s in mine if isinstance(s, PairSheet)]
        sums = [s for s in mine if isinstance(s, SumSheet)]
        rows = [r for s in names for r in s.rows if r.gift]
        asked = [c for c in view.groups if c.key in view.targets.names]
        # 名前の決まりでは出せないのに、人が「団体の名前だと確かめた」ので出している名前
        trusted = {
            reviews.names[spot].name
            for spot in view.used
            if reviews.names[spot].name != NOT_ORGANIZATION
            and not desk.allowed(reviews.names[spot].name)
        }
        print(
            f"{view.section.year} {view.section.org}：見る名前 {len(asked)}"
            f"（うち伏せ字 {sum(c.name is None for c in asked)}）、行 {len(rows)}"
            f"（まだ見ていない {sum(r.left for r in rows)}）、ページ {len(names)}、"
            f"似た組 {len(pairs)}（決めていない {sum(s.left for s in pairs)}、"
            f"短くて聞かない {view.targets.skipped}）、"
            f"「団体だと確かめた」印で出した名前 {len(trusted)}、"
            f"金額 {_how(sums)}"
        )
    print(f"残り {sum(1 for s in board.sheets if s.left)}件（全部で {len(board.sheets)}件）")
    return 1 if board.problems else 0


def _how(sums: list[SumSheet]) -> str:
    if not sums:
        return "見る所が無い"
    view = sums[0].view
    return SUMMED if view.summed else "検算済みにできない" if view.refused else "まだ押していない"


def main() -> int:
    parser = argparse.ArgumentParser(description="読み取りを確認して直す画面")
    choices = ["serve", "check", "check-donations", "check-political"]
    parser.add_argument("what", nargs="?", choices=choices, default="serve")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    stop_cleanly()
    sweep()  # 前に強制終了していれば、残った画像を消す
    try:
        if args.what == "check":
            return check_pictures()
        if args.what == "check-donations":
            return check_donation_pictures()
        if args.what == "check-political":
            return check_political()
        with Server(args.port) as server:
            print(f"http://127.0.0.1:{server.server_port}/ で開く。止めるときは Ctrl+C", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (FetchError, FigureError, OSError, ValueError) as error:
        # 番号（ポート）がもう使われているときも、ここに来る。表の中の言葉は出さない
        told = str(error) if isinstance(error, OSError) else tell(error)
        print(f"止めた: {told}", file=sys.stderr)
        return 1
    finally:
        stop_running()  # 画像を作っている途中でも、読み取りソフトを残さない
    return 0


if __name__ == "__main__":
    sys.exit(main())
