"""人が見比べた記録が、作り直しに反映されること。"""

import importlib
import io
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from seiji_shikin import readings
from seiji_shikin.collect import LOCAL
from seiji_shikin.fetch import FetchError, one_writer
from seiji_shikin.figures import (
    BUSINESS_TOTAL,
    FIGURES_FILE,
    GRANT,
    ITEMS,
    Checked,
    Figure,
    FigureError,
    Method,
    State,
    Status,
    Value,
    load_figures,
)
from seiji_shikin.grants import PageRead, Reader, load_reads, save_reads
from seiji_shikin.reading import Form
from seiji_shikin.readings import Mark, Place, Reading, build
from seiji_shikin.reviews import REVIEWS_FILE, Basis, Review, load_reviews, save_reviews
from seiji_shikin.screen import SCREEN_FILE, make_from_files
from test_readings import (
    BUSINESS,
    IN,
    LIVE,
    PDF,
    SALES,
    SUMMARY,
    change,
    save,
)

DUES = ITEMS[Form.SUMMARY][5]  # 読みは50


def review(place: Place, item: str, seen: Value, value: Value) -> Review:
    return Review(
        place.year, place.org, place.form, item, seen, value, Basis.PAGE, PDF, place.page, ""
    )


def made(folder: Path, *reviews: Review) -> tuple[dict[tuple[Form, str], Figure], list[str]]:
    save(folder, LIVE, LIVE)
    save_reviews(reviews, folder / REVIEWS_FILE.name)
    figures, problems = build(list(LIVE), folder)
    return {(f.form, f.item): f for f in figures}, problems


def test_the_same_value_is_confirmed_and_nothing_else_changes(tmp_path: Path) -> None:
    plain, _ = made(tmp_path)
    found, problems = made(tmp_path, review(SUMMARY, DUES, 50, 50))
    key = Form.SUMMARY, DUES
    assert found[key] == replace(plain[key], status=Status.CONFIRMED)
    assert {k: f for k, f in found.items() if k != key} == {
        k: f for k, f in plain.items() if k != key
    }
    assert problems == []


def test_a_fixed_value_keeps_the_reading_and_is_added_up_again(tmp_path: Path) -> None:
    plain, _ = made(tmp_path)
    key = Form.SUMMARY, "支出総額"
    assert plain[key].checked is Checked.MATCH
    fixed = review(SUMMARY, "支出総額", IN[3], 499)
    found, problems = made(tmp_path, fixed)
    assert (found[key].value, found[key].previous) == (499, (IN[3],))
    assert (found[key].status, found[key].method) == (Status.FIXED, Method.PERSON)
    assert found[key].checked is Checked.MISMATCH
    assert problems == []
    assert made(tmp_path, fixed)[0] == found


def test_an_unreadable_number_can_be_filled_in(tmp_path: Path) -> None:
    save(tmp_path, LIVE, {**LIVE, SUMMARY: Reading(Mark.LIVE, change(IN, 5, 51))})
    reviews = [review(SUMMARY, DUES, State.UNREADABLE, 50)]
    found = next(f for f in build(list(LIVE), tmp_path, reviews=reviews)[0] if f.item == DUES)
    assert (found.value, found.status, found.previous) == (50, Status.FIXED, (51,))


def test_fixing_the_total_decides_what_a_missing_table_means(tmp_path: Path) -> None:
    """支出の表が無い団体。支出総額が0円のときだけ、17の項目も0円になる。"""
    talk = {SUMMARY: Reading(Mark.LIVE, IN)}
    save(tmp_path, talk, talk)
    figures, problems = build([SUMMARY], tmp_path)
    assert {f.value for f in figures if f.form is Form.EXPENSE} == {State.NO_PAGE}
    assert problems
    figures, problems = build([SUMMARY], tmp_path, reviews=[review(SUMMARY, "支出総額", IN[3], 0)])
    expense = [f for f in figures if f.form is Form.EXPENSE]
    assert {f.value for f in expense} == {0}
    # 借りた数字は、総括表を見ただけでは「人が見た」にならない
    assert {f.status for f in expense} == {Status.UNCONFIRMED}
    assert problems == []


def test_a_fixed_business_total_is_compared_with_the_rows(tmp_path: Path) -> None:
    talk = {**LIVE, BUSINESS: Reading(Mark.LIVE, SALES)}
    save(tmp_path, talk, talk)
    figures, _ = build(list(talk), tmp_path, reviews=[review(BUSINESS, BUSINESS_TOTAL, 75, 76)])
    found = next(f for f in figures if f.form is Form.BUSINESS)
    assert (found.value, found.status, found.checked) == (76, Status.FIXED, Checked.MISMATCH)


