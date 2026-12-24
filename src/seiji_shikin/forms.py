"""ページの左上の「(その7)」という様式の番号だけを、名前の行に触れずに読む。

番号は、表のいちばん上の線より上にある。名前の行は、必ずその線より下にある。
線より上の、かっこで囲まれた短い文字だけを切り出し、たくさんのページの分を1枚に並べて読む。
線が見つからないページや、線がふつうより下にあるページは、切り出さずに「分からない」とする。
"""

import argparse
import hashlib
import re
import sys
import time
import unicodedata
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from itertools import batched
from multiprocessing import get_context
from pathlib import Path

import cv2
import numpy as np
import pypdfium2 as pdfium
from numpy.typing import NDArray
from PIL import Image

from seiji_shikin.collect import FILES_FILE, LOCAL, MANIFEST_FILE, load_files
from seiji_shikin.fetch import FetchError, Store, only_one
from seiji_shikin.ocr import OcrError, Token, read_images, stop_cleanly
from seiji_shikin.sorting import (
    FORMS_FILE,
    FormRecord,
    load_forms,
    report_listings,
    save_records,
)

DPI = 300
_WORKERS = 8

# 番号を探すときの画像の幅。下の長さは、すべてこの幅のときの画素の数
_WIDTH = 1755
_INK = 160
_RULE = 170  # これより長く横に続くインクを、表の線とみなす
_LOWEST_RULE = 0.30  # 表の上の線は、ページの上から3割までにある。名前の行だけは、これより上に来ない
_EDGE = 30  # 紙の端の影は、表の線と見なさない
_FRAME = 60  # 選んだ線より上に、これより長い縦の線が続いていれば、一番上の線ではない
_FARTHEST = 200  # 番号の下端から表の線までの、いちばん長い間
_LEFT_PART = 0.35


@dataclass(frozen=True)
class _Piece:
    """つながったインクのかたまり。"""

    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def middle(self) -> float:
        return self.top + self.height / 2

    @property
    def is_bracket(self) -> bool:
        return self.width <= 0.5 * self.height


