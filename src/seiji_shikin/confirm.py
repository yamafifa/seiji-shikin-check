"""確認の画面の中身：見比べるページの一覧、ページの画像、確認・直し・取り消しの保存。

画面（HTML）は confirm_html.py、手元のサーバーは confirm_server.py。
保存するのは人が見比べた記録（data/readings/reviews.tsv）だけで、数字と画面のデータは、いつも作り直す。
"""

import hashlib
import io
import json
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import cv2
from PIL import Image, ImageOps

from seiji_shikin.amounts import render_amount_page
from seiji_shikin.collect import FILES_FILE, LOCAL, MANIFEST_FILE, SOURCES_FILE
from seiji_shikin.fetch import one_writer, write_whole
from seiji_shikin.figures import SEEN, Checked, Figure, FigureError, State, Value, save_figures
from seiji_shikin.ocr import OcrError
from seiji_shikin.pages import LayoutError, render_table_page
from seiji_shikin.reading import Form
from seiji_shikin.readings import make_figures
from seiji_shikin.reviews import Basis, Key, Review, is_stated, load_reviews, save_reviews
from seiji_shikin.screen import SCREEN_FILE, make_from_files, screen_bytes
from seiji_shikin.sorting import (
    DONORS_FILE,
    FORMS_FILE,
    PDFS,
    SEEN_FILE,
    NotConfirmedError,
    require_readable,
)

FORMS = (Form.SUMMARY, Form.EXPENSE, Form.BUSINESS)
_DPI = 200
_KEEP = 4  # 覚えておく画像の数。メモリの中だけ
_MOST_DIGITS = 15


STALE = (
    "開いたあとに数字か状態が変わったので、保存していません。今の内容です。"
    "ボタンを2回押したときは、1回目で保存できています"
)


class StaleError(Exception):
    """画面を開いたあとに、数字かページが変わっている。何も保存していない。"""


class HalfSavedError(Exception):
    """人の記録は書いたが、数字か画面のデータを書けなかった。作り直せばそろう。"""


class RestartError(Exception):
    """仕分けの一覧か台帳が変わったので、サーバーを動かし直すまで、何もできない。"""


class EntryError(Exception):
    """入れた値が、金額でも決めた言葉でもない。why は項目から理由。打った文字は入れない。"""

    def __init__(self, why: dict[str, str]) -> None:
        super().__init__("保存していない。直してから、もう一度押す")
        self.why = why


@dataclass(frozen=True)
class Sheet:
    """見比べる1ページと、そこから読んだ数字。number は一覧の中の番号。"""

    number: int
    year: str
    org: str
    form: Form
    pdf: str
    page: int
    sha256: str
    figures: tuple[Figure, ...]
    borrowed: tuple[Figure, ...]  # このページを出典に借りているだけの数字。確認には入らない

    @property
    def left(self) -> int:
        return sum(f.status not in SEEN for f in self.figures)

    @property
    def checked(self) -> Checked:
        """いちばん悪い検算の結果。"""
        found = {f.checked for f in self.figures}
        order = (Checked.MISMATCH, Checked.UNKNOWN, Checked.MATCH)
        return next((c for c in order if c in found), Checked.NO_FORMULA)

    @property
    def doubtful(self) -> bool:
        return self.checked in (Checked.MISMATCH, Checked.UNKNOWN)

    @property
    def stamp(self) -> str:
        """今の中身の指紋。画面を開いたときと同じかを、保存の前に確かめる。"""
        parts = [self.pdf, self.page, self.sha256]
        for f in self.figures:
            parts += [f.item, f.value, f.status, *f.previous]
        return hashlib.sha256("\t".join(map(str, parts)).encode()).hexdigest()


def make_sheets(figures: Iterable[Figure]) -> list[Sheet]:
    pages: dict[tuple[str, str, Form, str, int, str], list[Figure]] = {}
    borrowed: dict[tuple[str, int], list[Figure]] = {}
    for f in figures:
        if f.borrowed:
            borrowed.setdefault((f.pdf, f.page), []).append(f)
        elif f.form in FORMS:
            pages.setdefault((f.year, f.org, f.form, f.pdf, f.page, f.sha256), []).append(f)
    return [
        Sheet(number, *key, tuple(found), tuple(borrowed.get((key[3], key[4]), ())))
        for number, (key, found) in enumerate(pages.items(), start=1)
    ]


# ---- 画像


WHOLE_PAGE, MONEY_ONLY = "ページ全体", "金額の欄だけ"


