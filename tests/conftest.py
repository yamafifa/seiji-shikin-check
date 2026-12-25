"""どの試しからも使う、作り物の置き場。"""

import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image

from fakes import Browser
from seiji_shikin import confirm
from seiji_shikin.confirm_server import Server

SMALL = Image.new("L", (30, 20), 0)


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


@pytest.fixture
def server(sample: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    monkeypatch.chdir(sample)
    # 事業収入の画像は読み取りソフトで名前を確かめるので、遅い。その道だけの試しは別にある
    monkeypatch.setattr(confirm, "render_amount_page", lambda *_: SMALL)
    with Server(0) as made:
        thread = threading.Thread(target=made.serve_forever, args=(0.01,))
        thread.start()
        yield made
        made.shutdown()
        thread.join()


@pytest.fixture
def browser(server: Server) -> Browser:
    return Browser(server.server_port)
