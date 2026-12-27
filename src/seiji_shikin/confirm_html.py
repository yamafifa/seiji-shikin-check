"""確認の画面の HTML。JavaScript は使わない。どの文字も、書き出す前に escape を通す。"""

import re
from collections.abc import Collection, Mapping
from html import escape

from seiji_shikin.confirm import (
    ADDED,
    MONEY_ONLY,
    Absence,
    Now,
    Sheet,
    Shown,
    address,
    show_entry,
)
from seiji_shikin.figures import ITEMS, SEEN, Checked, Figure, Method, State, Status
from seiji_shikin.grants import GrantView, IncomePage
from seiji_shikin.reading import Form

FORM_NAMES = {
    Form.SUMMARY: "総括表（収入と支出のまとめ）",
    Form.EXPENSE: "支出の表",
    Form.BUSINESS: "事業収入",
    Form.INCOME: "政党交付金",
}
# 報告書にページが無い（か、交付先の一覧に無い）数字
ABSENT_NAMES = {
    Form.EXPENSE: "支出の表の17項目（報告書にページが無い）",
    Form.BUSINESS: "事業収入の合計（報告書にページが無い）",
    Form.INCOME: "政党交付金（公表額の表に名前が無い）",
}
# 総務省のサイトか、どこにもつながらない見本の番地
_SAFE_URL = re.compile(r"https://(www\.soumu\.go\.jp|mihon\.invalid)/[!-~]*")
_UNCLEAR = "。政党交付金の行があるかをソフトで読めていないので、目で見るだけが頼りです"
ZOOMS = {"1": "幅に合わせる", "2": "2倍", "3": "3倍"}
SHOWS = {"all": "全部", "left": "未確認だけ", "doubt": "要確認だけ", "none": "ページが無い数字だけ"}
_RESULTS = {
    Checked.MATCH: "足し算が合う",
    Checked.MISMATCH: "数字の食い違い",
    Checked.UNKNOWN: "計算できない",
    Checked.NO_FORMULA: "足し算の式が無い",
}
_COMPARED = {
    Checked.MATCH: "公表額と一致",
    Checked.MISMATCH: "数字の食い違い",
    Checked.UNKNOWN: "合計が決まらない",
    Checked.NO_FORMULA: "比べる公表額が無い",
}


def _result(form: Form, checked: Checked) -> str:
    return (_COMPARED if form is Form.INCOME else _RESULTS)[checked]


def year_name(year: str) -> str:
    return f"令和{year[1:]}年分"


def _name(sheet: Sheet) -> str:
    return (ABSENT_NAMES if sheet.absent else FORM_NAMES)[sheet.form]


def _where(sheet: Sheet) -> str:
    return escape(f"{year_name(sheet.year)} {sheet.org} {_name(sheet)}")


def open_link(url: str, page: int, text: str) -> str:
    """報告書や公表額の表を開くリンク。行き先が総務省のサイトでなければ、押せない文字にする。"""
    if not _SAFE_URL.fullmatch(url):
        return (
            f'{escape(text)}<br><span class="alert">行き先が総務省のサイトではないので、'
            "開けないようにしています。data/manifest.json を確かめてください</span>"
        )
    return (
        f'<a href="{escape(f"{url}#page={page}")}" target="_blank" rel="noopener">'
        f"{escape(text)}を開く</a>"
    )


def frame(title: str, body: str, *, sample: bool, wide: bool = False) -> str:
    banner = '<p class="sample">見本：この報告書と数字は、全部作り物です</p>' if sample else ""
    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>{escape(title)}</title>
<link rel="stylesheet" href="/style.css">
</head>
<body{' class="wide"' if wide else ""}>
{banner}
{body}
</body>
</html>
"""


def message_page(title: str, text: str, *, sample: bool) -> str:
    body = f"""<main><h1>{escape(title)}</h1><p>{escape(text)}</p>
