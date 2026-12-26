"""寄附の名前と金額を確かめる画面の HTML。JavaScript は使わない。区分の言葉は Desk が持つ。"""

from collections.abc import Collection, Mapping
from html import escape

from seiji_shikin.confirm import Shown
from seiji_shikin.confirm_donations import (
    LEFT_ONLY,
    Board,
    Desk,
    NameSheet,
    PairSheet,
    Row,
    Sheet,
    Side,
    SumSheet,
)
from seiji_shikin.confirm_html import ZOOMS, file_name, frame, open_link, year_name
from seiji_shikin.donation_reviews import SUMMED
from seiji_shikin.figures import SEEN, Status

DIFFERENT = "different"
KEEPS = ("first", "second")  # 同じ寄附者のときに、どちらの名前を残すか


def _title(sheet: Sheet) -> str:
    if isinstance(sheet, NameSheet):
        return f"名前（{file_name(sheet.pdf, sheet.page, several=True)}）"
    if isinstance(sheet, PairSheet):
        return f"似た名前の組（「{sheet.first}」と「{sheet.second}」）"
    return "金額（明細の全部）"


def _where(sheet: Sheet) -> str:
    return escape(f"{year_name(sheet.year)} {sheet.org} {_title(sheet)}")


def _state(sheet: Sheet, desk: Desk) -> str:
    if isinstance(sheet, SumSheet):
        if sheet.view.summed:
            return SUMMED
        return "できない" if sheet.view.refused else "未確認"
    if isinstance(sheet, PairSheet):
        if sheet.sides is None:
            return "使っていない記録"
        if sheet.review and sheet.used:
            return desk.records.word(sheet.review.verdict)
        return "未確認"
    return f"残り{sheet.left}件" if sheet.left else "済み"


def board_page(board: Board, desk: Desk, *, sample: bool) -> str:
    kinds = (
        (NameSheet, "名前", _names_text(desk)),
        (PairSheet, "似た名前の組", _PAIRS + _skipped_text(board, desk)),
        (SumSheet, "金額", _SUMS),
    )
    sections = ""
    for kind, title, text in kinds:
        mine = [s for s in board.sheets if isinstance(s, kind)]
        rows = "".join(
            f"<tr><td>{year_name(s.year)}</td><td>{escape(s.org)}</td>"
            f'<td><a href="{desk.home}/{s.address}">{escape(_title(s))}</a></td>'
            f"<td>{_state(s, desk)}</td></tr>"
            for s in mine
        )
        table = (
            "<table><thead><tr><th>年</th><th>団体</th><th>見る所</th><th>状態</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
            if rows
            else "<p>いまは、ありません。</p>"
        )
        sections += f"<h2>{title}</h2><p>{text}</p>{table}"
    following = board.next_left()
    left = sum(1 for s in board.sheets if s.left)
    unable = sum(isinstance(s, SumSheet) and bool(s.view.refused) for s in board.sheets)
    unnamed = sum(not g.name for view in board.views for g in view.gifts)
    doubts = [escape(p) for p in board.problems]
    if unable:
        doubts.append(f"金額を「{SUMMED}」にできない団体が {unable}つあります")
    if unnamed:
        doubts.append(f"名前が読めない寄附が {unnamed}件あります。この画面では直せません")
    start = (
        f'<p><a class="go" href="{desk.home}/{following.address}">'
        f"続きから見る（{_where(following)}）</a></p>"
        if following
        else "<p>残りは0ですが、下の「要確認」が残っています。</p>"
        if doubts
        else "<p>この画面で見る所は、全部見終わりました。</p>"
        if board.sheets
        else "<p>見る所がありません。読みが欠けているかもしれません。</p>"
    )
    notice = "".join(f"<li>{x}</li>" for x in doubts)
    again = f"同じ{desk.one}にまとめたりすると、"
    body = f"""<main>
<p><a href="/">総括表などの確認の一覧へ</a></p>
<h1>{desk.title}</h1>
<p>残りは {left}件です（全部で {len(board.sheets)}件）。名前を直したり、{again}
順位が変わり、見る所が増えることがあります。</p>
{start}
{f'<section class="notice"><h2>要確認</h2><ul>{notice}</ul></section>' if notice else ""}
{sections}
</main>"""
    return frame(desk.title, body, sample=sample)


