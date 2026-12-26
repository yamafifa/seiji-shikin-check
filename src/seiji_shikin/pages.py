"""PDF のページを、正しい向きの画像にする。

寄附の明細のページには「職業（又は代表者の氏名）」の欄がある。個人の名前なので、
読み取りにも人の目にも渡さないよう、その欄を塗りつぶした画像だけを作る。

画像を作る render_…_page は、仕分けで「読む」と確かめたページかを自分で確かめる。確かめずに画像に
する render_page を使ってよいのは、このファイルと income・donors・amounts・left だけ。
"""

import argparse
import sys
from itertools import pairwise
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from numpy.typing import NDArray
from PIL import Image, ImageDraw

from seiji_shikin.sorting import (
    DONATION,
    PDFS,
    WHOLE,
    Donor,
    NotConfirmedError,
    require_donor,
    require_readable,
)

LOCAL = Path("local")
DEFAULT_DPI = 150

# 縦線を探すときの画像の幅。解像度が違っても同じ条件で探せるよう、ここにそろえる
_SCAN_WIDTH = 1755
_INK = 160
_STRIPS = 40
_MIN_STRIPS = 20
_MASK_MARGIN = 0.004

# 表の幅を1としたときの「代表者の氏名」の欄の左端・右端のありうる範囲。
# 表のいちばん右が「備考」、その左が「代表者の氏名」という並びは、測った2つの様式で同じ
_LEFT_RANGE = (0.80, 0.86)
_RIGHT_RANGE = (0.93, 0.99)
# 寄附の明細にあって、集計表には無い線の位置。始めの組は、名前の欄と金額の欄の間
_DONATION_SIGNS = ((0.10, 0.26), _LEFT_RANGE, _RIGHT_RANGE)
# 線が何本か欠けても、紙が傾いても明細と分かるよう、欄の左端のあたり（ページの幅を1とする）に
# 縦線の切れはしがある帯を数える。実物では、明細が 24 以上、集計表が 15 以下
_PIECES_RANGE = (0.70, 0.86)
_DONATION_PIECES = 16
# 測った2つの様式の、欄の左端と右端。ここから離れた線は、すじかもしれないので使わない
_KNOWN_COLUMNS = ((0.822, 0.951), (0.840, 0.984))
_TOLERANCE = 0.005


class LayoutError(Exception):
    """表の形が分からず、塗りつぶす欄を決められない。"""


def render_page(pdf: Path, page: int, dpi: int = DEFAULT_DPI) -> Image.Image:
    """1から数えたページ番号のページを、PDF の回転の印どおりの向きの白黒画像にする。

    読んでよいページかは確かめない。ほかのファイルからは render_…_page を使う。
    """
    document = pdfium.PdfDocument(pdf)
    try:
        if not 1 <= page <= len(document):
            raise ValueError(f"{page} ページは無い（全 {len(document)} ページ）")
        bitmap = document[page - 1].render(scale=dpi / 72, grayscale=True)
        image: Image.Image = bitmap.to_pil().convert("L")
        return image
    finally:
        document.close()


def page_rotation(pdf: Path, page: int) -> int:
    """PDF に付いている、回転の印（0・90・180・270）。"""
    document = pdfium.PdfDocument(pdf)
    try:
        if not 1 <= page <= len(document):
            raise ValueError(f"{page} ページは無い（全 {len(document)} ページ）")
        return int(document[page - 1].get_rotation())
    finally:
        document.close()


def number_band(image: Image.Image) -> Image.Image:
    """右下の番号（例 28-2-00102）が入る帯だけを切り出す。

    寄附の明細では、帯に代表者の欄がかかることがあるので、先に塗る。
    """
    image = image.copy()
    if column := _find_column(image):
        _paint(image, column)
    width, height = image.size
    return image.crop((int(width * 0.80), int(height * 0.90), width, height))


