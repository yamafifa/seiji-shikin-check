"""作り物の置き場。"""

import json
from pathlib import Path

import pytest

from seiji_shikin.confirm import Work
from seiji_shikin.figures import FIGURES_FILE, GRANT, Checked, Method, State, load_figures
from seiji_shikin.grants import income_pages
from seiji_shikin.sample import MARKER, SampleError, make_sample
from seiji_shikin.screen import SCREEN_FILE


def test_the_sample_has_every_kind_of_number(sample: Path) -> None:
    figures = load_figures(sample / FIGURES_FILE)
    assert (len({f.org for f in figures}), len({f.year for f in figures})) == (3, 2)
    values = {f.value for f in figures}
    assert {State.BLANK, State.STATED_UNKNOWN, 0} <= values
    assert {f.checked for f in figures} == set(Checked)
    assert any(f.borrowed for f in figures)
    assert any(f.more for f in figures)  # またがる交付金
    assert (sample / MARKER).exists()
    screen = json.loads((sample / SCREEN_FILE).read_text("utf-8"))
    assert len(screen["groups"]) == 5


def test_the_sample_has_every_kind_of_grant(sample: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(sample)
    found = {(f.year, f.org): f for f in load_figures() if f.item == GRANT}
    grants = {(s.year, s.org): s for s in Work().now().sheets if s.grant}
    entered = grants["R6", "かり党"].grant  # 人が合計を入れた。取り消すと「要確認」になる
    assert entered
    assert found["R6", "かり党"].method is Method.PERSON
    assert entered.read.value is State.TO_CHECK
    assert [p.page for p in grants["R6", "みほん党"].others] == [3]  # 形の分からないページ
    assert found["R6", "みほん党"].checked is Checked.MATCH
    assert found["R6", "ためし党"].method is Method.NOT_LISTED
    assert [p.page for p in income_pages() if (p.year, p.org) == ("R6", "ためし党")] == [3]


def test_report_links_go_nowhere(sample: Path) -> None:
    manifest = json.loads((sample / "data/manifest.json").read_text("utf-8"))
    assert all(x["url"].startswith("https://mihon.invalid/") for x in manifest.values())


def test_only_an_empty_folder_outside_a_repository_is_used(tmp_path: Path) -> None:
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "a.txt").write_text("a")
    with pytest.raises(SampleError, match="空の"):
        make_sample(tmp_path / "full")
    with pytest.raises(SampleError, match="空の"):
        make_sample(tmp_path / "full" / "a.txt")
    (tmp_path / "repository" / ".git").mkdir(parents=True)
    with pytest.raises(SampleError, match="リポジトリ"):
        make_sample(tmp_path / "repository" / "in" / "it")
    assert not (tmp_path / "repository" / "in").exists()
