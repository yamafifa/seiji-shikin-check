"""様式の番号の読み取り。作り物のページだけを使い、名前の行の代わりに灰色を塗る。"""

import hashlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from seiji_shikin import forms
from seiji_shikin.collect import FILES_FILE
from seiji_shikin.fetch import FetchError, Record, Store
from seiji_shikin.forms import SHEETS, agreed, label_image, parse_label, read_forms, top_rule
from seiji_shikin.ocr import Token
from seiji_shikin.sorting import load_forms

WIDTH, HEIGHT = 1755, 1241
MARK = 120  # 名前の代わり。インクとして数えられる濃さ


def draw_form(
    rule: int = 150,
    label: bool = True,
    gap: int = 6,
    rules: bool = True,
    left: int = 120,
    alone: bool = False,
) -> Image.Image:
    """「(その7)」の形のかたまりと、表。表の2段目から下は、全部が名前の行のつもり。"""
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    if label:
        x = left
        for width, height in ((6, 24), (18, 20), (18, 20), (10, 20), (6, 24)):
            draw.rectangle((x, rule - 40 - height, x + width, rule - 40), fill=0)
            x += width + gap
    if rules:
        for y in range(rule, rule + 900, 45):
            draw.line((110, y, 1650, y), fill=0, width=3)
        for x in (110, 1650):
            draw.line((x, rule, x, rule + 900), fill=0, width=3)
    for y in range(rule + 45, rule + 900, 45):
        # alone なら、名前の段にも、番号と同じ形のかたまりだけがある
        for x in range(200, 420, 30) if not alone else ():
            draw.rectangle((x, y + 10, x + 20, y + 34), fill=MARK)
        # 名前の行にも、かっこで囲まれた短い文字があるとする
        for x, width in ((130, 6), (142, 18), (166, 6)):
            draw.rectangle((x, y + 10, x + width, y + 34), fill=MARK)
    return image


def shows_name(image: Image.Image) -> bool:
    return bool((np.abs(np.asarray(image).astype(int) - MARK) < 15).any())


def test_label_is_cut_without_names() -> None:
    label = label_image(draw_form())
    assert label is not None
    assert not shows_name(label)
    assert label.height < 40


def test_wide_gap_in_the_label_is_closed() -> None:
    near, far = label_image(draw_form(gap=6)), label_image(draw_form(gap=30))
    assert near is not None and far is not None
    assert abs(near.width - far.width) <= 4


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(draw_form(label=False), id="番号が無い"),
        pytest.param(draw_form(rules=False), id="線が無い"),
        pytest.param(draw_form(rule=420), id="表が下にずれている"),
        pytest.param(draw_form().rotate(90, expand=True), id="縦長"),
        pytest.param(draw_form().rotate(180), id="上下が逆"),
        pytest.param(Image.new("L", (WIDTH, HEIGHT), 255), id="白紙"),
        pytest.param(Image.new("L", (WIDTH, HEIGHT), 0), id="真っ黒"),
    ],
)
def test_unknown_page_gives_no_label(page: Image.Image) -> None:
    assert label_image(page) is None


@pytest.mark.parametrize("label", [True, False])
@pytest.mark.parametrize("alone", [True, False])
@pytest.mark.parametrize("lost", range(1, 7))
def test_lost_rules_never_show_names(lost: int, alone: bool, label: bool) -> None:
    """上の線が何本消えても、番号だけが出るか、何も出ない。"""
    page = draw_form(label=label, alone=alone)
    draw = ImageDraw.Draw(page)
    for index in range(lost):
        draw.rectangle((0, 146 + 45 * index, WIDTH, 154 + 45 * index), fill=255)
    for x in (110, 1650):  # 縦の線は残っている
        draw.line((x, 150, x, 1050), fill=0, width=3)
    found = label_image(page)
    assert found is None or not shows_name(found)


@pytest.mark.parametrize("lost", range(1, 7))
def test_streak_across_the_frame_never_shows_names(lost: int) -> None:
    """上の線が消え、白いすじが縦の線を切っていても、名前の段は出ない。"""
    page = draw_form(label=False, alone=True)
    draw = ImageDraw.Draw(page)
    for index in range(lost):
        draw.rectangle((112, 146 + 45 * index, 1648, 154 + 45 * index), fill=255)
    draw.rectangle((0, 150 + 45 * lost - 30, WIDTH, 150 + 45 * lost - 28), fill=255)
    found = label_image(page)
    assert found is None or not shows_name(found)


