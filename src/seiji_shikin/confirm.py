"""確認の画面の中身：見比べるページの一覧、ページの画像、確認・直し・取り消しの保存。

画面（HTML）は confirm_html.py、手元のサーバーは confirm_server.py。
保存するのは人が見比べた記録だけで、数字と画面のデータは、いつも作り直す。
記録は data/readings/reviews.tsv。読んだ政党交付金だけは data/readings/grants.tsv の person の行。
"""

import hashlib
import io
import json
import re
import threading
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from itertools import pairwise

import cv2
from PIL import Image, ImageOps

from seiji_shikin.amounts import render_amount_page
from seiji_shikin.collect import (
    FILES_FILE,
    LOCAL,
    MANIFEST_FILE,
    SOURCES_FILE,
    Sources,
    load_sources,
)
from seiji_shikin.fetch import one_writer, write_whole
from seiji_shikin.figures import (
    GRANT,
    SEEN,
    Checked,
    Figure,
    FigureError,
    State,
    Value,
    save_figures,
)
from seiji_shikin.grants import (
    Grant,
    GrantView,
    IncomePage,
    PageRead,
    Reader,
    add_reads,
    grant_views,
    income_pages,
    load_grants,
    load_reads,
    save_reads,
    without_person,
)
from seiji_shikin.ocr import OcrError
from seiji_shikin.pages import LayoutError, render_table_page
from seiji_shikin.reading import Form
from seiji_shikin.readings import make_figures
from seiji_shikin.reviews import (
    Basis,
    Key,
    Review,
    is_stated,
    load_reviews,
    page_mark,
    save_reviews,
)
from seiji_shikin.screen import SCREEN_FILE, make_from_files, screen_bytes
from seiji_shikin.sorting import (
    DONORS_FILE,
    FORMS_FILE,
    OTHER_INCOME,
    PDFS,
    SEEN_FILE,
    NotConfirmedError,
    Page,
    load_all,
    require_readable,
)
from seiji_shikin.unsorted import AMOUNTS_FILE, ANSWERS_FILE

FORMS = (Form.SUMMARY, Form.EXPENSE, Form.BUSINESS)  # 画像を出すのは、この3つだけ
ADDED = "足したページ"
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
class Look:
    """報告書に無いことを確かめるために見る1ページ。form が None なら、様式の番号が分からない。"""

    pdf: str
    page: int
    form: int | None
    unclear: bool = False  # 政党交付金の行があるか、ソフトでは言えない


@dataclass(frozen=True)
class Absence:
    """報告書にページが無い（か、交付先の一覧に無い）数字を、人が確かめるときに見る所。"""

    looks: tuple[Look, ...] = ()
    table: str = ""  # その年の公表額の表の URL。ここから下は、政党交付金だけ
    name: str = ""  # その表に無いことを見る名前
    fund: str = ""  # 政治資金団体なら、その党の名前
    has_pages: bool = False  # looks が「その他の収入」のページか。無ければ、番号が飛ぶ所の前後
    unsure: tuple[str, ...] = ()  # looks のうち、行があるかソフトでは言えないページの目印
    recorded: bool = False  # この画面で前に確かめた記録がある。今は使っていないものも含む


def address(year: str, org: str, form: Form, *, absent: bool = False) -> str:
    """画面の番地に使う目印。一覧の中の順番と違い、ほかの数字が増えても減っても変わらない。"""
    name = hashlib.sha256(org.encode()).hexdigest()[:12]
    return f"{year}-{form}{'-none' if absent else ''}-{name}"


