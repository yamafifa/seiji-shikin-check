"""会社・団体の寄附の名前と金額を、人が確かめる画面の中身。

画面（HTML）は confirm_donations_html.py、番地と保存の受け付けは confirm_server.py。
見る所は3種類：名前（報告書の1ページごと）、似た名前の組、団体ごとの金額。
保存するのは人の記録（donation_reviews.py）だけで、web/src/donations.json はいつも作り直す。
"""

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace

from PIL import Image

from seiji_shikin.check import Result
from seiji_shikin.collect import LOCAL
from seiji_shikin.confirm import STALE, EntryError, HalfSavedError, Pictures, Shown, StaleError
from seiji_shikin.donation_reviews import (
    NOT_ORGANIZATION,
    DonationReviews,
    NameReview,
    PairReview,
    SumReview,
    Verdict,
    check_name,
    digest,
    load_donation_reviews,
    save_names,
    save_pairs,
    save_sums,
)
from seiji_shikin.donations import (
    SCREEN_FILE,
    Gift,
    PairKey,
    Place,
    Reads,
    View,
    donation_bytes,
    is_organization,
    is_pending,
    pair_basis,
    plain,
    screen_of,
    views_now,
)
from seiji_shikin.fetch import one_writer, write_whole
from seiji_shikin.figures import SEEN
from seiji_shikin.left import render_left
from seiji_shikin.pages import LayoutError, render_donation_page
from seiji_shikin.sorting import DONATION, PDFS, Donor, require_donor, require_readable

_DPI = 200
_MOST_LETTERS = 100
PAINTED, LEFT_ONLY = "代表者の欄を塗りつぶしたページ", "名前・金額・日付だけ"

_CONFLICT = (
    "ほかの組の記録と食い違います（同じ会社にした組の中に「別の会社」の組があるか、"
    "残す名前が2つになります）。先に、ほかの組を見直してください"
)
REFUSED = "いまは「検算済み」にできないので、保存していません"


def _mark(*parts: object) -> str:
    return digest(parts)[:12]


@dataclass(frozen=True)
class Row:
    """報告書に書いてある名前1つ。gift が None なら、今の読みに合わない記録だけがある。"""

    line: int
    gift: Gift | None
    recorded: bool
    hidden: bool = False  # 団体の名前ではないと、人が確かめた

    @property
    def left(self) -> bool:
        return self.gift is not None and self.gift.status not in SEEN

    @property
    def pending(self) -> bool:
        """名前の読みを出せない行。個人の名前かもしれない。"""
        return self.gift is not None and is_pending(self.gift.read)

    @property
    def shown(self) -> str:
        """入力の欄に始めから入れておく名前。"""
        if self.gift is None or is_pending(self.gift.name):
            return ""
        return self.gift.name


@dataclass(frozen=True)
class NameSheet:
    """報告書の1ページと、そこで見る名前。"""

    year: str
    org: str
    pdf: str
    page: int
    sha256: str
    rows: tuple[Row, ...]

    @property
    def address(self) -> str:
        return f"{self.year}-name-{_mark(self.pdf, self.page)}"

    @property
    def left(self) -> int:
        return sum(row.left for row in self.rows)

    @property
    def stamp(self) -> str:
        parts: list[object] = [self.pdf, self.page, self.sha256]
        for r in self.rows:
            g = r.gift
            parts += [r.line, r.recorded, r.hidden]
            parts += [g.read, g.name, g.status, g.basis] if g else [None]
        return digest(parts)


@dataclass(frozen=True)
class Side:
    """似た名前の組の片方。"""

    name: str
    root: str  # ほかの名前にまとめてあれば、その名前
    others: tuple[str, ...]  # この名前にまとめてある、ほかの名前
    total: int
    places: tuple[tuple[Place, str], ...]  # 書いてあるページと、その名前の画面の番地
    left: int  # まだ見ていない所の数


@dataclass(frozen=True)
class PairSheet:
    """1字違いの名前の組。sides が None なら、今の一覧に合わない記録だけがある。"""

    year: str
    org: str
    first: str
    second: str
    sides: tuple[Side, Side] | None
    basis: str
    review: PairReview | None
    used: bool  # 記録を使っているか
    asked: bool  # いま決められる組か。どちらも残っている名前で、まだ決めていない

    @property
    def key(self) -> PairKey:
        return self.year, self.org, self.first, self.second

    @property
    def address(self) -> str:
        return f"{self.year}-pair-{_mark(*self.key)}"

    @property
    def left(self) -> int:
        return int(self.asked)

    @property
    def ready(self) -> bool:
        """いま決められて、2つの名前の書いてある所を全部見たか。"""
        return self.asked and not any(side.left for side in self.sides or ())

    @property
    def stamp(self) -> str:
        return digest([*self.key, self.sides, self.basis, self.review, self.used, self.asked])


