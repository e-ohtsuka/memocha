"""公開検査に共通する安全なファイル・アーカイブの読み取り。"""

from __future__ import annotations

import io
import re
import stat
from pathlib import Path
from zipfile import ZipFile


MAX_FILE = 128 * 1024 * 1024
SIGNATURES = {
    "GitHub トークン": rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})",
    "秘密鍵": rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    "API キー": rb"(?<![A-Za-z0-9])(?:(?:AKIA|ASIA)[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{20,}|sk-(?:proj-)?[A-Za-z0-9_]{25,}|AIza[\w-]{35})(?![A-Za-z0-9])",
    "署名付きセッショントークン": rb"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{12,}",
    "認証ヘッダーまたは認証付き URL": rb"(?i)(?:Bearer +|[?&](?:access_token|client_secret|api_key|code|session|token)=)[A-Za-z0-9_./+%~=-]{24,}",
    "秘密の直接代入": rb"""(?im)(?:^|[^\w-])(?:[\w-]*[_-])?(?:client[_-]?secret|(?:access|refresh|oauth|sync|bridge|session|api|mcp)[_-]?token|api[_-]?key|cookie[_-]?(?:encryption[_-]?)?key|password|signing[_-]?key)["']?\s*[:=]\s*["']?(?![A-Za-z0-9_./+~=-]*(?:example|placeholder|dummy|fake|sample|replace|yyyy|env\.))[a-z0-9_./+~=-]{16,}(?=["'\s,;} ]|$)""",
}
PATTERNS = {label: re.compile(regex) for label, regex in SIGNATURES.items()}

class ScanError(ValueError):
    """本文を表示してよい、マスキング済みの検査エラー。"""


def safe_label(label: str) -> str:
    # ファイル名そのものに資格情報を含むケースも、値を伏せて出力する。
    label = re.sub(r"[\x00-\x1f\x7f]", "?", label)
    encoded = label.encode("utf-8", "replace")
    for pattern in PATTERNS.values():
        encoded = pattern.sub(b"[MASKED]", encoded)
    return encoded.decode("utf-8", "replace")


def reject(label: str, reason: str, line: int | None = None) -> None:
    location = safe_label(label)
    raise ScanError(f"{location}{f':{line}' if line else ''} [{reason}]")


def read_regular(root: Path, path: Path) -> bytes:
    # 検査ルートから各要素をたどり、読み取り前に再解析ポイントを拒否する。
    relative = path.relative_to(root)
    node = root
    for part in ("", *relative.parts):
        node = node / part
        info = node.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            reject(str(relative), "Unsafe: シンボリックリンクまたはジャンクション")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != path:
        reject(str(relative), "Unsafe: 通常の単独ファイルが必要です")
    if info.st_size > MAX_FILE:
        reject(str(relative), "検査できるサイズを超過")
    return path.read_bytes()


def scan_content(data: bytes, label: str, rules=PATTERNS) -> None:
    # バイナリ全体から NUL を除くと、別々の文字列がつながる。連続ワイド文字だけを読む。
    def payloads():
        yield data
        for wide in re.finditer(rb"(?:[\x20-\x7e]\x00){16,}", data):
            yield wide[0][::2]
    for payload in payloads():
        for kind, pattern in rules.items():
            match = pattern.search(payload)
            if match:
                reject(label, kind, payload.count(b"\n", 0, match.start()) + 1 if b"\0" not in data[:4096] else None)


def scan_zip(data: bytes, label: str, scan_member, *, allow=None) -> None:
    """展開せずに内容を検査する。未対応の形式や展開上限超過は失敗扱い。"""
    with ZipFile(io.BytesIO(data)) as archive:
        seen = set()
        total = 0
        for entry in archive.infolist():
            name = entry.filename
            parts = name.rstrip("/").split("/")
            mode = entry.external_attr >> 16
            member = f"{label}!{name}"
            if ("\\" in name or ":" in name or any(p in ("", ".", "..") for p in parts)
                    or name.casefold() in seen or stat.S_ISLNK(mode)
                    or entry.external_attr & 0x400 or entry.flag_bits & 1):
                reject(member, "危険または未対応の ZIP エントリー")
            seen.add(name.casefold())
            if entry.is_dir():
                continue
            total += entry.file_size
            if total > MAX_FILE or (allow is not None and name not in allow):
                reject(member, "ZIP の公開許可範囲外")
            scan_member(name, archive.read(entry), member)
        if allow is not None and seen != {name.casefold() for name in allow}:
            reject(label, "ZIP の必須ファイルが不足")
