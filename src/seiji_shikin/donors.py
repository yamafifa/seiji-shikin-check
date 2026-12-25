"""寄附の明細のページを、個人・会社や団体・政治団体に分ける。名前の行には触れない。

読むのは、表の1段目の「寄附者の区分」の答えの欄と、最後のページの金額の欄の数字だけ。
別々の手がかりが2つ合ったときだけ決める。
1. 1段目の答えを、並べ方を変えて2回読み、同じだった
2. 同じ区分が続く最後のページの合計が、総括表のその区分の金額と、1円まで同じだった
"""

import argparse
import csv
import re
import sys
import unicodedata
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from itertools import batched, cycle, islice, pairwise
from multiprocessing import get_context
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image

from seiji_shikin import tables
from seiji_shikin.collect import FILES_FILE, LOCAL, MANIFEST_FILE, load_files
from seiji_shikin.fetch import FetchError, Store, only_one
from seiji_shikin.forms import Sheet, top_rule
from seiji_shikin.ocr import OcrError, read_images, stop_cleanly
from seiji_shikin.pages import render_page, vertical_lines
from seiji_shikin.sorting import (
    DETAIL_YEARS,
    DONATION,
    DONORS_FILE,
    FORMS_FILE,
    PDFS,
    SEEN_FILE,
    Donor,
    DonorRecord,
    check_same,
    check_seen,
    load_forms,
    save_records,
    sort_all,
    with_seen,
)

TOTALS_FILE = Path("data/donor_totals.tsv")
DPI = 300
_WORKERS = 8
# 測った様式の、金額の欄の左端と右端（ページの幅を1とする）。スキャンの横のずれが 0.012 まである
_AMOUNTS = (
    (0.237, 0.371),
    (0.248, 0.500),
    (0.265, 0.397),
    (0.316, 0.479),
    (0.319, 0.538),
    (0.342, 0.444),
)
_AWAY = 0.018
_ROWS = 24  # 合計を読むとき、1枚に並べる行の数
_WIDTH = 1755  # 線を探すときの画像の幅。下の長さは、この幅のときの画素の数
_INK = 160
_SHEETS = (Sheet(30, 1300, 100, 1.3), Sheet(24, 1500, 120, 1.6))


_WORDS = {
    Donor.PERSON: ("1", "個人"),
    Donor.COMPANY: ("2", "法人"),
    Donor.POLITICAL: ("3", "政治団体"),
}


def _groups(marks: NDArray[np.bool_], gap: int) -> list[NDArray[np.intp]]:
    found = np.flatnonzero(marks)
    return [g for g in np.split(found, np.flatnonzero(np.diff(found) > gap) + 1) if g.size]


def _joins(column: NDArray[np.generic], rules: NDArray[np.generic], start: int) -> bool:
    """start から上と下へ続く縦の線の両端が、横の線に届いているか。"""
    white = np.flatnonzero(column == 0)
    above, below = white[white < start], white[white > start]
    first = int(above[-1]) + 1 if above.size else 0
    last = int(below[0]) if below.size else column.size
    return bool(rules[first:start].any() and rules[start:last].any())


def answer_cell(image: Image.Image) -> Image.Image | None:
    """1段目の「寄附者の区分」の答えの欄だけの画像。線の並びが様式と違えば None。

    名前の行に触れないための条件は3つ。上の線が見つかっている。段の高さが見出しの高さである。
    「代表者の氏名」の欄の左の線が無い（この線は2段目より下にだけある。表の右端なら、横の線も
    そこで終わる）。
    """
    scale = image.width / _WIDTH
    small = image.resize((_WIDTH, round(image.height / scale)))
    ink = (np.asarray(small) < _INK).astype(np.uint8)
    found = top_rule(ink)
    if found is None:
        return None
    across = cv2.morphologyEx(
        cv2.dilate(ink, np.ones((3, 1), np.uint8)), cv2.MORPH_OPEN, np.ones((1, 170), np.uint8)
    )
    middle = across[:, int(_WIDTH * 0.40) : int(_WIDTH * 0.78)].any(axis=1)
    middle[: max(found[0] - 15, 0)] = False
    rules = _groups(middle, 6)
    if len(rules) < 2:
        return None
    top, bottom = int(rules[0][-1]), int(rules[1][0])
    if not 14 <= bottom - top <= 50:
        return None
    thick = cv2.dilate(ink, np.ones((1, 3), np.uint8))
    down = thick[top : bottom + 1].mean(axis=0) > 0.97
    lines = [float(group.mean()) for group in _groups(down, 3)]
    ends = [x for x in lines if x > 0.82 * _WIDTH]
    table_end = int(np.flatnonzero(across[rules[0]].any(axis=0))[-1])
    if len(ends) > 1 or (ends and ends[0] < 0.93 * _WIDTH and table_end > ends[0] + 15):
        return None
    # 段が低いと、文字の縦の線も拾う。表の線だけが、上下の横の線につながる
    middle_row = (top + bottom) // 2
    inner = [
        x
        for x in lines
        if 0.38 * _WIDTH < x < 0.82 * _WIDTH
        and _joins(thick[:, round(x)], across[:, round(x)], middle_row)
    ]
    if len(inner) < 2 or inner[0] > 0.60 * _WIDTH or inner[1] < 0.50 * _WIDTH:
        return None
    right = ends[0] if ends else min(table_end, 0.97 * _WIDTH)
    box = (inner[1] + 4, top + 3, right - 4, bottom - 2)
    return image.crop(tuple(round(x * scale) for x in box))  # type: ignore[arg-type]