<p><a href="/">一覧に戻る</a></p></main>"""
    return frame(title, body, sample=sample)


def list_page(now: Now, show: str, *, sample: bool) -> str:
    left = sum(s.left for s in now.sheets)
    pages = sum(1 for s in now.sheets if s.left)
    chosen = [
        s
        for s in now.sheets
        if show == "all"
        or (show == "left" and s.left)
        or (show == "doubt" and s.doubtful)
        or (show == "none" and s.absent)
    ]
    following = now.next_left()
    start = (
        f'<p><a class="go" href="/page/{following.address}">'
        f"続きから見る（{_where(following)}）</a></p>"
        if following
        else f"<p>{_finished(now)}</p>"
    )
    tabs = "".join(
        f'<a href="/?show={key}"{" aria-current=true" if key == show else ""}>{name}</a>'
        for key, name in SHOWS.items()
    )
    problems = "".join(f"<li>{escape(p)}</li>" for p in now.problems)
    rows = "".join(
        f"<tr><td>{year_name(s.year)}</td><td>{escape(s.org)}</td>"
        f'<td><a href="/page/{s.address}">{escape(_name(s))}</a></td>'
        f'<td class="number">{f"{s.left}個" if s.left else "済み"}</td>'
        f"{_checked_cell(s)}</tr>"
        for s in chosen
    )
    table = (
        "<table><thead><tr><th>年</th><th>団体</th><th>ページ</th><th>残り</th>"
        f"<th>検算</th></tr></thead><tbody>{rows}</tbody></table>"
        if rows
        else "<p>当てはまるページはありません。</p>"
    )
    body = f"""<main>
<h1>読み取りの確認</h1>
<p>残りは {pages}件・{left}個です（全部で {len(now.sheets)}件）。1件は、報告書の1ページです。
政党交付金だけは、1つの団体の1年分を1件にしています。報告書にページが無いので0円とした数字は、
1つの理由を1件にして、一覧の最後に出します。</p>
{start}
{f'<section class="notice"><h2>要確認</h2><ul>{problems}</ul></section>' if problems else ""}
<nav>{tabs}</nav>
{table}
<p><a href="/donations">会社・団体の寄附の、名前と金額を確かめる画面へ</a></p>
<p><a href="/political">政治団体からの寄附の、名前と金額を確かめる画面へ</a></p>
</main>"""
    return frame("読み取りの確認", body, sample=sample)


def _finished(now: Now) -> str:
    if not now.sheets:
        return "見るページがありません。読みが欠けているかもしれません。"
    if not now.finished:
        return (
            f"残りは0ですが、「要確認」が {now.doubts}件あります。食い違いや計算できない所は、"
            "報告書のとおりに入れてあれば、そのままでかまいません。下の「要確認だけ」で見られます。"
        )
    return "この画面で見るページは、全部見終わりました。"


def _checked_cell(sheet: Sheet) -> str:
    if sheet.undecided:
        return '<td class="alert">0円と言えない</td>'
    if sheet.absent:
        return "<td>比べる数字が無い</td>"
    return f"<td{_alert(sheet.checked)}>{_result(sheet.form, sheet.checked)}</td>"


def _alert(checked: Checked) -> str:
    return ' class="alert"' if checked in (Checked.MISMATCH, Checked.UNKNOWN) else ""


def sheet_page(
    sheet: Sheet,
    *,
    url: str,
    token: str,
    shown: Shown,
    sample: bool,
    following: Sheet | None = None,
    zoom: str = "1",
    notice: str = "",
    entries: Mapping[str, str] | None = None,
    why: Mapping[str, str] | None = None,
) -> str:
    """following は次の未確認のページ。zoom は画像の大きさ。

    entries と why は、保存できなかったときに、打った値と、直してほしいわけを出すため。
    """
    entries, why = entries or {}, why or {}
    link = open_link(url, sheet.page, f"総務省の PDF の {sheet.page}ページ")
    left = _picture(sheet, shown, zoom)
    only = (
        "<p>確認するのは、いちばん下の「合計」の1つだけです。</p>"
        if sheet.form is Form.BUSINESS
        else ""
    )
    rows = "".join(
        _row(i, f, entries.get(f.item, show_entry(f.value)), why.get(f.item, ""))
        for i, f in enumerate(sheet.figures)
    )
    hidden = _hidden(sheet, token)
    seen = len(sheet.figures) - sheet.left
    fixed = any(f.status is Status.FIXED for f in sheet.figures)
    goes = _goes(following, zoom)
    all_seen = "全部見た" if shown.png else "総務省の PDF で全部見た"
    undo = (
        '<button name="do" value="undo">このページの確認を全部取り消す'
        f"{'（直した値も消えます）' if fixed else ''}</button>"
        if seen
        else ""
    )
    body = f"""<header><p><a href="/">一覧</a>{goes}</p>
