"""仕分けの決まりと、確かめていないページを断る入口のテスト。"""

import ast
import hashlib
from collections.abc import Callable, Iterator
from dataclasses import asdict
from pathlib import Path

import pytest
from PIL import Image

from seiji_shikin import amounts, income, measure, pages, reading, sorting
from seiji_shikin.collect import FILES_FILE, File, Listing, save_json
from seiji_shikin.fetch import FetchError, Record, Store
from seiji_shikin.reading import Form, Method, PageId, read_pages
from seiji_shikin.sorting import (
    Donor,
    DonorRecord,
    FormRecord,
    NotConfirmedError,
    Verdict,
    load_donors,
    load_forms,
    require_readable,
    save_records,
    settle,
    sort_listing,
    with_seen,
)

NAME = "R7/甲党/収支報告書_01-01.pdf"
N = None


@pytest.mark.parametrize(
    ("read", "expected"),
    [
        ([2, 3, 7, 7, 13], [2, 3, 7, 7, 13]),
        # 始めは表紙、終わりは宣誓書など
        ([N, 2, 13, 17, N, N], [1, 2, 13, 17, 20, 20]),
        # 表紙は1ページ目だけ。2ページ目は、読めなかった総括表かもしれない
        ([N, N, 2, 3], [1, N, 2, 3]),
        # どちらの読み違いか決まらなければ、どちらも分からない
        ([2, 6, 7, 6, 13], [2, 6, N, N, 13]),
        ([2, 5, 6, 5, 13], [2, 5, N, N, 13]),
        ([2, 15, 6], [2, N, N]),
        # 前後が同じ番号なら、その番号
        ([2, 7, N, N, 7, 13], [2, 7, 7, 7, 7, 13]),
        # 前後が違えば、どちらか分からない
        ([2, 6, N, 7], [2, 6, N, 7]),
        # 戻る番号と、飛び出した番号は読み違い
        ([2, 7, 1, 7, 13], [2, 7, 7, 7, 13]),
        ([2, 7, 17, 7, 7, 13, 15], [2, 7, 7, 7, 7, 13, 15]),
        ([2, 15, 5, 6, 7, 13], [2, N, 5, 6, 7, 13]),
        # 総括表より前が欠けていれば、始めを表紙と決めない。終わりも同じ
        ([N, 7, 7], [N, 7, 7]),
        ([2, 13, 15, N], [2, 13, 15, N]),
        ([N, N], [N, N]),
        ([], []),
    ],
)
def test_settle(read: list[int | None], expected: list[int | None]) -> None:
    assert settle(read) == expected


def sort(
    forms: list[int | None], donors: dict[int, Donor | None] | None = None, year: str = "R7"
) -> list[tuple[Verdict, str]]:
    records = {} if donors is None else {NAME: DonorRecord("x", donors)}
    listed = sort_listing(year, [NAME], {NAME: FormRecord("x", tuple(forms))}, records)
    assert [p.page for p in listed] == list(range(1, len(forms) + 1))
    return [(p.verdict, p.reason) for p in listed]


def test_donation_pages_need_a_confirmed_donor() -> None:
    donors = {2: Donor.PERSON, 3: Donor.COMPANY, 4: Donor.POLITICAL, 5: None}
    result = sort([2, 7, 7, 7, 7, 7], donors)
    assert [v for v, _ in result] == [
        Verdict.READ,
        Verdict.SKIP,
        Verdict.READ,
        Verdict.READ,
        Verdict.UNKNOWN,
        Verdict.UNKNOWN,  # 一覧に無いページ
    ]
    assert result[1][1] == "寄附の内訳：個人"
    assert [v for v, _ in sort([2, 7])] == [Verdict.READ, Verdict.UNKNOWN]


def test_donation_pages_of_other_years_are_not_read() -> None:
    assert sort([7], {1: Donor.COMPANY}, "R6")[0][0] is Verdict.SKIP


def test_only_the_last_page_of_loans_and_grants_is_for_the_total() -> None:
    verdicts = [v for v, _ in sort([4, 5, 5, 5, 6, 13, 15])]
    assert verdicts == [
        Verdict.TOTAL,
        Verdict.SKIP,
        Verdict.SKIP,
        Verdict.TOTAL,
        Verdict.READ,
        Verdict.READ,
        Verdict.SKIP,
    ]
    # 次のページの番号が分からなければ、最後のページか分からない
    verdicts = [v for v, _ in sort([5, None, 6])]
    assert verdicts == [Verdict.UNKNOWN, Verdict.UNKNOWN, Verdict.READ]


