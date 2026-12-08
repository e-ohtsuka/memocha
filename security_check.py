"""MemoCha の公開前検査。値を表示せず FAIL で公開処理を止める。"""

from __future__ import annotations

import argparse
import json
import re
import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath

from memocha_python import require_python_314
from publication_scan import MAX_FILE, ScanError, read_regular, reject, safe_label, scan_content, scan_zip


# ファイル名に依存する MemoCha 固有ルール。公開する例や移行 SQL は個別に限定する。
PRIVATE_DIRS = {".git", ".aws", ".ssh", ".codex", ".agents", "memocha-secrets", "private-data", "docs-private",
                "bridge_inbox", "inbox", "saves", "backup", "backups", "node_modules",
                "build", "dist", "release-artifacts", "__pycache__"}
PRIVATE_FILES = {"bridge_token.txt", "memos.json", "trash.json", "cloud_link.json", "sync_link.json",
                 "sync_state.json", "visibility_settings.json", "visibility_snapshot.json",
                 "worker-configuration.d.ts", ".git-credentials", ".npmrc", ".mcp.json", "mcp.json",
                 "auth.json", "auth_tokens.json", "token.json", "tokens.json", "cookies", "login data",
                 "local state", "config.private.json", "秘密情報管理台帳.md"}
PRIVATE_EXT = {".dpapi", ".key", ".pem", ".ppk", ".pfx", ".p12", ".kdbx", ".db", ".db3", ".sqlite",
               ".sqlite3", ".dump", ".dmp", ".bak", ".backup", ".bkp", ".log", ".har",
               ".zip", ".7z", ".7zip", ".rar", ".tar", ".gz", ".exe", ".msi", ".msix", ".whl"}
EXAMPLES = {".env.example", ".env.sample", ".dev.vars.example", "wrangler.example.jsonc",
            "wrangler.example.json", "wrangler.example.toml"}
ARTIFACTS = {".exe", ".zip"}
DB_DATA = re.compile(rb"(?im)^\s*(?:INSERT\s+INTO|COPY\s+)\b")
PRIVATE_DIR_PATTERN = re.compile(r"^(?:\.wrangler|backup[-_]|memocha[-_]backup)")
CONTAINERS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"7z\xbc\xaf\x27\x1c",
              b"Rar!\x1a\x07", b"\x1f\x8b", b"SQLite format 3\0", b"MSCF", b"\xfd7zXZ\0")
DPAPI_HEADER = bytes.fromhex("01000000d08c9ddf0115d1118c7a00c04fc297eb")
DEPLOYMENT_IDS = re.compile(rb'(?i)"database_id"\s*:\s*"[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}"')


def inspect_disguised_file(data: bytes, label: str) -> None:
    # 拡張子を変更しても、私用アーカイブや実行データの形式を検出する。
    if data.startswith((*CONTAINERS, DPAPI_HEADER, b"MZ")):
        reject(label, "検査できないコンテナ・実行ファイル・DPAPI")
    text = data
    if text.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = text.decode("utf-16", "strict").encode("utf-8")
    single_value = text.strip()
    if re.fullmatch(rb"[0-9a-fA-F]{64}", single_value):
        reject(label, "平文ブリッジトークン形式")
    if re.match(rb"(?i)(?:PRAGMA\s|BEGIN\s+TRANSACTION|CREATE\s+TABLE|INSERT\s+INTO)", single_value) and DB_DATA.search(text):
        reject(label, "データ入り SQL")
    if DEPLOYMENT_IDS.search(text) and re.search(rb'"(?:kv_namespaces|d1_databases)"', text):
        reject(label, "実機用 Wrangler 設定")
    if not text.lstrip(b"\xef\xbb\xbf \t\r\n").startswith((b"{", b"[")):
        return
    try:
        value = json.loads(text)
    except (UnicodeError, ValueError):
        return
    if isinstance(value, dict):
        if {"server_url", "enabled"} <= value.keys():
            reject(label, "個人用の接続設定")
        value = value.get("memos", value.get("trash", []))
    if isinstance(value, list) and any(
        isinstance(item, dict) and ({"id", "title", "body", "visible"} <= item.keys()
                                    or isinstance(item.get("memo"), dict) and "deleted_at" in item)
        for item in value
    ):
        reject(label, "個人用の付箋またはゴミ箱")