def _names_text(desk: Desk) -> str:
    top = desk.top
    text = (
        f"団体ごとに、金額の多い{top}{desk.unit}（{top}番目と同じ額も入ります）、"
        "まとめると上位の顔ぶれか額が変わる"
        f"似た名前、団体の名前か確かめ中のものです。ほかの{desk.one}の名前は「未確認」のまま残ります。"
    )
    if desk.no_picture:
        text += f"画像は出さず、総務省の PDF のリンクだけを出します（{escape(desk.no_picture)}）。"
    return text


def _skipped_text(board: Board, desk: Desk) -> str:
    if not desk.look.short:
        return ""
    skipped = sum(view.targets.skipped for view in board.views)
    return (
        f"2つとも{desk.look.short}文字までの名前は、別の{desk.one}でも1字違いになりやすいので、"
        f"聞いていません（いまは {skipped}組）。"
    )


_PAIRS = "1字だけ違う名前のうち、まとめると上位の顔ぶれか額が変わる組です。"
_PAIRS += "2つずつ見るので、3つ以上をまとめてはじめて上位に届く組は出ません。"
_SUMS = (
    f"明細の全部を足した額が、総括表と1円まで合う団体を「{SUMMED}」にします。"
    "1件ずつ報告書と見比べた「確認済み」とは別の印です。"
)


def _header(sheet: Sheet, desk: Desk, following: Sheet | None, zoom: str) -> str:
    goes = (
        f' <a href="{desk.home}/{following.address}?zoom={escape(zoom)}">次の未確認の所へ</a>'
        if following and following.address != sheet.address
        else ""
    )
    return f'<header><p><a href="{desk.home}">一覧</a>{goes}</p><h1>{_where(sheet)}</h1></header>'


def _notice(text: str) -> str:
    return f'<p class="notice" role="status">{escape(text)}</p>' if text else ""


def _form(sheet: Sheet, desk: Desk, token: str, body: str) -> str:
    return (
        f'<form method="post" action="{desk.home}/{sheet.address}" id="save" autocomplete="off">'
        f'<input type="hidden" name="token" value="{escape(token)}">'
        f'<input type="hidden" name="stamp" value="{sheet.stamp}">{body}</form>'
    )


def _yen(amount: int | None) -> str:
    return "読めない" if amount is None else f"{amount:,}円"


def _date(date: str) -> str:
    return "日付は読めない" if not date else "{}年{}月{}日".format(*date.split("-"))