def test_parts_are_sorted_as_one_report() -> None:
    second = "R7/甲党/収支報告書_02-02.pdf"
    forms = {NAME: FormRecord("x", (2, 5)), second: FormRecord("y", (None, 5, 6))}
    listed = sort_listing("R7", [NAME, second], forms, {})
    assert [(p.pdf, p.page, p.form) for p in listed][2:] == [
        (second, 1, 5),
        (second, 2, 5),
        (second, 3, 6),
    ]
    assert [p.verdict for p in listed][1:4] == [Verdict.SKIP, Verdict.SKIP, Verdict.TOTAL]


def seen_file(path: Path, *rows: tuple[str, int, int, str]) -> Path:
    lines = ["pdf\tpage\tform\tsha256", *("\t".join(map(str, row)) for row in rows)]
    path.write_text("\n".join(lines) + "\n", "utf-8")
    return path


def test_seen_numbers_fill_the_unread(tmp_path: Path) -> None:
    forms = {NAME: FormRecord("x", (2, None, 13))}
    assert with_seen(forms, tmp_path / "none.tsv") == forms
    seen = seen_file(tmp_path / "a.tsv", (NAME, 2, 7, "x"))
    assert with_seen(forms, seen) == {NAME: FormRecord("x", (2, 7, 13))}
    assert forms[NAME].forms == (2, None, 13)


@pytest.mark.parametrize(
    "row",
    [(NAME, 2, 7, "y"), (NAME, 0, 7, "x"), (NAME, 4, 7, "x"), ("a", 1, 7, "x")],
)
def test_seen_numbers_of_another_pdf_stop(tmp_path: Path, row: tuple[str, int, int, str]) -> None:
    with pytest.raises(FetchError, match="合わない"):
        with_seen({NAME: FormRecord("x", (2, None, 13))}, seen_file(tmp_path / "a.tsv", row))


def test_seen_number_out_of_range_is_told(tmp_path: Path) -> None:
    forms = {NAME: FormRecord("x", (2, None, 13))}
    # 使わない様式の番号も、目で見たとおりに書ける
    seen = seen_file(tmp_path / "a.tsv", (NAME, 2, 9, "x"))
    assert with_seen(forms, seen)[NAME].forms == (2, 9, 13)
    with pytest.raises(FetchError, match="番号が違う"):
        with_seen(forms, seen_file(tmp_path / "b.tsv", (NAME, 2, 99, "x")))


@pytest.mark.parametrize(
    "text",
    [
        "pdf\tpage\tform\tsha256\n山田\t1\t7\tx\n",
        "pdf\tpage\tform\tsha256\n山田\t山田\t7\tx\n",
        "pdf\tpage\tform\tsha256\n山田\t1\t山田\tx\n",
        "pdf\tpage\tform\tsha256\n山田\t1\t7\n",
        "pdf\tpage\tform\tsha256\n山田\t1\t7\tx\t山田\n",
        "pdf\tpage\tform\tsha256\n\n山田\t1\t7\tx\n",
        f"pdf\tpage\tform\tsha256\n{NAME}\t312345678\t7\tx\n",
        f"pdf\tpage\tform\tsha256\n{NAME}\t2\t312345678\tx\n",
        "pdf\tpage\tform\t山田\n",
    ],
)
def test_words_written_by_hand_are_never_told(tmp_path: Path, text: str) -> None:
    path = tmp_path / "a.tsv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(FetchError, match=r"2 行目|列が違う") as error:
        with_seen({NAME: FormRecord("x", (2, None, 13))}, path)
    assert "山田" not in str(error.value)
    assert "312345678" not in str(error.value)


def test_seen_number_is_never_overwritten(home: Path) -> None:
    digest = hashlib.sha256((Path("local/pdf") / NAME).read_bytes()).hexdigest()
    seen_file(sorting.SEEN_FILE, (NAME, 4, 2, digest))
    with pytest.raises(FetchError, match="前後の番号と合わない"):
        sorting.load_all()


