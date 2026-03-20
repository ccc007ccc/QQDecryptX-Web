from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True, slots=True)
class NtqqDerivationResult:
    nt_uid: str
    qq_uid_hash: str
    qq_path_hash: str
    rand: str
    cipher_hmac_algorithm_hint: str | None
    plaintext_header_size: int
    key: str


SQLITE_FILE_MAGIC: bytes = b"SQLite format 3\x00"
SQLITE_NT_HEADER_MAGIC: bytes = b"SQLite header 3\x00"
NT_DB_MARKER: bytes = b"QQ_NT DB"


def _md5_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data_bytes = data.encode("utf-8")
    else:
        data_bytes = data
    return hashlib.md5(data_bytes, usedforsecurity=False).hexdigest()


def derive_qq_uid_hash(nt_uid: str) -> str:
    """
    QQ_UID_hash = MD5(nt_uid)
    """
    return _md5_hex(nt_uid)


def derive_qq_path_hash(qq_uid_hash: str) -> str:
    """
    QQ_path_hash = MD5(QQ_UID_hash + "nt_kernel")
    """
    return _md5_hex(qq_uid_hash + "nt_kernel")


def derive_sqlcipher_key(qq_uid_hash: str, rand: str) -> str:
    """
    Key = MD5(QQ_UID_hash + rand)
    """
    return _md5_hex(qq_uid_hash + rand)


def quote_ident(name: str) -> str:
    """
    SQLite 标识符安全引用（双引号），用于 table/column 名。
    """
    return '"' + name.replace('"', '""') + '"'


def open_sqlite_readonly(path: os.PathLike[str] | str) -> sqlite3.Connection:
    """
    打开普通 sqlite（beacon_db 用）：
    - 优先只读 URI（mode=ro）
    - 不支持则回退普通 open（仍不执行写操作）
    """
    p = str(path)
    uri = f"file:{p}?mode=ro"
    try:
        return sqlite3.connect(uri, uri=True)
    except sqlite3.OperationalError:
        return sqlite3.connect(p)


def read_nt_uid_from_beacon_db(beacon_db_path: os.PathLike[str] | str) -> str:
    """
    从 beacon_db（标准 sqlite）提取 nt_uid：
    - 枚举所有表
    - 找到包含 uid 列的表
    - 取第一条非空 uid
    """
    path = Path(beacon_db_path)
    if not path.exists():
        raise FileNotFoundError(f"beacon_db 不存在：{path}")
    if not path.is_file():
        raise ValueError(f"beacon_db 不是文件：{path}")

    con = open_sqlite_readonly(path)
    try:
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'",
        )
        tables = [r[0] for r in cur.fetchall() if r and r[0]]
        for table in tables:
            if table == "android_metadata":
                continue
            # PRAGMA table_info 无法参数化 table 名，只能拼接，故必须做标识符引用
            cur.execute(f"PRAGMA table_info({quote_ident(table)})")
            cols = [row[1] for row in cur.fetchall() if row and row[1]]
            has_uid = any(str(c).lower() == "uid" for c in cols)
            if not has_uid:
                continue
            cur.execute(
                f"SELECT uid FROM {quote_ident(table)} "
                "WHERE uid IS NOT NULL AND LENGTH(uid) > 0 LIMIT 1",
            )
            row = cur.fetchone()
            if not row:
                continue
            val = row[0]
            if val is None:
                continue
            s = val.decode("utf-8", "ignore") if isinstance(val, (bytes, bytearray)) else str(val)
            s = s.strip()
            if s:
                return s
        raise RuntimeError(f"未在 beacon_db 中找到 uid（已扫描 {len(tables)} 张表）")
    finally:
        con.close()


def read_file_header(path: os.PathLike[str] | str, max_bytes: int) -> bytes:
    if max_bytes <= 0:
        raise ValueError("max_bytes 必须 > 0")
    with open(path, "rb") as f:
        return f.read(max_bytes)


def _is_printable_ascii(b: int) -> bool:
    # Kotlin 侧“可见 ASCII”语义：32..126
    return 0x20 <= b <= 0x7E


