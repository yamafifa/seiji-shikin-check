"""作り物の置き場。"""

import json
from pathlib import Path

import pytest

from seiji_shikin.figures import FIGURES_FILE, Checked, State, load_figures
from seiji_shikin.sample import MARKER, SampleError, make_sample
from seiji_shikin.screen import SCREEN_FILE


def test_the_sample_has_every_kind_of_number(sample: Path) -> None:
    figures = load_figures(sample / FIGURES_FILE)
    assert len({f.org for f in figures}) == len({f.year for f in figures}) == 2
    values = {f.value for f in figures}
    assert {State.BLANK, State.STATED_UNKNOWN, 0} <= values
    assert {f.checked for f in figures} == set(Checked)
    assert any(f.borrowed for f in figures)
    assert any(f.more for f in figures)  # またがる交付金
    assert (sample / MARKER).exists()
    screen = json.loads((sample / SCREEN_FILE).read_text("utf-8"))
    assert len(screen["groups"]) == 4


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
