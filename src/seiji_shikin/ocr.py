"""NDLOCR-Lite（国立国会図書館の無料の文字読み取りソフト）で、画像の文字と位置を読む。

部品の版がこのアプリとぶつかるので、uv が作る別の場所で動かす。
生の出力には、個人の名前などが入りうる。一時フォルダに書かせ、読んだらすぐ消す。
"""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

VERSION = "2.0.0"
# 部品の部品まで同じ版になるよう、この日より後に出たものは使わない
_EXCLUDE_NEWER = "2026-12-24T00:00:00Z"
_COMMAND = [
    "uv",
    "tool",
    "run",
    "--python",
    "3.13",
    "--exclude-newer",
    _EXCLUDE_NEWER,
    "--from",
    f"ndlocr-lite=={VERSION}",
    "ndlocr-lite",
]
_TIMEOUT_SECONDS = 1800
_PREFIX = "seiji-ocr-"

_gate = threading.Lock()
_running: set[int] = set()  # 動いている読み取りの番号
_closed = False


class OcrError(Exception):
    """読み取りソフトが失敗した。読み取った文字は、このエラーに入れない。"""


@dataclass(frozen=True)
class Token:
    """ひとまとまりの文字。位置は、画像の幅・高さを1とした値。"""

    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def x(self) -> float:
        return (self.left + self.right) / 2

    @property
    def y(self) -> float:
        return (self.top + self.bottom) / 2


def read_images(
    images: dict[str, Image.Image], command: list[str] | None = None, *, offline: bool = True
) -> dict[str, list[Token]]:
    """画像の名前ごとに、読み取った文字の一覧を返す。

    渡してよいのは、読むページと決まった画像（代表者の欄は塗る）、様式の番号・寄附者の区分・金額の
    所だけを切り出した画像。その他の収入の摘要は塗れないので、読んだ文字を呼んだ側ですぐに捨てる。
    画像と文字は一時フォルダに置き、読み終わりに消す。強制終了で残ったら、次に読むときに消す。
    """
    if not images:
        return {}
    sweep()
    with tempfile.TemporaryDirectory(prefix=f"{_PREFIX}{os.getpid()}-") as folder:
        source, output = Path(folder) / "in", Path(folder) / "out"
        source.mkdir()
        output.mkdir()
        for name, image in images.items():
            image.save(source / f"{name}.png")
        _run([*(command or _COMMAND), "--sourcedir", str(source), "--output", str(output)], offline)
        return {
            name: _tokens(output / f"{name}.json", name, image.size)
            for name, image in images.items()
        }


def stop_cleanly() -> None:
    """止める合図（SIGTERM と SIGHUP）が来たら、一時フォルダを消してから終わるようにする。"""
    # nohup のように、始めから無視する設定の合図は、そのままにする
    numbers = [n for n in (signal.SIGTERM, signal.SIGHUP) if signal.getsignal(n) != signal.SIG_IGN]

    def stop(number: int, _: object) -> None:
        # 片付けの途中に次の合図で止まらないようにする
        for other in (*numbers, signal.SIGINT):
            signal.signal(other, signal.SIG_IGN)
        sys.exit(128 + number)

    for number in numbers:
        signal.signal(number, stop)


def sweep() -> None:
    """強制終了で残った一時フォルダを消す。名前の番号のプログラムが動いているものは残す。"""
    for folder in Path(tempfile.gettempdir()).glob(f"{_PREFIX}*-*"):
        owner = folder.name.removeprefix(_PREFIX).partition("-")[0]
        if owner.isdecimal() and not _alive(int(owner)):
            shutil.rmtree(folder, ignore_errors=True)


def stop_running() -> None:
    """プログラムを終える前に、別の処理（スレッド）で動いている読み取りも止める。もう始めさせない。"""
    global _closed
    with _gate:
        _closed = True
        for pid in _running:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(pid, signal.SIGKILL)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):
        return True
    return True


def _run(command: list[str], offline: bool) -> None:
    environment = {**os.environ, **({"UV_OFFLINE": "1"} if offline else {})}
    try:
        with _gate:
            if _closed:
                raise OcrError("プログラムを終えるところなので、読み取りを始めない")
            # uv が起こす本体もまとめて止められるよう、新しいグループで動かす
            process = subprocess.Popen(
                [*command, "--json-only"],
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            _running.add(process.pid)
    except OSError as error:
        raise OcrError(f"読み取りソフトを動かせない（{type(error).__name__}）") from None
    try:
        code = process.wait(_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise OcrError("読み取りソフトが時間内に終わらない") from None
    finally:
        if process.returncode != 0:
            # uv だけが先に終わって、本体が残っていることもある
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        with _gate:
            _running.discard(process.pid)
    if code != 0:
        raise OcrError(
            f"読み取りソフトが失敗した（終了コード {code}）。"
            "初めて使うときは python -m seiji_shikin.ocr を動かす"
        )


def _tokens(path: Path, name: str, size: tuple[int, int]) -> list[Token]:
    width, height = size
    try:
        data: dict[str, Any] = json.loads(path.read_text("utf-8"))
        tokens = []
        for line in data["contents"][0]:
            xs = [float(x) / width for x, _ in line["boundingBox"]]
            ys = [float(y) / height for _, y in line["boundingBox"]]
            tokens.append(Token(str(line["text"]), min(xs), min(ys), max(xs), max(ys)))
        return tokens
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        # 元のエラーには読み取った文字が入りうるので、種類だけを伝える
        raise OcrError(f"{name} の読み取り結果が開けない（{type(error).__name__}）") from None


def main() -> int:
    """初めて使うときの準備。ソフトとモデル（約157MB）を取り、白い画像で動くか確かめる。"""
    stop_cleanly()
    try:
        read_images({"blank": Image.new("L", (400, 300), 255)}, offline=False)
    except OcrError as error:
        print(f"NG {error}", file=sys.stderr)
        return 1
    print(f"OK: NDLOCR-Lite {VERSION} を使えます。モデルが手元にあるあいだは通信しません")
    return 0


if __name__ == "__main__":
    sys.exit(main())