def test_deleting_the_record_brings_the_reading_back(tmp_path: Path) -> None:
    plain, _ = made(tmp_path)
    made(tmp_path, review(SUMMARY, DUES, 50, 51))
    assert made(tmp_path)[0] == plain


@pytest.mark.parametrize(
    "other",
    [
        {"sha256": "old"},
        {"page": 9},
        {"pdf": "R7/みほん党/ほか.pdf"},
        {"org": "ほか党", "pdf": "R7/ほか党/報告書.pdf"},
        {"basis": Basis.BORROWED, "value": 50},
    ],
)
def test_a_record_of_another_page_is_not_used_but_told(
    tmp_path: Path, other: dict[str, object]
) -> None:
    plain, _ = made(tmp_path)
    found, problems = made(tmp_path, replace(review(SUMMARY, DUES, 50, 51), **other))  # type: ignore[arg-type]
    assert found == plain
    assert len(problems) == 1
    assert "使っていない" in problems[0]


def test_when_the_reading_changes_later(tmp_path: Path) -> None:
    key = Form.SUMMARY, DUES
    found, problems = made(tmp_path, review(SUMMARY, DUES, 49, 49))
    assert (found[key].value, found[key].status) == (50, Status.UNCONFIRMED)
    assert "未確認に戻した" in problems[0]
    found, problems = made(tmp_path, review(SUMMARY, DUES, 49, 48))
    assert (found[key].value, found[key].status) == (48, Status.FIXED)
    assert "読みが変わった" in problems[0]
    # 新しい読みが、人の値と同じになった
    found, problems = made(tmp_path, review(SUMMARY, DUES, 49, 50))
    assert (found[key].value, found[key].status, problems) == (50, Status.CONFIRMED, [])


def test_a_borrowed_number_is_confirmed_only_by_its_own_record(tmp_path: Path) -> None:
    page = replace(review(BUSINESS, BUSINESS_TOTAL, 0, 0), page=SUMMARY.page)
    assert made(tmp_path, page)[0][Form.BUSINESS, BUSINESS_TOTAL].status is Status.UNCONFIRMED
    found, problems = made(tmp_path, replace(page, basis=Basis.BORROWED))
    assert found[Form.BUSINESS, BUSINESS_TOTAL].status is Status.CONFIRMED
    assert problems == []
    with pytest.raises(FigureError, match="直せない"):
        replace(page, basis=Basis.BORROWED, value=1)


@pytest.mark.parametrize("value", [-1, State.UNREADABLE, State.TO_CHECK, State.NO_PAGE])
def test_only_what_the_report_can_say_is_recorded(value: Value) -> None:
    with pytest.raises(FigureError):
        review(SUMMARY, DUES, 50, value)


def test_grants_and_unknown_items_are_not_recorded() -> None:
    with pytest.raises(FigureError):
        review(replace(SUMMARY, form=Form.INCOME), GRANT, 1, 1)
    income = replace(SUMMARY, form=Form.INCOME)
    with pytest.raises(FigureError, match="読んだ政党交付金"):
        review(income, GRANT, 0, 0)  # 0円でも、読んだページなら入れない
    unlisted = Review("R7", "みほん党", Form.INCOME, GRANT, 0, 0, Basis.BORROWED, PDF, 2, "")
    assert unlisted.value == 0
    for value in (5, State.BLANK):
        with pytest.raises(FigureError, match="読んだ政党交付金"):
            replace(unlisted, seen=value, value=value)
    assert replace(unlisted, unsure="0123456789ab 0123456789ab").unsure
    for words in ("山田", "0123456789ab ", "0123456789AB"):
        with pytest.raises(FigureError, match="目印の形"):
            replace(unlisted, unsure=words)
    with pytest.raises(FigureError, match="目印の形"):
        replace(review(SUMMARY, DUES, 50, 50), unsure="0123456789ab")
    with pytest.raises(FigureError):
        review(SUMMARY, "メモ", 1, 1)


def test_a_table_before_the_last_column_can_be_read(tmp_path: Path) -> None:
    path = tmp_path / "reviews.tsv"
    save_reviews([review(SUMMARY, DUES, 50, 50)], path)
    lines = [line.rsplit("\t", 1)[0] for line in path.read_text("utf-8").splitlines()]
    path.write_text("\n".join(lines) + "\n", "utf-8")
    assert "unsure" not in lines[0]
    assert list(load_reviews(path).values()) == [review(SUMMARY, DUES, 50, 50)]


