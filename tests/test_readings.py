"""会話の2回の読みとソフトの読みの突き合わせ。数字も団体の名前も作り物。"""

import json
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from seiji_shikin import grants, readings
from seiji_shikin.collect import MANIFEST_FILE, Sources
from seiji_shikin.donation_reviews import COMPANY_RECORDS, POLITICAL_RECORDS, load_donation_reviews
from seiji_shikin.donations import DONATIONS_FILE
from seiji_shikin.figures import (
    BUSINESS_TOTAL,
    FIGURES_FILE,
    ITEMS,
    Checked,
    Figure,
    FigureError,
    Method,
    State,
    Value,
    load_figures,
)
from seiji_shikin.pages import LayoutError
from seiji_shikin.reading import Form
from seiji_shikin.readings import (
    GUARDED,
    SHAPE,
    Mark,
    Place,
    Reading,
    add_talk,
    build,
    differences,
    load_readings,
    print_comparison,
    read_soft,
    save_readings,
    soft_result,
)
from seiji_shikin.reviews import REVIEWS_FILE
from seiji_shikin.unsorted import READS_FILE as POLITICAL_FILE

PDF = "R7/みほん党/報告書.pdf"
SUMMARY = Place("R7", "みほん党", Form.SUMMARY, PDF, 2)
EXPENSE = Place("R7", "みほん党", Form.EXPENSE, PDF, 9)
BUSINESS = Place("R7", "みほん党", Form.BUSINESS, PDF, 3)
# 式が全部合う数
IN = (900, 300, 600, 500, 400, 50, 10, 0, 20, 30, 60, 0, 5, 65)
OUT = (100, 10, 20, 30, 160, 40, 50, 100, 60, 25, 10, 5, 30, 110, 10, 340, 500)
SALES = (70, 5, 75, 75)  # 2つの事業、この頁の小計、合計


def line(place: Place, values: tuple[Value, ...], mark: str = "有効") -> str:
    return f"{place.pdf}\t{place.page}\t{mark}\t{' '.join(map(str, values))}\n"


def change(values: tuple[Value, ...], at: int, value: Value) -> tuple[Value, ...]:
    return (*values[:at], value, *values[at + 1 :])


def save(folder: Path, first: dict[Place, Reading], second: dict[Place, Reading]) -> None:
    for name, talk in (("talk1", first), ("talk2", second)):
        save_readings(name, {(p.pdf, p.page): r for p, r in talk.items()}, folder)


def both(folder: Path, talk: dict[Place, Reading]) -> tuple[list[Figure], list[str]]:
    save(folder, talk, talk)
    return build(list(talk), folder)


LIVE = {SUMMARY: Reading(Mark.LIVE, IN), EXPENSE: Reading(Mark.LIVE, OUT)}


# 足す


def test_readings_are_added_and_come_back(tmp_path: Path) -> None:
    assert add_talk("talk1", [line(SUMMARY, IN), "\n"], [SUMMARY, EXPENSE], tmp_path) == 1
    assert add_talk("talk1", [line(EXPENSE, OUT, "取り消し")], [SUMMARY, EXPENSE], tmp_path) == 1
    found = load_readings("talk1", tmp_path)
    assert found[PDF, 2] == Reading(Mark.LIVE, IN)
    assert found[PDF, 9] == Reading(Mark.CANCELLED, OUT)


@pytest.mark.parametrize(
    "bad",
    [
        line(EXPENSE, OUT[:-1]),  # 1行抜けた
        line(EXPENSE, IN),  # ページの取り違え（その2の数をその13に）
        line(SUMMARY, IN),  # もう読んである
        line(Place("R7", "みほん党", Form.EXPENSE, PDF, 10), OUT),  # 対象でないページ
        line(EXPENSE, OUT, "たぶん有効"),
        line(EXPENSE, OUT).replace("100", "1OO"),
    ],
)
def test_nothing_is_added_when_one_line_is_wrong(tmp_path: Path, bad: str) -> None:
    add_talk("talk1", [line(SUMMARY, IN)], [SUMMARY, EXPENSE], tmp_path)
    before = (tmp_path / "talk1.tsv").read_bytes()
    with pytest.raises((FigureError, ValueError)):
        add_talk("talk1", [line(EXPENSE, OUT), bad], [SUMMARY, EXPENSE], tmp_path)
    assert (tmp_path / "talk1.tsv").read_bytes() == before


