"""確認の画面を試すための、作り物の報告書とデータ一式を、空のフォルダに作る。

python -m seiji_shikin.sample <空のフォルダ>

本物の報告書には人の名前や住所が写るので、開発の途中や見本の画面写真には、いつもこれを使う。
作ったあとは、そのフォルダに移って、ほかの命令をそのまま動かす。
"""

import argparse
import hashlib
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from seiji_shikin.collect import (
    FILES_FILE,
    HEADQUARTERS,
    MANIFEST_FILE,
    REPORT,
    SOURCES_FILE,
    save_json,
)
from seiji_shikin.donations import DONATIONS_FILE, Way, save_reads
from seiji_shikin.donations import PageRead as DonationRead
from seiji_shikin.donors import TOTALS_FILE
from seiji_shikin.fetch import Record, write_whole
from seiji_shikin.figures import State, Value
from seiji_shikin.grants import (
    GRANTS_FILE,
    READS_FILE,
    SHAPE,
    Grant,
    PageRead,
    Reader,
    save_grants,
)
from seiji_shikin.grants import save_reads as save_grant_reads
from seiji_shikin.lines import DITTO, Kind, Line
from seiji_shikin.readings import TALKS, Mark, Reading, save_readings
from seiji_shikin.sorting import (
    DETAIL_YEARS,
    DONORS_FILE,
    FORMS_FILE,
    OTHER_INCOME,
    PDFS,
    Donor,
    DonorRecord,
    FormRecord,
    save_records,
)
from seiji_shikin.unsorted import READS_FILE as POLITICAL_FILE

# このファイルがある置き場は見本。確認の画面が「見本」と出す
MARKER = Path("data/mihon.txt")

_SIZE = 1755, 1241
_LEFT, _RIGHT = 110, 1662
_HEADING = 45

# 総括表の14の項目。式が合う数
_IN: tuple[Value, ...] = (
    *(912_345_000, 300_000_000, 612_345_000, 500_000_000, 412_345_000),
    *(50_000_000, 12_000_000, State.BLANK, 20_000_000, 30_000_000, 62_000_000),
    *(0, 0, 62_000_000),
)


class SampleError(Exception):
    """作ってはいけない所、作れない所。"""


@dataclass(frozen=True)
class _Report:
    year: str
    org: str
    pages: list[tuple[int, Image.Image]]  # 様式の番号と、その絵
    talk: dict[int, tuple[Value, ...]]  # 読み。ページに書いてある数とわざと違えた所がある
    grants: dict[int, tuple[Value, ...]] = field(default_factory=dict)
    unclear: tuple[int, ...] = ()  # ソフトが、表の形を分からなかったページ
    person: tuple[int, tuple[int, ...]] | None = None  # 人が入れた交付金の合計と、足したページ
    donors: dict[int, Donor] = field(default_factory=dict)
    gifts: dict[int, tuple[Line, ...]] = field(default_factory=dict)  # 会社・団体の寄附の読み
    political: dict[int, tuple[Line, ...]] = field(default_factory=dict)  # 政治団体の寄附の読み
    totals: tuple[int, int, int] = (0, 0, 0)  # 総括表の、個人・会社や団体・政治団体の寄附

    @property
    def pdf(self) -> str:
        return f"{self.year}/{self.org}/収支報告書_01-01.pdf"


def _across(ratio: float) -> int:
    return _LEFT + round(ratio * (_RIGHT - _LEFT))


