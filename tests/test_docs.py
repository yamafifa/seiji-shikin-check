"""文書の検査。1つが長くなりすぎず、文書どうしのリンクが切れていないこと。"""

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).parent.parent
MOST = 4000  # 1つの文書の字数。超えたら、足すのではなく分ける

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_CODE = re.compile(r"`[^`\n]*`")  # 文中のコード。リンクの見本を、本物のリンクと取り違えない
_FENCE = re.compile(r"^ *```.*?^ *```$", re.MULTILINE | re.DOTALL)


def _anchors(text: str) -> set[str]:
    """GitHub が見出しに付ける目印。同じ見出しの2つ目からに付く番号は、扱わない。"""
    heads = re.findall(r"^#+ (.+)$", _FENCE.sub("", text), re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", head.lower()).replace(" ", "-") for head in heads}


def problems(root: Path) -> list[str]:
    """README.md と docs/ の、直すところ。無ければ空。"""
    home = root / "README.md"
    docs = [home, *sorted((root / "docs").rglob("*.md"))]
    found: list[str] = []
    linked: set[Path] = set()
    for path in docs:
        name, text = path.relative_to(root).as_posix(), path.read_text(encoding="utf-8")
        if len(text) > MOST:
            found.append(f"{name}：{len(text)}字（{MOST}字まで）")
        for link in _LINK.findall(_CODE.sub("", _FENCE.sub("", text))):
            if re.match(r"https?://", link):
                continue
            place, _, anchor = unquote(link).partition("#")
            target = (path.parent / place).resolve() if place else path
            if not target.is_file():
                found.append(f"{name}：{link} が無い")
            elif anchor and anchor not in _anchors(target.read_text(encoding="utf-8")):
                found.append(f"{name}：{link} の見出しが無い")
            elif path == home:
                linked.add(target)
    for path in docs[1:]:
        if path.resolve() not in linked:
            found.append(f"{path.relative_to(root).as_posix()}：README の一覧に無い")
    return found


def test_documents_are_short_and_links_work() -> None:
    assert len(list((ROOT / "docs").rglob("*.md"))) > 10  # 置き場が変わって0件になったら落ちる
    assert problems(ROOT) == []


def test_documents_named_in_the_code_exist() -> None:
    """画面や端末の案内が指す文書と、そのすぐあとの「見出し」があること。"""
    named = [
        found
        for path in sorted((ROOT / "src").rglob("*.py"))
        for found in re.findall(r"(docs/[\w/-]+\.md)(?: の「([^」]+)」)?", path.read_text("utf-8"))
    ]
    assert len(named) >= 3
    for name, head in named:
        assert (ROOT / name).is_file(), name
        assert not head or head in _anchors((ROOT / name).read_text(encoding="utf-8")), head


def _write(root: Path, readme: str, page: str) -> None:
    (root / "docs" / "sub").mkdir(parents=True)
    (root / "README.md").write_text(readme, encoding="utf-8")
    (root / "docs" / "sub" / "a.md").write_text(page, encoding="utf-8")


GOOD = "# 見本\n\n## 「要確認」の 見方\n\n[a](docs/sub/a.md)\n"


def test_good_documents_pass(tmp_path: Path) -> None:
    page = "[`始め`](../../README.md#要確認の-見方)・[外](https://example.com/x)・`[例](無い.md)`\n"
    _write(tmp_path, GOOD, page + "あ" * (MOST - len(page)))
    assert problems(tmp_path) == []


@pytest.mark.parametrize(
    ("readme", "page", "why"),
    [
        (GOOD, "あ" * (MOST + 1), "字"),
        (GOOD + "あ" * MOST, "", "字"),
        (GOOD, "[b](b.md)", "b.md が無い"),
        (GOOD, "`例` [`b`](b.md)", "b.md が無い"),
        (GOOD, "[b](README.md)", "README.md が無い"),
        (GOOD, "[b](../../README.md#無い見出し)", "見出しが無い"),
        (GOOD, "[b](#無い見出し)", "見出しが無い"),
        (GOOD, "```text\n# 例\n```\n[b](#例)", "見出しが無い"),
        ("# 見本\n", "", "README の一覧に無い"),
    ],
)
def test_bad_documents_are_told(tmp_path: Path, readme: str, page: str, why: str) -> None:
    _write(tmp_path, readme, page)
    [problem] = problems(tmp_path)
    assert why in problem
