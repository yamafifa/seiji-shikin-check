"""寄附の名前と金額を確かめる画面の、番地と保存の受け付け。会社・団体と政治団体で1つずつ動かす。

行き先の名前・送り元・合言葉の守りは confirm_server.py が済ませてから、ここに渡す。
番地は /donations（一覧）、/donations/目印、/donations/目印/image。政治団体は /political。
"""

import re
from collections.abc import Callable, Mapping
from functools import partial

from seiji_shikin.confirm import STALE, EntryError, HalfSavedError, StaleError, pdf_urls
from seiji_shikin.confirm_donations import DonationWork, NameSheet, PairSheet, Sheet, SumSheet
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
        self._desk = work.desk
        self._token = token
        self._sample = sample

    def get(self, path: str, query: Mapping[str, list[str]]) -> Reply:
        if path == self._desk.home:
            page = board_page(self._work.now(), self._desk, sample=self._sample)
            return Reply(200, page.encode())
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
            # 保存を待つ間に止まると、今の指紋で画面を出し直す。古い窓なら、その前に断る
            if sheet.stamp != stamp:
                raise StaleError(STALE)
            if isinstance(sheet, NameSheet):
                return self._names(sheet, what, item, fields, zoom)
            if fields or item is not None:
                raise Refused(400, "読めない形です")
            return self._pair_or_sum(sheet, what, zoom)
        except StaleError as error:
            now = self._work.now().sheet(sheet.address)
            if now is None:
                raise Refused(409, MOVED) from error
            return self._page(409, now, str(error), zoom)
        except HalfSavedError as error:
            page = message_page("途中で止まりました", str(error), sample=self._sample)
            return Reply(500, page.encode())

    def _pair_or_sum(self, sheet: PairSheet | SumSheet, what: str, zoom: str) -> Reply:
        work, at = self._work, (sheet.address, sheet.stamp)
        do: Callable[[], None]
        if isinstance(sheet, PairSheet):
            keeps = {**dict(zip(KEEPS, (sheet.first, sheet.second), strict=True)), DIFFERENT: None}
            known = {name: partial(work.save_pair, *at, keep) for name, keep in keeps.items()}
            known["undo"] = partial(work.undo_pair, *at)
        else:
            known = {"all": partial(work.save_sum, *at), "undo": partial(work.undo_sum, *at)}
        if what not in known:
            raise Refused(400, "どのボタンか分かりません")
        do = known[what]
        failed = "取り消していません" if what == "undo" else "保存していません"
        try:
            do()
        except EntryError as error:
            return self._page(422, sheet, f"{failed}。{''.join(error.why.values())}", zoom)
        except (FetchError, FigureError, OSError) as error:
            return self._page(500, sheet, f"{failed}。{tell(error)}", zoom)
        # ここから後の失敗では、「保存していません」と言わない
        return self._undone(sheet, zoom) if what == "undo" else self._on(sheet, zoom)

    def _names(
        self, sheet: NameSheet, what: str, item: str | None, fields: Mapping[str, str], zoom: str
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
        if what == "undo" or item is not None:
            return self._undo_names(sheet, item, entries, checked, zoom)
        if what not in ("all", "changed"):
            raise Refused(400, "どのボタンか分かりません")
        try:
            count = self._work.save_names(
                sheet.address,
                sheet.stamp,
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
            return self._go(sheet, "stay", zoom)
        after = self._work.now().sheet(sheet.address)
        if after is not None and after.left:
            return self._go(sheet, "rest", zoom)
        shown = {r.line: r.shown for r in sheet.rows if r.gift}
        if any(text != shown.get(line) for line, text in entries.items()):
            return self._go(sheet, "look", zoom)
        return self._on(sheet, zoom)

    def _undo_names(
        self,
        sheet: NameSheet,
        item: str | None,
        entries: Mapping[int, str],
        checked: list[str],
        zoom: str,
    ) -> Reply:
        """取り消した行は元に戻し、ほかの行の、保存していない名前と印は残す。"""
        lines = {str(r.line): r.line for r in sheet.rows}
        if item is not None and item not in lines:
            raise StaleError("画面の項目が今と違うので、保存していません")
        line = None if item is None else lines[item]
        try:
            self._work.undo_names(sheet.address, sheet.stamp, line)
        except (FetchError, FigureError, OSError) as error:
            text = f"取り消していません。{tell(error)}"
            return self._page(500, sheet, text, zoom, entries, checked)
        gone = {r.line for r in sheet.rows if (r.recorded if line is None else r.line == line)}
        kept = [r for r in sheet.rows if r.gift and r.line not in gone]
        typed = {r.line: entries[r.line] for r in kept if entries.get(r.line, r.shown) != r.shown}
        marks = [f"{kind}{r.line}" for r in kept for kind in "oh" if f"{kind}{r.line}" in checked]
        after = self._work.now().sheet(sheet.address)
        saved = [f"h{r.line}" for r in kept if r.hidden]
        if not typed and marks == saved:
            return self._undone(sheet, zoom)
        # 直した先の寄附者が上位から外れると、ほかの行も見る所から外れることがある
        there = {r.line for r in after.rows if r.gift} if isinstance(after, NameSheet) else set()
        changed = {*typed, *(int(mark[1:]) for mark in {*marks} ^ {*saved})}
        note = "取り消しました。"
        if changed & there:
            note += "ほかの行の、打った名前と付けた印は、まだ保存していません。"
        if lost := sorted(changed - there):
            where = "・".join(map(str, lost))
            note += f"{where}行目は見る所から外れたので、打った名前と付けた印は残っていません。"
        if isinstance(after, NameSheet):
            return self._page(200, after, note, zoom, typed, marks)
        return Reply(200, message_page("取り消しました", note, sample=self._sample).encode())

    def _undone(self, sheet: Sheet, zoom: str) -> Reply:
        """記録だけが残っていた画面は、取り消すと一覧から消える。"""
        if self._work.now().sheet(sheet.address) is None:
            return Reply(303, location=self._desk.home)
        return self._go(sheet, "undone", zoom)

    def _on(self, sheet: Sheet, zoom: str) -> Reply:
        """保存が済んだので、次の未確認の所へ。"""
        board = self._work.now()
        following = board.next_left(sheet.address)
        if following:
            return self._go(following, "saved", zoom)
        if board.sheet(sheet.address):
            return self._go(sheet, "last", zoom)
        return Reply(303, location=self._desk.home)

    def _go(self, sheet: Sheet, note: str, zoom: str) -> Reply:
        return Reply(303, location=f"{self._desk.home}/{sheet.address}?note={note}&zoom={zoom}")

    def _sheet(self, path: str) -> tuple[Sheet, str]:
        """目印は、今の一覧にあるものだけ。"""
        home = self._desk.home.removeprefix("/")
        match path.split("/"):
            case ["", first, address, *rest] if first == home and rest in ([], ["image"]):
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
                self._desk,
                url=pdf_urls()[sheet.pdf],
                token=self._token,
                shown=self._work.picture(sheet),
                sample=self._sample,
                following=following,
                zoom=zoom,
                notice=notice,
                entries=entries,
                checked=checked,
                why=why,
            )
        elif isinstance(sheet, PairSheet):
            page = pair_page(
                sheet,
                self._desk,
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
                self._desk,
                token=self._token,
                sample=self._sample,
                following=following,
                zoom=zoom,
                notice=notice,
            )
        return Reply(code, page.encode())