class _Sheet:
    """作り物の1ページ。項目の名前の代わりに、上から数えた番号を書く。"""

    def __init__(self, title: str) -> None:
        self.image = Image.new("L", _SIZE, 255)
        self._draw = ImageDraw.Draw(self.image)
        self._font = ImageFont.load_default(26)
        self.text(_LEFT, 60, title)

    def text(self, x: int, y: int, text: str, *, right: bool = False) -> None:
        self._draw.text((x, y), text, fill=0, font=self._font, anchor="rt" if right else "lt")

    def upright(self, ratio: float, top: int, bottom: int) -> None:
        self._draw.line((_across(ratio), top, _across(ratio), bottom), fill=0, width=2)

    def rows(self, top: int, height: int, count: int) -> None:
        for i in range(count + 1):
            y = top + i * height
            self._draw.line((_LEFT, y, _RIGHT, y), fill=0, width=2)

    def money(self, ratio: float, y: int, value: Value) -> None:
        words = {State.BLANK: "", State.STATED_UNKNOWN: "FUMEI"}
        text = words[value] if isinstance(value, State) else f"{value:,}"
        self.text(_across(ratio) - 20, y + 10, text, right=True)


def _summary(title: str, values: tuple[Value, ...]) -> Image.Image:
    sheet = _Sheet(title)
    for start, top in ((0, 180), (3, 440)):
        for ratio in (0.0, 0.673, 1.0):
            sheet.upright(ratio, top, top + 40 * (3 if start == 0 else 2))
        sheet.rows(top, 40, 3 if start == 0 else 2)
        for i, value in enumerate(values[start : 3 if start == 0 else 5]):
            sheet.text(_across(0.02), top + 40 * i + 8, f"No. {start + i + 1}")
            sheet.money(1.0, top + 40 * i, value)
    for ratio in (0.0, 1.0):
        sheet.upright(ratio, 640 - _HEADING, 640 + 46 * 10)
    for ratio in (0.345, 0.673):
        sheet.upright(ratio, 640, 640 + 46 * 10)
    sheet.rows(640, 46, 10)
    names = ["No. 6", "NINZU", *(f"No. {i}" for i in range(7, 15))]
    # 本物と同じに、6番目のすぐ下は人の数。数字としては持たない
    for i, (name, value) in enumerate(zip(names, (values[5], 1_234, *values[6:]), strict=True)):
        sheet.text(_across(0.02), 650 + 46 * i, name)
        sheet.money(0.673, 640 + 46 * i, value)
    return sheet.image


def _expense(title: str, values: tuple[Value, ...], extra: tuple[float, ...] = ()) -> Image.Image:
    sheet = _Sheet(title)
    bottom = 250 + 50 * len(values)
    for ratio in (0.0, 1.0):
        sheet.upright(ratio, 250 - _HEADING, bottom)
    for ratio in (0.306, 0.516, 0.726, *extra):
        sheet.upright(ratio, 250, bottom)
    sheet.rows(250, 50, len(values))
    for i, value in enumerate(values):
        sheet.text(_across(0.02), 262 + 50 * i, f"No. {i + 1}")
        sheet.money(0.516, 250 + 50 * i, value)
    return sheet.image


def _business(title: str, values: tuple[Value, ...]) -> Image.Image:
    sheet = _Sheet(title)
    draw = ImageDraw.Draw(sheet.image)
    for ratio in (0.0, 1.0):
        sheet.upright(ratio, 250 - _HEADING, 1100)
    for ratio in (0.391, 0.629):
        sheet.upright(ratio, 250, 1100)
    draw.line((_LEFT, 250 - _HEADING, _RIGHT, 250 - _HEADING), fill=0, width=2)
    sheet.rows(250, 50, 17)
    *rows, page_total, total = values
    for i, value in [*enumerate(rows), (15, page_total), (16, total)]:
        sheet.text(_across(0.02), 262 + 50 * i, f"Jigyou {i + 1}")  # 写ってはいけない所
        sheet.money(0.629, 250 + 50 * i, value)
    return sheet.image