@dataclass(frozen=True)
class SumSheet:
    """1つの団体の、明細の金額の全部。"""

    view: View
    recorded: bool

    @property
    def year(self) -> str:
        return self.view.section.year

    @property
    def org(self) -> str:
        return self.view.section.org

    @property
    def address(self) -> str:
        return f"{self.year}-sum-{_mark(self.org)}"

    @property
    def left(self) -> int:
        return int(not self.view.summed and not self.view.refused)

    @property
    def stamp(self) -> str:
        view = self.view
        return digest([*view.key, view.basis, view.summed, self.recorded, *view.refused])


Sheet = NameSheet | PairSheet | SumSheet


@dataclass(frozen=True)
class Board:
    sheets: list[Sheet]
    problems: list[str]
    views: list[View]
    reads: Reads

    def sheet(self, address: str) -> Sheet | None:
        return next((s for s in self.sheets if s.address == address), None)

    def next_left(self, after: str = "") -> Sheet | None:
        """after より後ろの、まだ見ていない所。無ければ始めに戻って探す。"""
        at = next((i for i, s in enumerate(self.sheets) if s.address == after), None)
        order = self.sheets if at is None else [*self.sheets[at + 1 :], *self.sheets[:at]]
        return next((s for s in order if s.left), None)


def _name_sheets(view: View, reads: Reads, reviews: DonationReviews) -> list[NameSheet]:
    """見る名前のあるページと、記録のあるページ。順番は報告書のとおり。"""
    asked = {
        g.spot: g
        for company in view.groups
        if company.key in view.targets.names
        for g in company.gifts
        if g.written
    }
    written = {g.spot: g for g in view.gifts if g.written and g.name}
    sheets = []
    for place in view.section.places:
        mine = {spot for spot in {*asked, *reviews.names} if spot[:2] == place}
        if not mine:
            continue
        rows = []
        for spot in sorted(mine):
            review = reviews.names.get(spot)
            hidden = spot in view.used and review is not None and review.name == NOT_ORGANIZATION
            rows.append(Row(spot[2], written.get(spot), review is not None, hidden))
        read = reads.get(place)
        sheets.append(NameSheet(*view.key, *place, read.sha256 if read else "", tuple(rows)))
    return sheets


def _pair_sheets(view: View, reads: Reads, reviews: DonationReviews) -> list[PairSheet]:
    known = {g.name for g in view.gifts if g.name}
    keys = {(*view.key, *pair) for pair in view.targets.pairs}
    keys |= {key for key in reviews.pairs if key[:2] == view.key}

    joined = view.joined

    def side(name: str, used: bool) -> Side:
        # 決める前は、もうまとめた名前の分も一緒に見る
        others = () if used else {g.name for g in view.gifts if joined.root(g.name) == name}
        mine = [g for g in view.gifts if g.name in {name, *others}]
        written = [g for g in mine if g.written]
        places = dict.fromkeys(g.place for g in written)
        return Side(
            name,
            joined.root(name),
            tuple(sorted({*others} - {name})),
            sum(g.amount or 0 for g in mine),
            tuple((p, NameSheet(*view.key, *p, "", ()).address) for p in places),
            sum(g.status not in SEEN for g in written),
        )

    sheets = []
    for key in sorted(keys):
        both, used = key[2:], key in joined.used
        here = {*both} <= known
        asked = (
            here
            and not used
            and all(joined.root(name) == name for name in both)
            and frozenset(both) not in joined.different
        )
        sides = (side(key[2], used), side(key[3], used)) if here else None
        basis = pair_basis(view.gifts, reads, both)
        sheets.append(PairSheet(*key, sides, basis, reviews.pairs.get(key), used, asked))
    return sheets


