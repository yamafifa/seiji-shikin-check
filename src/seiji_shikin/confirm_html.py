"""確認の画面の HTML。JavaScript は使わない。どの文字も、書き出す前に escape を通す。"""

from collections.abc import Collection, Mapping
from html import escape

from seiji_shikin.confirm import ADDED, MONEY_ONLY, Now, Sheet, Shown, show_entry
from seiji_shikin.figures import SEEN, Checked, Figure, Method, State, Status
from seiji_shikin.grants import GrantView, IncomePage
from seiji_shikin.reading import Form

FORM_NAMES = {
    Form.SUMMARY: "総括表（収入と支出のまとめ）",
    Form.EXPENSE: "支出の表",
    Form.BUSINESS: "事業収入",
    Form.INCOME: "政党交付金",
}
ZOOMS = {"1": "幅に合わせる", "2": "2倍", "3": "3倍"}
SHOWS = {"all": "全部", "left": "未確認だけ", "doubt": "要確認だけ"}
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


def _year(year: str) -> str:
    return f"令和{year[1:]}年分"


def _where(sheet: Sheet) -> str:
    return escape(f"{_year(sheet.year)} {sheet.org} {FORM_NAMES[sheet.form]}")


def _frame(title: str, body: str, *, sample: bool, wide: bool = False) -> str:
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
    return _frame(title, body, sample=sample)


