"""ソース実行・配布ツールに必要な Python バージョンを確認する。"""

import sys


def require_python_314() -> None:
    # このアプリの Tcl/Tk と配布ビルドを検証した Python 系列。更新時は開発・CI・フックを揃える。
    if sys.version_info[:3] != (3, 14, 5):
        raise SystemExit("FAIL Python 3.14.5 が必要です。scripts/memocha-python.ps1 を使って起動してください。")