def vertical_lines(image: Image.Image) -> list[float]:
    """表の縦の罫線の位置を、画像の幅を1とした値で左から順に返す。

    紙のわずかな傾きで線が横にずれても見つかるよう、横長の帯に切って、帯ごとに探す。
    """
    columns = np.flatnonzero(_spread(_line_pieces(image), 4).sum(axis=0) >= _MIN_STRIPS)
    groups = np.split(columns, np.flatnonzero(np.diff(columns) > 3) + 1)
    return [float(group.mean()) / _SCAN_WIDTH for group in groups if group.size]


def _line_pieces(image: Image.Image) -> NDArray[np.bool_]:
    """横長の帯ごとに、上から下まで線が通っている横の位置。"""
    height = round(image.height * _SCAN_WIDTH / image.width)
    ink = np.asarray(image.resize((_SCAN_WIDTH, height))) < _INK
    thick = _spread(ink, 1)
    edges = [height * i // _STRIPS for i in range(_STRIPS + 1)]
    return np.array([thick[top:bottom].mean(axis=0) > 0.95 for top, bottom in pairwise(edges)])


def _spread(marks: NDArray[np.bool_], distance: int) -> NDArray[np.bool_]:
    result = marks.copy()
    for shift in range(1, distance + 1):
        result[:, shift:] |= marks[:, :-shift]
        result[:, :-shift] |= marks[:, shift:]
    return result


def _find_column(image: Image.Image) -> tuple[float, float] | None:
    """「代表者の氏名」の欄。集計表のように、欄が無いページなら None。

    寄附の明細かもしれないのに欄の位置が決められないときは、名前が見えないよう
    LayoutError にする。見分けられず、塗らずに None を返してしまうのは、絵が横倒しのページと、
    縦線が2割以上とぎれた薄いページ（試した明細219ページには無かった）。
    """
    try:
        return representative_column(image)
    except LayoutError:
        if image.width <= image.height:
            return None
        start, end = (int(x * _SCAN_WIDTH) for x in _PIECES_RANGE)
        if _line_pieces(image)[:, start:end].any(axis=1).sum() >= _DONATION_PIECES:
            raise
        lines = vertical_lines(image)
        if len(lines) < 3:
            return None
        ratios = [(x - lines[0]) / (lines[-1] - lines[0]) for x in lines[1:-1]]
        # 線が1本かすれたり、すじで表の幅がずれたりしても、どれかは残る
        if any(_in_range(x, limits) for x in ratios for limits in _DONATION_SIGNS):
            raise
        return None


def _in_range(value: float, limits: tuple[float, float]) -> bool:
    return limits[0] <= value <= limits[1]


def representative_column(image: Image.Image) -> tuple[float, float]:
    """「代表者の氏名」の欄の左端と右端を、画像の幅を1とした値で返す。"""
    if image.width <= image.height:
        raise LayoutError("横長のページではない")
    lines = vertical_lines(image)
    if len(lines) < 7:
        raise LayoutError(f"縦の罫線が足りない（{len(lines)} 本）")
    table_left, table_right = lines[0], lines[-1]
    left, right = lines[-3], lines[-2]
    table_width = table_right - table_left
    # スキャンのすじなどで、欄の左端の候補が2本あると、どちらが本物か分からない
    candidates = [x for x in lines if _in_range((x - table_left) / table_width, _LEFT_RANGE)]
    if len(candidates) > 1:
        raise LayoutError("欄の左端の候補が2本以上ある")
    left_ratio = (left - table_left) / table_width
    right_ratio = (right - table_left) / table_width
    if (
        table_width < 0.75
        or not _in_range(left_ratio, _LEFT_RANGE)
        or not _in_range(right_ratio, _RIGHT_RANGE)
    ):
        raise LayoutError(f"知らない表の形（欄が {left_ratio:.3f}〜{right_ratio:.3f}）")
    if not any(
        abs(left_ratio - left_known) <= _TOLERANCE and abs(right_ratio - right_known) <= _TOLERANCE
        for left_known, right_known in _KNOWN_COLUMNS
    ):
        raise LayoutError(f"知っている様式と違う（欄が {left_ratio:.3f}〜{right_ratio:.3f}）")
    return left, right


def render_donation_page(pdf: Path, page: int, dpi: int = DEFAULT_DPI) -> Image.Image:
    """寄附の明細のページを、代表者の氏名の欄を上から下まで塗りつぶした画像にする。

    会社・団体か政治団体のページと確かめていなければ NotConfirmedError、欄の位置が決められない
    ときは LayoutError にして、画像を返さない。
    """
    require_readable(pdf, page, DONATION)
    image = render_page(pdf, page, dpi)
    _paint(image, representative_column(image))
    return image


def require_company(pdf: Path, page: int) -> None:
    """人や会話が見る画像にしてよい明細か。会社・団体のページだけを通す。

    render_donation_page が塗るのは代表者の欄だけ。政治団体の所在地は個人の自宅のことがあるので、
    政治団体のページは left で画像にする。
    """
    require_readable(pdf, page, DONATION)
    name = pdf.resolve().relative_to(PDFS.resolve()).as_posix()
    require_donor(name, page, Donor.COMPANY)


def _paint(image: Image.Image, column: tuple[float, float]) -> None:
    left, right = column
    box = (
        int((left - _MASK_MARGIN) * image.width),
        0,
        int((right + _MASK_MARGIN) * image.width),
        image.height,
    )
    ImageDraw.Draw(image).rectangle(box, fill=0)


def render_table_page(pdf: Path, page: int, dpi: int = DEFAULT_DPI) -> Image.Image:
    """集計表のページを、塗らずに画像にする。寄附の明細の形なら、名前が出ないよう止める。"""
    require_readable(pdf, page, *WHOLE)
    image = render_page(pdf, page, dpi)
    refuse_donation(image)
    return image


def refuse_donation(image: Image.Image) -> None:
    if _find_column(image):
        raise LayoutError("寄附の明細の形なので、塗らずには画像にしない")


def render_band_page(pdf: Path, page: int, dpi: int = DEFAULT_DPI) -> Image.Image:
    """集計表のページの、右下の番号の帯だけ。"""
    require_readable(pdf, page, *WHOLE)
    return number_band(render_page(pdf, page, dpi))


def output_path(text: str) -> Path:
    """画像の書き先。local/ の中の .png だけ。"""
    path = Path(text)
    if not path.resolve().is_relative_to(LOCAL.resolve()):
        raise argparse.ArgumentTypeError("画像は local/ の中にだけ書ける")
    if path.suffix != ".png":
        raise argparse.ArgumentTypeError("出力の名前は .png にする")
    return path


def save_image(image: Image.Image, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".part")
    temporary.unlink(missing_ok=True)  # 前の残りがリンクなら、その先に書いてしまう
    try:
        image.save(temporary, "PNG")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="PDF の1ページを画像にする")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("page", type=int, help="1から数えたページ番号")
    parser.add_argument("output", type=output_path, help="local/ の中の画像ファイル")
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    parser.add_argument(
        "--kind",
        choices=["donation", "table", "band"],
        required=True,
        help="donation=会社・団体の寄附の明細（代表者の欄を塗る。個人と政治団体には使わない） "
        "table=集計表 band=右下の番号だけ",
    )
    args = parser.parse_args()
    # 止まったときに、前に作った画像を今回のものと取り違えないようにする
    args.output.unlink(missing_ok=True)
    try:
        if args.kind == "donation":
            require_company(args.pdf, args.page)
            image = render_donation_page(args.pdf, args.page, args.dpi)
        else:
            # 事業収入（その3）には事業の名前と備考があるので、人や会話が見る画像にはしない
            require_readable(args.pdf, args.page, 2, 13)
            render = render_table_page if args.kind == "table" else render_band_page
            image = render(args.pdf, args.page, args.dpi)
    except (LayoutError, NotConfirmedError, ValueError) as error:
        print(f"画像を出さずに止めた: {error}", file=sys.stderr)
        return 1
    save_image(image, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