def make_board(reviews: DonationReviews) -> Board:
    """名前のページ、似た名前の組、金額の順。"""
    views, reads, problems = views_now(reviews)
    names: list[Sheet] = [s for v in views for s in _name_sheets(v, reads, reviews)]
    pairs: list[Sheet] = [s for v in views for s in _pair_sheets(v, reads, reviews)]
    sums: list[Sheet] = [
        SumSheet(v, v.key in reviews.sums)
        for v in views
        # 0円で、明細のページも無い団体は、確かめるものが無い
        if v.section.places or v.key in reviews.sums or v.checked.result is not Result.MATCH
    ]
    return Board([*names, *pairs, *sums], problems, views, reads)


# ---- 画像


def donation_picture(pdf: str, page: int) -> tuple[Image.Image, str]:
    """代表者の氏名を隠した画像と、どの道で作ったか。どちらの道でも断られたら LayoutError。"""
    try:
        return render_donation_page(PDFS / pdf, page, _DPI), PAINTED
    except LayoutError:
        (made,) = render_left([(pdf, page)]).values()
    if isinstance(made, LayoutError):
        raise made
    return made, LEFT_ONLY


def require_company(pdf: str, page: int) -> None:
    require_readable(PDFS / pdf, page, DONATION)
    require_donor(pdf, page, Donor.COMPANY)


# ---- 入れた名前


def parse_name(text: str, *, organization: bool) -> str:
    """人が打った名前。ほかは ValueError（理由だけで、打った文字は入れない）。

    organization は、団体の名前だと人が確かめたか。
    """
    # 見えない文字は、空白と同じに消さずに断る
    name = plain(text)
    check_name(name)
    if len(name) > _MOST_LETTERS:
        raise ValueError(f"長すぎます。{_MOST_LETTERS}字までです")
    if re.search(r"読めない|確かめ中|団体ではない", name) or not re.search(r"\w", name):
        raise ValueError("報告書に書いてある名前を入れてください")
    if not (organization or is_organization(name)):
        raise ValueError(
            "団体の名前と言える言葉が無いか、代表者などの個人の名前が入っているかもしれません。"
            "団体の名前だけなら「団体の名前だと確かめた」に印を付けてください"
        )
    return name


def _entered(row: Row, text: str, organization: bool, hidden: bool) -> str:
    """1行に入れた名前。空は、まだ見ていない「確かめ中」。"""
    assert row.gift
    if hidden:
        if not row.pending:
            raise ValueError("名前を出している会社は、この印では隠せません")
        if text.strip() or organization:
            raise ValueError("名前と「団体の名前ではない」の、どちらか1つだけにしてください")
        return NOT_ORGANIZATION
    if not text.strip() and row.pending:
        if row.gift.status in SEEN:
            raise ValueError("元に戻すときは、「取り消す」を押してください")
        return ""
    name = plain(text)
    if name == row.gift.name:  # 出ている名前のまま
        return name
    return parse_name(text, organization=organization)


def _save(reviews: DonationReviews, record: Callable[[], None]) -> None:
    """画面のデータを作り終えてから、記録、画面のデータの順に書く。"""
    views, reads, _ = views_now(reviews)
    screen = donation_bytes(screen_of(views, reads))
    record()  # ここで止まれば、何も変わっていない
    try:
        write_whole(SCREEN_FILE, screen)
    except OSError:
        raise HalfSavedError(
            "記録は書き終わりましたが、寄附の一覧を作り直せませんでした。端末で "
            "donations build を動かすと、そろいます"
        ) from None


def _conflicts(reviews: DonationReviews) -> set[PairKey]:
    return {key for view in views_now(reviews)[0] for key in view.joined.conflicts}


# ---- 仕事


