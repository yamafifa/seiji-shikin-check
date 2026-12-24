"""読み取りソフトの代わりに、小さな偽のプログラムを動かす。"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

from seiji_shikin import ocr
from seiji_shikin.ocr import OcrError, Token, read_images

SECRET = "ひみつの名前"
WHITE = Image.new("L", (200, 100), 255)
LINE = {"boundingBox": [[20, 10], [20, 30], [120, 10], [120, 30]], "text": SECRET}


def fake(tmp_path: Path, body: str) -> list[str]:
    script = tmp_path / "fake.py"
    script.write_text(
        "import json, os, sys\nfrom pathlib import Path\n"
        "source = Path(sys.argv[sys.argv.index('--sourcedir') + 1])\n"
        "output = Path(sys.argv[sys.argv.index('--output') + 1])\n"
        f"Path({str(tmp_path / 'seen.json')!r}).write_text(json.dumps("
        "[str(source.parent), sys.argv, os.environ.get('UV_OFFLINE')]))\n" + body,
        "utf-8",
    )
    return [sys.executable, str(script)]


def seen(tmp_path: Path) -> tuple[Path, list[str], str | None]:
    folder, arguments, offline = json.loads((tmp_path / "seen.json").read_text("utf-8"))
    return Path(folder), arguments, offline


def write(content: str) -> str:
    return (
        "for image in source.iterdir():\n"
        f"    (output / (image.stem + '.json')).write_text({content!r}, 'utf-8')\n"
    )


def test_returns_tokens_and_deletes_everything(tmp_path: Path) -> None:
    command = fake(tmp_path, write(json.dumps({"contents": [[LINE]]})))
    result = read_images({"a": WHITE, "b": WHITE}, command)
    assert result["a"] == [Token(SECRET, 0.1, 0.1, 0.6, 0.3)]
    assert set(result) == {"a", "b"}
    folder, arguments, offline = seen(tmp_path)
    assert not folder.exists()
    assert "--json-only" in arguments
    assert offline == "1"


@pytest.mark.parametrize(
    "body",
    [
        f"print({SECRET!r}); print({SECRET!r}, file=sys.stderr); sys.exit(3)",
        write(SECRET),
        write(json.dumps({"contents": [[{"text": SECRET}]]})),
        write(json.dumps({"contents": []})),
        "",
    ],
    ids=["exit", "not-json", "no-box", "no-page", "no-file"],
)
def test_failure_deletes_everything_and_hides_the_text(
    tmp_path: Path, body: str, capfd: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(OcrError) as caught:
        read_images({"a": WHITE}, fake(tmp_path, body))
    assert not seen(tmp_path)[0].exists()
    captured = capfd.readouterr()
    assert SECRET not in str(caught.value) + captured.out + captured.err
    # 元のエラーをたどって、読んだ文字が画面に出ることも無い
    assert caught.value.__suppress_context__ or caught.value.__context__ is None


def test_missing_program(tmp_path: Path) -> None:
    with pytest.raises(OcrError, match="動かせない"):
        read_images({"a": WHITE}, [str(tmp_path / "none")])


def test_no_images_does_not_start_the_program(tmp_path: Path) -> None:
    assert read_images({}, [str(tmp_path / "none")]) == {}


def test_timeout_stops_the_whole_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """uv のように、本体を別のプログラムとして起こすものも、まとめて止める。"""
    monkeypatch.setattr(ocr, "_TIMEOUT_SECONDS", 2)
    late = tmp_path / "late.txt"
    child = f"import time; time.sleep(4); open({str(late)!r}, 'w').close()"
    body = f"import subprocess; subprocess.run([sys.executable, '-c', {child!r}])"
    with pytest.raises(OcrError, match="時間内"):
        read_images({"a": WHITE}, fake(tmp_path, body))
    assert not seen(tmp_path)[0].exists()
    time.sleep(3)
    assert not late.exists()


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_stopping_deletes_everything(tmp_path: Path, number: signal.Signals) -> None:
    late = tmp_path / "late.txt"
    command = fake(tmp_path, f"import time; time.sleep(4); open({str(late)!r}, 'w').close()")
    program = (
        "from PIL import Image\nfrom seiji_shikin import ocr\nocr.stop_cleanly()\n"
        f"ocr.read_images({{'a': Image.new('L', (9, 9))}}, {command!r})\n"
    )
    process = subprocess.Popen([sys.executable, "-c", program])
    deadline = time.monotonic() + 20
    while not (tmp_path / "seen.json").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    folder = seen(tmp_path)[0]
    assert folder.exists()
    process.send_signal(number)
    assert process.wait(10) == 128 + number
    assert not folder.exists()
    time.sleep(4)
    assert not late.exists()


def test_leftovers_of_a_killed_run_are_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    names = [f"seiji-ocr-{ended.pid}-a", f"seiji-ocr-{os.getpid()}-a", "seiji-ocr-x-a", "other"]
    names.append(f"seiji-ocr-{10**12}-a")
    for name in names:
        (tmp_path / name).mkdir()
        (tmp_path / name / "raw.json").write_text(SECRET, "utf-8")
    command = fake(tmp_path, write(json.dumps({"contents": [[LINE]]})))
    read_images({"a": WHITE}, command)
    assert [(tmp_path / name).exists() for name in names] == [False, True, True, True, True]


SLOW = "import time; time.sleep(30)"


def start(tmp_path: Path, body: str, before: str = "") -> tuple[subprocess.Popen[bytes], Path]:
    """読み取りの途中まで進んだプログラムと、その一時フォルダ。"""
    program = (
        f"import signal\nfrom PIL import Image\nfrom seiji_shikin import ocr\n{before}\n"
        "ocr.stop_cleanly()\n"
        "ocr.read_images({str(i): Image.new('L', (9, 9)) for i in range(300)},"
        f" {fake(tmp_path, body)!r})\n"
    )
    process = subprocess.Popen([sys.executable, "-c", program], stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 20
    while not (tmp_path / "seen.json").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    return process, seen(tmp_path)[0]


def test_second_signal_does_not_stop_the_cleanup(tmp_path: Path) -> None:
    process, folder = start(tmp_path, SLOW)
    for _ in range(3):
        process.send_signal(signal.SIGHUP)
        time.sleep(0.001)
    process.wait(10)
    assert not folder.exists()


def test_interrupt_deletes_everything(tmp_path: Path) -> None:
    # 裏で動かしたテストでは、始めから SIGINT を無視する設定になっていることがある
    process, folder = start(
        tmp_path, SLOW, "signal.signal(signal.SIGINT, signal.default_int_handler)"
    )
    process.send_signal(signal.SIGINT)
    process.wait(10)
    assert not folder.exists()


def test_nohup_is_kept(tmp_path: Path) -> None:
    process, folder = start(tmp_path, SLOW, "signal.signal(signal.SIGHUP, signal.SIG_IGN)")
    process.send_signal(signal.SIGHUP)
    time.sleep(0.5)
    assert process.poll() is None
    process.terminate()
    process.wait(10)
    assert not folder.exists()


def test_child_left_by_a_failed_program_is_stopped(tmp_path: Path) -> None:
    late = tmp_path / "late.txt"
    child = f"import time; time.sleep(2); open({str(late)!r}, 'w').close()"
    body = f"import subprocess; subprocess.Popen([sys.executable, '-c', {child!r}]); sys.exit(3)"
    with pytest.raises(OcrError, match="終了コード 3"):
        read_images({"a": WHITE}, fake(tmp_path, body))
    time.sleep(2.5)
    assert not late.exists()