def test_a_broken_table_stops(tmp_path: Path) -> None:
    path = tmp_path / "reviews.tsv"
    save_reviews([review(SUMMARY, DUES, 50, State.BLANK)], path)
    assert list(load_reviews(path).values()) == [review(SUMMARY, DUES, 50, State.BLANK)]
    good = path.read_text("utf-8")
    head, row = good.splitlines()
    for bad in (
        f"{head}\n{row}\n{row}\n",  # 同じ項目が2行
        f"{head}\tmemo\n{row}\tx\n",
        f"{head}\n{row}\tx\n",
        good.replace("空欄", "たぶん"),
        good.replace("読んだページ", "見たページ"),
        good.replace(DUES, "たぶん"),
        good.replace("みほん党/", "たぶん/"),
        good.replace(f"{PDF}\t2", f"{PDF}\tたぶん"),
        "",
    ):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(FigureError) as error:
            load_reviews(path)
        assert "たぶん" not in str(error.value)


def test_a_blank_line_is_told_by_its_own_number(tmp_path: Path) -> None:
    """空の行を飛ばして数えると、知らせる行の番号がずれ、違う行を直させてしまう。"""
    path = tmp_path / "table.tsv"
    save_reviews([review(SUMMARY, DUES, 50, State.BLANK)], path)
    head, row = path.read_text("utf-8").splitlines()
    path.write_text(f"{head}\n\n{row}\n", encoding="utf-8")
    with pytest.raises(FigureError, match="の 2 行目が空"):
        load_reviews(path)
    path.write_text(f"{head}\n{row}\n\n", encoding="utf-8")  # 終わりの空の行は、番号に関わらない
    assert len(load_reviews(path)) == 1

    save_reads([PageRead("a.pdf", page, Reader.SOFT, (), "", "x") for page in (1, 2)], path)
    head, first, second = path.read_text("utf-8").splitlines()
    path.write_text(f"{head}\n{first}\n\n{second}\n", encoding="utf-8")
    with pytest.raises(FigureError, match="の 3 行目が空"):
        load_reads(path)


def test_marks_that_disappear_are_told(tmp_path: Path) -> None:
    old = list(made(tmp_path, review(SUMMARY, DUES, 50, 50))[0].values())
    seen = next(f for f in old if f.item == DUES)
    assert readings.lost_marks(old, old) == []
    others = [f for f in old if f is not seen]
    assert "無くなった" in readings.lost_marks(others, old)[0]
    back = replace(seen, status=Status.UNCONFIRMED)
    assert "未確認に戻った" in readings.lost_marks([*others, back], old)[0]
    moved = replace(seen, page=5)
    assert "変わった" in readings.lost_marks([*others, moved], old)[0]


# 順番待ち

ADD = """
import sys, time
from pathlib import Path
from seiji_shikin.fetch import one_writer
path = Path(sys.argv[1])
for _ in range(20):
    with one_writer(path.parent):
        n = int(path.read_text())
        time.sleep(0.002)
        path.write_text(str(n + 1))
"""


def test_two_programs_never_lose_each_other_s_work(tmp_path: Path) -> None:
    path = tmp_path / "n"
    path.write_text("0")
    running = [subprocess.Popen([sys.executable, "-c", ADD, str(path)]) for _ in range(3)]
    assert [p.wait(60) for p in running] == [0, 0, 0]
    assert path.read_text() == "60"


def test_a_busy_writer_is_told_and_nothing_is_written(tmp_path: Path) -> None:
    with (
        one_writer(tmp_path),
        pytest.raises(FetchError, match="何も書いていない"),
        one_writer(tmp_path, wait=0.1),
    ):
        pass
    with one_writer(tmp_path, wait=0):  # 終われば、また使える
        pass


def in_sample(folder: Path, module: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", f"seiji_shikin.{module}", *args],
        cwd=folder,
        capture_output=True,
        text=True,
        input="",
        check=False,
    )


def group(folder: Path, year: str) -> dict[str, Any]:
    screen: Any = json.loads((folder / SCREEN_FILE).read_text("utf-8"))
    found: dict[str, Any] = next(
        g for g in screen["groups"] if (g["year"], g["org"]) == (year, "みほん党")
    )
    return found


def result(found: dict[str, Any], name: str) -> str:
    return next(str(c["result"]) for c in found["checks"] if c["name"] == name)