<h1>{_where(sheet)}</h1>
<p>{link}</p></header>
{f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""}
<div class="desk">
<section>{only}{left}</section>
<section>
<form method="post" action="/page/{sheet.address}" id="save" autocomplete="off">{hidden}
<button name="do" value="changed" class="enter" tabindex="-1" aria-hidden="true">保存</button>
<table><thead><tr><th>項目</th><th>金額（円）</th><th>検算</th><th>状態</th></tr></thead>
<tbody>{rows}</tbody></table>
<p class="hint">報告書と違う所は、金額を書き換えます。
欄に何も書いていなければ「空欄」、「不明」と書いてあれば「不明」と入れます。
足し算が合わなくても、報告書のとおりに入れてください。</p>
{_not_included(sheet)}
<div class="buttons">
<button name="do" value="changed">変えた所だけ保存</button>
<button name="do" value="all" class="main">{all_seen}（確認済みにして次へ）</button>
</div>{undo}</form>
</section></div>"""
    return frame(f"{year_name(sheet.year)} {sheet.org}", body, sample=sample, wide=True)


def _picture(sheet: Sheet, shown: Shown, zoom: str) -> str:
    if not shown.png:
        return (
            '<p class="alert">このページは、画像を出せません。'
            f"上のリンクから、総務省の PDF を見てください。</p><p>理由：{shown.text}</p>"
            # 次のページで画像が出るとき、選んだ大きさに戻す
            f"{_keep_zoom(zoom)}"
        )
    sizes = "".join(
        f'<label><input type="radio" form="save" name="zoom" value="{size}" id="z{size}"'
        f"{' checked' if size == zoom else ''}>{name}</label>"
        for size, name in ZOOMS.items()
    )
    return f"""{f"<p>{_limits(sheet)}</p>" if shown.text == MONEY_ONLY else ""}
<fieldset class="zoom"><legend>画像の大きさ</legend>{sizes}</fieldset>
<div class="picture" tabindex="0" role="region" aria-label="報告書のページ">
<img src="/page/{sheet.address}/image" alt="報告書の {sheet.page}ページ"></div>"""


def _keep_zoom(zoom: str) -> str:
    return f'<input type="hidden" form="save" name="zoom" value="{escape(zoom)}">'


def _hidden(sheet: Sheet, token: str) -> str:
    return (
        f'<input type="hidden" name="token" value="{escape(token)}">'
        f'<input type="hidden" name="stamp" value="{sheet.stamp}">'
    )


def _goes(following: Sheet | None, zoom: str) -> str:
    if following is None:
        return ""
    return f' <a href="/page/{following.address}?zoom={escape(zoom)}">次の未確認のページへ</a>'


def file_name(pdf: str, page: int, *, several: bool) -> str:
    return f"{pdf.rsplit('/', 1)[-1]} の {page}ページ" if several else f"{page}ページ"


def absent_page(
    sheet: Sheet,
    absent: Absence,
    *,
    urls: Mapping[str, str],
    token: str,
    shown: Shown,
    sample: bool,
    following: Sheet | None = None,
    zoom: str = "1",
    notice: str = "",
) -> str:
    """ページが無い数字。見る所と、押すと何を確かめたことになるかを出す。金額は変えられない。"""
    several = len({sheet.pdf, *(look.pdf for look in absent.looks)}) > 1

    def link(pdf: str, page: int) -> str:
        return open_link(
            urls[pdf], page, f"総務省の PDF の {file_name(pdf, page, several=several)}"
        )

    looks = "".join(
        f"<li>{link(x.pdf, x.page)}<br><small>読んだ様式の番号：{_form_number(x.form)}"
        f"{_UNCLEAR if x.unclear else ''}</small></li>"
        for x in absent.looks
    )
    if sheet.form is Form.EXPENSE:
        see = f"""<p>総括表の「支出総額」が0円であることを見ます。</p>