def top_rule(ink: NDArray[np.uint8]) -> tuple[int, NDArray[np.uint8]] | None:
    """表のいちばん上の線の高さと、左半分の横線だけの絵。"""
    left = cv2.dilate(ink[:, : ink.shape[1] // 2], np.ones((3, 1), np.uint8))
    rules = cv2.morphologyEx(left, cv2.MORPH_OPEN, np.ones((1, _RULE), np.uint8)).astype(np.uint8)
    ys = np.flatnonzero(rules.any(axis=1))
    if not ys.size or ys[0] > ink.shape[0] * _LOWEST_RULE:
        return None
    if _goes_up(left[: int(ys[0])]):
        return None
    return int(ys[0]), rules


def _goes_up(above: NDArray[np.integer | np.floating]) -> bool:
    """選んだ線より上に、表の縦の線が続いているか。上の線が消えていれば、名前の段が上にある。"""
    if above.shape[0] <= _FRAME:
        return False
    thick = cv2.dilate(above[-_FRAME - 5 : -5], np.ones((1, 3), np.uint8))
    # 白いすじで少し途切れていても、線と見なす
    return bool(((thick[:, _EDGE:] > 0).mean(axis=0) >= 0.85).any())


def _find_pieces(ink: NDArray[np.uint8]) -> list[_Piece] | None:
    """「(その7)」の文字のかたまりを、左から順に返す。"""
    found = top_rule(ink)
    if found is None:
        return None
    rule, rules = found
    # 紙の傾きで、左のほうの線が少し下にあることがある
    area = ink[: rule + 8, : int(ink.shape[1] * _LEFT_PART)].copy()
    area[cv2.dilate(rules[: area.shape[0], : area.shape[1]], np.ones((3, 9), np.uint8)) > 0] = 0
    _, _, stats, _ = cv2.connectedComponentsWithStats(area, connectivity=8)
    pieces = [_Piece(int(x), int(y), int(w), int(h)) for x, y, w, h, _ in stats[1:]]
    rows: list[list[_Piece]] = []
    for piece in sorted(pieces, key=lambda piece: piece.middle):
        if not (9 <= piece.height <= 32 and piece.width < 45 and piece.left > 8):
            continue
        if rows and piece.middle - np.mean([other.middle for other in rows[-1]]) < 9:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    for row in rows:
        groups: list[list[_Piece]] = []
        for piece in sorted(row, key=lambda piece: piece.left):
            if groups and piece.left - max(other.right for other in groups[-1]) < 45:
                groups[-1].append(piece)
            else:
                groups.append([piece])
        for group in groups:
            if _is_label(group) and rule - max(p.top + p.height for p in group) < _FARTHEST:
                return group
    return None


def _is_label(group: list[_Piece]) -> bool:
    first, last = group[0], max(group, key=lambda piece: piece.right)
    # 始めのかっこは、「そ」とくっついていることがある
    starts = first.is_bracket or first.width > 1.1 * first.height
    return (
        len(group) >= 3
        and 38 <= last.right - first.left <= 190
        and starts
        and last.is_bracket
        and last is not first
    )


def label_image(image: Image.Image) -> Image.Image | None:
    """番号の文字だけを、すき間を詰めて並べた画像。見つからなければ None。

    「(その　　7)」のすき間が広いと、7 が 17 に読まれるため、詰める。
    """
    if image.width <= image.height:
        return None
    small = image.resize((_WIDTH, round(image.height * _WIDTH / image.width)))
    pieces = _find_pieces((np.asarray(small) < _INK).astype(np.uint8))
    if pieces is None:
        return None
    spans = [[pieces[0].left, pieces[0].right]]
    for piece in pieces[1:]:
        if piece.left - spans[-1][1] > 4:
            spans.append([piece.left, piece.right])
        else:
            spans[-1][1] = max(spans[-1][1], piece.right)
    scale = image.width / _WIDTH
    top = round((min(p.top for p in pieces) - 2) * scale)
    bottom = round((max(p.top + p.height for p in pieces) + 0.5) * scale)
    parts = [
        image.crop((round((left - 1.5) * scale), top, round((right + 1.5) * scale), bottom))
        for left, right in spans
    ]
    label = Image.new("L", (sum(part.width + 4 for part in parts), bottom - top), 255)
    x = 0
    for part in parts:
        label.paste(part, (x, 0))
        x += part.width + 4
    return label


@dataclass(frozen=True)
class Sheet:
    """小さな画像を縦1列に並べる形。横に並べると、つなげて読まれる。"""

    rows: int
    width: int
    pitch: int
    scale: float

    def compose(self, images: list[Image.Image]) -> Image.Image:
        sheet = Image.new("L", (self.width, self.rows * self.pitch + 80), 255)
        for index, image in enumerate(images):
            size = (round(image.width * self.scale), round(image.height * self.scale))
            resized = image.resize(size, Image.Resampling.LANCZOS)
            sheet.paste(resized, (60, 60 + index * self.pitch))
        return sheet

    def texts(self, tokens: list[Token], count: int) -> list[str]:
        found: list[list[Token]] = [[] for _ in range(count)]
        height = self.rows * self.pitch + 80
        for token in tokens:
            index = int((token.y * height - 40) // self.pitch)
            if 0 <= index < count:
                found[index].append(token)
        return ["".join(t.text for t in sorted(row, key=lambda t: t.left)) for row in found]


# 並べ方と大きさを変えて2回読み、同じ答えのときだけ使う
SHEETS = (Sheet(40, 1000, 70, 1.0), Sheet(30, 800, 90, 1.4))


def read_twice(images: list[Image.Image]) -> list[tuple[str, str]]:
    """画像ごとに、2通りの並べ方で読んだ文字。"""
    composed: dict[str, Image.Image] = {}
    for kind, sheet in enumerate(SHEETS):
        for number, part in enumerate(batched(images, sheet.rows, strict=False)):
            composed[f"{kind}-{number}"] = sheet.compose(list(part))
    tokens = read_images(composed)
    readings: list[list[str]] = []
    for kind, sheet in enumerate(SHEETS):
        texts: list[str] = []
        for number, part in enumerate(batched(images, sheet.rows, strict=False)):
            texts += sheet.texts(tokens[f"{kind}-{number}"], len(part))
        readings.append(texts)
    return list(zip(*readings, strict=True))


def parse_label(text: str) -> int | None:
    plain = re.sub(r"\s", "", unicodedata.normalize("NFKC", text))
    match = re.fullmatch(r"\(?その([1-9]\d?)\)?", plain)
    return int(match[1]) if match else None


def agreed(readings: tuple[str, str]) -> int | None:
    first, second = (parse_label(text) for text in readings)
    return first if first == second else None


def pages_of(pdf: Path, dpi: int = DPI) -> Iterator[Image.Image]:
    document = pdfium.PdfDocument(pdf)
    try:
        for page in document:
            image: Image.Image = page.render(scale=dpi / 72, grayscale=True).to_pil().convert("L")
            yield image
    finally:
        document.close()


def _labels(pdf: Path) -> tuple[str, list[Image.Image | None]]:
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    return digest, [label_image(image) for image in pages_of(pdf)]


def read_forms(names: list[str], store: Store, path: Path = FORMS_FILE) -> int:
    """まだ読んでいない PDF の番号を読んで足す。途中で止めても、続きから読める。"""
    records = load_forms(path)
    todo = [
        name
        for name in names
        if name not in records or records[name].sha256 != store.records[name].sha256
    ]
    started = time.monotonic()
    done = 0
    with ProcessPoolExecutor(_WORKERS, get_context("forkserver")) as pool:
        for part in batched(todo, 16, strict=False):
            results = list(pool.map(_labels, [store.local / "pdf" / name for name in part]))
            for name, (digest, _) in zip(part, results, strict=True):
                if digest != store.records[name].sha256:
                    raise FetchError(f"PDF の中身が、取ったときと違う: {name}")
            found = [label for _, pages in results for label in pages if label is not None]
            numbers = iter([agreed(readings) for readings in read_twice(found)] if found else [])
            for name, (digest, pages) in zip(part, results, strict=True):
                forms = tuple(None if label is None else next(numbers) for label in pages)
                records[name] = FormRecord(digest, forms)
            save_records(records, path)
            done += len(part)
            seconds = time.monotonic() - started
            print(f"{done}/{len(todo)} ファイル（{seconds:.0f}秒）", flush=True)
    return len(todo)


def main() -> int:
    parser = argparse.ArgumentParser(description="収支報告書の全ページの、様式の番号を読む")
    parser.parse_args()
    stop_cleanly()
    store = Store(LOCAL, MANIFEST_FILE)
    listings = report_listings(load_files(FILES_FILE))
    names = [file.name for _, listing in listings for file in listing.files]
    if missing := [n for n in names if n not in store.records or not (LOCAL / "pdf" / n).exists()]:
        print(
            f"止めた: 手元に無い PDF が {len(missing)} 件ある。先に collect fetch", file=sys.stderr
        )
        return 1
    try:
        with only_one(LOCAL):
            new = read_forms(names, store)
    except (FetchError, OcrError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1
    forms = [form for name in names for form in load_forms(FORMS_FILE)[name].forms]
    print(
        f"新しく読んだ {new} ファイル。全 {len(forms)} ページ、番号が分からない {forms.count(None)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
