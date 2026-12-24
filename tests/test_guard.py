import subprocess
from pathlib import Path

import pytest

from seiji_shikin.guard import check_file, check_index, check_not_added, main

# このファイル自身が検査に引っかからないよう、分けて書く
PDF = b"%PD" + b"F-1.4\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def add(repo: Path, name: str, content: bytes) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    # .gitignore をすり抜けて入れた場合も見つけたいので -f
    subprocess.run(["git", "-C", str(repo), "add", "-f", name], check=True)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("report.pdf", b"x"),
        ("REPORT.PDF", b"x"),
        ("report.txt", PDF),
        ("report.dat", b"\r\n\xef\xbb\xbf" + PDF),
        ("page.png", b"x"),
        ("page.txt", b"\x89PNG\r\n\x1a\n"),
        ("page", b"\xff\xd8\xff\xe0"),
        ("page.bin", b"II*\x00"),
        ("page.bin", b"RIFF\x00\x00\x00\x00WEBPVP8 "),
        ("model.onnx", b"x"),
        ("pages.dat", b"PK\x03\x04"),
        ("local/memo.txt", b"x"),
        ("ocr.json", b'[{"bounding' + b'Box": [], "is' + b'Vertical": "true"}]'),
        ("ocr.xml", b"<OCR" + b"DATASET></OCR" + b"DATASET>"),
        ("a.md", b"ai" + b"-work/memo"),
        ("a.md", "マイ".encode() + "ドライブ".encode()),
        ("a.md", b"C:\\" + b"Users\\someone"),
        ("a.md", b"/mnt/c/" + b"Users/someone"),
        ("a.md", b"/home" + b"/someone/x"),
        ("a.md", b"AI" + b"-WORK"),
        ("a.md", b"c:\\" + b"users\\someone"),
        ("a.md", b"\\home" + b"\\someone"),
        ("a.md", b"\\\\home" + b"\\\\someone"),
        ("a.txt", "住所".encode("cp932")),
        ("a.txt", "abc".encode("utf-16-le")),
        ("a.dat", b"BM\x9a\xff"),
        ("a.html", b"data:" + b"image/png;base64,AAAA"),
        ("a.json", b"JVBER" + b"i0xLjQK"),
        ("a.ipynb", b'"iVBORw0' + b'KGgoAAAA"'),
        ("a.txt", b"/9j" + b"/4AAQ"),
        ("a.txt", b"/9j" + b"/2wBD"),
        ("a.txt", b"/9j" + b"/7gAO"),
        ("a.dat", b"GIF89a"),
        ("a.dat", b"\x00\x00\x00\x0cjP  \r\n"),
        ("a.dat", b"\x1f\x8b\x08"),
        ("a.dat", b"7z\xbc\xaf\x27\x1c"),
        ("a.dat", b"x" * 257 + b"ustar"),
    ],
)
def test_forbidden_file_is_reported(repo: Path, name: str, content: bytes) -> None:
    add(repo, name, content)
    assert [p.path for p in check_index(repo)][:1] == [name]


def test_ordinary_files_pass(repo: Path) -> None:
    add(repo, "README.md", "要確認の一覧。PDF は手元に置く".encode())
    add(repo, "日本語 の名前.json", b'{"amount": 1}')
    add(repo, "empty.txt", b"")
    assert check_index(repo) == []


def test_other_repository_is_reported(repo: Path) -> None:
    entry = f"160000,{'1' * 40},sub"
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "--add", "--cacheinfo", entry], check=True
    )
    assert [p.path for p in check_index(repo)] == ["sub"]


def test_files_not_added_yet_are_checked(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "new 日本.txt").write_bytes(PDF)
    (repo / ".gitignore").write_text("/local/\n")
    (repo / "local").mkdir()
    (repo / "local/a.pdf").write_bytes(PDF)
    assert [p.path for p in check_not_added(repo)] == ["new 日本.txt"]
    (repo / "link").symlink_to("/nowhere")
    assert "link" in [p.path for p in check_not_added(repo)]
    monkeypatch.chdir(repo)
    assert main() == 1


def test_reads_staged_content_not_the_working_file(repo: Path) -> None:
    add(repo, "a.txt", PDF)
    (repo / "a.txt").write_bytes(b"clean")
    assert [p.path for p in check_index(repo)] == ["a.txt"]


def test_checks_whole_repository_from_a_subfolder(repo: Path) -> None:
    add(repo, "a.txt", PDF)
    add(repo, "sub/b.txt", b"ok")
    assert [p.path for p in check_index(repo / "sub")] == ["a.txt"]


def test_exit_code(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    assert main() == 0
    add(repo, "a.txt", PDF)
    assert main() == 1


def test_local_is_only_the_top_folder() -> None:
    assert check_file("src/local/x.py", b"") == []


def test_changed_but_not_added_content_is_checked(repo: Path) -> None:
    add(repo, "a.txt", b"clean")
    add(repo, "gone.txt", b"clean")
    (repo / "a.txt").write_bytes(PDF)
    (repo / "gone.txt").unlink()
    assert [p.path for p in check_not_added(repo)] == ["a.txt"]