<p>{link(sheet.pdf, sheet.page)}</p>
{_picture(sheet, shown, zoom)}"""
    elif sheet.form is Form.BUSINESS:
        see = f"""<p>総括表のすぐ後ろに、事業収入の表（様式の番号が「その3」）が無いことを見ます。
様式は番号の順に並ぶので、「その4」以降のページまで見れば足ります。
人の名前が載りうるので、この画面には画像を出しません。</p>
<p>総括表：{link(sheet.pdf, sheet.page)}</p>
<h2>総括表の後ろのページ</h2><ul>{looks}</ul>"""
    else:
        see = _see_unlisted(absent, looks, sample=sample)
    if sheet.pictured is None:
        see += _keep_zoom(zoom)
    rows = "".join(
        f'<tr><th scope="row">{escape(f.item)}</th><td class="number">{_amount(f)}</td>'
        f'<td><span class="{"seen" if f.status in SEEN else "soft"}">{f.status}</span></td></tr>'
        for f in sheet.figures
    )
    summary = f'<a href="/page/{address(sheet.year, sheet.org, Form.SUMMARY)}">総括表の画面</a>'
    main = (
        '<div class="buttons"><button name="do" value="all" class="main">'
        "見る所を全部見た（確認済みにして次へ）</button></div>"
        if sheet.confirmable and sheet.left
        else ""
    )
    undo = (
        '<button name="do" value="undo">確認を取り消す（この画面の数字の全部）</button>'
        if absent.recorded
        else ""
    )
    meaning = (
        f"<h2>押すと、確かめたことになるもの</h2><p>{_meaning(sheet, absent)}</p>"
        if sheet.confirmable
        else f'<p class="alert">{_not_sure(sheet)}</p>'
    )
    body = f"""<header><p><a href="/">一覧</a>{_goes(following, zoom)}</p>
<h1>{_where(sheet)}</h1></header>
{f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""}
<div class="desk grant">
<section><h2>見る所</h2>{see}</section>
<section>
<form method="post" action="/page/{sheet.address}" id="save" autocomplete="off">
{_hidden(sheet, token)}
<table><thead><tr><th>項目</th><th>金額</th><th>状態</th></tr></thead><tbody>{rows}</tbody></table>
{meaning}
<h2>違ったとき</h2><p>{_if_wrong(sheet, summary)}</p>
{main}{undo}</form>
</section></div>"""
    return frame(f"{year_name(sheet.year)} {sheet.org}", body, sample=sample, wide=True)


def _form_number(form: int | None) -> str:
    return "番号は不明" if form is None else f"その{form}"


def _amount(f: Figure) -> str:
    return (
        f'<span class="alert">{f.value}</span>' if isinstance(f.value, State) else f"{f.value:,}円"
    )


def _see_unlisted(absent: Absence, looks: str, *, sample: bool) -> str:
    fund = (
        f"この団体は、政党ではなく、{escape(absent.fund)}の政治資金団体です。"
        f"「{escape(absent.fund)}」の名前は、表にあってもかまいません。"
        if absent.fund
        else ""
    )
    pages = (
        "<p>「政党交付金」と書いてある行が、どのページにも無いことを見ます。</p>"
        if absent.has_pages
        else "<p>この報告書には、「その他の収入」（様式の番号が「その6」）にあたるページが"
        "見つかっていません。番号が飛ぶ所の前後のページを開き、間に「その6」が無いことを見ます。</p>"
    )
    return f"""<h2>1. 総務省による公表額の表</h2>