@pytest.mark.parametrize(
    "bad",
    [
        "甲野乙郎",
        "甲野乙郎\t2\t有効\t1",
        f"{PDF}\t甲野乙郎\t有効\t1",
        f"{PDF}\t2\t甲野乙郎\t1",
        f"{PDF}\t2\t有効\t甲野乙郎",
        f"{PDF}\t2\t有効\t1",
    ],
)
def test_a_wrong_line_is_told_by_its_number_and_not_by_its_words(tmp_path: Path, bad: str) -> None:
    with pytest.raises(FigureError, match="2 行目") as error:
        add_talk("talk1", ["\n", bad], [SUMMARY], tmp_path)
    assert "甲野" not in str(error.value)


def test_a_page_written_twice_is_not_loaded(tmp_path: Path) -> None:
    add_talk("talk1", [line(SUMMARY, IN)], [SUMMARY], tmp_path)
    path = tmp_path / "talk1.tsv"
    text = path.read_text(encoding="utf-8")
    path.write_text(text + text.splitlines()[1] + "\n", encoding="utf-8")
    with pytest.raises(FigureError, match="2つある"):
        load_readings("talk1", tmp_path)


# 比べる


def test_a_difference_in_one_digit_is_found_at_its_row() -> None:
    first = Reading(Mark.LIVE, IN)
    assert differences(SUMMARY, first, first) == ""
    for at, value in enumerate(IN):
        second = Reading(Mark.LIVE, change(IN, at, int(value) + 1))
        assert differences(SUMMARY, first, second) == f"違う行 {at + 1}"


@pytest.mark.parametrize("other", [*State])
def test_a_missing_number_is_not_the_same_as_zero(other: State) -> None:
    second = Reading(Mark.LIVE, change(IN, 7, other))
    assert differences(SUMMARY, Reading(Mark.LIVE, IN), second) == "違う行 8"


@pytest.mark.parametrize(
    "second",
    [
        None,
        Reading(Mark.LIVE, IN[:-1]),
        Reading(Mark.LIVE, OUT),
        Reading(Mark.CANCELLED, IN),
        Reading(Mark.UNSEEN, (), SHAPE),
        Reading(Mark.UNSEEN, ()),
    ],
)
def test_a_page_that_cannot_be_compared_is_never_a_match(second: Reading | None) -> None:
    assert differences(SUMMARY, Reading(Mark.LIVE, IN), second)
    assert differences(SUMMARY, second, Reading(Mark.LIVE, IN))


def test_readings_of_a_replaced_pdf_are_not_compared() -> None:
    old, new = Reading(Mark.LIVE, IN, sha256="old"), Reading(Mark.LIVE, IN, sha256="new")
    place = replace(SUMMARY, sha256="new")
    assert differences(place, new, new) == ""
    for pair in ((old, old), (old, new), (new, old), (new, replace(old, stopped=SHAPE))):
        assert "PDF が替わっている" in differences(place, *pair)


def test_comparison_shows_places_but_no_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wrong = {SUMMARY: Reading(Mark.LIVE, change(IN, 0, 987654)), EXPENSE: LIVE[EXPENSE]}
    save(tmp_path, LIVE, wrong)
    soft = {(PDF, 2): Reading(Mark.UNSEEN, change(IN, 3, 123456))}
    save_readings("soft", soft, tmp_path)
    assert print_comparison([SUMMARY, EXPENSE], tmp_path) == 1
    shown = capsys.readouterr().out
    assert "違う行 1" in shown and "違う行 4" in shown and "読みが無い" in shown
    assert not any(str(x) in shown for x in (987654, 123456, 900, 500))


# ソフトで読む


def test_soft_gives_every_page_one_result(monkeypatch: pytest.MonkeyPatch) -> None:
    places = [Place("R7", "みほん党", Form.SUMMARY, PDF, n) for n in range(1, 5)]
    found = {
        "0": readings.as_lines(Form.SUMMARY, IN),
        "1": readings.as_lines(Form.SUMMARY, change(IN, 0, State.UNREADABLE)),
        "2": LayoutError("わけ"),
        "3": LayoutError("わけ"),
    }

    def render(_: Path, page: int) -> None:
        if page == 4:
            raise LayoutError("寄附の明細かもしれない")

    monkeypatch.setattr(readings, "read_pages", lambda *_: found)
    monkeypatch.setattr(readings, "render_table_page", render)
    soft = read_soft(places)
    results = [soft_result(p, soft.get((p.pdf, p.page))) for p in places]
    assert results == ["合う", "計算できない", SHAPE, GUARDED]
    assert soft_result(places[0], None) == "読んでいない"
    wrong = Reading(Mark.UNSEEN, change(IN, 0, 901))
    assert soft_result(places[0], wrong) == "合わない"