def names_page(
    sheet: NameSheet,
    desk: Desk,
    *,
    url: str,
    token: str,
    shown: Shown,
    sample: bool,
    following: Sheet | None,
    zoom: str,
    notice: str = "",
    entries: Mapping[int, str] | None = None,
    checked: Collection[str] | None = None,
    why: Mapping[str, str] | None = None,
) -> str:
    """entries・checked・why は、保存できなかったときの、打った名前と印と、直してほしいわけ。"""
    entries, why = entries or {}, why or {}
    link = open_link(url, sheet.page, f"総務省の PDF の {sheet.page}ページ")
    rows = "".join(
        _row(r, desk, entries.get(r.line, r.shown), checked, why.get(str(r.line), ""))
        for r in sheet.rows
    )
    recorded = any(r.recorded for r in sheet.rows)
    all_seen = "全部見た" if shown.png else "総務省の PDF で全部見た"
    undo = (
        '<button name="do" value="undo">このページの名前の確認を全部取り消す'
        "（直した名前も消えます）</button>"
        if recorded
        else ""
    )
    form = f"""
<button name="do" value="changed" class="enter" tabindex="-1" aria-hidden="true">保存</button>
<table><thead><tr><th>名前</th><th>その行の金額・日付</th><th>状態</th></tr></thead>
<tbody>{rows}</tbody></table>
<p class="hint">報告書と違う所は、名前を書き換えます。代表者などの個人の名前は入れません。
見るのは名前だけで、金額と日付は、行を見つけるために出しています。
{_same_way(desk)}</p>
<div class="buttons">
<button name="do" value="changed">変えた所だけ保存</button>
<button name="do" value="all" class="main">{all_seen}（確認済みにして次へ）</button>
</div>{undo}"""
    body = f"""{_header(sheet, desk, following, zoom)}
{_notice(notice)}
<div class="desk">
<section><p>{link}</p>{_picture(sheet, desk, shown, zoom)}</section>
<section>{_form(sheet, desk, token, form)}</section></div>"""
    return frame(f"{year_name(sheet.year)} {sheet.org}", body, sample=sample, wide=True)


def _same_way(desk: Desk) -> str:
    """名前の書き方の注意。書き方が違うと、同じ寄附者でも別の行のままになる。"""
    if desk.unit == "社":
        return "空白・全角と半角・（株）と株式会社の違いは、そろえて記録します。"
    return (
        "党の詳しい画面の「政治団体からの寄附」の一覧に出ている団体なら、同じ書き方で入れます。「一般財団法人」などを抜くと、"
        "別の行のまま残ります。空白と、全角・半角の違いは、そろえて記録します。"
    )


def _picture(sheet: NameSheet, desk: Desk, shown: Shown, zoom: str) -> str:
    if not shown.png:
        text = (
            "画像は出しません。"
            if desk.no_picture
            else "このページは、代表者の名前を隠した画像を作れません。"
        )
        return (
            f'<p class="alert">{text}'
            f"上のリンクから、総務省の PDF を見てください。</p><p>理由：{escape(shown.text)}</p>"
            f'<input type="hidden" form="save" name="zoom" value="{escape(zoom)}">'
        )
    sizes = "".join(
        f'<label><input type="radio" form="save" name="zoom" value="{size}" id="z{size}"'
        f"{' checked' if size == zoom else ''}>{name}</label>"
        for size, name in ZOOMS.items()
    )
    text = (
        "名前・金額・日付の欄だけを写しています。灰色の所は、数字が見つからず隠した所です。"
        if shown.text == LEFT_ONLY
        else "代表者の氏名の欄は、塗りつぶしています。"
    )
    return f"""<p>{text}</p>
<fieldset class="zoom"><legend>画像の大きさ</legend>{sizes}</fieldset>
<div class="picture" tabindex="0" role="region" aria-label="報告書のページ">
<img src="{desk.home}/{sheet.address}/image" alt="報告書の {sheet.page}ページ"></div>"""