<p>表に「{escape(absent.name)}」の名前が無いことを見ます。{fund}</p>
<p>{_table_link(absent.table, sample=sample)}</p>
<h2>2. 報告書</h2>{pages}
<p>人の名前が載りうるので、この画面には画像を出しません。</p><ul>{looks}</ul>"""


def _meaning(sheet: Sheet, absent: Absence) -> str:
    if sheet.form is Form.EXPENSE:
        return (
            "総括表の「支出総額」が0円なので、支出の表の17項目も、どれも0円であること。"
            "17個をまとめて「確認済み」にします。"
        )
    if sheet.form is Form.BUSINESS:
        return "総括表の後ろに事業収入の表が無いので、事業収入の合計が0円であること。"
    where = "「その他の収入」のページに行が無い" if absent.has_pages else "載るはずのページが無い"
    return f"公表額の表に名前が無く、報告書にも{where}ので、政党交付金が0円であること。"


def _not_sure(sheet: Sheet) -> str:
    if sheet.form is Form.EXPENSE:
        why = "総括表の「支出総額」が0円と決まっていないのに、支出の表が見つかっていません。"
    elif sheet.undecided:
        why = "事業収入の表があるとも無いとも言えないページがあります。"
    else:
        why = "見る所が見つかりません。"
    return f"{why}0円とは言えないので、確認済みにできません。"


def _if_wrong(sheet: Sheet, summary: str) -> str:
    guide = "docs/confirm/missing.md の「ページが無い数字が違ったとき」のとおりに直します。"
    if sheet.absent and sheet.absent.recorded:
        stop = "先に、下の「確認を取り消す」を押してください。"
    else:
        stop = "押さないでください。" if sheet.confirmable else ""
    if sheet.form is Form.EXPENSE:
        return (
            f"{stop}「支出総額」が違えば、{summary}で直します。"
            f"支出の表のページが報告書にあれば、{guide}"
        )
    if sheet.form is Form.BUSINESS:
        return f"{stop}事業収入の表があれば、そのページの番号を控えて、{guide}"
    return f"{stop}政党交付金の行か「その6」のページがあったとき、表に名前があったときは、{guide}"


def grant_page(
    sheet: Sheet,
    grant: GrantView,
    *,
    urls: Mapping[str, str],
    token: str,
    sample: bool,
    following: Sheet | None = None,
    zoom: str = "1",
    notice: str = "",
    entries: Mapping[str, str] | None = None,
    why: Mapping[str, str] | None = None,
    added: Collection[int] | None = None,
) -> str:
    """政党交付金の1年分。画像は出さず、総務省の PDF のリンクだけを並べる。

    urls は PDF から総務省の URL。added は、選んであるページ（grant.pages の中の位置）。
    """
    entries, why = entries or {}, why or {}
    added = sheet.added if added is None else added
    figure = sheet.figures[0]
    several = len({p.pdf for p in grant.pages}) > 1

    def name(p: IncomePage) -> str:
        return file_name(p.pdf, p.page, several=several)

    def link(p: IncomePage) -> str:
        return open_link(urls[p.pdf], p.page, f"総務省の PDF の {name(p)}")

    places = {(sheet.pdf, n) for n in (sheet.page, *figure.more)}
    main = "".join(f"<li>{link(p)}</li>" for p in grant.pages if (p.pdf, p.page) in places)
    more = "".join(
        f"<li>{link(p)}<br><small>"
        + (
            "表の形が分からず、政党交付金の行があるか、ソフトでは言えないページです"
            if p in grant.unclear
            else "政党交付金の行がありますが、合計に足していません"
        )
        + "</small></li>"
        for p in sheet.others
    )
    unsure = (
        "<p>「ほかに見る所」に、政党交付金の行が無いことも見てください。</p>"
        if any(p in grant.unclear for p in sheet.others)
        else ""
    )
    undecided = isinstance(figure.value, State)
    rest = "".join(f"<li>{link(p)}</li>" for p in sheet.without_rows)
    boxes = "".join(
        f'<label><input type="checkbox" name="p{i}" value="on"{" checked" if i in added else ""}>'
        f"{escape(name(p))}</label>"
        for i, p in enumerate(grant.pages)
    )
    wrong = f'<span class="alert" id="whypages">{escape(why[ADDED])}</span>' if ADDED in why else ""
    entry = entries.get(figure.item, show_entry(figure.value))
    row = _row(0, figure, entry, why.get(figure.item, ""), alone=True)
    goes = _goes(following, zoom)
    undo = (
        f'<button name="do" value="undo">{_undo_grant(figure, grant)}</button>'
        if figure.status in SEEN
        else ""
    )
    body = f"""<header><p><a href="/">一覧</a>{goes}</p>