def _donations(
    title: str, lines: tuple[Line, ...], *, known: bool = True, address: bool = False
) -> Image.Image:
    """寄附の明細。known でなければ、知らない様式で、代表者の欄を隠せない。address は住所も書く。"""
    sheet = _Sheet(title)
    count = 16  # 線が短いと、塗る欄が見つからない。本物と同じに、空の行を下まで引く
    bottom = 250 + 50 * count
    for ratio in (0.0, 0.26, 0.4, 0.5, *((0.822, 0.951) if known else (0.7, 0.9)), 1.0):
        sheet.upright(ratio, 250 - _HEADING, bottom)
    sheet.rows(250, 50, count)
    for i, line in enumerate(lines):
        y = 250 + 50 * i
        name = "same as above" if line.name == DITTO else f"SAMPLE Co. {i + 1}"
        sheet.text(_across(0.02), y + 12, name if line.kind is Kind.ROW else line.kind)
        sheet.money(0.4, y, State.UNREADABLE if line.amount is None else line.amount)
        sheet.text(_across(0.42), y + 12, line.date)
        if line.kind is Kind.ROW:
            sheet.text(_across(0.83), y + 12, f"HIDE ME {i + 1}")  # 代表者の名前の代わり
            if address:
                sheet.text(_across(0.52), y + 12, f"HOME ADDRESS {i + 1}")  # 住所の代わり
    return sheet.image


def _plain(title: str) -> Image.Image:
    return _Sheet(title).image


def _reports() -> list[_Report]:
    out: tuple[Value, ...] = (
        *(100_000_000, 10_000_000, 20_000_000, 30_000_000, 160_000_000),
        *(40_000_000, 50_000_000, 100_000_000, 60_000_000, 25_000_000),
        *(10_000_000, 5_000_000, 30_000_000, 110_000_000, 10_000_000),
        *(340_000_000, 500_000_000),
    )
    before = _replace(_IN, {0: 812_345_000, 1: 200_000_000, 4: 312_345_000})
    before = _replace(before, {4: 300_000_000, 3: 512_345_000})
    out_before = _replace(out, {5: 52_345_000, 15: 352_345_000, 16: 512_345_000})
    sales: tuple[Value, ...] = (70_000_000, 5_000_000, 75_000_000, 75_000_000)
    nothing: tuple[Value, ...] = (
        *(7_000_000, 6_900_000, 100_000, 0, 7_000_000),
        *(State.BLANK, 100_000, State.BLANK, 0, 0, 100_000, 0, 0, 100_000),
    )
    unknown = _replace(nothing, {1: State.STATED_UNKNOWN})
    paid = _replace(nothing, {0: 47_000_000, 2: 40_100_000, 4: 47_000_000})
    others = _replace(nothing, {6: 0, 9: 100_000})
    # 政治団体からの寄附が、全額「その他の寄附」で、名前の載った行が1つも無い
    nobody = tuple(
        Line(kind, "", amount)
        for kind, amount in ((Kind.PAGE_TOTAL, 0), (Kind.OTHER, 100_000), (Kind.TOTAL, 100_000))
    )
    a, b, hidden = "みほん党", "ためし党", (0.13, 0.2, 0.822, 0.951)
    gifts, political = _gifts(), _political()
    grant: dict[int, tuple[Value, ...]] = {4: (120_000_000, 80_000_000), 5: (100_000_000,)}
    return [
        _Report(
            "R7",
            a,
            [
                (1, _plain("SAMPLE R7-A 1")),
                (2, _summary("SAMPLE R7-A 2", _IN)),
                (3, _business("SAMPLE R7-A 3", sales)),
                (6, _plain("SAMPLE R7-A 4")),
                (6, _plain("SAMPLE R7-A 5")),
                (7, _plain("SAMPLE R7-A 6 KOJIN")),
                (7, _donations("SAMPLE R7-A 7", gifts[7])),
                (7, _donations("SAMPLE R7-A 8", gifts[8])),
                (7, _donations("SAMPLE R7-A 9", gifts[9], known=False)),
                (7, _donations("SAMPLE R7-A 10", political[10], address=True)),
                (7, _donations("SAMPLE R7-A 11", political[11], address=True)),
                (13, _expense("SAMPLE R7-A 12", out)),
                (20, _plain("SAMPLE R7-A 13")),
            ],
            # 総括表の6番目を、わざと読み違えてある。支出の表の12番目も違い、足し算が合わない
            {
                2: _replace(_IN, {5: 56_000_000}),
                3: sales,
                12: _replace(out, {11: 6_000_000}),
            },
            grant,
            donors={
                6: Donor.PERSON,
                **dict.fromkeys(gifts, Donor.COMPANY),
                **dict.fromkeys(political, Donor.POLITICAL),
            },
            gifts=gifts,
            political=political,
            totals=(12_000_000, 20_000_000, 30_000_000),
        ),
        _Report(
            "R7",
            b,
            [
                (1, _plain("SAMPLE R7-B 1")),
                (2, _summary("SAMPLE R7-B 2", unknown)),
                (20, _plain("SAMPLE R7-B 3")),  # その3・その6・その13が、どれも無い
            ],
            {2: unknown},
            totals=(100_000, 0, 0),
        ),
        _Report(
            "R6",
            a,
            [
                (1, _plain("SAMPLE R6-A 1")),
                (2, _summary("SAMPLE R6-A 2", before)),
                (6, _plain("SAMPLE R6-A 3")),
                (6, _plain("SAMPLE R6-A 4")),
                (6, _plain("SAMPLE R6-A 5")),
                # 寄附の明細に似た線があるので、画像を断られる
                (13, _expense("SAMPLE R6-A 6", out_before, hidden)),
            ],
            {2: before, 6: out_before},
            grant,
            unclear=(3,),
        ),
        _Report(
            "R6",
            b,
            [
                (1, _plain("SAMPLE R6-B 1")),
                (2, _summary("SAMPLE R6-B 2", nothing)),
                (6, _plain("SAMPLE R6-B 3")),  # 交付先の一覧に無いが、その他の収入はある
            ],
            {2: nothing},
        ),
        _Report(
            "R6",
            "かり党",
            [
                (1, _plain("SAMPLE R6-C 1")),
                (2, _summary("SAMPLE R6-C 2", paid)),
                (6, _plain("SAMPLE R6-C 3")),
                (6, _plain("SAMPLE R6-C 4")),
                (6, _plain("SAMPLE R6-C 5")),
                (6, _plain("SAMPLE R6-C 6")),
                (6, _plain("SAMPLE R6-C 7")),
            ],
            {2: paid},
            unclear=(3, 4, 5, 6),
            person=(40_000_000, (3, 4, 5, 6)),
        ),
        _Report(
            "R7",
            "むら党",
            [
                (1, _plain("SAMPLE R7-C 1")),
                (2, _summary("SAMPLE R7-C 2", others)),
                (7, _donations("SAMPLE R7-C 3", nobody, address=True)),
            ],
            {2: others},
            donors={3: Donor.POLITICAL},
            political={3: nobody},
            totals=(0, 0, 100_000),
        ),
    ]