def picture(sheet: Sheet) -> tuple[Image.Image, str]:
    """人が見る画像と、どの道で作ったか。

    どの道でも断られたら、LayoutError か NotConfirmedError か OcrError。

    総括表と支出の表は、ページ全体。寄附の明細かもしれないと断られたら、金額の欄だけ。
    事業収入は、事業の名前や備考に人の名前が載りうるので、いつも金額の欄だけ。
    """
    path = PDFS / sheet.pdf
    if sheet.form is not Form.BUSINESS:
        try:
            return render_table_page(path, sheet.page, _DPI), WHOLE_PAGE
        except LayoutError:
            pass
    return _close(render_amount_page(path, sheet.page, _DPI)), MONEY_ONLY


def _close(image: Image.Image) -> Image.Image:
    """まわりの白い所を切り、数字を大きく見せる。"""
    box = ImageOps.invert(image).getbbox()
    return ImageOps.expand(image.crop(box), 20, 255) if box else image


@dataclass(frozen=True)
class Shown:
    """画面に出す1枚。png が空なら出せないページで、text はその理由。あれば、どの道で作ったか。"""

    png: bytes
    text: str


def _why(error: Exception) -> str:
    """画像を出せない理由の種類だけ。元のエラーの文は、読んだ字やファイルの道が入りうるので出さない。"""
    if isinstance(error, NotConfirmedError):
        return "開いてよいページか、PDF が前と同じかを確かめられない"
    if isinstance(error, LayoutError):
        return "人の名前が写るかもしれない形か、金額の欄が分からない形"
    if isinstance(error, OcrError):
        return "名前を確かめる読み取りソフトが動かない"
    if isinstance(error, FileNotFoundError):
        return "手元に PDF が無い"
    return "PDF を画像にできない"