@dataclass(frozen=True)
class Sheet:
    """見比べる1ページと、そこから読んだ数字。

    政党交付金だけは、1つの団体・年の合計1つで、いくつかのページにまたがる。grant に見る所を持つ。
    absent があれば、ページが無い数字。1つの理由の数字だけを持ち、出典は総括表のページを借りている。
    """

    year: str
    org: str
    form: Form
    pdf: str
    page: int
    sha256: str
    figures: tuple[Figure, ...]
    borrowed: tuple[Figure, ...]  # このページを出典に借りているだけの数字。確認には入らない
    grant: GrantView | None = None
    absent: Absence | None = None

    @property
    def address(self) -> str:
        return address(self.year, self.org, self.form, absent=self.absent is not None)

    @property
    def pictured(self) -> Form | None:
        """画像にするページの様式。None なら、人の名前が載りうるなどの理由で、画像にしない。"""
        if self.absent:  # 支出の表が無い数字は、総括表の「支出総額」を見る
            return Form.SUMMARY if self.form is Form.EXPENSE else None
        return self.form if self.form in FORMS else None

    @property
    def undecided(self) -> bool:
        """ページが無い数字のうち、0円と言えないもの。"""
        return self.absent is not None and any(f.value != 0 for f in self.figures)

    @property
    def confirmable(self) -> bool:
        """ページが無い数字を、0円と確かめられるか。見る所が決まらなければ、確かめられない。"""
        if self.absent is None or self.undecided:
            return False
        return self.form is Form.EXPENSE or bool(self.absent.looks)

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
        return self.checked in (Checked.MISMATCH, Checked.UNKNOWN) or self.undecided

    @property
    def stamp(self) -> str:
        """今の中身の指紋。画面を開いたときと同じかを、保存の前に確かめる。"""
        parts = [self.pdf, self.page, self.sha256]
        for f in self.figures:
            parts += [f.item, f.value, f.status, f.method, *f.more, *f.previous]
        if self.grant:
            parts.append(self.grant)  # 公表額・その6のページと指紋・読みのどれが変わっても違う
        if self.absent:
            parts.append(self.absent)  # 見る所が変われば、前に見たことにならない
        return hashlib.sha256("\t".join(map(str, parts)).encode()).hexdigest()

    @property
    def added(self) -> frozenset[int]:
        """政党交付金：合計に足したページ（grant.pages の中の位置）。合計が決まっていなければ空。"""
        if self.grant is None:
            return frozenset()
        f = self.figures[0]
        if isinstance(f.value, State):
            return frozenset()
        return _positions(self.grant, f)

    @property
    def others(self) -> tuple[IncomePage, ...]:
        """政党交付金：合計のページのほかに見る所。"""
        if self.grant is None:
            return ()
        shown = _positions(self.grant, self.figures[0])
        doubtful = {*self.grant.unclear, *self.grant.with_rows}
        return tuple(p for i, p in enumerate(self.grant.pages) if i not in shown and p in doubtful)

    @property
    def without_rows(self) -> tuple[IncomePage, ...]:
        """政党交付金：ソフトが行が無いと読んだページ。見落としもありうるので、これも見られるようにする。"""
        if self.grant is None:
            return ()
        shown = _positions(self.grant, self.figures[0])
        others = self.others
        return tuple(
            p for i, p in enumerate(self.grant.pages) if i not in shown and p not in others
        )


def _positions(grant: GrantView, f: Figure) -> frozenset[int]:
    pages = {(f.pdf, page) for page in (f.page, *f.more)}
    return frozenset(i for i, p in enumerate(grant.pages) if (p.pdf, p.page) in pages)


Group = tuple[str, str]


def _next_pages(pages: list[Page], summary: int) -> list[Page]:
    """総括表のすぐ後ろから、その4より後ろの様式のページまで。事業収入（その3）が入るはずの所。"""
    found = []
    for page in pages[summary + 1 :]:
        found.append(page)
        if page.form is not None and page.form > int(Form.BUSINESS):
            break
    return found


def _around_other_income(pages: list[Page]) -> list[Page]:
    """「その他の収入」（その6）が1つも無いとき、入るはずの所の前後。番号が6を飛びこえる所。"""
    known = [(i, p.form) for i, p in enumerate(pages) if p.form is not None]
    chosen: set[int] = set()
    for (i, before), (j, after) in pairwise(known):
        if before < OTHER_INCOME < after:
            chosen |= set(range(i, j + 1))
    return [pages[i] for i in sorted(chosen)]