def _gifts() -> dict[int, tuple[Line, ...]]:
    """1字違いの名前、離れた所にも出る会社、名前を伏せた行がある、合計の合う明細。"""

    def row(name: str, amount: int, date: str) -> Line:
        return Line(Kind.ROW, name, amount, date)

    def end(kind: Kind, amount: int) -> Line:
        return Line(kind, "", amount)

    return {
        7: (
            row("みほん第一株式会社", 5_000_000, "7-1-10"),
            row(DITTO, 1_000_000, "7-2-10"),
            end(Kind.SUBTOTAL, 6_000_000),
            row("株式会社見本製作所", 3_000_000, "7-3-1"),
            row("みほん商事株式会社", 2_000_000, "7-3-2"),
            row("（確かめ中1）", 1_500_000, "7-4-5"),
            end(Kind.PAGE_TOTAL, 12_500_000),
        ),
        8: (
            row("みほん商亊株式会社", 2_000_000, "7-6-7"),
            row("みほん第一株式会社", 1_000_000, "7-8-9"),
            row("見本連盟", 1_500_000, "7-9-1"),
            end(Kind.PAGE_TOTAL, 4_500_000),
        ),
        9: (
            row("みほん協同組合", 2_000_000, "7-12-1"),
            end(Kind.PAGE_TOTAL, 2_000_000),
            end(Kind.OTHER, 1_000_000),
            end(Kind.TOTAL, 20_000_000),
        ),
    }


