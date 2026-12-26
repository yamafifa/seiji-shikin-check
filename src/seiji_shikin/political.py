"""政治団体からの寄附の明細（その7）を読み、1件ずつの表にして、党の詳しい画面のデータを作る。

python -m seiji_shikin.political read              政治団体のページをソフトで全部読み、検算する
                                                   （約10分。途中で止めても続きから）
python -m seiji_shikin.political add <talk1|talk2> 会話の読みを標準入力から足す
python -m seiji_shikin.political enter             人が PDF を見て打った行を、標準入力から足す
python -m seiji_shikin.political check             検算の結果だけを出す。読まない
python -m seiji_shikin.political build             web/src/political.json を作る

読みのまとめ方と検算は、会社・団体（donations.py）と同じ。読みの置き場・画面のデータ・総括表の額・
名前を出す決まりは別で、会社・団体のファイルには何も書かない。

出すのは数とページの番号だけで、名前は出さない。所在地と代表者の氏名は、読まず、欄も持たない。
"""

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from seiji_shikin.collect import LOCAL
from seiji_shikin.donation_reviews import (
    POLITICAL_RECORDS,
    DonationReviews,
    load_donation_reviews,
)
from seiji_shikin.donations import (
    SOFT,
    TALKS,
    Look,
    Reads,
    Section,
    View,
    Way,
    _digests,
    _stated,
    add_talk,
    donation_bytes,
    load_reads,
    plain,
    print_check,
    read_soft,
    review_problems,
    save_reads,
    screen_of,
    sections_for,
    settle,
    view_of,
)
from seiji_shikin.donors import TOTALS_FILE, load_expected
from seiji_shikin.fetch import FetchError, one_writer, only_one, write_whole
from seiji_shikin.figures import FigureError
from seiji_shikin.ocr import OcrError, stop_cleanly
from seiji_shikin.sorting import Donor, NotConfirmedError, load_all, require_donor
from seiji_shikin.unsorted import READS_FILE

SCREEN_FILE = Path("web/src/political.json")
# 名前を伏せる前の読み。git に入れない
RAW = LOCAL / "political"
ENTERED = "entered"
SUMMARY_ITEM = "政治団体からの寄附"  # 総括表での、政治団体の寄附の項目の名前
# 人が名前を見る所。3文字の名前どうし（「〇〇会」など）は、別の団体でも1字違いになるので聞かない
LOOK = Look(top=10, short=3)

# 政治団体の名前の終わりの言葉。個人の名前の終わりにはならないものだけ
_END = re.compile(
    "(?:会|連盟|同盟|連合|組合|支部|本部|政党|の党|[ぁ-んァ-ヶー一-鿿]党|団体|機構|倶楽部|クラブ|事務所|"
    "研究所|フォーラム|ネットワーク|センター|グループ)$"
)
# 団体の役の肩書き。代表者の名前も書いてあるかもしれない。「〇〇議員を応援する会」の「議員」は、
# 団体の役ではないので見ない
_TITLE = re.compile(
    "代表|会長|社長|理事|組合長|支部長|本部長|所長|委員長|会頭|総裁|専務|常務|役員|職員|"
    "幹事|監事|顧問|責任|秘書|議長|局長|団長|塾長|院長|世話人|発起人|主宰|書記|会計(?!士|事務所)"
)
# 団体の言葉のあとに続いてもよい形。支部か、団体の言葉だけか、「 で始まる会の名前。
# ほかは、代表者の名前が続いているかもしれない
_REST = (
    "(?:「.*|.*(?:支部|本部)|(?:[^会]{0,8}[都道府県市])?"
    "(?:総|全国|中央|地方|政治|青年|女性|婦人|労働|連盟|連合|協議|協会|団体|研究|活動|委員|"
    "ネットワーク|クラブ|事務所|部|会|の)*)$"
)
_FIRST = re.compile("後援会|事務所|組合|連盟|[のる]会(?!議)")
# 肩書きに見えるが、そうでない字だけ。「〇〇会長野支部」「〇〇協会長崎県支部」の「長野」と、
# 「〇〇市職員組合」の「職員」。後ろの字は残し、ほかの肩書きが無いかも見る
_NOT_TITLE = re.compile(
    "(?<!^)長(?:野|崎|岡|浜)(?=(?:[県市].{0,8})?(?:支部|本部|連合会)$)|教職員(?=の会$)"
    f"|教?職員(?=(?:労働|政治)?(?:組合|連盟|連合|団体|協会|協議会){_REST})"
)
_INSIDE = re.compile(r"\(([^()]*)\)")
# 名前にある字。ほかの記号が混じるのは、読みくずれ
_LETTERS = re.compile(
    r"[ぁ-んァ-ヶー一-鿿\u3400-\u4dbf\uf900-\ufaff々〆〇ゝゞヽヾ~〜A-Za-z0-9・&'’.()「」\-]{3,}"
)