def test_empty_list_stops(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    FILES_FILE.write_text("{}", "utf-8")
    with pytest.raises(FetchError, match="一覧が無い"):
        sorting.load_all()


def test_records_are_kept(tmp_path: Path) -> None:
    forms = {NAME: FormRecord("x", (2, None, 7))}
    donors = {NAME: DonorRecord("x", {3: Donor.COMPANY, 4: None})}
    save_records(forms, tmp_path / "forms.json")
    save_records(donors, tmp_path / "donors.json")
    assert load_forms(tmp_path / "forms.json") == forms
    assert load_donors(tmp_path / "donors.json") == donors
    assert load_forms(tmp_path / "none.json") == {}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """総括表・個人・会社・区分の分からない明細・政治活動費の5ページの報告書が1つある。"""
    monkeypatch.chdir(tmp_path)
    pdf = tmp_path / "local/pdf" / NAME
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"pdf")
    digest = hashlib.sha256(b"pdf").hexdigest()
    store = Store(Path("local"), Path("data/manifest.json"))
    store.records[NAME] = Record("https://example.com", "", "2026-12-24", digest, 3, 5)
    store.save()
    listing = Listing("収支報告書", "政党本部", "甲党", [File(NAME, "https://example.com", "")])
    sorting_files(listing)
    save_records({NAME: FormRecord(digest, (2, 7, 7, 7, 15))}, sorting.FORMS_FILE)
    donors = {2: Donor.PERSON, 3: Donor.COMPANY, 4: None}
    save_records({NAME: DonorRecord(digest, donors)}, sorting.DONORS_FILE)
    clear()
    yield tmp_path
    clear()


def sorting_files(listing: Listing) -> None:
    save_json(FILES_FILE, {"R7": [asdict(listing)]})


def clear() -> None:
    sorting._readable.cache_clear()
    sorting._digest.cache_clear()


def test_only_confirmed_pages_pass(home: Path) -> None:
    pdf = Path("local/pdf") / NAME
    require_readable(pdf, 1, 2)
    require_readable(pdf.resolve(), 3, 7)
    for page, form, reason in (
        (2, 7, "個人"),
        (4, 7, "確かめられない"),
        (5, 15, "政治活動費"),
        (6, 7, "一覧に無い"),
        (1, 7, "様式が違う"),
        (3, 2, "様式が違う"),
    ):
        with pytest.raises(NotConfirmedError, match=reason):
            require_readable(pdf, page, form)


def test_unknown_or_changed_pdf_is_refused(home: Path) -> None:
    pdf = home / "local/pdf" / NAME
    other = pdf.with_name("ほか.pdf")
    other.write_bytes(b"pdf")
    outside = home / "a.pdf"
    outside.write_bytes(b"pdf")
    for path in (other, outside, home / "local/pdf/../../a.pdf"):
        with pytest.raises(NotConfirmedError):
            require_readable(path, 1, 2)
    pdf.write_bytes(b"changed")
    with pytest.raises(NotConfirmedError, match="仕分けたときと違う"):
        require_readable(pdf, 1, 2)
    pdf.unlink()
    with pytest.raises(NotConfirmedError):
        require_readable(pdf, 1, 2)


@pytest.mark.parametrize("name", [sorting.FORMS_FILE, sorting.DONORS_FILE])
def test_old_sorting_is_not_used(home: Path, name: Path) -> None:
    name.write_text(name.read_text("utf-8").replace('"sha256": "', '"sha256": "0'), "utf-8")
    with pytest.raises(NotConfirmedError, match="替わっている"):
        require_readable(Path("local/pdf") / NAME, 1, 2)


def test_missing_sorting_is_refused(home: Path) -> None:
    sorting.FORMS_FILE.unlink()
    with pytest.raises(NotConfirmedError, match="まだ読んでいない"):
        require_readable(Path("local/pdf") / NAME, 1, 2)


def test_missing_donors_refuse_only_donations(home: Path) -> None:
    sorting.DONORS_FILE.unlink()
    require_readable(Path("local/pdf") / NAME, 1, 2)
    with pytest.raises(NotConfirmedError):
        require_readable(Path("local/pdf") / NAME, 3, 7)


def test_unconfirmed_page_never_reaches_ocr(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reading, "read_images", lambda *_: pytest.fail("読み取りに渡した"))
    monkeypatch.setattr(pages, "render_page", lambda *_: pytest.fail("画像にした"))
    for page, form in ((2, Form.DONATION), (4, Form.DONATION), (3, Form.SUMMARY)):
        page_id = PageId(Path("local/pdf") / NAME, page, form)
        with pytest.raises(NotConfirmedError):
            read_pages({"p": page_id}, Method("packed", 150, packed=True))


RENDERERS: dict[str, Callable[[Path, int, int], Image.Image]] = {
    "donation": pages.render_donation_page,
    "table": pages.render_table_page,
    "band": pages.render_band_page,
    "amount": amounts.render_amount_page,
    "income": income.render_income_page,
    "income_ocr": income.render_ocr_page,
}