# 画面に出す数字にする


def test_two_equal_readings_become_figures(tmp_path: Path) -> None:
    figures, problems = both(tmp_path, LIVE)
    assert problems == []
    assert [f.value for f in figures] == [*IN, *OUT, 0]  # 事業収入のページは無い
    assert {f.method for f in figures} == {Method.TALK, Method.NO_BUSINESS}
    assert {f.page for f in figures if f.form is Form.EXPENSE} == {9}
    no_formula = {f.item for f in figures if f.checked is Checked.NO_FORMULA}
    assert "うち特定寄附" in no_formula and "収入総額" not in no_formula
    assert {f.checked for f in figures} == {Checked.MATCH, Checked.NO_FORMULA}


def test_two_different_readings_are_unreadable_until_a_third_look(tmp_path: Path) -> None:
    other = {**LIVE, SUMMARY: Reading(Mark.LIVE, change(IN, 0, 901))}
    save(tmp_path, LIVE, other)
    figures, _ = build([SUMMARY, EXPENSE], tmp_path)
    assert figures[0].value is State.UNREADABLE
    assert figures[0].checked is Checked.UNKNOWN
    assert figures[0].previous == (900, 901)

    header = "pdf\tpage\titem\tvalue\tsha256\n"
    decided = tmp_path / "decided.tsv"
    decided.write_text(f"{header}{PDF}\t2\t収入総額\t900\t\n", encoding="utf-8")
    figures, problems = build([SUMMARY, EXPENSE], tmp_path)
    assert (figures[0].value, figures[0].method) == (900, Method.THIRD_LOOK)
    assert figures[0].previous == (901,)
    assert problems == []

    decided.write_text(f"{header}{PDF}\t3\t収入総額\t900\t\n", encoding="utf-8")
    assert "使われなかった" in build([SUMMARY, EXPENSE], tmp_path)[1][0]

    # 前の PDF を見た3回目の読みは使わない
    decided.write_text(f"{header}{PDF}\t2\t収入総額\t900\told\n", encoding="utf-8")
    figures, problems = build([SUMMARY, EXPENSE], tmp_path)
    assert figures[0].value is State.UNREADABLE
    assert "使われなかった" in problems[0]


def test_the_software_never_decides_a_value(tmp_path: Path) -> None:
    save_readings("soft", {(PDF, 2): Reading(Mark.UNSEEN, change(IN, 0, 777))}, tmp_path)
    figures, _ = both(tmp_path, LIVE)
    assert figures[0].value == 900
    assert figures[0].previous == ()


def test_a_broken_formula_and_a_stated_unknown_are_not_a_match(tmp_path: Path) -> None:
    figures, _ = both(tmp_path, {**LIVE, SUMMARY: Reading(Mark.LIVE, change(IN, 0, 901))})
    assert figures[0].checked is Checked.MISMATCH
    unknown = Reading(Mark.LIVE, change(IN, 0, State.STATED_UNKNOWN))
    figures, _ = both(tmp_path, {**LIVE, SUMMARY: unknown})
    assert (figures[0].value, figures[0].checked) == (State.STATED_UNKNOWN, Checked.UNKNOWN)


def test_a_blank_counts_as_nothing_but_stays_blank(tmp_path: Path) -> None:
    values = change(change(IN, 12, State.BLANK), 13, 60)
    figures, _ = both(tmp_path, {**LIVE, SUMMARY: Reading(Mark.LIVE, values)})
    blank = figures[ITEMS[Form.SUMMARY].index("政党匿名寄附")]
    assert (blank.value, blank.checked) == (State.BLANK, Checked.MATCH)


def test_a_cancelled_page_is_not_used(tmp_path: Path) -> None:
    old = Place("R7", "みほん党", Form.SUMMARY, PDF, 1)
    talk = {old: Reading(Mark.CANCELLED, change(IN, 0, 1)), **LIVE}
    figures, problems = both(tmp_path, talk)
    assert problems == []
    assert (figures[0].value, figures[0].page) == (900, 2)


