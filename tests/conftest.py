"""どの試しからも使う、作り物の置き場。"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def _made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("mihon") / "a"
    command = [sys.executable, "-m", "seiji_shikin.sample", str(folder)]
    subprocess.run(command, check=True, capture_output=True)
    return folder


@pytest.fixture
def sample(_made: Path, tmp_path: Path) -> Path:
    """作り物の報告書とデータ一式の写し。試しごとに新しい。"""
    return Path(shutil.copytree(_made, tmp_path / "sample"))
