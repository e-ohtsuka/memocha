"""One-click Windows EXE build using PyInstaller (install needed only to build)."""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path

from memocha_python import require_python_314
from public_package import public_sources
from publication_scan import reject
from security_check import check_repository, inspect_exe, run_check


# PyInstaller の tkinter フックの収録先が変わった場合は、実際のアーカイブと照合して更新する。
_TK_STARTUP_FILES = (
    "pyi_rth__tkinter",
    "_tcl_data/auto.tcl",
    "_tcl_data/init.tcl",
    "_tcl_data/package.tcl",
    "_tcl_data/tclIndex",
    "_tcl_data/encoding/cp932.enc",
    "_tk_data/tk.tcl",
    "_tk_data/tclIndex",
    "_tk_data/ttk/defaults.tcl",
    "_tk_data/ttk/ttk.tcl",
    "_tk_data/ttk/utils.tcl",
)
_TK_NATIVE_FILES = {
    "_tkinter.pyd": re.compile(r"_tkinter\.pyd"),
    "Tcl DLL": re.compile(r"tcl\d+(?:\.\d+)?t?\.dll"),
    "Tk DLL": re.compile(r"tk\d+(?:\.\d+)?t?\.dll"),
}


def main() -> int:
    require_python_314()
    base = Path(__file__).resolve().parent
    if sys.platform != "win32":
        print("Windows上で実行してください。Windows向けexeはWindows環境でビルドします。")
        return 1
    try:
        import pystray  # noqa: F401
        import PIL  # noqa: F401
    except ImportError:
        print("トレイ動作に必要なライブラリをインストールしてください：")
        print(f'"{sys.executable}" -m pip install -r "{base / "requirements.txt"}"')
        return 1
    result = subprocess.run([sys.executable, "-m", "PyInstaller", "--version"], capture_output=True, text=True)
    if result.returncode != 0:
        print("PyInstallerが未インストールです。以下を実行してください：")
        print(f'"{sys.executable}" -m pip install pyinstaller')
        return 1
    if (base / ".git").exists() and not run_check("公開ビルド前", lambda: check_repository(base)):
        return 1

    def build_public_sources():
        sources = public_sources(base)
        with tempfile.TemporaryDirectory(prefix="memocha-build-") as work:
            stage = Path(work)
            for name, data in sources.items():
                destination = stage / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
            build(stage, base / "dist")
    return int(not run_check("公開ビルド・成果物検査", build_public_sources))


def _verify_tk_bundle(names: Iterable[str], read: Callable[[str], bytes]) -> None:
    members = {name.replace("\\", "/").casefold(): name for name in names}
    missing = [name for name in _TK_STARTUP_FILES
               if name.casefold() not in members or not read(members[name.casefold()]).strip()]
    for label, pattern in _TK_NATIVE_FILES.items():
        if not any(pattern.fullmatch(name) and read(original).startswith(b"MZ")
                   for name, original in members.items()):
            missing.append(label)
    if missing:
        raise ValueError("EXE内のTcl/Tk必須ファイルを確認できません: " + ", ".join(missing))


def build(base: Path, output: Path) -> None:
    from PyInstaller.archive.readers import CArchiveReader

    if output.resolve() != output:
        reject(output.name, "出力先のリンクまたはジャンクション")
    output.mkdir(parents=True, exist_ok=True)
    # 検証に合格してから同一ボリューム内で置き換え、失敗時は既存のEXEを保持する。
    with tempfile.TemporaryDirectory(dir=output, prefix=".memocha-build-") as work:
        candidate = Path(work).resolve() / "MemoCha.exe"
        # アプリの VERSION を Windows のファイル情報にも使い、版番号を二重管理しない。
        match = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"$', (base / "memocha.py").read_text(encoding="utf-8"), re.M)
        if not match:
            reject("memocha.py", "Windows バージョン定義を確認できません")
        version = match[1]
        numbers = (*map(int, version.split(".")), 0)
        resource = candidate.with_suffix(".version.txt")
        resource.write_text(
            f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, "
            "mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)), "
            "kids=[StringFileInfo([StringTable('040904B0', ["
            "StringStruct('ProductName', 'MemoCha'), StringStruct('FileDescription', 'MemoCha'), "
            "StringStruct('OriginalFilename', 'MemoCha.exe'), "
            f"StringStruct('FileVersion', '{version}'), StringStruct('ProductVersion', '{version}')"
            "])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n",
            encoding="utf-8",
        )
        cmd = [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
            "--name", "MemoCha", "--distpath", str(candidate.parent),
            "--hidden-import=pystray._win32", "--hidden-import=PIL.ImageTk",
            "--add-data", str(base / "design_theme.json") + ";.",
            "--add-data", str(base / "memocha.ico") + ";.",
            "--icon", str(base / "memocha.ico"),
            "--manifest", str(base / "memocha.manifest"),
            "--version-file", str(resource),
            str(base / "start_memocha.py"),
        ]
        print("MemoCha.exeを作成中...")
        subprocess.run(cmd, cwd=base, check=True)
        try:
            archive = CArchiveReader(str(candidate))
        except Exception as exc:
            raise ValueError("EXEの収録内容を検証できません。") from exc
        _verify_tk_bundle(archive.toc, archive.extract)
        inspect_exe(candidate, archive=archive)
        print("PASS EXE の収録検査")
        candidate.replace(output / "MemoCha.exe")
    print("作成しました：", output / "MemoCha.exe")


if __name__ == "__main__":
    raise SystemExit(main())
