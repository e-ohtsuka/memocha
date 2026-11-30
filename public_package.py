"""Stage only approved desktop files for local builds and distribution."""
from __future__ import annotations

import argparse
import re
import stat
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

SOURCE_FILES = (
    "build_windows.py",
    "design_theme.json",
    "memocha.ico",
    "memocha.manifest",
    "memocha.py",
    "memocha_bridge.py",
    "memocha_cloud.py",
    "memocha_dpi.py",
    "memocha_rich_text.py",
    "memocha_sync.py",
    "memocha_ui.py",
    "public_package.py",
    "requirements.txt",
    "start_memocha.py",
)
CREDENTIAL_SIGNATURE = re.compile(
    rb"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"
    rb"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{20,}"
)


def public_sources(root: Path) -> dict[str, bytes]:
    sources = {}
    for name in SOURCE_FILES:
        source = root / name
        try:
            info = source.lstat()
        except FileNotFoundError as exc:
            raise ValueError(f"Missing public source: {name}") from exc
        # 許可された名前でも、リンクから作業領域外のファイルを読み込まない。
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or source.resolve() != source):
            raise ValueError(f"Unsafe or missing public source: {name}")
        data = source.read_bytes()
        if CREDENTIAL_SIGNATURE.search(data):
            raise ValueError(f"Credential signature in public source: {name}")
        sources[name] = data
    return sources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New desktop source ZIP path")
    options = parser.parse_args()
    sources = public_sources(Path(__file__).resolve().parent)
    with ZipFile(options.output, "x", compression=ZIP_DEFLATED) as archive:
        for name, data in sources.items():
            archive.writestr(name, data)


if __name__ == "__main__":
    main()
