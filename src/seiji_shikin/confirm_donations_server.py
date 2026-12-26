"""会社・団体の寄附の名前と金額を確かめる画面の、番地と保存の受け付け。

行き先の名前・送り元・合言葉の守りは confirm_server.py が済ませてから、ここに渡す。
番地は /donations（一覧）、/donations/目印、/donations/目印/image。
"""

import re
from collections.abc import Mapping

from seiji_shikin.confirm import EntryError, HalfSavedError, StaleError, pdf_urls
from seiji_shikin.confirm_donations import DonationWork, NameSheet, PairSheet, Sheet
from seiji_shikin.confirm_donations_html import (
    DIFFERENT,
    KEEPS,
    board_page,
    names_page,
    pair_page,
    sum_page,
)
from seiji_shikin.confirm_html import ZOOMS, message_page
from seiji_shikin.confirm_reply import MOVED, Refused, Reply, tell
from seiji_shikin.fetch import FetchError
from seiji_shikin.figures import FigureError

_NOTES = {
    "saved": "保存しました。次の所です",
    "stay": "保存しました",
    "look": "保存しました。直した名前を、報告書ともう一度見比べてください",
    "rest": "保存しました。まだ見ていない名前があります。報告書を見て、名前か印を入れてください",
    "undone": "取り消しました",
    "last": "保存しました。残りは0です。一覧で「要確認」が無いかを見てください",
}
_FIELD = re.compile(r"([noh])([1-9][0-9]{0,3})")