def test_two_live_pages_are_not_chosen_or_added(tmp_path: Path) -> None:
    second = Place("R7", "みほん党", Form.SUMMARY, PDF, 3)
    figures, problems = both(tmp_path, {**LIVE, second: Reading(Mark.LIVE, IN)})
    assert "どちらか決まらない" in problems[0]
    assert {f.form for f in figures} == {Form.EXPENSE}  # 出典の無い事業収入の0円も作らない


@pytest.mark.parametrize(
    "second",
    [{EXPENSE: LIVE[EXPENSE]}, {**LIVE, SUMMARY: Reading(Mark.CANCELLED, IN)}],
)
def test_a_page_read_once_or_marked_differently_is_not_used(
    tmp_path: Path, second: dict[Place, Reading]
) -> None:
    save(tmp_path, LIVE, second)
    figures, problems = build([SUMMARY, EXPENSE], tmp_path)
    assert any("そろっていない" in p for p in problems)
    assert Form.SUMMARY not in {f.form for f in figures if f.value == 900}


def test_without_an_expense_page_only_a_total_of_zero_means_zero(tmp_path: Path) -> None:
    nothing = change(change(IN, 3, 0), 4, 900)
    for values, expected in ((nothing, 0), (IN, State.NO_PAGE)):
        figures, _ = both(tmp_path, {SUMMARY: Reading(Mark.LIVE, values)})
        expenses = [f for f in figures if f.form is Form.EXPENSE]
        assert [f.value for f in expenses] == [expected] * len(ITEMS[Form.EXPENSE])
        assert {f.page for f in expenses} == {2}


@pytest.mark.parametrize("values", [(*IN, 1), IN[:-1], (1, *IN)])
def test_a_saved_page_with_a_wrong_count_makes_no_numbers(
    tmp_path: Path, values: tuple[Value, ...]
) -> None:
    figures, problems = both(tmp_path, {**LIVE, SUMMARY: Reading(Mark.LIVE, values)})
    assert not [f for f in figures if f.form is Form.SUMMARY]
    assert any("金額の数が違う" in p for p in problems)


def test_a_third_look_does_not_replace_two_equal_readings(tmp_path: Path) -> None:
    save(tmp_path, LIVE, LIVE)
    (tmp_path / "decided.tsv").write_text(
        f"pdf\tpage\titem\tvalue\tsha256\n{PDF}\t2\t本年の収入額\t7\t\n", encoding="utf-8"
    )
    figures, problems = build(list(LIVE), tmp_path)
    assert next(f.value for f in figures if f.item == "本年の収入額") == 600
    assert any("使われなかった" in p for p in problems)


def test_a_third_look_written_twice_or_an_unknown_word_stops(tmp_path: Path) -> None:
    save(tmp_path, LIVE, LIVE)
    row = f"{PDF}\t2\t本年の収入額\t7\t\n"
    (tmp_path / "decided.tsv").write_text(
        f"pdf\tpage\titem\tvalue\tsha256\n{row}{row}", encoding="utf-8"
    )
    with pytest.raises(FigureError, match="2つある"):
        build(list(LIVE), tmp_path)
    save_readings("soft", {(PDF, 2): Reading(Mark.UNSEEN, (), "ほかのわけ")}, tmp_path)
    with pytest.raises(FigureError, match="決めていない言葉"):
        load_readings("soft", tmp_path)


def test_two_pages_of_the_same_form_that_were_mixed_up_are_found(tmp_path: Path) -> None:
    other = Place("R6", "みほん党", Form.SUMMARY, "R6/みほん党/報告書.pdf", 2)
    a, b = Reading(Mark.LIVE, IN), Reading(Mark.LIVE, change(IN, 0, 901))
    save(tmp_path, {SUMMARY: a, other: b}, {SUMMARY: b, other: a})
    assert print_comparison([SUMMARY, other], tmp_path) == 2


# 命令