def find_absences(
    figures: Iterable[Figure],
    pages: Mapping[Group, list[Page]],
    sources: Sources,
    grants: Mapping[Group, Grant],
    views: Mapping[Group, GrantView],
) -> dict[tuple[str, str, Form], Absence]:
    """ページが無い数字の、理由（年・団体・様式）ごとの見る所。"""
    tables = {grant.year: grant.url for grant in grants.values()}
    found: dict[tuple[str, str, Form], Absence] = {}
    for f in figures:
        key = f.year, f.org, f.form
        if not f.borrowed or key in found:
            continue
        mine = pages[f.year, f.org]
        unknown = [p for p in mine if p.form is None]
        if f.form is Form.BUSINESS:
            summary = next(i for i, p in enumerate(mine) if (p.pdf, p.page) == (f.pdf, f.page))
            looks = _next_pages(mine, summary)
            looks += [p for p in mine if p.form in (None, int(Form.BUSINESS)) and p not in looks]
            found[key] = Absence(_looks(looks))
        elif f.form is Form.INCOME:
            own = [p for p in mine if p.form == OTHER_INCOME]
            looks = own or _around_other_income(mine)
            looks += [p for p in unknown if p not in looks]
            fund = sources.funds.get(f.org, "")
            name = f.org if fund else sources.parties.get(f.org, f.org)
            view = views[f.year, f.org]
            unclear = *view.unclear, *view.unnumbered
            unsure = tuple(page_mark(p.pdf, p.page, p.sha256) for p in unclear)
            seen = _looks(looks, {(p.pdf, p.page) for p in unclear})
            found[key] = Absence(seen, tables[f.year], name, fund, bool(own), unsure)
        else:
            found[key] = Absence()
    return found


def _looks(pages: Iterable[Page], unclear: Collection[tuple[str, int]] = ()) -> tuple[Look, ...]:
    return tuple(Look(p.pdf, p.page, p.form, (p.pdf, p.page) in unclear) for p in pages)


def make_sheets(
    figures: Iterable[Figure],
    views: Mapping[Group, GrantView] | None = None,
    absences: Mapping[tuple[str, str, Form], Absence] | None = None,
) -> list[Sheet]:
    """画像で見比べるページの一覧。views があれば政党交付金、absences があれば無い数字も。"""
    grants = []
    none: dict[tuple[str, str, Form], list[Figure]] = {}
    pages: dict[tuple[str, str, Form, str, int, str], list[Figure]] = {}
    borrowed: dict[tuple[str, int], list[Figure]] = {}
    for f in figures:
        if f.borrowed:
            borrowed.setdefault((f.pdf, f.page), []).append(f)
            none.setdefault((f.year, f.org, f.form), []).append(f)
        elif f.form in FORMS:
            pages.setdefault((f.year, f.org, f.form, f.pdf, f.page, f.sha256), []).append(f)
        elif views is not None:
            grants.append(f)
    sheets = [
        Sheet(*key, tuple(found), tuple(borrowed.get((key[3], key[4]), ())))
        for key, found in pages.items()
    ]
    for f in grants:
        place = f.year, f.org, f.form, f.pdf, f.page, f.sha256
        view = (views or {})[f.year, f.org]
        sheets.append(Sheet(*place, (f,), (), view))
    if absences is not None:
        for reason, found in none.items():
            f = found[0]
            at = f.pdf, f.page, f.sha256
            sheets.append(Sheet(*reason, *at, tuple(found), (), None, absences[reason]))
    return sheets


# ---- 画像


WHOLE_PAGE, MONEY_ONLY = "ページ全体", "金額の欄だけ"


def picture(sheet: Sheet) -> tuple[Image.Image, str]:
    """人が見る画像と、どの道で作ったか。

    どの道でも断られたら、LayoutError か NotConfirmedError か OcrError。

    総括表と支出の表は、ページ全体。寄附の明細かもしれないと断られたら、金額の欄だけ。
    事業収入は、事業の名前や備考に人の名前が載りうるので、いつも金額の欄だけ。
    """
    path = PDFS / sheet.pdf
    if sheet.pictured is not Form.BUSINESS:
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
        form = sheet.pictured
        if form is None:  # その6の摘要や、寄附の内訳には、人の名前が載りうる
            return Shown(b"", "このページは、画像にしない")
        return self.take(
            (sheet.pdf, sheet.page, sheet.sha256),
            lambda: require_readable(PDFS / sheet.pdf, sheet.page, int(form)),
            lambda: picture(sheet),
        )

    def take(
        self,
        key: tuple[str, int, str],
        require: Callable[[], None],
        make: Callable[[], tuple[Image.Image, str]],
    ) -> Shown:
        """key は PDF・ページ・中身の指紋。require は、開いてよいページかの確かめ。"""
        with self._lock:
            try:
                # 覚えている画像でも、開いてよいページか、PDF が替わっていないかを毎回確かめる
                require()
                if key not in self._kept:
                    file = io.BytesIO()
                    image, how = make()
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