def is_political(name: str) -> bool:
    """政治団体の名前として、そのまま出してよいか。

    「〇〇後援会」のように、政治家の名前が入っていても、団体の言葉で終わっていれば出す。団体の言葉で
    終わらない名前と、代表者の名前が混じっているかもしれない名前は出さない。
    「見本次郎みほん会」のように、肩書きの無い個人の名前が前に付いた形は、見分けられない。
    """
    text = plain(name)
    if not _LETTERS.fullmatch(text) or not _END.search(text):
        return False
    if any(not re.match(_REST, text[first.end() :]) for first in _FIRST.finditer(text)):
        return False
    # かっこの中が団体の言葉で終わらないか、かっこが片方だけなら、中は人の名前かもしれない
    if any(not _END.search(inside) for inside in _INSIDE.findall(text)):
        return False
    if re.search("[()]", _INSIDE.sub("", text)):
        return False
    return not _TITLE.search(_NOT_TITLE.sub("／", text))


def sections_of_political() -> list[Section]:
    return sections_for(load_all(), Donor.POLITICAL)


def _expected() -> dict[tuple[str, str], int]:
    return {key: amounts[Donor.POLITICAL] for key, amounts in load_expected(TOTALS_FILE).items()}


def _settled(
    sections: Sequence[Section],
    digests: Mapping[str, str],
    raw: tuple[Reads, Reads, Reads, Reads] = ({}, {}, {}, {}),
) -> tuple[Reads, list[str]]:
    """git に入っている読みに、raw（ソフト・会話の2回・人が入れたもの）を足したもの。"""
    return settle(
        sections,
        digests,
        load_reads(READS_FILE),
        raw[0],
        (raw[1], raw[2]),
        entered=raw[3],
        shown=is_political,
    )


def views_now(reviews: DonationReviews) -> tuple[list[View], Reads, list[str]]:
    """今のファイルに記録を当てた、読む年の団体の全部と、使った読みと、知らせ。"""
    sections = sections_of_political()
    digests = _digests()
    reads, notes = _settled(sections, digests)
    expected, stated = _expected(), _stated(digests, SUMMARY_ITEM)
    views = [
        view_of(s, reads, expected[s.year, s.org], stated.get((s.year, s.org)), reviews, LOOK)
        for s in sections
    ]
    return views, reads, notes + review_problems(views, reviews, POLITICAL_RECORDS)


def make_from_files() -> dict[str, Any]:
    views, reads, notes = views_now(load_donation_reviews(POLITICAL_RECORDS))
    for note in notes:
        print(f"要確認 {note}")
    return screen_of(views, reads)


def _run(args: argparse.Namespace) -> int:
    if args.command == "build":
        with one_writer(LOCAL):
            write_whole(SCREEN_FILE, donation_bytes(make_from_files()))
        print(f"{SCREEN_FILE} を書いた")
        return 0
    sections = sections_of_political()
    digests, expected = _digests(), _expected()
    notes: list[str] = []
    if args.command == "read":
        for pdf, page in (place for section in sections for place in section.places):
            require_donor(pdf, page, Donor.POLITICAL)
        with only_one(LOCAL):
            notes = read_soft(sections, digests, RAW / f"{SOFT}.tsv")
    elif args.command in ("add", "enter"):
        text = sys.stdin.readlines()  # 打ち終わるまで、ほかの命令を待たせない
        entered = args.command == "enter"
        path = RAW / f"{ENTERED if entered else args.name}.tsv"
        way = Way.PERSON if entered else Way.TALK
        with one_writer(LOCAL):
            old = load_reads(path)
            save_reads(path, add_talk(text, sections, digests, old, donor=Donor.POLITICAL, way=way))
    if args.command == "check":
        reads, _ = _settled(sections, digests)
        _, _, more = views_now(load_donation_reviews(POLITICAL_RECORDS))
    else:
        with one_writer(LOCAL):
            soft, first, second, person = (
                load_reads(RAW / f"{name}.tsv") for name in (SOFT, *TALKS, ENTERED)
            )
            reads, more = _settled(sections, digests, (soft, first, second, person))
            save_reads(READS_FILE, reads)
    notes += more
    for note in notes:
        print(f"要確認 {note}")
    return 0 if print_check(sections, reads, expected) and not notes else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="政治団体からの寄附の明細を読む")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add").add_argument("name", choices=TALKS)
    for name in ("read", "enter", "check", "build"):
        commands.add_parser(name)
    args = parser.parse_args()
    stop_cleanly()
    try:
        return _run(args)
    except (
        FetchError,
        FigureError,
        NotConfirmedError,
        OcrError,
        OSError,
        KeyError,
        UnicodeError,
    ) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