class DonationWork:
    """どの操作でも、いつもファイルから作り直す。check は、仕分けの一覧が替わっていないか。"""

    def __init__(self, pictures: Pictures, check: Callable[[], None]) -> None:
        self._pictures = pictures
        self._check = check

    def now(self) -> Board:
        self._check()
        return make_board(load_donation_reviews())

    def picture(self, sheet: NameSheet) -> Shown:
        return self._pictures.take(
            (sheet.pdf, sheet.page, sheet.sha256),
            lambda: require_company(sheet.pdf, sheet.page),
            lambda: donation_picture(sheet.pdf, sheet.page),
        )

    def save_names(
        self,
        address: str,
        stamp: str,
        entries: Mapping[int, str],
        *,
        organizations: Collection[int],
        hidden: Collection[int],
        everything: bool,
    ) -> int:
        """人が見た名前を記録する。鍵は、行の番号。戻り値は、記録した名前の数。

        organizations は「団体の名前だと確かめた」、hidden は「団体の名前ではない」に印のある行。
        everything が無ければ、変えた行だけ。空のままの「確かめ中」は、どちらでも記録しない。
        """
        with one_writer(LOCAL):
            sheet, reviews = self._open(address, stamp)
            if not isinstance(sheet, NameSheet):
                raise StaleError(STALE)
            rows = {r.line: r for r in sheet.rows if r.gift}
            if set(entries) != set(rows) or not {*organizations, *hidden} <= set(rows):
                raise StaleError("画面の項目が今と違うので、保存していません")
            found = {}
            why = {}
            for line, row in rows.items():
                try:
                    name = _entered(row, entries[line], line in organizations, line in hidden)
                except ValueError as error:
                    why[str(line)] = str(error)
                    continue
                assert row.gift
                same = name == (NOT_ORGANIZATION if row.hidden else row.gift.name)
                if name and (everything or not same):
                    at = sheet.pdf, sheet.page, line
                    found[at] = NameReview(*at, sheet.sha256, row.gift.basis, name)
            if why:
                raise EntryError(why)
            if found:
                names = {**reviews.names, **found}
                _save(replace(reviews, names=names), lambda: save_names(names.values()))
        return len(found)

    def undo_names(self, address: str, stamp: str, line: int | None = None) -> None:
        """ページの全部か1つの記録を消し、元の読みと「未確認」に戻す。使っていない記録も消す。"""
        with one_writer(LOCAL):
            sheet, reviews = self._open(address, stamp)
            if not isinstance(sheet, NameSheet):
                raise StaleError(STALE)
            gone = {(sheet.pdf, sheet.page, r.line) for r in sheet.rows if line in (None, r.line)}
            names = {k: r for k, r in reviews.names.items() if k not in gone}
            if len(names) != len(reviews.names):
                _save(replace(reviews, names=names), lambda: save_names(names.values()))

    def save_pair(self, address: str, stamp: str, keep: str | None) -> None:
        """keep は、同じ会社のときに残す名前。None なら別の会社。"""
        with one_writer(LOCAL):
            sheet, reviews = self._open(address, stamp)
            if not isinstance(sheet, PairSheet) or not sheet.ready:
                raise StaleError(
                    "いまは決められない組なので、保存していません。まだ見ていない所があるか、"
                    "もう決めてあります。変えるときは、先に記録を取り消してください"
                )
            verdict = Verdict.DIFFERENT if keep is None else Verdict.SAME
            new = PairReview(*sheet.key, verdict, keep or "", sheet.basis)
            pairs = {**reviews.pairs, new.key: new}
            after = replace(reviews, pairs=pairs)
            if _conflicts(after) - (_conflicts(reviews) - {new.key}):
                raise EntryError({"": _CONFLICT})
            _save(after, lambda: save_pairs(pairs.values()))

    def undo_pair(self, address: str, stamp: str) -> None:
        with one_writer(LOCAL):
            sheet, reviews = self._open(address, stamp)
            if not isinstance(sheet, PairSheet):
                raise StaleError(STALE)
            pairs = {k: r for k, r in reviews.pairs.items() if k != sheet.key}
            if len(pairs) != len(reviews.pairs):
                _save(replace(reviews, pairs=pairs), lambda: save_pairs(pairs.values()))

    def save_sum(self, address: str, stamp: str) -> None:
        with one_writer(LOCAL):
            sheet, reviews = self._open(address, stamp)
            if not isinstance(sheet, SumSheet) or sheet.view.refused:
                raise StaleError(REFUSED)
            new = SumReview(*sheet.view.key, sheet.view.total, sheet.view.basis)
            sums = {**reviews.sums, new.key: new}
            _save(replace(reviews, sums=sums), lambda: save_sums(sums.values()))

    def undo_sum(self, address: str, stamp: str) -> None:
        with one_writer(LOCAL):
            sheet, reviews = self._open(address, stamp)
            if not isinstance(sheet, SumSheet):
                raise StaleError(STALE)
            sums = {k: r for k, r in reviews.sums.items() if k != sheet.view.key}
            if len(sums) != len(reviews.sums):
                _save(replace(reviews, sums=sums), lambda: save_sums(sums.values()))

    def _open(self, address: str, stamp: str) -> tuple[Sheet, DonationReviews]:
        self._check()
        reviews = load_donation_reviews()
        sheet = make_board(reviews).sheet(address)
        if sheet is None or sheet.stamp != stamp:
            raise StaleError(STALE)
        return sheet, reviews
