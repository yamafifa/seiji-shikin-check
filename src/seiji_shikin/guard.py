"""git に入れてはいけないものが入っていないかを調べる検査。

調べるのは git のインデックス（次のコミットに入る中身）と、まだ git add していない中身。
インデックスの中身を読むので、ステージしたあとで書き換えても見落とさない。

見つけられないもの：ふつうの文章や表に書かれた、個人の名前・住所。過去のコミットの中身。
「data:」の付かない base64（文字に置きかえた形）の TIFF・WebP・GIF。
"""

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

LOCAL_DIR = "local"

FORBIDDEN_SUFFIXES = {
    ".pdf": "PDF",
    ".png": "画像",
    ".jpg": "画像",
    ".jpeg": "画像",
    ".tif": "画像",
    ".tiff": "画像",
    ".gif": "画像",
    ".bmp": "画像",
    ".webp": "画像",
    ".jp2": "画像",
    ".onnx": "モデル",
}

MAGIC_NUMBERS = [
    (b"\x89PNG\r\n\x1a\n", "画像"),
    (b"\xff\xd8\xff", "画像"),
    (b"II*\x00", "画像"),
    (b"MM\x00*", "画像"),
    (b"GIF8", "画像"),
    (b"\x00\x00\x00\x0cjP  ", "画像"),
    (b"PK\x03\x04", "圧縮ファイル（中身を調べられない）"),
    (b"\x1f\x8b", "圧縮ファイル（中身を調べられない）"),
    (b"7z\xbc\xaf\x27\x1c", "圧縮ファイル（中身を調べられない）"),
]

# この検査のコード自身が引っかからないよう、文字列を分けて書く
PRIVATE_PATHS = re.compile(
    "|".join(
        [
            "ai" + "-work",
            "マイ" + "ドライブ",
            r"[A-Za-z]:[\\/]+" + r"Users[\\/]",
            r"/mnt/[a-z]/" + r"Users/",
            r"[\\/]home" + r"[\\/]+[A-Za-z0-9_]",
        ]
    ),
    re.IGNORECASE,
)

# NDLOCR-Lite の生の出力（JSON と XML）の目印
OCR_JSON_KEYS = ('"bounding' + 'Box"', '"is' + 'Vertical"')
OCR_XML_TAG = "<OCR" + "DATASET"

# 文字に置きかえて埋め込んだ PDF と画像
EMBEDDED = re.compile(
    "JVBER" + "i0|iVBORw0" + "KGgo|/9j" + "/[2-7]|data:" + r"(image/|application/pdf)"
)


@dataclass(frozen=True)
class Problem:
    path: str
    reason: str


def check_file(path: str, content: bytes) -> list[str]:
    """1つのファイルの、入れてはいけない理由を返す。無ければ空。"""
    reasons: list[str] = []
    posix = PurePosixPath(path)
    if posix.parts[0] == LOCAL_DIR:
        reasons.append(f"{LOCAL_DIR}/ の中は手元だけに置く")
    if kind := FORBIDDEN_SUFFIXES.get(posix.suffix.lower()):
        reasons.append(f"{kind}の拡張子")
    # PDF は、先頭に少しごみがあっても開けるので、始めの 1024 バイトを見る
    if b"%PDF-" in content[:1024]:
        reasons.append("中身が PDF")
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        reasons.append("中身が画像")
    if content[257:262] == b"ustar":
        reasons.append("中身が圧縮ファイル（中身を調べられない）")
    reasons.extend(f"中身が{kind}" for magic, kind in MAGIC_NUMBERS if content.startswith(magic))

    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        # 知らない形の画像や圧縮ファイル、ほかの文字コードの文章は、中身を調べられない
        reasons.append("UTF-8 の文章ではない（中身を調べられない）")
        text = content.decode("utf-8", errors="replace")
    if "\0" in text:
        reasons.append("文章ではない（中身を調べられない）")
    if EMBEDDED.search(text):
        reasons.append("PDF か画像が埋め込まれている")
    if all(key in text for key in OCR_JSON_KEYS) or OCR_XML_TAG in text:
        reasons.append("OCR の生の出力")
    if PRIVATE_PATHS.search(text) or PRIVATE_PATHS.search(path):
        reasons.append("手元の PC の場所（パス）が書かれている")
    return reasons


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def check_index(repo: Path) -> list[Problem]:
    """インデックスにあるファイルを全部調べる。"""
    problems: list[Problem] = []
    for entry in _git(repo, "ls-files", "--stage", "--full-name", "-z", ":/").split(b"\0"):
        if not entry:
            continue
        meta, raw_path = entry.split(b"\t", 1)
        mode, object_id, _stage = meta.decode().split()
        path = raw_path.decode("utf-8", errors="replace")
        if mode == "160000":
            problems.append(Problem(path, "別のリポジトリ（中身を調べられない）"))
            continue
        content = _git(repo, "cat-file", "blob", object_id)
        problems.extend(Problem(path, reason) for reason in check_file(path, content))
    return problems


def check_not_added(repo: Path) -> list[Problem]:
    """まだ git add していない、新しいファイルと書き換えたファイルを調べる。

    .gitignore で除いたものは調べない。
    """
    root = Path(_git(repo, "rev-parse", "--show-toplevel").decode().rstrip("\n"))
    listed = _git(root, "ls-files", "--others", "--modified", "--exclude-standard", "-z")
    deleted = _git(root, "ls-files", "--deleted", "-z")
    names = sorted(set(listed.split(b"\0")) - set(deleted.split(b"\0")))
    problems: list[Problem] = []
    for name in filter(None, names):
        path = name.decode("utf-8", errors="replace")
        file = root / os.fsdecode(name)
        if file.is_symlink() or not file.is_file():
            problems.append(Problem(path, "ふつうのファイルではない（中身を調べられない）"))
            continue
        problems.extend(Problem(path, reason) for reason in check_file(path, file.read_bytes()))
    return problems


def main() -> int:
    problems = [*check_index(Path.cwd()), *check_not_added(Path.cwd())]
    for problem in problems:
        print(f"NG {problem.path}: {problem.reason}", file=sys.stderr)
    if problems:
        return 1
    print("OK: 入れてはいけないファイルはありません（文章の中の名前・住所は調べていません）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