@pytest.fixture
def no_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (pages, income, amounts):
        monkeypatch.setattr(module, "render_page", lambda *_: pytest.fail("画像にした"))


@pytest.mark.parametrize("name", RENDERERS)
def test_every_renderer_refuses_by_itself(home: Path, no_picture: None, name: str) -> None:
    """命令を通さず直接呼んでも、確かめていないページは画像にならない。"""
    pdf = Path("local/pdf") / NAME
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    # 5 総括表の次から：交付金（合計だけ）・個人・区分不明・資産・番号不明
    save_records({NAME: FormRecord(digest, (2, 5, 7, 7, None))}, sorting.FORMS_FILE)
    donors = {3: Donor.PERSON, 4: None}
    save_records({NAME: DonorRecord(digest, donors)}, sorting.DONORS_FILE)
    clear()
    render = RENDERERS[name]
    for page in (2, 3, 4, 5, 6, 0):
        with pytest.raises(NotConfirmedError):
            render(pdf, page, 150)
    other = pdf.with_name("ほか.pdf")
    other.write_bytes(b"pdf")
    with pytest.raises(NotConfirmedError, match="一覧に無い"):
        render(other, 1, 150)


@pytest.mark.parametrize(
    ("name", "good"),
    [("donation", 7), ("table", 2), ("band", 13), ("amount", 13), ("income", 6), ("income_ocr", 6)],
)
def test_every_renderer_takes_only_its_own_form(
    home: Path, monkeypatch: pytest.MonkeyPatch, name: str, good: int
) -> None:
    class DrawnError(Exception):
        pass

    def draw(*_: object) -> Image.Image:
        raise DrawnError

    for module in (pages, income, amounts):
        monkeypatch.setattr(module, "render_page", draw)
    pdf = Path("local/pdf") / NAME
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    forms = (2, 3, 6, 7, 13)
    save_records({NAME: FormRecord(digest, forms)}, sorting.FORMS_FILE)
    save_records({NAME: DonorRecord(digest, {4: Donor.COMPANY})}, sorting.DONORS_FILE)
    clear()
    own = {"table": {2, 3, 13}, "band": {2, 3, 13}, "amount": {2, 3, 13}}.get(name, {good})
    for page, form in enumerate(forms, start=1):
        with pytest.raises(DrawnError if form in own else NotConfirmedError):
            RENDERERS[name](pdf, page, 150)
    # 仕分けたあとに中身が替わった PDF は、読むページでも断る
    pdf.write_bytes(b"changed")
    with pytest.raises(NotConfirmedError, match="仕分けたときと違う"):
        RENDERERS[name](pdf, forms.index(good) + 1, 150)


def _names_used(path: Path) -> set[str]:
    """ファイルが使う名前。別名での取り込みや、部品.名前 の形も拾う。"""
    used = set()
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.Import | ast.ImportFrom):
            used |= {part for alias in node.names for part in alias.name.split(".")}
            used |= set((getattr(node, "module", None) or "").split("."))
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
        elif isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            used.add(node.value)
    return used


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        ("render_page", {"pages", "income", "donors", "amounts", "left"}),
        ("pypdfium2", {"pages", "forms", "fetch", "grants"}),
        ("pages_of", {"forms"}),
    ],
)
def test_unchecked_ways_to_a_picture_stay_inside(name: str, allowed: set[str]) -> None:
    """読んでよいかを確かめずに PDF を画像にできる道具を、決めたファイルのほかで使わない。

    grants が開くのは公表額の PDF だけ（test_grants.py で試す）。
    """
    source = Path(sorting.__file__).parent
    assert {p.stem for p in source.rglob("*.py") if name in _names_used(p)} == allowed