def inspect_name(name: str, label: str, *, bundled=False) -> None:
    parts = name.replace("\\", "/").casefold().split("/")
    if any(part in ("", ".", "..") or ":" in part for part in parts):
        reject(label, "不正なファイルパス")
    filename = parts[-1]
    suffix = PurePosixPath(filename).suffix
    allowed_sql = bool(re.fullmatch(r"memocha-mcp-oauth/migrations/\d{4}_[^/]+\.sql", "/".join(parts)))
    if (any(n in PRIVATE_DIRS or PRIVATE_DIR_PATTERN.match(n) for n in parts[:-1])
            or filename in PRIVATE_FILES or (parts[0] == ".vscode" and filename == "settings.json")
            or (suffix in PRIVATE_EXT and not (bundled and filename == "base_library.zip"))
            or re.search(r"\.(?:bak|sqlite3?|db3?)-?\b|^id_(?:rsa|dsa|ecdsa|ed25519)\b|^(?:credentials?|service[-_]account).*\.json$|\.(?:local|private)\.json$", filename)
            or (filename.startswith((".env", ".dev.vars", "wrangler")) and filename not in EXAMPLES)
            or (suffix == ".sql" and not allowed_sql)):
        reject(label, "公開禁止ファイル")


def inspect_source(name: str, data: bytes, label: str | None = None, *, bundled=False) -> None:
    label = label or name
    inspect_name(name, label, bundled=bundled)
    if not bundled:
        inspect_disguised_file(data, label)
    if name.lower().endswith(".sql"):
        match = DB_DATA.search(data)
        if match:
            reject(label, "データ入り SQL", data.count(b"\n", 0, match.start()) + 1)
    scan_content(data, label)


def inspect_zip(path: Path, *, allow=None) -> None:
    data = read_regular(path.parent, path)
    scan_zip(data, path.name, lambda name, blob, label: inspect_source(name, blob, label), allow=allow)


def inspect_exe(path: Path, archive=None) -> None:
    # 生の PE、PyInstaller の外側アーカイブ、圧縮済み Python モジュールを検査する。
    # 現行のバンドルと異なる形式は、検査対応を追加してから公開する。
    scan_content(read_regular(path.parent, path), path.name)
    if archive is None:
        from PyInstaller.archive.readers import CArchiveReader
        archive = CArchiveReader(str(path))
        if not {"PYZ.pyz", "base_library.zip"}.issubset(archive.toc):
            reject(path.name, "PyInstaller の必須アーカイブを確認できません")
    for name in archive.toc:
        label = f"{path.name}!{name}"
        inspect_name(name, label, bundled=True)
        if name == "PYZ.pyz":
            pyz = archive.open_embedded_archive(name)
            for module in pyz.toc:
                data = pyz.extract(module, raw=True)
                if data is not None:
                    scan_content(data, f"{label}!{module}")
        elif name == "base_library.zip":
            scan_zip(archive.extract(name), label, lambda n, d, l: inspect_source(n, d, l, bundled=True))
        else:
            scan_content(archive.extract(name), label)


def git_read(root: Path, *arguments: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), "--no-optional-locks", *arguments],
                          check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout


def names(payload: bytes) -> list[str]:
    return [entry.decode("utf-8") for entry in payload.split(b"\0") if entry]