def run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    places: list[Place],
    command: str,
    more: Iterable[tuple[str, str]] = (),
    doubtful: Iterable[tuple[str, str]] = (),
) -> int:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(readings, "all_places", lambda: places)
    groups = [*dict.fromkeys((p.year, p.org) for p in places), *more]
    monkeypatch.setattr(readings, "all_groups", lambda: groups)
    monkeypatch.setattr(readings, "doubtful_groups", lambda: set(doubtful))
    # 政党交付金は test_grants.py で試す
    monkeypatch.setattr(grants, "income_pages", lambda *_: [])
    monkeypatch.setattr(grants, "load_grants", lambda: {("R7", "ほか党"): None})
    monkeypatch.setattr(readings, "load_sources", lambda _: Sources([], {}, {}, set()))
    monkeypatch.setattr("sys.argv", ["readings", command])
    return readings.main()


def test_soft_lists_every_page_and_the_forms_found_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    again = Place("R7", "みほん党", Form.SUMMARY, PDF, 3)
    results = {
        SUMMARY: Reading(Mark.UNSEEN, IN),
        again: Reading(Mark.UNSEEN, (), SHAPE),
        EXPENSE: Reading(Mark.UNSEEN, (), GUARDED),
    }
    monkeypatch.setattr(
        readings, "read_soft", lambda _: {(p.pdf, p.page): r for p, r in results.items()}
    )
    assert run(monkeypatch, tmp_path, list(results), "soft") == 0
    out = capsys.readouterr().out
    assert f"合う\t{SUMMARY}" in out
    assert f"{SHAPE}\t{again}" in out
    assert f"{GUARDED}\t{EXPENSE}" in out
    assert "要確認 同じ様式が 2 ページある: R7 みほん党 その2" in out


def test_compare_and_build_end_with_1_when_something_is_wrong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / readings.FOLDER
    save(folder, LIVE, LIVE)
    assert run(monkeypatch, tmp_path, list(LIVE), "compare") == 0
    assert run(monkeypatch, tmp_path, list(LIVE), "build") == 0
    save(folder, LIVE, {**LIVE, SUMMARY: Reading(Mark.CANCELLED, IN)})
    assert run(monkeypatch, tmp_path, list(LIVE), "compare") == 1
    assert run(monkeypatch, tmp_path, list(LIVE), "build") == 1
    assert "要確認" in capsys.readouterr().out


def test_a_party_never_vanishes_from_the_saved_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / readings.FOLDER
    save(folder, LIVE, LIVE)
    assert run(monkeypatch, tmp_path, list(LIVE), "build") == 0
    before = (tmp_path / FIGURES_FILE).read_bytes()
    # 仕分けで、総括表も支出の総括表も見つからなかった団体
    assert run(monkeypatch, tmp_path, list(LIVE), "build", [("R7", "ほか党")]) == 1
    assert "R7 ほか党 その2" in capsys.readouterr().out
    # 2回目の読みが両方とも無い団体
    save(folder, LIVE, {})
    assert run(monkeypatch, tmp_path, list(LIVE), "build") == 1
    assert (tmp_path / FIGURES_FILE).read_bytes() == before


def test_readings_of_a_replaced_pdf_are_not_used(tmp_path: Path) -> None:
    save(tmp_path, LIVE, LIVE)
    figures, problems = build([replace(SUMMARY, sha256="new"), EXPENSE], tmp_path)
    assert not [f for f in figures if f.form is Form.SUMMARY]
    assert any("PDF が替わっている" in p for p in problems)


def test_a_cancelled_page_of_a_replaced_pdf_is_not_trusted(tmp_path: Path) -> None:
    nothing = change(change(IN, 3, 0), 4, 900)
    talk = {
        SUMMARY: Reading(Mark.LIVE, nothing),
        EXPENSE: Reading(Mark.CANCELLED, OUT, sha256="old"),
    }
    figures, problems = both(tmp_path, talk)
    assert not [f for f in figures if f.form is Form.EXPENSE]
    assert any("PDF が替わっている" in p for p in problems)


def test_a_missing_expense_table_is_told_unless_nothing_was_spent(tmp_path: Path) -> None:
    _, problems = both(tmp_path, {SUMMARY: Reading(Mark.LIVE, IN)})
    assert any("支出の総括表が無い" in p for p in problems)
    nothing = change(change(IN, 3, 0), 4, 900)
    assert both(tmp_path, {SUMMARY: Reading(Mark.LIVE, nothing)})[1] == []