def test_shadow_at_the_edge_of_the_paper_does_not_stop() -> None:
    page = draw_form()
    ImageDraw.Draw(page).rectangle((0, 0, 12, HEIGHT), fill=0)
    assert label_image(page) is not None


def test_top_rule_ignores_short_lines() -> None:
    ink = np.zeros((HEIGHT, WIDTH), np.uint8)
    ink[50, 100:200] = 1
    assert top_rule(ink) is None
    ink[80, 100:500] = 1
    found = top_rule(ink)
    assert found is not None
    assert abs(found[0] - 80) <= 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(その7)", 7),
        ("(その17)", 17),
        ("（その１３）", 13),
        ("( その 2 )", 2),
        ("その3", 3),
        ("(その)", None),
        ("(その0)", None),
        ("(その123)", None),
        ("(その7)山田", None),
        ("山田7", None),
        ("", None),
    ],
)
def test_parse_label(text: str, expected: int | None) -> None:
    assert parse_label(text) == expected


def test_two_readings_must_agree() -> None:
    assert agreed(("(その7)", "(その 7)")) == 7
    assert agreed(("(その7)", "(その17)")) is None
    assert agreed(("(その7)", "")) is None


@pytest.mark.parametrize("sheet", SHEETS)
def test_sheet_returns_texts_in_order(sheet: forms.Sheet) -> None:
    count = 3
    image = sheet.compose([Image.new("L", (100, 30), 0)] * count)
    ink = np.flatnonzero((np.asarray(image) < 128).any(axis=1))
    starts = [int(y) for y in ink if y - 1 not in ink]
    tokens = [
        Token(f"{part}{i}", 0.1 + 0.2 * n, y - 0.001, 0.2 + 0.2 * n, y + 0.001)
        for i, y in enumerate((s + 15) / image.height for s in starts)
        for n, part in ((1, "b"), (0, "a"))
    ]
    assert sheet.texts(tokens, count) == ["a0b0", "a1b1", "a2b2"]


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Store:
    monkeypatch.chdir(tmp_path)
    store = Store(Path("local"), Path("data/manifest.json"))
    for number in range(2):
        name = f"R7/甲党/収支報告書_0{number}.pdf"
        path = Path("local/pdf") / name
        path.parent.mkdir(parents=True, exist_ok=True)
        draw_form(label=number == 0).save(path, resolution=150)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        store.records[name] = Record("https://example.com", "", "2026-12-24", digest, 1, 1)
    return store


def read(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[int]:
    calls: list[int] = []

    def answer(images: list[Image.Image]) -> list[tuple[str, str]]:
        calls.append(len(images))
        return [(answers[0], answers[-1])] * len(images)

    monkeypatch.setattr(forms, "read_twice", answer)
    return calls


def test_forms_are_read_once(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = read(monkeypatch, "(その7)")
    names = list(store.records)
    path = Path("data/forms.json")
    assert read_forms(names, store, path) == 2
    assert [record.forms for record in load_forms(path).values()] == [(7,), (None,)]
    assert read_forms(names, store, path) == 0
    assert calls == [1]


def test_changed_pdf_stops_the_reading(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    read(monkeypatch, "(その7)")
    names = list(store.records)
    (Path("local/pdf") / names[0]).write_bytes((Path("local/pdf") / names[1]).read_bytes())
    with pytest.raises(FetchError, match="取ったときと違う"):
        read_forms(names, store, Path("data/forms.json"))
    assert not Path("data/forms.json").exists()


def test_command_stops_when_pdfs_are_missing(
    store: Store, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    FILES_FILE.parent.mkdir(exist_ok=True)
    FILES_FILE.write_text(
        '{"R7": [{"kind": "収支報告書", "role": "政党本部", "org": "甲党",'
        ' "files": [{"name": "R7/甲党/a.pdf", "url": "https://example.com", "contents": ""}]}]}',
        "utf-8",
    )
    monkeypatch.setattr("sys.argv", ["forms"])
    monkeypatch.setattr(forms, "stop_cleanly", lambda: None)
    assert forms.main() == 1
    assert "手元に無い" in capsys.readouterr().err