def extract_rand_from_nt_msg_db_header(header: bytes, *, max_rand_len: int = 128) -> str:
    """
    从 nt_msg.db 头部 bytes 提取 rand：
    1) 找到 marker "QQ_NT DB"
    2) 从 marker 后开始扫描，取第一个“可见 ASCII 连续片段”
    3) 该片段需满足：len>=6 且只包含字母数字
    """
    if max_rand_len <= 0:
        raise ValueError("max_rand_len 必须 > 0")
    idx = header.find(NT_DB_MARKER)
    if idx < 0:
        raise RuntimeError('未在 nt_msg.db 文件头找到标识 "QQ_NT DB"')
    i = idx + len(NT_DB_MARKER)
    n = len(header)
    while i < n:
        while i < n and not _is_printable_ascii(header[i]):
            i += 1
        if i >= n:
            break
        buf = bytearray()
        while i < n and _is_printable_ascii(header[i]) and len(buf) < max_rand_len:
            buf.append(header[i])
            i += 1
        candidate = buf.decode("ascii", "ignore").strip()
        if len(candidate) >= 6 and candidate.isalnum():
            return candidate
    raise RuntimeError("rand 解析失败（标识存在但未找到符合规则的字符串）")


def extract_cipher_hmac_algorithm_hint(header: bytes) -> str | None:
    """
    头部字符串扫描，提取可选 HMAC 算法提示：
    - HMAC_SHA1 / HMAC_SHA256 / HMAC_SHA512
    """
    s = header.decode("iso-8859-1", "ignore")
    if "HMAC_SHA1" in s:
        return "HMAC_SHA1"
    if "HMAC_SHA256" in s:
        return "HMAC_SHA256"
    if "HMAC_SHA512" in s:
        return "HMAC_SHA512"
    return None


def detect_plaintext_header_size(
    nt_msg_db_path: os.PathLike[str] | str,
    *,
    max_scan_bytes: int = 32 * 1024,
    default: int = 1024,
) -> int:
    """
    移植 Android 端 Kotlin 逻辑：侦测 NTQQ 明文头长度（用于 cipher_plaintext_header_size）。

    优先级：
    1) 若文件头伪装为 SQLite header，并把 pageSize 字段写成头长度，则优先采用
    2) 否则扫描前 32KB，找到 "SQLite format 3\\0" 出现位置，并按对齐规则返回
    3) 兜底返回 default（默认 1024）
    """
    path = Path(nt_msg_db_path)
    if not path.exists():
        raise FileNotFoundError(f"nt_msg.db 不存在：{path}")
    if not path.is_file():
        raise ValueError(f"nt_msg.db 不是文件：{path}")

    try:
        prefix = read_file_header(path, 32)
        if len(prefix) >= 18:
            magic = prefix[:16]
            looks_like_sqlite_header = magic in (SQLITE_NT_HEADER_MAGIC, SQLITE_FILE_MAGIC)
            if looks_like_sqlite_header:
                hi = prefix[16] & 0xFF
                lo = prefix[17] & 0xFF
                page_size = (hi << 8) | lo
                effective = 65536 if page_size == 1 else page_size
                if 512 <= effective <= 65536 and effective % 512 == 0:
                    return int(effective)
    except OSError:
        # 读不到前缀时不直接失败，继续走 scan/兜底
        pass

    scan = read_file_header(path, max_scan_bytes)
    idx = scan.find(SQLITE_FILE_MAGIC)
    if idx <= 0:
        return int(default)
    aligned = (idx % 512 == 0) or (idx % 1024 == 0)
    if not aligned:
        return int(default)
    if idx < 512 or idx > 65536:
        return int(default)
    return int(idx)


def derive_from_paths(
    *,
    beacon_db_path: os.PathLike[str] | str,
    nt_msg_db_path: os.PathLike[str] | str,
    nt_uid: str | None = None,
    header_bytes_to_read: int = 4096,
) -> NtqqDerivationResult:
    """
    一站式推导（只负责计算，不负责打开 SQLCipher）。
    """
    nt_uid_value = nt_uid.strip() if nt_uid else read_nt_uid_from_beacon_db(beacon_db_path)
    if not nt_uid_value:
        raise RuntimeError("nt_uid 为空")

    qq_uid_hash = derive_qq_uid_hash(nt_uid_value)
    qq_path_hash = derive_qq_path_hash(qq_uid_hash)

    header = read_file_header(nt_msg_db_path, header_bytes_to_read)
    rand = extract_rand_from_nt_msg_db_header(header)
    hmac_hint = extract_cipher_hmac_algorithm_hint(header)
    plaintext_header_size = detect_plaintext_header_size(nt_msg_db_path)
    key = derive_sqlcipher_key(qq_uid_hash, rand)

    return NtqqDerivationResult(
        nt_uid=nt_uid_value,
        qq_uid_hash=qq_uid_hash,
        qq_path_hash=qq_path_hash,
        rand=rand,
        cipher_hmac_algorithm_hint=hmac_hint,
        plaintext_header_size=plaintext_header_size,
        key=key,
    )