def list_page(now: Now, show: str, *, sample: bool) -> str:
    left = sum(s.left for s in now.sheets)
    pages = sum(1 for s in now.sheets if s.left)
    chosen = [
        s
        for s in now.sheets
        if show == "all" or (show == "left" and s.left) or (show == "doubt" and s.doubtful)
    ]
    following = now.next_left()
    start = (
        f'<p><a class="go" href="/page/{following.number}">'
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
        f"<tr><td>{_year(s.year)}</td><td>{escape(s.org)}</td>"
        f'<td><a href="/page/{s.number}">{FORM_NAMES[s.form]}</a></td>'
        f'<td class="number">{f"{s.left}個" if s.left else "済み"}</td>'
        f"<td{_alert(s.checked)}>{_result(s.form, s.checked)}</td></tr>"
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
政党交付金だけは、1つの団体の1年分を1件にしています。報告書にページの無い数字は、この画面にはまだ出ません。</p>
{start}
{f'<section class="notice"><h2>要確認</h2><ul>{problems}</ul></section>' if problems else ""}
<nav>{tabs}</nav>
{table}
</main>"""
    return _frame("読み取りの確認", body, sample=sample)


def _finished(now: Now) -> str:
    if not now.sheets:
        return "見るページがありません。読みが欠けているかもしれません。"
    if now.problems:
        return "ここに出ているページは見終わりましたが、「要確認」が残っています。"
    return "この画面で見るページは、全部見終わりました。"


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
    link = (
        f'<a href="{escape(f"{url}#page={sheet.page}")}" target="_blank" rel="noopener">'
        f"総務省の PDF の {sheet.page}ページを開く</a>"
    )
    if shown.png:
        sizes = "".join(
            f'<label><input type="radio" form="save" name="zoom" value="{size}" id="z{size}"'
            f"{' checked' if size == zoom else ''}>{name}</label>"
            for size, name in ZOOMS.items()
        )
        left = f"""{f"<p>{_limits(sheet)}</p>" if shown.text == MONEY_ONLY else ""}
<fieldset class="zoom"><legend>画像の大きさ</legend>{sizes}</fieldset>
<div class="picture" tabindex="0" role="region" aria-label="報告書のページ">
<img src="/page/{sheet.number}/image" alt="報告書の {sheet.page}ページ"></div>"""
    else:
        left = (
            '<p class="alert">このページは、画像を出せません。'
            f"上のリンクから、総務省の PDF を見てください。</p><p>理由：{shown.text}</p>"
            # 次のページで画像が出るとき、選んだ大きさに戻す
            f'<input type="hidden" form="save" name="zoom" value="{escape(zoom)}">'
        )
    only = (
        "<p>確認するのは、いちばん下の「合計」の1つだけです。</p>"
        if sheet.form is Form.BUSINESS
        else ""
    )
    rows = "".join(
        _row(i, f, entries.get(f.item, show_entry(f.value)), why.get(f.item, ""))
        for i, f in enumerate(sheet.figures)
    )
    hidden = (
        f'<input type="hidden" name="token" value="{escape(token)}">'
        f'<input type="hidden" name="stamp" value="{sheet.stamp}">'
        f'<input type="hidden" name="of" value="{escape(sheet.place)}">'
    )
    seen = len(sheet.figures) - sheet.left
    fixed = any(f.status is Status.FIXED for f in sheet.figures)
    goes = (
        f' <a href="/page/{following.number}?zoom={zoom}">次の未確認のページへ</a>'
        if following
        else ""
    )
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
<form method="post" action="/page/{sheet.number}" id="save" autocomplete="off">{hidden}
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
    return _frame(f"{_year(sheet.year)} {sheet.org}", body, sample=sample, wide=True)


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
        return f"{p.pdf.rsplit('/', 1)[-1]} の {p.page}ページ" if several else f"{p.page}ページ"

    def link(p: IncomePage) -> str:
        return (
            f'<a href="{escape(f"{urls[p.pdf]}#page={p.page}")}" target="_blank" rel="noopener">'
            f"総務省の PDF の {escape(name(p))}を開く</a>"
        )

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
    goes = (
        f' <a href="/page/{following.number}?zoom={escape(zoom)}">次の未確認のページへ</a>'
        if following
        else ""
    )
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
<form method="post" action="/page/{sheet.number}" id="save" autocomplete="off">
<input type="hidden" name="token" value="{escape(token)}">
<input type="hidden" name="stamp" value="{sheet.stamp}">
<input type="hidden" name="of" value="{escape(sheet.place)}">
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
    return _frame(f"{_year(sheet.year)} {sheet.org}", body, sample=sample, wide=True)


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
        return "確認を取り消す（0円に戻り、この画面には出なくなります）"
    if isinstance(grant.read.value, State):
        return "確認を取り消す（金額が消えて「要確認」に戻ります）"
    if figure.status is Status.FIXED:
        return "確認を取り消す（直した値が消えて、元の読みに戻ります）"
    return "確認を取り消す"


def _published(grant: GrantView, *, sample: bool) -> str:
    paid = grant.published
    if paid is None:
        return "<p>交付先の一覧に、この団体はありません。</p>"
    table = "総務省の公表額の表（PDF）"
    # 見本の公表額も、形の決まりで総務省のサイトの名前になる。押せないようにする
    shown = (
        f"{table}（見本なので開けません）"
        if sample
        else f'<a href="{escape(paid.url)}#page=1" target="_blank" rel="noopener">{table}を開く</a>'
    )
    return f"""<p class="number"><strong>{paid.total:,}円</strong><br>
<small>12月より前に {paid.before:,}円、12月に {paid.december:,}円</small></p>
<p>{shown}</p>"""


def _limits(sheet: Sheet) -> str:
    """金額の欄だけの画像の見方。"""
    if sheet.form is Form.BUSINESS:
        return "金額の欄だけを写しています。"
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
    names = {
        Form.BUSINESS: "事業収入の合計（報告書にそのページが"
        f"{'あるか分からない' if unsure else '無い'}）",
        Form.EXPENSE: "支出の表の17項目（報告書にそのページが無い）",
        Form.INCOME: "政党交付金（総務省の交付先の一覧に無い）",
    }
    found = "・".join(names[form] for form in dict.fromkeys(f.form for f in sheet.borrowed))
    return f'<p class="hint">次の数字は、この確認に入りません：{escape(found)}</p>'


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