def circled(cell: Image.Image) -> Donor | None:
    """3つの答えが並んでいて、番号に丸を付ける様式で、丸の付いた答え。"""
    ink = np.asarray(cell) < _INK
    widths = []
    for start, end in ((0.03, 0.10), (0.21, 0.295), (0.715, 0.79)):
        part = ink[:, int(start * cell.width) : int(end * cell.width)]
        columns = np.flatnonzero(part.sum(axis=0) >= 2)
        widths.append(int(columns[-1] - columns[0] + 1) if columns.size else 0)
    order = sorted(widths)
    if order[0] < 0.01 * cell.width or order[2] < 1.4 * order[1]:
        return None
    return list(Donor)[widths.index(order[2])]


def parse_answer(text: str, cell: Image.Image) -> Donor | None:
    plain = re.sub(r"\s", "", unicodedata.normalize("NFKC", text))
    found = [donor for donor, (_, word) in _WORDS.items() if word in plain]
    if len(found) >= 2:
        return circled(cell)
    if not found:
        return None
    # 番号も読めたのに言葉と違えば、どちらかの読み違い
    numbers = set(re.findall(r"[1-3]", plain))
    return found[0] if numbers <= {_WORDS[found[0]][0]} else None


def tidy(cell: Image.Image) -> Image.Image:
    """点のごみを消して、左右の余白を切る。"""
    ink = (np.asarray(cell) < _INK).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    small = np.asarray(stats)[:, cv2.CC_STAT_AREA] < 12
    ink[small[np.asarray(labels, dtype=np.intp)]] = 0
    columns = np.flatnonzero(ink.any(axis=0))
    if columns.size:
        ink = ink[:, max(int(columns[0]) - 10, 0) : int(columns[-1]) + 10]
    return Image.fromarray(np.where(ink > 0, 0, 255).astype(np.uint8))


def read_donors(cells: list[Image.Image]) -> list[Donor | None]:
    if not cells:
        return []
    tidied = [tidy(cell) for cell in cells]
    composed: dict[str, Image.Image] = {}
    for kind, sheet in enumerate(_SHEETS):
        for start in range(0, len(cells), sheet.rows):
            # 空きの多い紙では文字が見つからないことがあるので、くり返して紙を埋める
            part = list(islice(cycle(tidied[start : start + sheet.rows]), sheet.rows))
            composed[f"{kind}-{start}"] = sheet.compose(part)
    tokens = read_images(composed)
    texts = [
        [
            text
            for start in range(0, len(cells), sheet.rows)
            for text in sheet.texts(tokens[f"{kind}-{start}"], min(sheet.rows, len(cells) - start))
        ]
        for kind, sheet in enumerate(_SHEETS)
    ]
    result = []
    for cell, first, second in zip(cells, *texts, strict=True):
        a, b = parse_answer(first, cell), parse_answer(second, cell)
        result.append(a if a == b else None)
    return result


def amount_range(lines: list[float]) -> tuple[float, float] | None:
    """縦の線の並びから、金額の欄の左右を決める。

    様式は何種類もあるが、右半分でいちばん広い欄が住所、その左が年月日、名前と年月日の間が
    金額。名前の欄は、年月日より左でいちばん広い。
    """
    gaps = [after - before for before, after in pairwise(lines)]
    if len(gaps) < 5:
        return None
    address = max(
        (i for i in range(len(gaps)) if lines[i] > 0.40), key=lambda i: gaps[i], default=0
    )
    if address < 3:
        return None
    name = max(range(address - 1), key=lambda i: gaps[i])
    left, right = lines[name + 1], lines[address - 1]
    # 名前の欄にすじがあると、名前の欄まで広がる。測った様式の位置でなければ読まない
    if not any(abs(left - a) < _AWAY and abs(right - b) < _AWAY for a, b in _AMOUNTS):
        return None
    return left, right