UID_REGEX = re.compile(r"""["']uid["']\s*:\s*["'](u_[A-Za-z0-9_-]{6,})["']""")
UID_DIR_ENTRY_REGEX = re.compile(r"""^(\d+)###(u_[A-Za-z0-9_-]{6,})$""")


def scan_nt_uid_candidates_in_file(file_path: os.PathLike[str] | str, *, max_bytes: int = 16 * 1024 * 1024) -> set[str]:
    """
    兜底：从文件中按正则扫描 nt_uid（只读前 max_bytes）。
    - 主要用于 beacon_db 无法打开/结构变化时的弱匹配手段
    """
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        return set()
    try:
        data = read_file_header(path, max_bytes)
    except OSError:
        return set()
    try:
        s = data.decode("utf-8", "ignore")
    except Exception:
        return set()
    return set(m.group(1) for m in UID_REGEX.finditer(s))


def scan_nt_uid_candidates_in_uid_dir(qq_app_dir: os.PathLike[str] | str) -> list[tuple[int, str]]:
    """
    从 QQ 目录 `files/uid/` 扫描 nt_uid 候选。

    该目录常见条目形如：`<uin>###<nt_uid>`（文件本体通常为空），比 beacon_db 更稳定。
    """
    app = Path(qq_app_dir)
    uid_dir = app / "files" / "uid"
    if not (uid_dir.exists() and uid_dir.is_dir()):
        return []

    out: list[tuple[int, str]] = []
    try:
        for p in uid_dir.iterdir():
            if not p.is_file():
                continue
            m = UID_DIR_ENTRY_REGEX.match(p.name)
            if not m:
                continue
            try:
                uin = int(m.group(1))
            except Exception:
                continue
            nt_uid = m.group(2)
            out.append((uin, nt_uid))
    except OSError:
        return []

    # 去重保持顺序（同一 uid 可能存在重复 entry）
    seen = set()
    uniq: list[tuple[int, str]] = []
    for uin, nt_uid in out:
        if nt_uid in seen:
            continue
        seen.add(nt_uid)
        uniq.append((uin, nt_uid))
    return uniq


def try_extract_path_hash_from_nt_msg_db_path(nt_msg_db_path: os.PathLike[str] | str) -> str | None:
    """
    从 nt_msg.db 路径中提取 `nt_qq_<pathHash>` 中的 pathHash。
    """
    p = Path(nt_msg_db_path)
    for parent in p.parents:
        name = parent.name
        if name.startswith("nt_qq_") and len(name) > len("nt_qq_"):
            return name[len("nt_qq_") :]
    return None


def iter_qq_app_dir_candidates() -> Iterable[Path]:
    """
    轻量枚举 QQ App 数据目录候选（需要相应权限）：
    - /data/user/<id>/com.tencent.mobileqq
    - /data/user_de/<id>/com.tencent.mobileqq
    - /data/data/com.tencent.mobileqq（legacy）
    """
    out: list[Path] = []

    def add(p: str) -> None:
        pp = Path(p)
        if pp.exists() and pp.is_dir():
            out.append(pp)

    add("/data/user/0/com.tencent.mobileqq")
    add("/data/user_de/0/com.tencent.mobileqq")
    add("/data/data/com.tencent.mobileqq")

    for root in ("/data/user", "/data/user_de"):
        try:
            for child in Path(root).iterdir():
                if not child.is_dir():
                    continue
                if not child.name.isdigit():
                    continue
                add(str(child / "com.tencent.mobileqq"))
        except OSError:
            continue

    # 去重保持顺序
    seen = set()
    for p in out:
        s = str(p)
        if s in seen:
            continue
        seen.add(s)
        yield p