def check_index(root: Path, *, changed_only=False) -> int:
    # インデックスのモードと blob を調べる。作業ツリーで値を隠してもフックで検出できる。
    changed = None
    if changed_only:
        changed = set(names(git_read(root, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRT")))
    checked = 0
    for entry in names(git_read(root, "ls-files", "--stage", "-z")):
        metadata, name = entry.split("\t", 1)
        if changed is not None and name not in changed:
            continue
        mode, oid, stage = metadata.split()
        if mode not in ("100644", "100755") or stage != "0":
            reject(name, "Git インデックスのリンクまたは競合")
        inspect_name(name, name)
        if int(git_read(root, "cat-file", "-s", oid)) > MAX_FILE:
            reject(name, "Git blob が検査上限を超過")
        inspect_source(name, git_read(root, "cat-file", "blob", oid))
        checked += 1
    return checked


def check_worktree(root: Path) -> tuple[int, int]:
    tracked = names(git_read(root, "ls-files", "-z"))
    candidates = names(git_read(root, "ls-files", "--others", "--exclude-standard", "-z"))
    for name in dict.fromkeys(tracked + candidates):
        path = root / name
        if not path.exists() and not path.is_symlink() and name in tracked:
            continue  # 作業ツリーで削除した追跡ファイルはインデックス側を検査する。
        inspect_name(name, name)
        inspect_source(name, read_regular(root, path))
    return len(tracked), len(candidates)


def check_repository(root: Path) -> None:
    # 未導入の端末では Git 自体がフックを呼ばないため、公開前処理で止める。
    try:
        hooks = git_read(root, "config", "--local", "--get", "core.hooksPath").strip()
        executable = git_read(root, "config", "--local", "--get", "memocha.securityPython").strip()
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        hooks, executable = b"", b""
    if hooks != b".githooks" or not executable:
        reject(".githooks/pre-commit", "公開前に scripts/memocha-python.ps1 -InstallHook が必要です")
    read_regular(root, root / ".githooks" / "pre-commit")
    count = check_index(root)
    tracked, candidates = check_worktree(root)
    print(f"PASS Git 追跡 {tracked}件 / ステージ（全インデックス）{count}件 / 未追跡候補 {candidates}件")


def artifact_paths(root: Path):
    # ローカルの既定配布先だけを列挙する。テスト用の build/ は明示指定で検査する。
    for name in ("dist", "release-artifacts"):
        directory = root / name
        if not directory.exists() and not directory.is_symlink() and not directory.is_junction():
            continue
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            reject(name, "配布先に再解析ポイントを使用できません")
        for path in sorted(directory.iterdir()):
            if path.is_dir() and path.name.startswith(".memocha-") and not path.is_junction() and not path.is_symlink():
                continue  # ビルドの仮出力は昇格時に直接検査する。
            yield path


def run_check(label, action) -> bool:
    try:
        action()
    except ScanError as exc:
        print(f"FAIL {label} - {exc}", file=sys.stderr)
        return False
    except Exception as exc:
        print(f"FAIL {label} - {type(exc).__name__}", file=sys.stderr)
        return False
    return True


def main() -> int:
    require_python_314()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="コミット前に変更されたインデックスだけを検査")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--artifact", type=Path, action="append", default=[], help="配布成果物を追加指定")
    options = parser.parse_args()
    root = options.root.absolute()
    if options.staged:
        return int(not run_check("コミット前", lambda: print(f"PASS ステージ {check_index(root, changed_only=True)}件")))
    from public_package import SOURCE_FILES, public_sources
    results = [run_check("Git とソース", lambda: check_repository(root)),
               run_check("ビルド入力", lambda: print(f"PASS ビルド入力 {len(public_sources(root))}件"))]
    paths = []
    results.append(run_check("配布先", lambda: paths.extend(artifact_paths(root))))
    paths.extend(path.absolute() for path in options.artifact)
    for suffix in sorted(ARTIFACTS - {path.suffix.lower() for path in paths}):
        print(f"SKIP {suffix.upper()} - 成果物なし")
    for path in dict.fromkeys(paths):
        def inspect():
            if path.suffix.lower() == ".exe":
                inspect_exe(path)
            elif path.suffix.lower() == ".zip":
                inspect_zip(path, allow=SOURCE_FILES)
            else:
                reject(path.name, "検査未対応の配布形式")
            print(f"PASS 成果物 {safe_label(path.name)}")
        results.append(run_check(safe_label(path.name), inspect))
    return int(not all(results))


if __name__ == "__main__":
    # -m で起動する場合も、公開パッケージ側と同じモジュール実体を使う。
    sys.modules.setdefault("security_check", sys.modules[__name__])
    raise SystemExit(main())