def _row(row: Row, desk: Desk, entry: str, checked: Collection[str] | None, why: str) -> str:
    """checked は、出し直しのときに付いていた印。None なら、記録のとおりに出す。"""
    at = row.line
    undo = (
        f'<button name="item" value="{at}" aria-label="{at}行目の名前の確認を取り消す">'
        "取り消す</button>"
        if row.recorded
        else ""
    )
    if row.gift is None:
        return (
            '<tr><td class="giver"><span class="alert">前に確かめた記録がありますが、今の読みに'
            f"この行の名前がありません（{at}行目）</span></td><td></td><td>使っていない{undo}</td></tr>"
        )
    g = row.gift
    notes = [f'<span class="alert" id="why{at}">{escape(why)}</span>'] if why else []
    if row.pending:
        notes.append(
            "ソフトなどが読んだ名前は、個人の名前かもしれないので出していません。"
            "報告書を見て、団体なら名前を入れます。個人なら、名前を入れずに下の印を付けます"
        )
    elif g.name != g.read:
        notes.append(f"前の読み {escape(g.read)}")
    boxes = ""
    sure = f"o{at}" in (checked or ())
    if row.pending or why or sure:
        if desk.unit != "社":  # 印を付ければ、個人の名前でも書ける
            notes.append("入れた名前は、一覧と git に入るファイルに出ます")
        boxes += _box(f"o{at}", "団体の名前だと確かめた", sure)
    if row.pending:
        ticked = row.hidden if checked is None else f"h{at}" in checked
        boxes += _box(f"h{at}", "団体の名前ではない（名前はどこにも書かない）", ticked)
    if g.status is Status.FIXED:
        state = f"<strong>{g.status}</strong>"
    elif row.hidden:
        state = '<span class="seen">確認済み<br>（団体の名前ではない）</span>'
    else:
        state = f'<span class="{"seen" if g.status in SEEN else "soft"}">{g.status}</span>'
    count, more = g.below
    below = f"<br><small>下の「〃」{count}件（{more:,}円）も同じ名前</small>" if count else ""
    invalid = f' aria-invalid="true" aria-describedby="why{at}"' if why else ""
    return (
        f'<tr><td class="giver"><input class="name" id="n{at}" name="n{at}" value="{escape(entry)}"'
        f' maxlength="200" aria-label="{at}行目の名前"{invalid}>'
        f"{''.join(f'<small>{n}</small>' for n in notes)}{boxes}</td>"
        f'<td class="number">{_yen(g.amount)}<br>{_date(g.date)}{below}</td>'
        f"<td>{state}{undo}</td></tr>"
    )


def _box(name: str, text: str, ticked: bool) -> str:
    return (
        f'<label><input type="checkbox" name="{name}" value="on"'
        f"{' checked' if ticked else ''}> {text}</label>"
    )


def pair_page(
    sheet: PairSheet,
    desk: Desk,
    *,
    urls: Mapping[str, str],
    token: str,
    sample: bool,
    following: Sheet | None,
    zoom: str,
    notice: str = "",
) -> str:
    keep = f'<input type="hidden" name="zoom" value="{escape(zoom)}">'
    undo = '<button name="do" value="undo">この組の記録を取り消す</button>' if sheet.review else ""
    if sheet.sides is None:
        see = (
            '<p class="alert">前に決めた記録がありますが、今の一覧に、この2つの名前が'
            "そろっていません。</p>"
        )
        choose = ""
    else:
        see = "".join(_side(side, desk, urls) for side in sheet.sides)
        choose = _choose(sheet, desk, sheet.sides)
    body = f"""{_header(sheet, desk, following, zoom)}
{_notice(notice)}
<div class="desk grant">
<section><h2>見る所</h2>{see}</section>
<section>{_form(sheet, desk, token, f"{keep}{choose}{undo}")}</section></div>"""
    return frame(f"{year_name(sheet.year)} {sheet.org}", body, sample=sample, wide=True)


def _side(side: Side, desk: Desk, urls: Mapping[str, str]) -> str:
    several = len({place[0] for place, _ in side.places}) > 1
    links = "".join(
        "<li>"
        + open_link(urls[pdf], page, f"総務省の PDF の {file_name(pdf, page, several=several)}")
        + f'<br><a href="{desk.home}/{address}">名前を確かめる画面</a></li>'
        for (pdf, page), address in side.places
    )
    into = f"（いまは「{escape(side.root)}」にまとめてあります）" if side.root != side.name else ""
    if side.others:
        names = "".join(f"「{escape(x)}」" for x in side.others)
        into = f"（もうまとめた {names}の分も入っています）"
    seen = (
        f'<span class="alert">まだ見ていない所が {side.left}つあります</span>'
        if side.left
        else "書いてある所は全部見ました"
    )
    return f"<h3>{escape(side.name)}</h3><p>{into}合計 {side.total:,}円。{seen}</p><ul>{links}</ul>"