def _political() -> dict[int, tuple[Line, ...]]:
    """政治団体からの寄附。上位10の外、伏せた名前（正しい名前はほかの行にある）、頭の1字が欠けた名前、
    1字違いが3つつながる名前、1字違いの3文字の名前がある、合計の合う明細。"""

    def row(name: str, amount: int, date: str) -> Line:
        return Line(Kind.ROW, name, amount, date)

    def end(kind: Kind, amount: int) -> Line:
        return Line(kind, "", amount)

    return {
        10: (
            row("一般財団法人みほん政治協会", 8_000_000, "7-1-10"),
            row(DITTO, 2_000_000, "7-2-10"),
            end(Kind.SUBTOTAL, 10_000_000),
            row("般財団法人みほん政治協会", 4_000_000, "7-3-10"),
            row("（確かめ中1）", 3_000_000, "7-4-10"),
            row("甲山会", 1_500_000, "7-5-1"),
            row("乙山会", 1_400_000, "7-5-2"),
            row("みほん連盟", 1_300_000, "7-5-3"),
            end(Kind.PAGE_TOTAL, 21_200_000),
        ),
        11: (
            row("見本太郎後援会", 1_200_000, "7-6-1"),
            row("見本大郎後援会", 1_100_000, "7-6-2"),
            row("見本大朗後援会", 1_000_000, "7-6-3"),
            row("ためし政経研究会", 900_000, "7-7-1"),
            row("かり政治連盟", 800_000, "7-7-2"),
            row("見本青年部会", 700_000, "7-7-3"),
            end(Kind.PAGE_TOTAL, 5_700_000),
            end(Kind.OTHER, 3_100_000),
            end(Kind.TOTAL, 30_000_000),
        ),
    }


def _replace(values: tuple[Value, ...], new: Mapping[int, Value]) -> tuple[Value, ...]:
    return tuple(new.get(i, value) for i, value in enumerate(values))


def _sources(reports: list[_Report]) -> str:
    years = "".join(
        f'[[year]]\nyear = "{year}"\nreports = "SS"\ngrants = "SK"\nheadquarters = 2\nfunds = 0\n'
        "report_files = 2\ngrant_files = 0\n\n"
        for year in dict.fromkeys(r.year for r in reports)
    )
    parties = "".join(
        f'[[party]]\nname = "{org}"\nnames = ["{org}"]\n\n'
        for org in dict.fromkeys(r.org for r in reports)
    )
    return f"fund = []\n\n{years}{parties}"


