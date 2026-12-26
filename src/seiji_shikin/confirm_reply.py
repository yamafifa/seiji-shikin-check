"""手元のサーバーの返事と断りの形。確認の画面の受け付け（confirm_server.py など）が使う。"""

from dataclasses import dataclass

from seiji_shikin.fetch import FetchError
from seiji_shikin.figures import FigureError

MOVED = (
    "この画面の数字は、一覧の中で形が変わったので、何もしていません。一覧から開き直してください。"
    "ボタンを2回押したときは、1回目で済んでいます"
)


class Refused(Exception):
    def __init__(self, code: int, text: str) -> None:
        super().__init__(text)
        self.code = code


@dataclass(frozen=True)
class Reply:
    code: int
    body: bytes = b""
    kind: str = "text/html; charset=utf-8"
    location: str = ""


def tell(error: Exception) -> str:
    """画面に出してよい文。自分で書いた文のほかは、ファイルの道や中身が入りうるので、種類だけ。"""
    if isinstance(error, FetchError | FigureError):
        return str(error)
    return f"ファイルを読み書きできないか、中身が決まった形ではありません（{type(error).__name__}）"