class DonationPages:
    def __init__(self, work: DonationWork, token: str, *, sample: bool) -> None:
        self._work = work
        self._token = token
        self._sample = sample

    def get(self, path: str, query: Mapping[str, list[str]]) -> Reply:
        if path == "/donations":
            return Reply(200, board_page(self._work.now(), sample=self._sample).encode())
        sheet, rest = self._sheet(path)
        if rest == "image":
            png = self._work.picture(sheet).png if isinstance(sheet, NameSheet) else b""
            if not png:
                raise Refused(404, "このページは、画像を出せません")
            return Reply(200, png, "image/png")
        zoom = query.get("zoom", ["1"])[0]
        note = _NOTES.get(query.get("note", [""])[0], "")
        return self._page(200, sheet, note, zoom if zoom in ZOOMS else "1")

    def post(self, path: str, fields: dict[str, str]) -> Reply:
        try:
            sheet, rest = self._sheet(path)
        except Refused:
            raise Refused(409, MOVED) from None  # 一覧から消えた
        if rest:
            raise Refused(404, "そのページはありません")
        stamp, what = fields.pop("stamp", ""), fields.pop("do", "")
        item, zoom = fields.pop("item", None), fields.pop("zoom", "1")
        if zoom not in ZOOMS:
            raise Refused(400, "読めない形です")
        try:
            if isinstance(sheet, NameSheet):
                return self._names(sheet, stamp, what, item, fields, zoom)
            if fields or item is not None:
                raise Refused(400, "読めない形です")
            if what == "undo":
                undo = self._work.undo_pair if isinstance(sheet, PairSheet) else self._work.undo_sum
                undo(sheet.address, stamp)
                return self._undone(sheet, zoom)
            if isinstance(sheet, PairSheet):
                keeps = dict(zip(KEEPS, (sheet.first, sheet.second), strict=True))
                if what not in (*keeps, DIFFERENT):
                    raise Refused(400, "どのボタンか分かりません")
                self._work.save_pair(sheet.address, stamp, keeps.get(what))
            elif what == "all":
                self._work.save_sum(sheet.address, stamp)
            else:
                raise Refused(400, "どのボタンか分かりません")
            return self._on(sheet, zoom)
        except StaleError as error:
            now = self._work.now().sheet(sheet.address)
            if now is None:
                raise Refused(409, MOVED) from error
            return self._page(409, now, str(error), zoom)
        except EntryError as error:  # 名前の画面の分は _names が返す
            return self._page(422, sheet, "保存していません。" + "".join(error.why.values()), zoom)
        except HalfSavedError as error:
            page = message_page("途中で止まりました", str(error), sample=self._sample)
            return Reply(500, page.encode())
        except (FetchError, FigureError, OSError) as error:
            return self._page(500, sheet, f"保存していません。{tell(error)}", zoom)

    def _names(
        self,
        sheet: NameSheet,
        stamp: str,
        what: str,
        item: str | None,
        fields: Mapping[str, str],
        zoom: str,
    ) -> Reply:
        found = {name: _FIELD.fullmatch(name) for name in fields}
        if None in found.values():
            raise StaleError("画面の項目が今と違うので、保存していません")
        kinds: dict[str, dict[int, str]] = {"n": {}, "o": {}, "h": {}}
        for name, match in found.items():
            assert match
            kinds[match[1]][int(match[2])] = fields[name]
        entries = kinds["n"]
        checked = [name for name in fields if name[0] != "n"]
        shown = {r.line: r.shown for r in sheet.rows if r.gift}
        if what == "undo" or item is not None:
            lines = {str(r.line): r.line for r in sheet.rows}
            if item is not None and item not in lines:
                raise StaleError("画面の項目が今と違うので、保存していません")
            line = None if item is None else lines[item]
            self._work.undo_names(sheet.address, stamp, line)
            typed = {k: v for k, v in entries.items() if k != line and k in shown and v != shown[k]}
            after = self._work.now().sheet(sheet.address)
            if typed and isinstance(after, NameSheet):
                note = "取り消しました。ほかの欄に打った名前は、まだ保存していません"
                return self._page(200, after, note, zoom, typed, checked)
            return self._undone(sheet, zoom)
        if what not in ("all", "changed"):
            raise Refused(400, "どのボタンか分かりません")
        try:
            count = self._work.save_names(
                sheet.address,
                stamp,
                entries,
                organizations=kinds["o"].keys(),
                hidden=kinds["h"].keys(),
                everything=what == "all",
            )
        except EntryError as error:
            # 打った名前は、直してもらうためにそのまま返す。ほかの人には見えず、どこにも残さない
            return self._page(422, sheet, str(error), zoom, entries, checked, error.why)
        except (FetchError, FigureError, OSError) as error:
            text = f"保存していません。{tell(error)}"
            return self._page(500, sheet, text, zoom, entries, checked)
        if not count:
            text = "見た名前がありません" if what == "all" else "変えた所がありません"
            return self._page(200, sheet, text, zoom, entries, checked)
        if what == "changed":
            return _go(sheet, "stay", zoom)
        after = self._work.now().sheet(sheet.address)
        if after is not None and after.left:
            return _go(sheet, "rest", zoom)
        if any(text != shown.get(line) for line, text in entries.items()):
            return _go(sheet, "look", zoom)
        return self._on(sheet, zoom)

    def _undone(self, sheet: Sheet, zoom: str) -> Reply:
        """記録だけが残っていた画面は、取り消すと一覧から消える。"""
        if self._work.now().sheet(sheet.address) is None:
            return Reply(303, location="/donations")
        return _go(sheet, "undone", zoom)

    def _on(self, sheet: Sheet, zoom: str) -> Reply:
        """保存が済んだので、次の未確認の所へ。"""
        board = self._work.now()
        following = board.next_left(sheet.address)
        if following:
            return _go(following, "saved", zoom)
        if board.sheet(sheet.address):
            return _go(sheet, "last", zoom)
        return Reply(303, location="/donations")

    def _sheet(self, path: str) -> tuple[Sheet, str]:
        """目印は、今の一覧にあるものだけ。"""
        match path.split("/"):
            case ["", "donations", address, *rest] if rest in ([], ["image"]):
                sheet = self._work.now().sheet(address)
                if sheet:
                    return sheet, "".join(rest)
        raise Refused(404, "そのページはありません")

    def _page(
        self,
        code: int,
        sheet: Sheet,
        notice: str,
        zoom: str,
        entries: Mapping[int, str] | None = None,
        checked: list[str] | None = None,
        why: Mapping[str, str] | None = None,
    ) -> Reply:
        following = self._work.now().next_left(sheet.address)
        if isinstance(sheet, NameSheet):
            page = names_page(
                sheet,
                url=pdf_urls()[sheet.pdf],
                token=self._token,
                shown=self._work.picture(sheet),
                sample=self._sample,
                following=following,
                zoom=zoom,
                notice=notice,
                entries=entries,
                checked=checked or (),
                why=why,
            )
        elif isinstance(sheet, PairSheet):
            page = pair_page(
                sheet,
                urls=pdf_urls(),
                token=self._token,
                sample=self._sample,
                following=following,
                zoom=zoom,
                notice=notice,
            )
        else:
            page = sum_page(
                sheet,
                token=self._token,
                sample=self._sample,
                following=following,
                zoom=zoom,
                notice=notice,
            )
        return Reply(code, page.encode())


def _go(sheet: Sheet, note: str, zoom: str) -> Reply:
    return Reply(303, location=f"/donations/{sheet.address}?note={note}&zoom={zoom}")