@pytest.mark.parametrize("item", ["党費・会費", "うち特定寄附"])
@pytest.mark.parametrize("state", [State.UNREADABLE, State.STATED_UNKNOWN])
def test_an_unreadable_number_without_a_formula_is_not_no_formula(item: str, state: State) -> None:
    values: dict[str, Value] = dict(zip(ITEMS[Form.SUMMARY], IN, strict=True))
    name = next(n for n in values if item in n)
    assert readings.checked_items(Form.SUMMARY, values)[name] is Checked.NO_FORMULA
    assert readings.checked_items(Form.SUMMARY, {**values, name: state})[name] is Checked.UNKNOWN


def test_blank_totals_are_never_a_match() -> None:
    blank: dict[str, Value] = dict.fromkeys(ITEMS[Form.EXPENSE], State.BLANK)
    assert set(readings.checked_items(Form.EXPENSE, blank).values()) == {Checked.UNKNOWN}
    zeros: dict[str, Value] = dict(zip(ITEMS[Form.EXPENSE], [0] * 17, strict=True))
    result = readings.checked_items(Form.EXPENSE, {**zeros, "合計": State.BLANK})
    assert result["合計"] is Checked.UNKNOWN


@pytest.mark.parametrize("extra", ["\tmemo", "列の外のメモ"])
def test_notes_cannot_be_hidden_in_the_tables(tmp_path: Path, extra: str) -> None:
    save(tmp_path, LIVE, LIVE)
    path = tmp_path / "talk1.tsv"
    head, *rows = path.read_text("utf-8").splitlines()
    if extra.startswith("\t"):
        head += extra
    else:
        rows[0] += f"\t{extra}"
    path.write_text("\n".join([head, *rows]), encoding="utf-8")
    with pytest.raises(FigureError, match=r"列が違う|欄の数が違う"):
        load_readings("talk1", tmp_path)
    decided = tmp_path / "decided.tsv"
    decided.write_text(f"pdf\tpage\titem\tvalue\tsha256\n{PDF}\t2\tメモ\t7\t\n", encoding="utf-8")
    with pytest.raises(FigureError, match="決めていない項目"):
        readings.load_decided(decided)


TALK_HEAD = "pdf\tpage\tmark\tvalues\tstopped\tsha256"
DECIDED_HEAD = "pdf\tpage\titem\tvalue\tsha256"


@pytest.mark.parametrize(
    ("name", "head", "row"),
    [
        ("talk1", TALK_HEAD, "山田\t山田\t有効\t1\t\t"),
        ("talk1", TALK_HEAD, "山田\t2\t山田\t1\t\t"),
        ("talk1", TALK_HEAD, "山田\t2\t有効\t山田\t\t"),
        ("talk1", TALK_HEAD, "山田\t2\t有効\t007\t\t山田"),
        ("talk1", TALK_HEAD, "山田\t2\t有効\t1\t山田\t"),
        ("talk2", TALK_HEAD, "山田\t2\t有効\t1\t\t\n山田\t2\t有効\t1\t\t"),
        ("talk2", TALK_HEAD, "\n山田\t2\t有効\t1\t\t"),
        ("decided", DECIDED_HEAD, "山田\t山田\t支出総額\t1\t"),
        ("decided", DECIDED_HEAD, "山田\t2\t山田\t1\t"),
        ("decided", DECIDED_HEAD, "山田\t2\t支出総額\t山田\t"),
        ("decided", DECIDED_HEAD, "山田\t2\t支出総額\t1\t山田\n山田\t2\t支出総額\t1\t山田"),
        ("decided", DECIDED_HEAD, "山田\t2\t支出総額\t1"),
    ],
)
def test_words_written_by_hand_in_the_tables_are_never_told(
    tmp_path: Path, name: str, head: str, row: str
) -> None:
    save(tmp_path, LIVE, LIVE)
    (tmp_path / f"{name}.tsv").write_text(f"{head}\n{row}\n", encoding="utf-8")
    with pytest.raises(FigureError, match=r"[23] 行目") as error:
        build(list(LIVE), tmp_path)
    assert "山田" not in str(error.value)
    assert "007" not in str(error.value)


def test_an_unused_third_look_is_told_without_its_words(tmp_path: Path) -> None:
    save(tmp_path, LIVE, LIVE)
    known = f"{PDF}\t2\t支出総額\t1\t山田"  # 今あるページなら、ページの名前で知らせる
    rows = f"{DECIDED_HEAD}\n{known}\n山田.pdf\t2\t支出総額\t1\t山田\n"
    (tmp_path / "decided.tsv").write_text(rows, encoding="utf-8")
    problems = [p for p in build(list(LIVE), tmp_path)[1] if "使われなかった" in p]
    assert len(problems) == 2
    assert f"{PDF} の 2 ページ（支出総額）" in problems[0]
    assert "decided.tsv の 3 行目" in problems[1]
    assert "山田" not in "".join(problems)


