"""One-click Windows EXE build using PyInstaller (install needed only to build)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> None:
    base = Path(__file__).resolve().parent
    if sys.platform != "win32":
        print("Windows上で実行してください。Windows向けexeはWindows環境でビルドします。")
        return
    try:
        import pystray  # noqa: F401
        import PIL  # noqa: F401
    except ImportError:
        print("トレイ動作に必要なライブラリをインストールしてください：")
        print(f'"{sys.executable}" -m pip install -r "{base / "requirements.txt"}"')
        return
    result = subprocess.run([sys.executable, "-m", "PyInstaller", "--version"], capture_output=True, text=True)
    if result.returncode != 0:
        print("PyInstallerが未インストールです。以下を実行してください：")
        print(f'"{sys.executable}" -m pip install pyinstaller')
        return
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", "MemoCha", "--hidden-import=pystray._win32", "--hidden-import=PIL.ImageTk",
        "--add-data", str(base / "design_theme.json") + ";.",
        "--manifest", str(base / "memocha.manifest"),
        str(base / "start_memocha.py"),
    ]
    print("MemoCha.exeを作成中...")
    subprocess.run(cmd, cwd=base, check=True)
    print("作成しました：", base / "dist" / "MemoCha.exe")


if __name__ == "__main__":
    main()