<h1>{_where(sheet)}</h1></header>
{f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""}
<div class="desk grant">
<section>
<h2>{"見るページ" if undecided else ADDED}</h2>
<p>「その他の収入」のページです。人の名前が載りうるので、この画面には画像を出しません。
リンクを開き、「政党交付金」と書いてある行の金額を、全部足してください。
×印や訂正印で取り消した行とページは足しません。</p>
<ul>{main}</ul>
{f"<h2>ほかに見る所</h2><ul>{more}</ul>{unsure}" if more else ""}
{_without_rows(rest, opened=sheet.doubtful) if rest else ""}
<h2>総務省による公表額</h2>
{_published(grant, sample=sample)}
</section>
<section>
<form method="post" action="/page/{sheet.address}" id="save" autocomplete="off">
{_hidden(sheet, token)}
<input type="hidden" name="zoom" value="{escape(zoom)}">
<button name="do" value="changed" class="enter" tabindex="-1" aria-hidden="true">保存</button>
<table><thead><tr><th>項目</th><th>1年分の合計（円）</th><th>公表額との比べ</th><th>状態</th></tr>
</thead><tbody>{row}</tbody></table>
<fieldset class="pages"{' aria-describedby="whypages"' if wrong else ""}>
<legend>{ADDED}</legend>{boxes}{wrong}</fieldset>
<p class="hint">報告書と違えば、金額と、足したページを直します。公表額と違っても、
報告書のとおりに入れてください（公表額には合わせません）。{_same_pages(grant)}</p>
<div class="buttons">
<button name="do" value="changed">変えた所だけ保存</button>
<button name="do" value="all" class="main">総務省の PDF で全部見た（確認済みにして次へ）</button>
</div>{undo}</form>
</section></div>"""
    return frame(f"{year_name(sheet.year)} {sheet.org}", body, sample=sample, wide=True)


def _without_rows(links: str, *, opened: bool) -> str:
    """ソフトが行を見落とすこともある。合計が合わないときは、始めから開いておく。"""
    return f"""<details{" open" if opened else ""}>
<summary>ソフトが、行が無いと読んだページ</summary>
<p>見落としもありえます。足した額が公表額と合わないときは、ここも見てください。</p>
<ul>{links}</ul></details>"""


def _same_pages(grant: GrantView) -> str:
    """金額が読みと同じなら、出典は読んだページのまま。読めた金額が無ければ、当てはまらない。"""
    read = grant.read
    if isinstance(read.value, State) or read.method is Method.NOT_LISTED:
        return ""
    return (
        f"\n金額が、ソフトなどが読んだ金額（{read.value:,}円）と同じなら、"
        "ページの選び方を変えても、読んだページのままになります。"
    )


def _undo_grant(figure: Figure, grant: GrantView) -> str:
    """取り消すと、どうなるか。"""
    if grant.read.method is Method.NOT_LISTED:
        return "確認を取り消す（0円に戻り、ページが無い数字として一覧の最後に出ます）"
    if isinstance(grant.read.value, State):
        return "確認を取り消す（金額が消えて「要確認」に戻ります）"
    if figure.status is Status.FIXED:
        return "確認を取り消す（直した値が消えて、元の読みに戻ります）"
    return "確認を取り消す"


def _published(grant: GrantView, *, sample: bool) -> str:
    paid = grant.published
    if paid is None:
        return "<p>交付先の一覧に、この団体はありません。</p>"
    return f"""<p class="number"><strong>{paid.total:,}円</strong><br>