def test_the_real_tables_have_only_the_decided_columns() -> None:
    assert {p.name for p in readings.FOLDER.iterdir()} <= {
        *(f"{name}.tsv" for name in (*readings.TALKS, readings.SOFT)),
        readings.DECIDED_FILE.name,
        grants.READS_FILE.name,
        REVIEWS_FILE.name,
        DONATIONS_FILE.name,  # 列は、読み込むときに確かめる（test_donations.py）
        POLITICAL_FILE.name,  # 会社・団体と同じ列
        # 人が画面で保存すると、できる。列は、読み込むときに確かめる
        *(p.name for r in (COMPANY_RECORDS, POLITICAL_RECORDS) for p in (r.names, r.pairs, r.sums)),
    }
    for records in (COMPANY_RECORDS, POLITICAL_RECORDS):
        load_donation_reviews(records)
    assert [len(load_readings(n)) for n in (*readings.TALKS, readings.SOFT)] == [123, 123, 93]
    readings.load_decided(readings.DECIDED_FILE)
    # どの読みも、台帳にある PDF の、今の中身を読んだもの
    manifest = json.loads(MANIFEST_FILE.read_text("utf-8"))
    for name in (*readings.TALKS, readings.SOFT):
        for (pdf, _), reading in load_readings(name).items():
            assert reading.sha256 == manifest[pdf]["sha256"]


# 事業収入


def business(figures: list[Figure]) -> Figure:
    return next(f for f in figures if f.form is Form.BUSINESS)


def test_only_the_total_of_the_business_page_becomes_a_figure(tmp_path: Path) -> None:
    figures, problems = both(tmp_path, {**LIVE, BUSINESS: Reading(Mark.LIVE, SALES)})
    assert problems == []
    found = business(figures)
    assert (found.item, found.value, found.page) == (BUSINESS_TOTAL, 75, 3)
    assert (found.method, found.checked) == (Method.TALK, Checked.MATCH)
    assert len(figures) == len(IN) + len(OUT) + 1


@pytest.mark.parametrize(
    ("values", "result"),
    [
        ((70, 5, 75, 75), Checked.MATCH),
        ((70, State.BLANK, 5, 75, 75), Checked.MATCH),
        ((70, 5, State.BLANK, 75), Checked.MATCH),  # 小計の欄が無い様式
        ((71, 5, 75, 75), Checked.MISMATCH),
        ((70, 5, 76, 75), Checked.MISMATCH),
        ((70, 5, 75, 76), Checked.MISMATCH),
        ((70, 5, State.BLANK, 76), Checked.MISMATCH),
        ((State.UNREADABLE, 5, 75, 75), Checked.UNKNOWN),
        ((70, 5, State.STATED_UNKNOWN, 75), Checked.UNKNOWN),
        ((70, 5, 75, State.BLANK), Checked.UNKNOWN),
        ((State.BLANK, State.BLANK, 0, 0), Checked.UNKNOWN),
    ],
)
def test_business_rows_are_added_up(values: tuple[Value, ...], result: Checked) -> None:
    assert readings.check_rows(values, values) is result


def test_business_rows_read_differently_are_not_a_match(tmp_path: Path) -> None:
    assert readings.check_rows(SALES, change(SALES, 0, 71)) is Checked.UNKNOWN
    first = {**LIVE, BUSINESS: Reading(Mark.LIVE, SALES)}
    save(tmp_path, first, {**LIVE, BUSINESS: Reading(Mark.LIVE, change(SALES, 3, 76))})
    found = business(build(list(first), tmp_path)[0])
    assert (found.value, found.previous) == (State.UNREADABLE, (75, 76))
    assert found.checked is Checked.UNKNOWN


