"""合成した秘密と一時リポジトリで公開失敗を再現する。"""

import io
import os
import stat
import struct
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from publication_scan import ScanError, read_regular
from security_check import check_index, check_repository, check_worktree, inspect_source, inspect_zip, run_check


# 誤検出を避けるため、完全なダミー値は公開ソースには直接記載しない。
DUMMY = b"ghp_" + b"MemoChaRegression0123456789" * 2


class PublicationTests(unittest.TestCase):
    def test_secret_diagnostic_omits_the_value(self):
        with self.assertRaises(ScanError) as result:
            inspect_source("candidate.py", b"# sample\n" + DUMMY)
        self.assertIn("candidate.py:2", str(result.exception))
        self.assertNotIn(DUMMY.decode(), str(result.exception))

    def test_runtime_files_and_sql_dumps_are_blocked(self):
        for path in (".vscode/mcp.json", "cloud_link.json", "account.dpapi", "wrangler.production.jsonc"):
            with self.subTest(path=path), self.assertRaises(ScanError):
                inspect_source(path, b"ordinary content")
        inspect_source("memocha-mcp-oauth/migrations/9999_example.sql", b"CREATE TABLE example(id);")
        with self.assertRaises(ScanError):
            inspect_source("memocha-mcp-oauth/migrations/9999_example.sql", b"INSERT INTO example VALUES (1);")

    def test_index_and_untracked_content_are_independent(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            subprocess.run(["git", "init", "-q", work], check=True)
            source = root / "candidate.py"
            source.write_bytes(DUMMY)
            subprocess.run(["git", "-C", work, "add", "candidate.py"], check=True)
            source.write_bytes(b"# clean worktree")
            self.assertEqual(check_worktree(root), (1, 0))
            with self.assertRaises(ScanError):
                check_index(root, changed_only=True)
            (root / "untracked.py").write_bytes(DUMMY)
            with self.assertRaises(ScanError):
                check_worktree(root)

    def test_git_force_add_does_not_bypass_index_rules(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            subprocess.run(["git", "init", "-q", work], check=True)
            (root / ".gitignore").write_text(".env\n", encoding="utf-8")
            (root / ".env").write_text("configured", encoding="utf-8")
            subprocess.run(["git", "-C", work, "add", "-f", ".env"], check=True)
            with self.assertRaisesRegex(ScanError, r"\.env.*公開禁止"):
                check_index(root, changed_only=True)
            # フックのない新規作業ツリーは公開処理で合格にならない。
            with redirect_stderr(io.StringIO()):
                self.assertFalse(run_check("preflight", lambda: check_repository(root)))

    def test_private_document_is_rejected_even_when_force_added(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            subprocess.run(["git", "init", "-q", work], check=True)
            ignore = Path(__file__).resolve().parents[1] / ".gitignore"
            (root / ".gitignore").write_bytes(ignore.read_bytes())
            public = root / "docs" / "example.md"
            private = root / "docs-private" / "runbook.md"
            for path in (public, private):
                path.parent.mkdir()
                path.write_text("synthetic documentation", encoding="utf-8")
            self.assertEqual(check_worktree(root), (0, 2))
            subprocess.run(["git", "-C", work, "add", "-f", "docs-private/runbook.md"], check=True)
            with self.assertRaisesRegex(ScanError, r"docs-private/runbook.md.*公開禁止"):
                check_index(root, changed_only=True)

    def test_disguised_data_and_binary_credentials(self):
        for data in (
            b'{"memos":[{"id":"example","title":"sample","body":"sample","visible":true}]}',
            b'{"server_url":"https://example.org","enabled":true}',
            b"\x01\x00\x00\x00" + bytes.fromhex("d08c9ddf0115d1118c7a00c04fc297eb"),
            b"abcdef0123456789" * 4 + b"\n",
            b"PRAGMA foreign_keys = OFF;\nINSERT INTO notes VALUES (1);\n",
            b"\x00\xff\x00" + DUMMY.decode().encode("utf-16le"),
            b"\x00\xff\x00" + DUMMY,
        ):
            with self.assertRaises(ScanError):
                inspect_source("renamed.txt", data)

    def test_nested_zip_under_any_extension_is_rejected(self):
        inner = io.BytesIO()
        with ZipFile(inner, "w") as archive:
            archive.writestr("note.py", DUMMY)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work).resolve() / "outer.zip"
            for name in ("inner.zip", "readme.txt"):
                with ZipFile(path, "w") as archive:
                    archive.writestr(name, inner.getvalue())
                with self.assertRaises(ScanError):
                    inspect_zip(path)

    def test_uninspectable_zip_and_scanner_crash_fail_closed(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work).resolve() / "encrypted.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr("note.py", b"body")
            # 暗号化フラグが立ったエントリーは、パスワード要求前に止める。
            data = bytearray(path.read_bytes())
            struct.pack_into("<H", data, 6, 1)
            struct.pack_into("<H", data, data.index(b"PK\x01\x02") + 8, 1)
            path.write_bytes(data)
            with self.assertRaises(ScanError):
                inspect_zip(path)
        output = io.StringIO()
        def fail():
            raise RuntimeError(DUMMY.decode())
        with redirect_stderr(output):
            self.assertFalse(run_check("exception test", fail))
        self.assertIn("FAIL", output.getvalue())
        self.assertNotIn(DUMMY.decode(), output.getvalue())

    def test_zip_links_and_hidden_data_are_blocked(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            link = ZipInfo("outside.txt")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            for member, content in ((link, b"external"), ("../outside.txt", b"text"),
                                    ("note.py", DUMMY), ("memos.json", b"{}"),
                                    ("docs-private/runbook.md", b"text")):
                with self.subTest(member=member):
                    path = root / "bad.zip"
                    with ZipFile(path, "w") as archive:
                        archive.writestr(member, content)
                    with self.assertRaises(ScanError):
                        inspect_zip(path)

    @unittest.skipUnless(os.name == "nt", "Windows ジャンクションの回帰テスト")
    def test_junction_is_rejected_before_read(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            (root / "protected").mkdir()
            (root / "protected" / "notes.txt").write_bytes(b"synthetic")
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(root / "alias"), str(root / "protected")],
                           check=True, capture_output=True)
            with self.assertRaises(ScanError):
                read_regular(root, root / "alias" / "notes.txt")