<small>12月より前に {paid.before:,}円、12月に {paid.december:,}円</small></p>
<p>{_table_link(paid.url, sample=sample)}</p>"""


def _table_link(url: str, *, sample: bool) -> str:
    table = "総務省の公表額の表（PDF）"
    # 見本の公表額も、形の決まりで総務省のサイトの名前になる。押せないようにする
    return f"{table}（見本なので開けません）" if sample else open_link(url, 1, table)


def _limits(sheet: Sheet) -> str:
    """金額の欄だけの画像の見方。"""
    if sheet.form is Form.BUSINESS:
        return "金額の欄だけを写しています。"
    if sheet.absent:
        at = ITEMS[Form.SUMMARY].index("支出総額") + 1
        return (
            "金額の欄だけを写しています。項目の名前は写りません。"
            f"上から{at}つ目が「支出総額」です。"
        )
    text = "金額の欄だけを写しています。項目の名前は写りません。上から、右の表と同じ順です。"
    if sheet.form is Form.SUMMARY:
        text += "「党費・会費」のすぐ下の「員数」（党費を払った人の数）は、右の表にはありません。"
    return text + "迷ったら、総務省の PDF で確かめてください。"


def _row(index: int, f: Figure, entry: str, why: str, *, alone: bool = False) -> str:
    """alone は、数字が1つだけのページ。1つずつの取り消しを出さない。"""
    before = "・".join(f"{v}" if isinstance(v, State) else f"{v:,}" for v in f.previous)
    notes = [f'<span class="alert" id="why{index}">{escape(why)}</span>'] if why else []
    if isinstance(f.value, State) and f.value not in (State.BLANK, State.STATED_UNKNOWN):
        notes.append(f'<span class="alert">{f.value}</span>')
    if before:
        notes.append(f"前の読み {before}")
    undo = (
        f'<button name="item" value="{escape(f.item)}"'
        f' aria-label="{escape(f.item)}の確認を取り消す">取り消す</button>'
        if f.status in SEEN and not alone
        else ""
    )
    state = f'<span class="{"seen" if f.status in SEEN else "soft"}">{f.status}</span>'
    if f.status is Status.FIXED:
        state = f"<strong>{f.status}</strong>"
    invalid = f' aria-invalid="true" aria-describedby="why{index}"' if why else ""
    return (
        f'<tr><th scope="row"><label for="v{index}">{escape(f.item)}</label></th>'
        f'<td><input id="v{index}" name="v{index}" value="{escape(entry)}" maxlength="24"'
        f"{invalid}>{''.join(f'<small>{n}</small>' for n in notes)}</td>"
        f"<td{_alert(f.checked)}>{_result(f.form, f.checked)}</td><td>{state}{undo}</td></tr>"
    )


def _not_included(sheet: Sheet) -> str:
    if not sheet.borrowed:
        return ""
    unsure = any(f.method is Method.UNSURE_BUSINESS for f in sheet.borrowed)
    names = dict(ABSENT_NAMES)
    if unsure:
        names[Form.BUSINESS] = "事業収入の合計（報告書にページがあるか分からない）"
    found = "・".join(
        f'<a href="/page/{address(sheet.year, sheet.org, form, absent=True)}">'
        f"{escape(names[form])}</a>"
        for form in dict.fromkeys(f.form for f in sheet.borrowed)
    )
    return f'<p class="hint">次の数字は、この確認に入りません。別の画面で確かめます：{found}</p>'


STYLE = """:root { color-scheme: light dark; --surface: #fff; --band: #eef1f5; --ink: #1b2330;
  --soft: #576072; --line: #d5dae2; --alert: #8f3a00; --go: #1d5fae; --on-go: #fff; }
@media (prefers-color-scheme: dark) { :root { --surface: #191919; --band: #262a31; --ink: #efefef;
  --soft: #aab1bd; --line: #3a3f48; --alert: #ffb58a; --go: #8fbdf5; --on-go: #10151c; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--surface); color: var(--ink);
  font: 1rem/1.7 "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", sans-serif; }
main { max-width: 64rem; margin: 0 auto; padding: 2rem 1.5rem 4rem; }
h1, h2 { font-family: "BIZ UDPMincho", "Hiragino Mincho ProN", "Noto Serif JP", serif;
  font-weight: 400; line-height: 1.3; margin: 0; }
h1 { font-size: 1.9rem; } h2 { font-size: 1.2rem; }
a { color: var(--go); }
:focus-visible { outline: 3px solid var(--go); outline-offset: 2px; }
.sample { margin: 0; padding: .4rem 1.5rem; background: var(--ink); color: var(--surface); }
.go, button.main { display: inline-block; padding: .6rem 1.1rem; border: 1px solid var(--go);
  border-radius: 4px; background: var(--go); color: var(--on-go); font: inherit;
  text-decoration: none; cursor: pointer; }
button { padding: .6rem 1.1rem; border: 1px solid var(--line); border-radius: 4px;
  background: none; color: var(--ink); font: inherit; cursor: pointer; }
nav { display: flex; gap: 1.5rem; margin: 2rem 0 1rem; border-bottom: 1px solid var(--line); }
nav a { padding: .5rem 0; color: var(--soft); text-decoration: none; }
nav a[aria-current] { color: var(--ink); font-weight: 700; border-bottom: 3px solid var(--ink); }
table { width: 100%; border-collapse: collapse; }
th, td { padding: .35rem .6rem .35rem 0; border-bottom: 1px solid var(--line); text-align: left;
  vertical-align: baseline; }
thead th { color: var(--soft); font-weight: 400; }
tbody th { font-weight: 400; }
.number { font-variant-numeric: tabular-nums; }
.alert { color: var(--alert); } .soft, .hint { color: var(--soft); }
.notice { margin: 1.5rem 0; padding: .8rem 1.2rem; background: var(--band); }
.wide header { padding: 1rem 1.5rem 0; } .wide header p { margin: 0; }
.wide .notice { margin: 1rem 1.5rem 0; }
.desk { display: grid; grid-template-columns: minmax(0, 1fr) minmax(41rem, 1fr); gap: 1.5rem;
  padding: 1rem 1.5rem 3rem; align-items: start; }
.desk > section:first-child { position: sticky; top: 1rem; }
.picture { height: calc(100vh - 6rem); overflow: auto; border: 1px solid var(--line);
  background: #fff; }
.picture img { display: block; width: 100%; }
section:has(#z2:checked) .picture img { width: 200%; }
section:has(#z3:checked) .picture img { width: 300%; }
.zoom { display: flex; gap: 1rem; margin: 0 0 .5rem; padding: 0; border: 0; color: var(--soft); }
.zoom legend { float: left; margin-right: 1rem; }
.grant ul { margin: 0 0 1rem; padding-left: 1.2rem; } .grant small { color: var(--soft); }
.grant h2 { margin: 1.2rem 0 .3rem; } .grant h2:first-child { margin-top: 0; }
.pages { display: flex; flex-wrap: wrap; gap: .4rem 1.2rem; margin: 1rem 0; padding: .6rem 1rem;
  border: 1px solid var(--line); border-radius: 4px; }
.pages .alert { flex-basis: 100%; }
td input { width: 11rem; padding: .25rem .5rem; border: 1px solid var(--line); border-radius: 3px;
  background: var(--surface); color: var(--ink); font: inherit; text-align: right;
  font-variant-numeric: tabular-nums; }
td input[aria-invalid] { border: 2px solid var(--alert); }
td small { display: block; max-width: 11rem; white-space: normal; color: var(--soft); }
td small .alert { color: var(--alert); }
td input.name { width: 100%; min-width: 14rem; text-align: left; }
td input[type="checkbox"] { width: auto; }
.wide td.giver { white-space: normal; } td.giver small, td.giver label { max-width: none; }
td.giver label { display: block; font-size: .85rem; }
td button { margin-left: .5rem; padding: 0 .4rem; font-size: .85rem; }
.wide td, .wide tbody th { padding-block: .15rem; line-height: 1.4; }
.wide td input { padding-block: .1rem; }
.wide th, .wide td { white-space: nowrap; }
.desk p { margin: 0 0 .5rem; } .desk table + p { margin-top: .5rem; }
@media (max-width: 42rem) { .wide th, .wide td { white-space: normal; } td input { width: 8rem; } }
/* 欄で Enter を押すと、始めのボタンが働く。取り消しではなく、変えた所の保存にする */
.enter { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
.buttons { display: flex; flex-wrap: wrap; gap: .8rem; margin: 1rem 0; }
@media (max-width: 72rem) { .desk { grid-template-columns: minmax(0, 1fr); }
  .desk > section:first-child { position: static; } .picture { height: 60vh; } }
"""