def test_a_total_decided_by_the_third_look_is_added_up_again(tmp_path: Path) -> None:
    first = {**LIVE, BUSINESS: Reading(Mark.LIVE, SALES)}
    (tmp_path / "decided.tsv").write_text(
        f"pdf\tpage\titem\tvalue\tsha256\n{PDF}\t{BUSINESS.page}\t{BUSINESS_TOTAL}\t75\t\n",
        encoding="utf-8",
    )
    save(tmp_path, first, {**LIVE, BUSINESS: Reading(Mark.LIVE, change(SALES, 3, 76))})
    figures, problems = build(list(first), tmp_path)
    found = business(figures)
    assert (found.value, found.method) == (75, Method.THIRD_LOOK)
    assert (found.checked, problems) == (Checked.MATCH, [])


def test_business_rows_read_differently_are_told(tmp_path: Path) -> None:
    first = {**LIVE, BUSINESS: Reading(Mark.LIVE, SALES)}
    save(tmp_path, first, {**LIVE, BUSINESS: Reading(Mark.LIVE, change(SALES, 0, 71))})
    assert any("行の読みが" in p for p in build(list(first), tmp_path)[1])


def test_another_business_page_may_hide_behind_a_doubtful_page(tmp_path: Path) -> None:
    pages = {**LIVE, BUSINESS: Reading(Mark.LIVE, SALES)}
    save(tmp_path, pages, pages)
    problems = build(list(pages), tmp_path, {("R7", "みほん党")})[1]
    assert any("ほかにもあるか" in p for p in problems)


def test_business_pages_have_any_number_of_rows_but_never_less_than_three(tmp_path: Path) -> None:
    assert add_talk("talk1", [line(BUSINESS, (75, 75, 75))], [BUSINESS], tmp_path) == 1
    with pytest.raises(FigureError, match="数が違う"):
        add_talk("talk2", [line(BUSINESS, (75, 75))], [BUSINESS], tmp_path)
    more = Reading(Mark.LIVE, (70, 5, 0, 75, 75))
    assert differences(BUSINESS, Reading(Mark.LIVE, SALES), more) == "行の数が違う"


def test_no_business_page_is_zero_only_when_no_page_is_doubtful(tmp_path: Path) -> None:
    save(tmp_path, LIVE, LIVE)
    figures, problems = build(list(LIVE), tmp_path)
    found = business(figures)
    assert (found.value, found.method, found.page) == (0, Method.NO_BUSINESS, SUMMARY.page)
    assert found.checked is Checked.NO_FORMULA
    assert problems == []
    figures, problems = build(list(LIVE), tmp_path, {("R7", "みほん党")})
    found = business(figures)
    assert (found.value, found.method) == (State.UNSURE, Method.UNSURE_BUSINESS)
    assert found.checked is Checked.UNKNOWN
    assert any("あるか分からない" in p for p in problems)


@pytest.mark.parametrize(
    "reading", [Reading(Mark.CANCELLED, SALES), Reading(Mark.LIVE, SALES, sha256="old")]
)
def test_a_business_page_that_is_not_used_is_not_zero(tmp_path: Path, reading: Reading) -> None:
    figures, problems = both(tmp_path, {**LIVE, BUSINESS: reading})
    assert problems
    assert not [f for f in figures if f.form is Form.BUSINESS and f.value == 0]


@pytest.mark.parametrize(
    ("forms", "doubtful"),
    [
        ([1, 2, None, 4], True),
        ([1, 2, 17, None, 18], True),  # 場所から見て違いそうでも、決めつけない
        ([1, 2, 4, 13], False),
    ],
)
def test_a_page_without_a_number_is_doubtful(
    monkeypatch: pytest.MonkeyPatch, forms: list[int | None], doubtful: bool
) -> None:
    pages = [SimpleNamespace(form=f) for f in forms]
    monkeypatch.setattr(readings, "load_all", lambda: {("R7", "みほん党"): pages})
    assert bool(readings.doubtful_groups()) is doubtful


def test_the_software_is_not_compared_on_business_pages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    save(tmp_path, {BUSINESS: Reading(Mark.LIVE, SALES)}, {BUSINESS: Reading(Mark.LIVE, SALES)})
    assert print_comparison([BUSINESS], tmp_path) == 0
    assert "ソフト" not in capsys.readouterr().out


def test_the_build_command_tells_about_a_doubtful_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    save(tmp_path / readings.FOLDER, LIVE, LIVE)
    group = [("R7", "みほん党")]
    assert run(monkeypatch, tmp_path, list(LIVE), "build", doubtful=group) == 1
    assert "事業収入のページがあるか分からない" in capsys.readouterr().out
    assert business(load_figures(tmp_path / FIGURES_FILE)).value is State.UNSURE