class Pictures:
    """画像をメモリの中だけに少し覚える。

    PDF の部品は、同時に2つの処理から使えないので、1枚ずつ作る。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kept: dict[tuple[str, int, str], Shown] = {}

    def get(self, sheet: Sheet) -> Shown:
        key = sheet.pdf, sheet.page, sheet.sha256
        with self._lock:
            try:
                # 覚えている画像でも、開いてよいページか、PDF が替わっていないかを毎回確かめる
                require_readable(PDFS / sheet.pdf, sheet.page, int(sheet.form))
                if key not in self._kept:
                    file = io.BytesIO()
                    image, how = picture(sheet)
                    image.save(file, "PNG")
                    while len(self._kept) >= _KEEP:
                        del self._kept[next(iter(self._kept))]
                    self._kept[key] = Shown(file.getvalue(), how)
            except (
                *(LayoutError, NotConfirmedError, OcrError, OSError, ValueError),
                *(RuntimeError, cv2.error),  # PDF の部品と画像の部品の失敗
            ) as error:
                self._kept.pop(key, None)
                return Shown(b"", _why(error))
            return self._kept[key]


# ---- 今の数字


_WATCHED = (FORMS_FILE, DONORS_FILE, SEEN_FILE, FILES_FILE, MANIFEST_FILE, SOURCES_FILE)


def _marks() -> list[tuple[int, int] | None]:
    found: list[tuple[int, int] | None] = []
    for path in _WATCHED:
        try:
            stat = path.stat()
            found.append((stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            found.append(None)
    return found


@dataclass(frozen=True)
class Now:
    sheets: list[Sheet]
    problems: list[str]

    def sheet(self, number: int) -> Sheet | None:
        return self.sheets[number - 1] if 1 <= number <= len(self.sheets) else None

    def next_left(self, after: int = 0) -> Sheet | None:
        """after 番より後ろの、まだ見ていない数字のあるページ。無ければ始めに戻って探す。"""
        order = [*self.sheets[after:], *self.sheets[: max(after - 1, 0)]]
        return next((s for s in order if s.left), None)


class Work:
    """画面1つ分の仕事。どの操作でも、いつもファイルから今の数字を作り直す。"""

    def __init__(self) -> None:
        self.pictures = Pictures()
        self._started = _marks()

    def _check(self) -> None:
        # 仕分けの一覧は、始めの1回だけ読んで覚えている
        if _marks() != self._started:
            raise RestartError("仕分けの一覧か台帳が変わりました。止めて、動かし直してください")

    def now(self) -> Now:
        self._check()
        figures, problems, missing = make_figures()
        problems += [f"数字が1つも無い: {where}" for where in missing]
        return Now(make_sheets(figures), problems)

    def confirm(
        self, number: int, stamp: str, entries: Mapping[str, str], *, everything: bool
    ) -> int:
        """人が見た値を記録する。戻り値は、記録した数字の数。

        everything が無ければ、画面の値から変えた所だけ。あれば、変えていない所も「見た」とする。
        「読めない」のままの数字は、どちらでも記録しない。
        """
        with one_writer(LOCAL):
            sheet, reviews = self._open(number, stamp)
            values = _parse(sheet, entries)
            # 記録に残す「読み」は、人の値を当てる前のもの
            plain = {f.key: f.value for f in make_figures([])[0]}
            found = {}
            for f in sheet.figures:
                value = values.get(f.item, f.value)
                if value == f.value and not everything:
                    continue
                if is_stated(value):
                    at = sheet.pdf, sheet.page, sheet.sha256
                    found[f.key] = Review(*f.key, plain[f.key], value, Basis.PAGE, *at)
            if found:
                self._save({**reviews, **found})
        return len(found)

    def undo(self, number: int, stamp: str, item: str | None = None) -> int:
        """ページ全部か1つの項目の記録を消し、元の読みと「未確認」に戻す。"""
        with one_writer(LOCAL):
            sheet, reviews = self._open(number, stamp)
            keys = {f.key for f in sheet.figures if f.status in SEEN and item in (None, f.item)}
            if keys:
                self._save({k: r for k, r in reviews.items() if k not in keys})
        return len(keys)

    def _open(self, number: int, stamp: str) -> tuple[Sheet, dict[Key, Review]]:
        self._check()
        reviews = load_reviews()
        sheet = Now(make_sheets(make_figures(reviews.values())[0]), []).sheet(number)
        if sheet is None or sheet.stamp != stamp:
            raise StaleError(STALE)
        return sheet, reviews

    @staticmethod
    def _save(reviews: Mapping[Key, Review]) -> None:
        """全部を作り終えてから、記録・数字・画面のデータの順に書く。

        途中で止まっても、記録が先にあるので、readings build と screen を動かせばそろう。
        """
        figures, _, missing = make_figures(reviews.values())
        if missing:
            raise FigureError(f"数字が1つも無い所があるので、保存していない: {missing[0]}")
        screen = screen_bytes(make_from_files(figures))
        save_reviews(reviews.values())
        try:
            save_figures(figures)
            write_whole(SCREEN_FILE, screen)
        except OSError:
            raise HalfSavedError(
                "記録は書き終わりましたが、数字を作り直せませんでした。端末で readings build と "
                "screen を順に動かすと、そろいます（README の「読み取りを確認して直す画面」）"
            ) from None


# ---- 入れた値

_PLAIN = re.compile(r"0|[1-9][0-9]*")
_COMMAS = re.compile(r"[1-9][0-9]{0,2}(,[0-9]{3})+")


def parse_entry(text: str) -> Value:
    """0以上の金額か「空欄」か「不明」。ほかは ValueError（理由だけで、打った文字は入れない）。"""
    text = text.strip(" ")
    if text in (State.BLANK, State.STATED_UNKNOWN):
        return State(text)
    if not text:
        raise ValueError("何も入っていません。報告書の欄が空なら「空欄」と入れてください")
    if not (_PLAIN.fullmatch(text) or _COMMAS.fullmatch(text)):
        raise ValueError("半角の数字（0以上）か、「空欄」「不明」のどれかを入れてください")
    digits = text.replace(",", "")
    if len(digits) > _MOST_DIGITS:
        raise ValueError("けたが多すぎます")
    return int(digits)


def show_entry(value: Value) -> str:
    """入力の欄に始めから入れておく形。読めなかった所は空にする。"""
    if isinstance(value, State):
        return str(value) if is_stated(value) else ""
    return f"{value:,}"


def _parse(sheet: Sheet, entries: Mapping[str, str]) -> dict[str, Value]:
    if set(entries) != {f.item for f in sheet.figures}:
        raise StaleError("画面の項目が今と違うので、保存していません")
    values, why = {}, {}
    for f in sheet.figures:
        text = entries[f.item]
        if not text.strip(" ") and not is_stated(f.value):
            continue  # 「読めない」のまま、手を付けていない
        try:
            values[f.item] = parse_entry(text)
        except ValueError as error:
            why[f.item] = str(error)
    if why:
        raise EntryError(why)
    return values


def pdf_urls() -> dict[str, str]:
    """PDF から、総務省の URL。"""
    raw = json.loads(MANIFEST_FILE.read_text("utf-8"))
    return {name: str(x["url"]) for name, x in raw.items()}