_WATCHED = (
    *(FORMS_FILE, DONORS_FILE, SEEN_FILE, FILES_FILE, MANIFEST_FILE, SOURCES_FILE),
    *(ANSWERS_FILE, AMOUNTS_FILE),  # 「不明」のページを、政治団体のページと決めたもの
)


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

    def sheet(self, address: str) -> Sheet | None:
        return next((s for s in self.sheets if s.address == address), None)

    def next_left(self, after: str = "") -> Sheet | None:
        """after より後ろの、まだ見ていない数字のあるページ。無ければ始めに戻って探す。"""
        at = next((i for i, s in enumerate(self.sheets) if s.address == after), None)
        order = self.sheets if at is None else [*self.sheets[at + 1 :], *self.sheets[:at]]
        return next((s for s in order if s.left), None)

    @property
    def doubts(self) -> int:
        """「要確認」の数。知らせと、数字の食い違いや決まらない数字のあるページ。"""
        return len(self.problems) + sum(s.doubtful for s in self.sheets)

    @property
    def finished(self) -> bool:
        """全部見終わったか。「残り」と「要確認」の両方が0のときだけ。"""
        return bool(self.sheets) and self.next_left() is None and not self.doubts


class Work:
    """画面1つ分の仕事。どの操作でも、いつもファイルから今の数字を作り直す。"""

    def __init__(self) -> None:
        self.pictures = Pictures()
        self._started = _marks()

    def check_lists(self) -> None:
        # 仕分けの一覧は、始めの1回だけ読んで覚えている
        if _marks() != self._started:
            raise RestartError("仕分けの一覧か台帳が変わりました。止めて、動かし直してください")

    def now(self) -> Now:
        self.check_lists()
        return self._make(load_reviews(), load_reads())

    @staticmethod
    def _make(reviews: Mapping[Key, Review], reads: list[PageRead]) -> Now:
        figures, problems, missing = make_figures(reviews.values(), reads)
        problems += [f"数字が1つも無い: {where}" for where in missing]
        sources = load_sources(SOURCES_FILE)
        grants = load_grants()
        views = grant_views(figures, income_pages(), reads, grants, sources, income_pages(None))
        absences = find_absences(figures, load_all(), sources, grants, views)
        recorded = {key[:3] for key, r in reviews.items() if r.basis is Basis.BORROWED}
        absences = {k: replace(a, recorded=k in recorded) for k, a in absences.items()}
        return Now(make_sheets(figures, views, absences), problems)

    def confirm(
        self,
        address: str,
        stamp: str,
        entries: Mapping[str, str],
        *,
        everything: bool,
        added: Collection[int] = (),
    ) -> int:
        """人が見た値を記録する。戻り値は、記録した数字の数。

        everything が無ければ、画面の値から変えた所だけ。あれば、変えていない所も「見た」とする。
        「読めない」のままの数字は、どちらでも記録しない。
        added は、政党交付金の合計に足したページ（grant.pages の中の位置）。
        ページが無い数字は、値を変えられず、0円と確かめたことだけを記録する。
        """
        with one_writer(LOCAL):
            sheet, reviews, reads = self._open(address, stamp)
            if sheet.absent:
                if not (everything and sheet.confirmable):
                    raise StaleError("この数字は確認済みにできないので、保存していません")
                at = sheet.pdf, sheet.page, sheet.sha256
                unsure = " ".join(sheet.absent.unsure)
                seen = {
                    f.key: Review(*f.key, f.value, f.value, Basis.BORROWED, *at, unsure)
                    for f in sheet.figures
                }
                self._save_reviews({**reviews, **seen}, reads)
                return len(seen)
            if sheet.grant:
                new = _person(sheet, sheet.grant, entries, added, reads, everything=everything)
                if new is None:
                    return 0
                self._save_reads(sheet, reviews, new)
                return 1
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
                self._save_reviews({**reviews, **found}, reads)
        return len(found)

    def undo(self, address: str, stamp: str, item: str | None = None) -> int:
        """ページ全部か1つの項目の記録を消し、元の読みと「未確認」に戻す。"""
        with one_writer(LOCAL):
            sheet, reviews, reads = self._open(address, stamp)
            keys = {f.key for f in sheet.figures if f.status in SEEN and item in (None, f.item)}
            if sheet.absent:  # 使わずに残っている記録も消す。残すと、読みが戻ったとき生き返る
                # 読んだページで人が直した値は、番号が戻ればまた使うので、ここでは消さない
                borrowed = {key for key, r in reviews.items() if r.basis is Basis.BORROWED}
                keys = {f.key for f in sheet.figures} & borrowed
            if keys and sheet.grant:
                rest = without_person(reads, sheet.year, sheet.org)
                self._save_reads(sheet, reviews, rest, undo=True)
            elif keys:
                self._save_reviews({k: r for k, r in reviews.items() if k not in keys}, reads)
        return len(keys)

    def _open(self, address: str, stamp: str) -> tuple[Sheet, dict[Key, Review], list[PageRead]]:
        self.check_lists()
        reviews, reads = load_reviews(), load_reads()
        sheet = self._make(reviews, reads).sheet(address)
        if sheet is None or sheet.stamp != stamp:
            raise StaleError(STALE)
        return sheet, reviews, reads

    def _save_reads(
        self,
        sheet: Sheet,
        reviews: Mapping[Key, Review],
        reads: list[PageRead],
        *,
        undo: bool = False,
    ) -> None:
        """政党交付金の、人の値を書く。前に「一覧に無い0円」と確かめた記録があれば、もう使わないので消す。

        2つのファイルの途中で止まっても、人が入れた合計が消えず、取り消した0円が生き返らない順に書く。
        """
        key = sheet.figures[0].key
        rest = {k: r for k, r in reviews.items() if k != key}

        records: list[Callable[[], None]] = [lambda: save_reads(reads)]
        if len(rest) != len(reviews):
            records.insert(0 if undo else 1, lambda: save_reviews(rest.values()))
        self._save(rest, reads, *records)

    def _save_reviews(self, reviews: Mapping[Key, Review], reads: list[PageRead]) -> None:
        self._save(reviews, reads, lambda: save_reviews(reviews.values()))

    @staticmethod
    def _save(
        reviews: Mapping[Key, Review], reads: list[PageRead], *records: Callable[[], None]
    ) -> None:
        """全部を作り終えてから、記録・数字・画面のデータの順に書く。records は記録を1つずつ書く。

        途中で止まっても、記録が先にあるので、readings build と screen を動かせばそろう。
        """
        figures, _, missing = make_figures(reviews.values(), reads)
        if missing:
            raise FigureError(f"数字が1つも無い所があるので、保存していない: {missing[0]}")
        screen = screen_bytes(make_from_files(figures))
        records[0]()  # ここで止まれば、何も変わっていない
        try:
            for record in records[1:]:
                record()
        except OSError:
            raise HalfSavedError(
                "記録の一部だけを書きました。端末で readings build と screen を順に動かしてから、"
                "この画面を開き直し、もう一度見てください"
            ) from None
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