def test_a_fixed_value_reaches_the_screen_and_comes_back(sample: Path) -> None:
    """記録を置いて build と screen を動かすと、引き算と繰越しの検算まで変わる。消すと戻る。"""
    data = [sample / FIGURES_FILE, sample / SCREEN_FILE]
    before = [p.read_bytes() for p in data]
    old = group(sample, "R7")
    figures = {(f.year, f.org, f.item): f for f in load_figures(sample / FIGURES_FILE)}
    income = figures["R7", "みほん党", "本年の収入額"]
    carried = figures["R7", "みほん党", "前年からの繰越額"]
    save_reviews(
        [
            Review(*f.key, f.value, f.value + 1, Basis.PAGE, f.pdf, f.page, f.sha256)
            for f in (income, carried)
            if isinstance(f.value, int)
        ],
        sample / REVIEWS_FILE,
    )
    after = []
    for _ in range(2):
        assert in_sample(sample, "readings", "build").returncode == 0
        assert in_sample(sample, "screen").returncode == 0
        after.append([p.read_bytes() for p in data])
    assert after[0] == after[1] != before
    new = group(sample, "R7")
    assert (new["income"]["status"], new["income"]["method"]) == ("直した", Method.PERSON)
    assert new["rest"]["value"] == old["rest"]["value"] + 1
    assert result(old, "前の年からの繰越し") == "合う"
    assert result(new, "前の年からの繰越し") == "合わない"
    save_reviews([], sample / REVIEWS_FILE)
    told = in_sample(sample, "readings", "build").stdout
    assert told.count("未確認に戻った") == 2
    assert in_sample(sample, "screen").returncode == 0
    assert [p.read_bytes() for p in data] == before


@pytest.mark.parametrize("statuses", [("直した",), ("直した", "確認済み")])
def test_fixed_numbers_count_as_seen_in_the_subtraction(
    sample: Path, monkeypatch: pytest.MonkeyPatch, statuses: tuple[str, ...]
) -> None:
    monkeypatch.chdir(sample)
    seen = [
        replace(f, status=Status(statuses[i % len(statuses)])) for i, f in enumerate(load_figures())
    ]
    groups: Any = make_from_files(seen)["groups"]
    assert {g["rest"]["status"] for g in groups} == {"確認済み"}
    seen[0] = replace(seen[0], status=Status.UNCONFIRMED)
    figure = next(f for f in seen if f.item == "本年の収入額")
    seen[seen.index(figure)] = replace(figure, status=Status.UNCONFIRMED)
    groups = make_from_files(seen)["groups"]
    assert "未確認" in {g["rest"]["status"] for g in groups}


def test_nothing_changes_when_the_numbers_cannot_be_made(sample: Path) -> None:
    data = [sample / FIGURES_FILE, sample / SCREEN_FILE]
    before = [p.read_bytes() for p in data]
    grants = sample / "data/grants.tsv"
    grants.write_text(grants.read_text("utf-8").replace("300000000", "300000001"), encoding="utf-8")
    assert in_sample(sample, "readings", "build").returncode == 1
    assert in_sample(sample, "screen").returncode == 1
    assert [p.read_bytes() for p in data] == before


@pytest.mark.parametrize(
    "command",
    [
        ["readings", "add", "talk1"],
        ["readings", "soft"],
        ["readings", "build"],
        ["grants", "add", "person"],
        ["grants", "soft"],
        ["grants", "fetch"],
        ["screen"],
    ],
)
def test_every_writing_command_waits_for_its_turn(
    command: list[str], sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """どの命令も、鍵が取れなければ書かずに止まる。長い読み取りの間は、鍵を持たない。"""
    module = importlib.import_module(f"seiji_shikin.{command[0]}")
    before = {p: p.read_bytes() for p in sample.rglob("*.*") if p.is_file()}
    monkeypatch.chdir(sample)
    monkeypatch.setattr(sys, "argv", command)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    free = []

    def slow(*_: object) -> list[object]:
        with one_writer(LOCAL, wait=0):
            free.append(True)
        return []

    def busy(_: Path) -> None:
        raise FetchError("ほかの命令が書いている")

    if command[1:] in (["soft"], ["fetch"]):
        name = "fetch_grants" if command[1] == "fetch" else "read_soft"
        monkeypatch.setattr(module, name, slow)
    monkeypatch.setattr(module, "one_writer", busy)
    assert module.main() == 1
    assert free == ([True] if command[1:] in (["soft"], ["fetch"]) else [])
    assert {p: p.read_bytes() for p in before} == before