def make_sample(folder: Path) -> None:
    """folder は、無いか空のフォルダ。git のリポジトリの中には作らない。"""
    folder = folder.resolve()
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise SampleError("空のフォルダではない")
    if any((parent / ".git").exists() for parent in (folder, *folder.parents)):
        raise SampleError("git のリポジトリの中には作らない")
    reports = _reports()
    records: dict[str, Record] = {}
    forms: dict[str, FormRecord] = {}
    talk: dict[tuple[str, int], Reading] = {}
    reads: list[PageRead] = []
    files: dict[str, list[dict[str, object]]] = {}
    gifts: dict[tuple[str, int], DonationRead] = {}
    political: dict[tuple[str, int], DonationRead] = {}
    totals = ["\t".join(["年", "団体", *Donor, "小計"])]
    for number, r in enumerate(reports):
        path = folder / PDFS / r.pdf
        path.parent.mkdir(parents=True)
        first, *rest = (image for _, image in r.pages)
        first.save(path, "PDF", resolution=150, save_all=True, append_images=rest)
        content = path.read_bytes()
        sha256 = hashlib.sha256(content).hexdigest()
        # .invalid は、どこにもつながらないと決められた名前
        url = f"https://mihon.invalid/{number}.pdf"
        records[r.pdf] = Record(url, "見本", "2026-01-01", sha256, len(content), len(r.pages))
        forms[r.pdf] = FormRecord(sha256, tuple(form for form, _ in r.pages))
        for page, values in r.talk.items():
            talk[r.pdf, page] = Reading(Mark.LIVE, values, "", sha256)
        for page, (form, _) in enumerate(r.pages, start=1):
            if form == OTHER_INCOME:
                amounts = r.grants.get(page, ())
                stopped = SHAPE if page in r.unclear else ""
                reads.append(PageRead(r.pdf, page, Reader.SOFT, amounts, stopped, sha256))
        if r.person:
            total, (start, *more) = r.person
            reads.append(PageRead(r.pdf, start, Reader.PERSON, (total,), "", sha256))
            reads += [PageRead(r.pdf, page, Reader.PERSON, (), "", sha256) for page in more]
        for page, lines in r.gifts.items():
            gifts[r.pdf, page] = DonationRead(sha256, Way.SOFT, lines)
        for page, lines in r.political.items():
            # 寄附の行が無いページは、人が見て入れたときだけ「合う」になる
            rows = any(x.kind is Kind.ROW for x in lines)
            way = Way.SOFT if rows else Way.PERSON
            political[r.pdf, page] = DonationRead(sha256, way, lines)
        if r.year in DETAIL_YEARS:
            totals.append("\t".join(map(str, [r.year, r.org, *r.totals, sum(r.totals)])))
        files.setdefault(r.year, []).append(
            {
                "kind": REPORT,
                "role": HEADQUARTERS,
                "org": r.org,
                "files": [{"name": r.pdf, "url": url, "contents": "見本"}],
            }
        )
    save_json(folder / FILES_FILE, files)
    save_json(folder / MANIFEST_FILE, {name: asdict(x) for name, x in records.items()})
    save_records(forms, folder / FORMS_FILE)
    save_records(
        {r.pdf: DonorRecord(forms[r.pdf].sha256, {**r.donors}) for r in reports},
        folder / DONORS_FILE,
    )
    save_reads(folder / DONATIONS_FILE, gifts)
    save_reads(folder / POLITICAL_FILE, political)
    write_whole(folder / TOTALS_FILE, "\n".join([*totals, ""]).encode())
    write_whole(folder / SOURCES_FILE, _sources(reports).encode())
    for name in TALKS:
        save_readings(name, talk, folder / "data/readings")
    save_grant_reads(reads, folder / READS_FILE)
    paid = "https://www.soumu.go.jp/main_content/mihon.pdf"  # 公表額は、この形でないと読めない
    save_grants(
        [
            *(Grant(y, "みほん党", 200_000_000, 100_000_000, 300_000_000, paid) for y in files),
            Grant("R6", "かり党", 30_000_000, 10_000_000, 40_000_000, paid),
        ],
        folder / GRANTS_FILE,
    )
    write_whole(folder / MARKER, "この置き場の報告書と数字は、全部作り物です。\n".encode())


def main() -> int:
    parser = argparse.ArgumentParser(description="作り物の報告書とデータ一式を作る")
    parser.add_argument("folder", type=Path, help="空のフォルダ")
    args = parser.parse_args()
    try:
        make_sample(args.folder)
    except (SampleError, OSError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1
    # 置き場はどれも、動かしたフォルダからの道なので、見本のフォルダで動かす
    for module in ("readings", "screen", "donations", "political"):
        command = [sys.executable, "-m", f"seiji_shikin.{module}"]
        if module != "screen":
            command.append("build")
        if subprocess.run(command, cwd=args.folder, check=False).returncode:
            print("止めた: 見本の数字を作れなかった", file=sys.stderr)
            return 1
    print(f"見本を作った。そこに移って動かす: {args.folder.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