def last_amounts(pdf: Path, page: int, dpi: int) -> list[tables.DigitRow]:
    """ページの金額の欄の、下から3つまでの数字の行。最後のページでは、この中に「合計」がある。"""
    image = render_page(pdf, page, dpi)
    ink = tables.ink_of(image)
    # 短い表でも縦の線が見つかるよう、表のある高さだけで探す
    across = cv2.morphologyEx(
        cv2.dilate(ink, np.ones((5, 1), np.uint8)), cv2.MORPH_OPEN, np.ones((1, 340), np.uint8)
    )
    heights = np.flatnonzero(across.any(axis=1))
    if heights.size < 2 or heights[-1] - heights[0] < 0.08 * image.height:
        return []
    top, bottom = int(heights[0]), int(heights[-1])
    found = amount_range(vertical_lines(image.crop((0, top, image.width, bottom))))
    if found is None:
        return []
    left, right = (round(x * image.width) for x in found)
    return tables.digit_rows(ink, left + 4, right - 3, top, bottom + 3)[-3:]


def read_totals(pages: list[tuple[Path, int]]) -> list[set[int]]:
    """ページごとの、合計かもしれない数。"""
    # 数字の大きい様式は、小さめの画像でないと数字と見なされない
    rows = [
        [row for dpi in (tables.DPI, 240) for row in last_amounts(pdf, page, dpi)]
        for pdf, page in pages
    ]
    pairs: list[tables.DigitPair] = [(row, None) for page_rows in rows for row in page_rows]
    # 1枚に多く並べると、縦に長すぎて読めなくなる
    parts = {f"{n:03d}": list(part) for n, part in enumerate(batched(pairs, _ROWS, strict=False))}
    if not parts:
        return [set() for _ in pages]
    tokens = read_images({key: tables.compose(part) for key, part in parts.items()})
    read = iter(x for key, part in parts.items() for x in tables.read_composed(part, tokens[key]))
    return [{int(a) for a, _ in islice(read, len(r)) if a} for r in rows]


# 1つの報告書の寄附の明細のページと、1段目の答え
Answer = tuple[str, int, Donor | None]


def sections(answers: list[Answer]) -> list[tuple[Donor, list[Answer]]]:
    """同じ区分が続くページのまとまり。読めなかったページは、前後が同じ区分ならその中に入れる。"""
    result: list[tuple[Donor, list[Answer]]] = []
    waiting: list[Answer] = []
    for answer in answers:
        donor = answer[2]
        if donor is None:
            waiting.append(answer)
        elif result and result[-1][0] is donor:
            result[-1][1].extend([*waiting, answer])
            waiting = []
        else:
            result.append((donor, [answer]))
            waiting = []
    return result


def load_expected(path: Path) -> dict[tuple[str, str], dict[Donor, int]]:
    """総括表の、区分ごとの寄附の金額。会話で読んだもの。3つを足して小計と合うことを確かめる。"""
    result = {}
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, delimiter="\t")
        for number, row in enumerate(reader, start=2):
            if reader.line_num != number:
                raise FetchError(f"{path} の {number} 行目が空か、1つの行に収まっていない")
            # 手で書いた文字は、名前かもしれないので出さない
            try:
                amounts = {donor: int(row[donor.value]) for donor in Donor}
                total, key = int(row["小計"]), (row["年"], row["団体"])
            except (KeyError, TypeError, ValueError):
                raise FetchError(f"{path} の {number} 行目に、読めない欄がある") from None
            if sum(amounts.values()) != total:
                raise FetchError(f"{path} の {number} 行目の足し算が合わない")
            if key in result:
                raise FetchError(f"{path} に同じ団体・年が2つある: {number} 行目")
            result[key] = amounts
    return result


def _before(donor: Donor) -> list[Donor]:
    order = list(Donor)
    return order[: order.index(donor)]