def _choose(sheet: PairSheet, desk: Desk, sides: tuple[Side, Side]) -> str:
    records = desk.records
    if sheet.used and sheet.review:
        kept = f"（「{escape(sides[0].root)}」の名前で出しています）" if sheet.review.keep else ""
        return (
            f"<h2>いまの記録</h2><p><strong>{records.word(sheet.review.verdict)}</strong>{kept}</p>"
            "<p>変えるときは、取り消してから選び直します。</p>"
        )
    if not sheet.asked:
        return (
            '<p class="alert">前に決めた記録がありますが、いまは使っていません。どちらかの名前が、'
            f"もうほかの名前にまとめてあるか、{records.different}と決めてあります。"
            "記録を取り消してください。</p>"
        )
    if not sheet.ready:
        return (
            "<p>先に、左の「名前を確かめる画面」で、2つの名前の書いてある所を全部見てください。"
            "読み違いだったら、名前を直すと1つにまとまります。</p>"
        )
    same = "".join(
        f'<button name="do" value="{value}">{records.same}'
        f"（「{escape(side.name)}」の名前で出す）</button>"
        for value, side in zip(KEEPS, sides, strict=True)
    )
    return f"""<h2>{records.same}ですか</h2>
<p>報告書の住所などで見分けます。分からなければ、決めずに残します。
{records.same}にすると、2つの額を足して1行にまとめます。団体の全体の合計は変わりません。</p>
<div class="buttons">{same}
<button name="do" value="{DIFFERENT}">{records.different}</button></div>"""


def sum_page(
    sheet: SumSheet,
    desk: Desk,
    *,
    token: str,
    sample: bool,
    following: Sheet | None,
    zoom: str,
    notice: str = "",
) -> str:
    view = sheet.view
    keep = f'<input type="hidden" name="zoom" value="{escape(zoom)}">'
    refused = "".join(f"<li>{escape(x)}</li>" for x in view.refused)
    if view.summed:
        main = f"<p><strong>{SUMMED}</strong></p>"
    elif refused:
        main = f'<p class="alert">いまは「{SUMMED}」にできません。</p><ul>{refused}</ul>'
    else:
        rows = (
            f"{len(view.gifts):,}件の金額をまとめて「{SUMMED}」にします。"
            if view.gifts
            else "名前の載った寄附は無く、全額が「その他の寄附」（名前の載っていない分）です。"
            f"その額を「{SUMMED}」にします。"
        )
        main = f"""<h2>押すと、認めたことになるもの</h2>
<p>この団体の明細は、どのページの小計も、全部の合計も、総括表の額と1円まで合い、読めない行も
読めていないページもありません。{rows}
名前と日付の印は変わりません。打ち消し合う2つの読み違いは、足し算では見つかりません。</p>
<div class="buttons"><button name="do" value="all" class="main">{SUMMED}にして次へ</button></div>"""
    undo = (
        f'<button name="do" value="undo">「{SUMMED}」の記録を取り消す</button>'
        if sheet.recorded
        else ""
    )
    body = f"""{_header(sheet, desk, following, zoom)}
{_notice(notice)}
<div class="desk grant"><section>
<table><tbody>
<tr><th scope="row">総括表の額</th><td class="number">{view.total:,}円</td></tr>
<tr><th scope="row">明細のページ</th><td class="number">{len(view.section.places)}ページ</td></tr>
<tr><th scope="row">名前の載った寄附</th><td class="number">{len(view.gifts):,}件</td></tr>
<tr><th scope="row">明細と総括表</th><td>{view.checked.result}</td></tr>
</tbody></table></section>
<section>{_form(sheet, desk, token, f"{keep}{main}{undo}")}</section></div>"""
    return frame(f"{year_name(sheet.year)} {sheet.org}", body, sample=sample, wide=True)
