"""Stage only approved desktop files for local builds and distribution."""
from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from memocha_python import require_python_314
from publication_scan import read_regular, reject
from security_check import check_repository, inspect_source, inspect_zip, run_check

SOURCE_FILES = (
    ".gitattributes",
    ".githooks/pre-commit",
    "build_windows.py",
    "design_theme.json",
    "memocha.ico",
    "memocha.manifest",
    "memocha.py",
    "memocha_bridge.py",
    "memocha_cloud.py",
    "memocha_dpi.py",
    "memocha_python.py",
    "memocha_rich_text.py",
    "memocha_sync.py",
    "memocha_ui.py",
    "publication_scan.py",
    "public_package.py",
    "requirements.txt",
    "scripts/memocha-python.ps1",
    "security_check.py",
    "start_memocha.py",
)


def public_sources(root: Path) -> dict[str, bytes]:
    sources = {}
    for name in SOURCE_FILES:
        data = read_regular(root, root / name)
        inspect_source(name, data)
        if name == ".githooks/pre-commit" and b"\r" in data:
            reject(name, "フックを LF に正規化してください")
        sources[name] = data
    return sources


def create_zip(root: Path, output: Path) -> None:
    sources = public_sources(root)
    if output.parent.resolve(strict=True) != output.parent:
        reject(output.name, "出力先のリンクまたはジャンクション")
    # 検査済みの ZIP だけを確定する。既存ファイルには上書きしない。
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".memocha-zip-") as work:
        candidate = Path(work).resolve() / "source.zip"
        with ZipFile(candidate, "x", compression=ZIP_DEFLATED) as archive:
            for name, data in sources.items():
                if name == ".githooks/pre-commit":
                    # ZIP から復元する環境でも、フックにシェル用の実行属性を付ける。
                    entry = ZipInfo(name)
                    entry.create_system = 3
                    entry.external_attr = 0o100755 << 16
                    archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
                else:
                    archive.writestr(name, data)
        inspect_zip(candidate, allow=SOURCE_FILES)
        os.link(candidate, output)
    print("PASS 公開用ソース ZIP")


def main() -> int:
    require_python_314()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New desktop source ZIP path")
    options = parser.parse_args()
    root = Path(__file__).resolve().parent
    # 配布 ZIP に展開して使うときは Git インデックスがないため、許可リストを検査する。
    if (root / ".git").exists() and not run_check("ZIP 生成前", lambda: check_repository(root)):
        return 1
    return int(not run_check("ZIP 生成・検査", lambda: create_zip(root, options.output.absolute())))


if __name__ == "__main__":
    raise SystemExit(main())