def confirm(
    answers: list[Answer], totals: list[set[int]], expected: dict[Donor, int]
) -> tuple[dict[tuple[str, int], Donor | None], list[str]]:
    """2つの手がかりが合った区分だけを決める。totals は、まとまりごとの最後のページの数。

    食い違えば、その区分のページを全部「分からない」にする。会社・団体と政治団体は、前にある
    まとまりが全部決まったときだけ決める。前の個人のまとまりの最後が、会社・団体と読み違えられて
    いるかもしれないため（そのときは、個人の合計が合わない）。
    """
    result: dict[tuple[str, int], Donor | None] = {(a[0], a[1]): None for a in answers}
    problems = []
    found = sections(answers)
    count = Counter(donor for donor, _ in found)
    # 並びは、個人・会社や団体・政治団体の順。ここまでのまとまりと、総括表に寄附がある前の区分が
    # 全部決まっていなければ、読み違えたページがまざっているかもしれない
    sure = True
    settled = set()
    for (donor, members), total in zip(found, totals, strict=True):
        name, page, _ = members[-1]
        if count[donor] > 1:
            problems.append(
                f"{donor} のまとまりが {count[donor]} つに分かれている（{name} p{page}）"
            )
        elif not expected[donor] or expected[donor] not in total:
            problems.append(f"{donor} の合計が総括表と合うか確かめられない（{name} p{page}）")
        elif donor is not Donor.PERSON and (
            not sure or any(expected[d] and d not in settled for d in _before(donor))
        ):
            problems.append(f"{donor} の前のまとまりが決まらないので、始まりが分からない")
        else:
            # 前後が個人のページに挟まれたページは、読めなくても個人とする（読まない側）。
            # 会社・団体や政治団体に挟まれたページは、個人かもしれないので「分からない」のまま
            person = donor is Donor.PERSON
            settled.add(donor)
            result.update({(n, p): donor if person else d for n, p, d in members})
            continue
        sure = False
    for donor in Donor:
        if expected[donor] and not count[donor]:
            problems.append(f"総括表に {donor} の寄附があるのに、明細のページが見つからない")
    return result, problems


def _cells(place: tuple[str, int]) -> Image.Image | None:
    name, page = place
    return answer_cell(render_page(PDFS / name, page, DPI))


def main() -> int:
    parser = argparse.ArgumentParser(description="寄附の明細のページを、寄附者の区分で分ける")
    parser.parse_args()
    stop_cleanly()
    try:
        with only_one(LOCAL):
            return _run()
    except (FetchError, OcrError) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1


def _run() -> int:
    expected = load_expected(TOTALS_FILE)
    store = Store(LOCAL, MANIFEST_FILE)
    places: dict[tuple[str, str], list[tuple[str, int]]] = {}
    everything = sort_all(
        load_files(FILES_FILE), store, with_seen(load_forms(FORMS_FILE), SEEN_FILE), {}
    )
    for (year, org), pages in everything.items():
        if year in DETAIL_YEARS:
            places[year, org] = [(p.pdf, p.page) for p in pages if p.form == DONATION]
    names = {name for listed in places.values() for name, _ in listed}
    if not names or DETAIL_YEARS - {year for year, _ in places}:
        raise FetchError(f"{'・'.join(sorted(DETAIL_YEARS))} の寄附の明細が、一覧に無い")
    if lost := [str(n) for n, key in enumerate(expected, start=2) if key not in places]:
        raise FetchError(f"{TOTALS_FILE} の {'・'.join(lost)} 行目の団体が、一覧に無い")
    check_seen(everything, SEEN_FILE)
    for name in sorted(names):
        check_same(PDFS / name, store.records[name].sha256)
    records = {name: DonorRecord(store.records[name].sha256, {}) for name in names}
    answers = find_answers([place for listed in places.values() for place in listed])
    found = {
        key: [(name, page, answers[name, page]) for name, page in listed]
        for key, listed in places.items()
    }
    ends = [members[-1] for listed in found.values() for _, members in sections(listed)]
    totals = iter(read_totals([(PDFS / name, page) for name, page, _ in ends]))
    unknown = 0
    for key, listed in found.items():
        amounts = expected.get(key, dict.fromkeys(Donor, 0))
        confirmed, problems = confirm(listed, list(islice(totals, len(sections(listed)))), amounts)
        for (name, page), donor in confirmed.items():
            records[name].donors[page] = donor
        count = Counter(confirmed.values())
        unknown += count[None]
        told = "、".join(f"{d} {count[d]}" for d in Donor if count[d])
        print(f"{' '.join(key)}: {told or '決まったページは無い'}、不明 {count[None]}")
        for problem in problems:
            print(f"  要確認 {problem}")
    save_records(records, DONORS_FILE)
    print(f"不明 {unknown} ページ")
    return 0


def find_answers(places: list[tuple[str, int]]) -> dict[tuple[str, int], Donor | None]:
    with ProcessPoolExecutor(_WORKERS, get_context("forkserver")) as pool:
        cells = list(pool.map(_cells, places, chunksize=8))
    read = iter(read_donors([cell for cell in cells if cell is not None]))
    return {
        place: None if cell is None else next(read)
        for place, cell in zip(places, cells, strict=True)
    }


if __name__ == "__main__":
    sys.exit(main())
