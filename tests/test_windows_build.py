"""配布ファイルの選別とEXEの収録検証を、一時データだけで確認する。"""

import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from build_windows import _verify_tk_bundle, build
from public_package import SOURCE_FILES, public_sources


TK_ASSETS = {
    "pyi_rth__tkinter": b"test runtime hook",
    "_tcl_data\\auto.tcl": b"test Tcl autoload",
    "_tcl_data\\init.tcl": b"test Tcl script",
    "_tcl_data\\package.tcl": b"test Tcl package loader",
    "_tcl_data\\tclIndex": b"test Tcl index",
    "_tcl_data\\encoding\\cp932.enc": b"test Japanese encoding",
    "_tk_data\\tk.tcl": b"test Tk script",
    "_tk_data\\tclIndex": b"test Tk index",
    "_tk_data\\ttk\\defaults.tcl": b"test ttk defaults",
    "_tk_data\\ttk\\ttk.tcl": b"test ttk script",
    "_tk_data\\ttk\\utils.tcl": b"test ttk utilities",
    "_tkinter.pyd": b"MZ test extension",
    "TCL90.DLL": b"MZ test Tcl library",
    "tk86t.dll": b"MZ test Tk library",
}


class TkBundleTests(unittest.TestCase):
    def test_complete_tk_runtime_is_accepted(self):
        _verify_tk_bundle(TK_ASSETS, TK_ASSETS.__getitem__)

    def test_missing_and_invalid_tk_assets_are_rejected(self):
        for name, label in (
            ("pyi_rth__tkinter", "pyi_rth__tkinter"),
            ("_tcl_data\\auto.tcl", "auto.tcl"),
            ("_tcl_data\\init.tcl", "init.tcl"),
            ("_tcl_data\\package.tcl", "package.tcl"),
            ("_tcl_data\\tclIndex", "_tcl_data/tclIndex"),
            ("_tcl_data\\encoding\\cp932.enc", "cp932.enc"),
            ("_tk_data\\tk.tcl", "tk.tcl"),
            ("_tk_data\\tclIndex", "_tk_data/tclIndex"),
            ("_tk_data\\ttk\\defaults.tcl", "defaults.tcl"),
            ("_tk_data\\ttk\\ttk.tcl", "ttk.tcl"),
            ("_tk_data\\ttk\\utils.tcl", "utils.tcl"),
            ("_tkinter.pyd", "_tkinter.pyd"),
            ("TCL90.DLL", "Tcl DLL"),
            ("tk86t.dll", "Tk DLL"),
        ):
            replacements = (None, b" ")
            if name.lower().endswith((".dll", ".pyd")):
                replacements += (b"not a Windows library",)
            for replacement in replacements:
                with self.subTest(name=name, replacement=replacement):
                    assets = TK_ASSETS.copy()
                    if replacement is None:
                        del assets[name]
                    else:
                        assets[name] = replacement
                    with self.assertRaises(ValueError) as failure:
                        _verify_tk_bundle(assets, assets.__getitem__)
                    self.assertIn(label, str(failure.exception))

    def test_unverified_build_does_not_replace_an_existing_executable(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            output = root / "dist"
            output.mkdir()
            (root / "memocha.py").write_text('VERSION = "0.0.1"\n', encoding="utf-8")
            final = output / "MemoCha.exe"
            final.write_bytes(b"existing executable")

            def run_pyinstaller(command, *, cwd, check):
                destination = Path(command[command.index("--distpath") + 1])
                self.assertNotEqual(destination, output)
                self.assertTrue(check)
                (destination / "MemoCha.exe").write_bytes(b"next executable")

            def open_bundle(path):
                self.assertEqual(Path(path).read_bytes(), b"next executable")
                self.assertEqual(final.read_bytes(), b"existing executable")
                assets = TK_ASSETS.copy()
                del assets["tk86t.dll"]
                return SimpleNamespace(toc=assets, extract=assets.__getitem__)

            readers = SimpleNamespace(CArchiveReader=open_bundle)
            with patch.dict(sys.modules, {"PyInstaller.archive.readers": readers}), \
                 patch("build_windows.subprocess.run", side_effect=run_pyinstaller), \
                 redirect_stdout(StringIO()):
                with self.assertRaisesRegex(ValueError, "Tk DLL"):
                    build(root, output)
            self.assertEqual(final.read_bytes(), b"existing executable")
            self.assertEqual(list(output.iterdir()), [final])

    def test_valid_build_replaces_the_executable_after_validation(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            output = root / "dist"
            output.mkdir()
            (root / "memocha.py").write_text('VERSION = "0.0.1"\n', encoding="utf-8")
            final = output / "MemoCha.exe"
            final.write_bytes(b"existing executable")

            def run_pyinstaller(command, *, cwd, check):
                destination = Path(command[command.index("--distpath") + 1])
                (destination / "MemoCha.exe").write_bytes(b"checked executable")

            def open_bundle(path):
                self.assertEqual(Path(path).read_bytes(), b"checked executable")
                self.assertEqual(final.read_bytes(), b"existing executable")
                return SimpleNamespace(toc=TK_ASSETS, extract=TK_ASSETS.__getitem__)

            readers = SimpleNamespace(CArchiveReader=open_bundle)
            with patch.dict(sys.modules, {"PyInstaller.archive.readers": readers}), \
                 patch("build_windows.subprocess.run", side_effect=run_pyinstaller), \
                 redirect_stdout(StringIO()):
                build(root, output)
            self.assertEqual(final.read_bytes(), b"checked executable")
            self.assertEqual(list(output.iterdir()), [final])


class PublicSourceTests(unittest.TestCase):
    def test_allowlist_excludes_unlisted_files_and_rejects_hardlinks(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            for name in SOURCE_FILES:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(b"synthetic source")
            external = root / "other-file.txt"
            external.write_bytes(b"synthetic unlisted data")
            self.assertEqual(tuple(public_sources(root)), SOURCE_FILES)
            allowed = root / SOURCE_FILES[0]
            allowed.unlink()
            os.link(external, allowed)
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                public_sources(root)


if __name__ == "__main__":
    unittest.main()