@pytest.mark.parametrize("kind", ["table", "band", "donation"])
def test_other_income_never_becomes_a_whole_picture(
    home: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """その他の収入は「読む」ページだが、摘要が写る画像は作れない。"""
    pdf = Path("local/pdf") / NAME
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    save_records({NAME: FormRecord(digest, (2, 6, 7, 7, 15))}, sorting.FORMS_FILE)
    clear()
    require_readable(pdf, 2, 6)
    monkeypatch.setattr(pages, "render_page", lambda *_: pytest.fail("画像にした"))
    monkeypatch.setattr("sys.argv", ["pages", str(pdf), "2", "local/a.png", "--kind", kind])
    assert pages.main() == 1
    assert not Path("local/a.png").exists()


def test_measure_section_refuses_people(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(reading, "read_images", lambda *_: pytest.fail("読み取りに渡した"))
    monkeypatch.setattr("sys.argv", ["measure", "section", f"local/pdf/{NAME}:2-3"])
    with pytest.raises(SystemExit):
        measure.main()
    assert "読むページではない" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("page", "kind"), [(2, "donation"), (4, "donation"), (2, "band"), (3, "table"), (5, "table")]
)
def test_image_command_refuses_unconfirmed_pages(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    page: int,
    kind: str,
) -> None:
    monkeypatch.setattr(pages, "render_page", lambda *_: pytest.fail("画像にした"))
    args = ["pages", f"local/pdf/{NAME}", str(page), "local/a.png", "--kind", kind]
    monkeypatch.setattr("sys.argv", args)
    assert pages.main() == 1
    assert "画像を出さずに止めた" in capsys.readouterr().err
    assert not Path("local/a.png").exists()


def test_table(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["sorting"])
    assert sorting.main() == 0
    out = capsys.readouterr().out
    row = next(line for line in out.splitlines() if "甲党" in line)
    assert row.split() == ["R7", "甲党", "5", "1", "1", "0", "2", "1"]
    assert "支出の総括表のページが見つからない" in out
    monkeypatch.setattr("sys.argv", ["sorting", "pages"])
    assert sorting.main() == 0
    out = capsys.readouterr().out
    assert [line.split("\t")[0:3:2] for line in out.splitlines()] == [
        ["読む", "p1"],
        ["読む", "p3"],
        ["不明", "p4"],
    ]
    assert out.splitlines()[1].endswith("#page=3")
    monkeypatch.setattr("sys.argv", ["sorting", "all"])
    assert sorting.main() == 0
    out = capsys.readouterr().out
    assert [line.split("\t")[2] for line in out.splitlines()] == ["p1", "p2", "p3", "p4", "p5"]


def test_table_stops_without_forms(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sorting.FORMS_FILE.unlink()
    monkeypatch.setattr("sys.argv", ["sorting"])
    assert sorting.main() == 1
    assert "まだ読んでいない" in capsys.readouterr().err


def test_many_pages_to_read_are_told(capsys: pytest.CaptureFixture[str]) -> None:
    many = [sorting.Page(NAME, n, 2, Verdict.READ, "") for n in range(sorting.LIMIT + 1)]
    sorting.print_table({("R7", "甲党"): many})
    assert f"{sorting.LIMIT} ページを超える" in capsys.readouterr().out


def test_missing_manifest_record_stops(home: Path) -> None:
    Path("data/manifest.json").write_text("{}", "utf-8")
    with pytest.raises(FetchError):
        sorting.load_all()


def test_missing_summary_page_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    listed = [sorting.Page(NAME, 1, 13, Verdict.READ, "")]
    assert not sorting.print_table({("R7", "甲党"): listed})
    assert "収支の総括表のページが見つからない" in capsys.readouterr().out


def test_amount_pages_know_their_own_form(home: Path) -> None:
    pdf = Path("local/pdf") / NAME
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    save_records({NAME: FormRecord(digest, (2, 3, 13, 14, 17))}, sorting.FORMS_FILE)
    save_records({NAME: DonorRecord(digest, {})}, sorting.DONORS_FILE)
    clear()
    assert [amounts._form(pdf, page) for page in (1, 2, 3)] == [2, 3, 13]


@pytest.mark.parametrize("kind", ["table", "band"])
@pytest.mark.parametrize(("form", "made"), [(2, True), (3, False), (13, True)])
def test_business_income_is_not_shown_to_people(
    home: Path, monkeypatch: pytest.MonkeyPatch, form: int, made: bool, kind: str
) -> None:
    """事業収入には事業の名前と備考があるので、命令では画像にしない。"""
    pdf = Path("local/pdf") / NAME
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    save_records({NAME: FormRecord(digest, (form, 14, 14, 15, 17))}, sorting.FORMS_FILE)
    save_records({NAME: DonorRecord(digest, {})}, sorting.DONORS_FILE)
    clear()
    blank = Image.new("L", (100, 100), 255)
    monkeypatch.setattr(pages, "render_page", lambda *_: blank)
    monkeypatch.setattr("sys.argv", ["pages", str(pdf), "1", "local/a.png", "--kind", kind])
    assert (pages.main() == 0) is made
    assert Path("local/a.png").exists() is made


def test_a_table_read_as_another_table_is_refused(home: Path) -> None:
    page = PageId(Path("local/pdf") / NAME, 1, Form.EXPENSE)
    with pytest.raises(NotConfirmedError):
        read_pages({"p": page}, Method("packed", 150, packed=True))