def _person(
    sheet: Sheet,
    grant: GrantView,
    entries: Mapping[str, str],
    added: Collection[int],
    reads: list[PageRead],
    *,
    everything: bool,
) -> list[PageRead] | None:
    """政党交付金の、人が見た合計を入れた読みの全部。今と同じで、全部見たのでもなければ None。"""
    if set(entries) != {GRANT} or not set(added) <= set(range(len(grant.pages))):
        raise StaleError("画面の項目が今と違うので、保存していません")
    pages = [grant.pages[i] for i in sorted(added)]
    why, amount = {}, None
    with suppress(ValueError):
        amount = parse_entry(entries[GRANT])
    if not isinstance(amount, int):
        why[GRANT] = (
            "0以上の金額を、半角の数字（15けたまで）で入れてください。「空欄」と「不明」は入りません"
        )
    if not pages:
        why[ADDED] = "足したページを、1つ以上選んでください"
    if len({p.pdf for p in pages}) > 1:
        why[ADDED] = "2つの PDF にまたがっています。1つの PDF のページだけを選んでください"
    if why:
        raise EntryError(why)
    if amount == grant.read.value:
        # 読みと同じなら、数字の出典は読んだページのまま。記録も同じページにする
        at = _positions(grant, grant.read)
        pages = [grant.pages[i] for i in sorted(at)] or pages
    now = sheet.figures[0]
    before = now.value, now.pdf, (now.page, *now.more)
    if (amount, pages[0].pdf, tuple(p.page for p in pages)) == before and not everything:
        return None
    line = f"{pages[0].pdf}\t{','.join(str(p.page) for p in pages)}\t{amount}"
    rest = without_person(reads, sheet.year, sheet.org)
    return add_reads(Reader.PERSON, [line], list(grant.pages), rest)


def pdf_urls() -> dict[str, str]:
    """PDF から、総務省の URL。"""
    raw = json.loads(MANIFEST_FILE.read_text("utf-8"))
    return {name: str(x["url"]) for name, x in raw.items()}
