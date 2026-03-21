from __future__ import annotations

import base64
import os
import queue
import re
import threading
import time
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .app_config import AppConfig
from . import ntqq_key
from .message_adapter import adapt
from .proto_text import extract_best_text
from .sqlcipher import CipherConfig, SqlCipherBackend, choose_backend


@dataclass(frozen=True, slots=True)
class ServiceStatus:
    ready: bool
    backend: str | None
    db_path: str | None
    beacon_db_path: str | None
    nt_uid_masked: str | None
    rand_masked: str | None
    key_masked: str | None
    hmac: str | None
    plaintext_header_size: int | None
    error: str | None

    # 媒体索引（用于把消息里的 md5 文件名映射到本地 Cache_* 文件）
    media_index_running: bool
    media_index_indexed: int
    media_index_scanned: int
    media_index_errors: int


@dataclass(frozen=True, slots=True)
class SessionRow:
    rowid: int
    chat_type: int
    peer_uid: str | None
    peer_uin_alt: int | None
    peer_uin: int | None
    conv_uin: int | None
    conv_id: int | None
    session_id: int | None
    last_seq: int | None
    last_msg_id: int | None
    last_time: int
    avatar_path: str | None
    send_nick_name: str | None
    display_name: str | None
    remark_name: str | None
    group_nick_name: str | None
    last_message_hex_prefix: str | None


@dataclass(frozen=True, slots=True)
class MessageSource:
    table: str
    where_sql: str
    where_args: list[Any]
    time_column: str | None
    columns: set[str]


@dataclass(frozen=True, slots=True)
class MediaExtract:
    """消息体里解析出来的媒体信息（仅用于 UI 展示/二次解析）。

    说明：
    - `ref` 可能是本地路径，也可能是 download URL（通常缺 rkey，不一定可用）
    - `src` 是可直接用于 <img>/<video> 的地址（命中本地缓存才会有）
    - `md5` 用于后续按需解析本地 Cache_*（消息里常见 <md5>.jpg，但本地文件名不是 md5）
    """

    kind: str | None
    ref: str | None
    src: str | None
    md5: str | None
    specs: list[int]
    remote_needs_rkey: bool
    fileid: str | None = None
    expected_size: int | None = None
    sha1: str | None = None
    appid: int | None = None


def _qident(name: str) -> str:
    """
    SQLite 标识符安全引用：使用方括号。

    背景：Termux / SQLCipher 的 sqlite shell 常启用 DQS（双引号字符串），
    会导致 `"40010"` 在 SELECT/WHERE 中被当作字符串常量，而不是列名，
    进而出现“命中不到消息/字段全是常量”的严重误判。
    """

    return "[" + str(name).replace("]", "]]") + "]"


def _mask(s: str, *, left: int = 6, right: int = 4) -> str:
    if s is None:
        return None  # type: ignore[return-value]
    if len(s) <= left + right + 3:
        return s
    return f"{s[:left]}...{s[-right:]}"


def _int_or_none(v: Any) -> int | None:
    if v is None:
        return None
    try:
        x = int(v)
    except Exception:
        return None
    return x


def _str_or_none(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s if s else None


def _hex_to_bytes(hex_str: str | None) -> bytes | None:
    if not hex_str:
        return None
    s = str(hex_str).strip()
    if not s:
        return None
    # sqlite hex() 输出大写十六进制；允许有空白
    s = "".join(ch for ch in s if ch.strip())
    try:
        return bytes.fromhex(s)
    except Exception:
        return None


def _bytes_to_ascii_lower_probe(data: bytes | None, *, max_chars: int = 2048) -> str | None:
    if not data:
        return None
    n = min(len(data), max_chars)
    out = []
    for b in data[:n]:
        if 0x30 <= b <= 0x39:
            out.append(chr(b))
        elif 0x41 <= b <= 0x5A:
            out.append(chr(b + 0x20))
        elif 0x61 <= b <= 0x7A:
            out.append(chr(b))
        elif b in (0x2E, 0x2F, 0x3A, 0x5F, 0x2D, 0x40):  # . / : _ - @
            out.append(chr(b))
        else:
            out.append(" ")
    return "".join(out)


def _extract_utf8_attr_value(data: bytes | None, *, attr_name: bytes, max_value_bytes: int = 80) -> str | None:
    """
    从 bytes 中抽取形如：attr="...（utf-8）" 的值。

    用途：
    - 某些 group 消息行里 40090/40093 为空，但 40800 内含 <qq ... nm="昵称"/> 可作为“发送者显示名”。
    - 只扫前缀（调用方传入的是 BLOB prefix），避免慢与风险。
    """
    if not data:
        return None
    marker = attr_name + b'="'
    i = data.find(marker)
    if i < 0:
        return None
    start = i + len(marker)
    end = data.find(b'"', start)
    if end < 0 or end <= start:
        return None
    raw = data[start:end][: max(1, int(max_value_bytes))]
    try:
        s = raw.decode("utf-8", errors="strict")
    except Exception:
        s = raw.decode("utf-8", errors="ignore")
    s = s.strip()
    return s or None


_IMG_EXT_RE = re.compile(r"\.(jpe?g|png|gif|webp|bmp)(?:$|[?#\"'\\s])", re.IGNORECASE)

_MEDIA_EXT_RE = re.compile(r"\.(jpe?g|png|gif|webp|bmp|mp4|mov|mkv|3gp|webm|amr|silk|opus|mp3|m4a|aac|wav|flac)(?:$|[?#\"'\s])", re.IGNORECASE)


def _extract_first_media_ref(blob: bytes | None, *, max_scan: int = 4096) -> str | None:
    """
    从消息内容前缀里提取“可预览的媒体引用”（尽量轻量）：
    - 优先 <img src="..."> 的 src
    - 其次扫描 http(s) URL 或本地路径中带图片扩展名的 token
    """
    if not blob:
        return None

    data = blob[: max(64, min(int(max_scan), len(blob)))]

    # 1) XML/gtip 常见：img src="..."
    src = _extract_utf8_attr_value(data, attr_name=b"src", max_value_bytes=320)
    if src and _MEDIA_EXT_RE.search(src):
        return src

    # 2) 扫描 token：找出包含媒体扩展名的可见 ASCII 片段（图片/视频）
    lower = data.lower()
    exts = [b".jpg", b".jpeg", b".png", b".gif", b".webp", b".bmp", b".mp4", b".mov", b".mkv", b".3gp", b".webm", b".amr", b".silk", b".opus", b".mp3", b".m4a", b".aac", b".wav", b".flac"]
    for ext in exts:
        idx = lower.find(ext)
        if idx < 0:
            continue

        # 向两侧扩展，抽取“像 URL/路径”的 token
        start = idx
        while start > 0:
            b = data[start - 1]
            # 只接受可见 ASCII 作为 token 的组成部分（避免把 proto 的控制字节拼进路径里）
            if b < 0x20 or b > 0x7E:
                break
            if b in b" \r\n\t\"'<>":
                break
            start -= 1
        end = idx + len(ext)
        while end < len(data):
            b = data[end]
            if b < 0x20 or b > 0x7E:
                break
            if b in b" \r\n\t\"'<>":
                break
            end += 1

        raw = data[start:end]
        if not raw:
            continue
        try:
            token = raw.decode("utf-8", errors="strict").strip()
        except Exception:
            token = raw.decode("utf-8", errors="ignore").strip()
        if not token:
            continue

        # 仅接受：http(s) 或绝对路径 或 file://
        if token.startswith(("http://", "https://", "/")) or token.startswith("file://"):
            return token

    return None


def _media_ref_to_src(ref: str) -> str | None:
    """
    将媒体引用转换为可用于 Web UI 的 src：
    - http(s) 直接返回（浏览器直连）
    - file:// 或绝对路径：走 /media?path=... 由后端只读代理（需要 root）
    """
    if not ref:
        return None
    s = ref.strip()
    if not s:
        return None
    if s.startswith(("http://", "https://")):
        return s
    path = s
    if path.startswith("file://"):
        path = path[len("file://") :]
    if path.startswith("/"):
        return "/media?path=" + quote(path, safe="")
    return None




_MEDIA_EXT_IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
_MEDIA_EXT_VIDEO = {".mp4", ".mov", ".mkv", ".3gp", ".webm"}
_MEDIA_EXT_AUDIO = {".amr", ".silk", ".opus", ".mp3", ".m4a", ".aac", ".wav", ".flac"}

# 形如：0B1381C93F0AA67868FDBC7EEF2CCE18.jpg / a9b452..._750.jpg
_MD5_NAME_RE = re.compile(
    rb"([0-9A-Fa-f]{32})(?:_([0-9]{1,4}))?\.(jpe?g|png|gif|webp|bmp|mp4|mov|mkv|3gp|webm|amr|silk|opus|mp3|m4a|aac|wav|flac)",
)

# 形如：Cache_-1011be5950a9372b（外置 diskcache 常见），通常无扩展名
_CACHE_NAME_RE = re.compile(rb"(cache_[0-9a-zA-Z_-]{6,96})", re.IGNORECASE)

# 形如：/download?appid=1406&fileid=...&spec=720
_DOWNLOAD_RE = re.compile(
    rb"/download\?appid=(\d+)&fileid=([A-Za-z0-9_-]+)&spec=(\d+)",
)

_RKEY_RE = re.compile(rb"rkey=([A-Za-z0-9_-]{10,})")


@dataclass(frozen=True, slots=True)
class FileIdInfo:
    """解析 download fileid（base64url protobuf）得到的关键字段。"""

    appid: int | None
    size: int | None
    md5: str | None  # 32 hex
    sha1: str | None  # 40 hex
    env: str | None


_FILEID_TEXT_RE = re.compile(r"^[A-Za-z0-9_-]{20,260}$")


def _read_proto_varint(buf: bytes, i: int) -> tuple[int, int] | None:
    """protobuf varint 解码（无 schema）。返回 (value, next_index)。"""

    shift = 0
    v = 0
    n = len(buf)
    while i < n and shift < 64:
        b0 = buf[i]
        i += 1
        v |= (b0 & 0x7F) << shift
        if (b0 & 0x80) == 0:
            return v, i
        shift += 7
    return None


@lru_cache(maxsize=4096)
def parse_ntqq_download_fileid(fileid: str) -> FileIdInfo | None:
    """解析 NTQQ `/download?...&fileid=...` 的 fileid，提取 appid/size/md5/sha1 等信息。

    观察到的典型结构（无 schema 的启发式解析）：
    - field 4 (varint) = appid（例：1407）
    - field 3 (varint) = size（字节数）
    - field 11 (len=16) = md5 bytes
    - field 2  (len=20) = sha1 bytes
    - field 6  (len=4)  = env（例：prod）
    """

    s = (fileid or "").strip()
    if not s or not _FILEID_TEXT_RE.fullmatch(s):
        return None

    # base64url 解码（补齐 padding）
    pad = "=" * ((4 - (len(s) % 4)) % 4)
    try:
        raw = base64.urlsafe_b64decode(s + pad)
    except Exception:
        return None

    # fileid 通常很短（< 128B），这里限制上限避免恶意输入拖垮 CPU
    if not raw or len(raw) > 512:
        return None

    appid: int | None = None
    size: int | None = None
    md5_hex: str | None = None
    sha1_hex: str | None = None
    env: str | None = None

    i = 0
    steps = 0
    n = len(raw)
    while i < n and steps < 80:
        steps += 1
        tag = _read_proto_varint(raw, i)
        if tag is None:
            break
        key, i = tag
        field_num = int(key >> 3)
        wire_type = int(key & 0x7)

        if wire_type == 0:
            v = _read_proto_varint(raw, i)
            if v is None:
                break
            val, i = v
            if field_num == 4:
                try:
                    appid = int(val)
                except Exception:
                    pass
            elif field_num == 3:
                try:
                    size = int(val)
                except Exception:
                    pass
            continue

        if wire_type == 2:
            ln0 = _read_proto_varint(raw, i)
            if ln0 is None:
                break
            ln, i = ln0
            ln_i = int(ln)
            if ln_i < 0 or (i + ln_i) > n:
                break
            data = raw[i : i + ln_i]
            i += ln_i

            if field_num == 11 and len(data) == 16:
                md5_hex = data.hex().lower()
            elif field_num == 2 and len(data) == 20:
                sha1_hex = data.hex().lower()
            elif field_num == 6 and 1 <= len(data) <= 16:
                try:
                    t = data.decode("utf-8", errors="strict").strip()
                except Exception:
                    t = data.decode("utf-8", errors="ignore").strip()
                if t and all(32 <= ord(ch) <= 126 for ch in t):
                    env = t
            continue

        # 其它 wire type：fileid 中暂未观察到，直接退出
        break

    if appid is None and size is None and md5_hex is None and sha1_hex is None and env is None:
        return None
    return FileIdInfo(appid=appid, size=size, md5=md5_hex, sha1=sha1_hex, env=env)


def _infer_media_kind_from_ext(ext: str) -> str | None:
    e = (ext or "").lower()
    if e in _MEDIA_EXT_IMAGE:
        return "image"
    if e in _MEDIA_EXT_VIDEO:
        return "video"
    if e in _MEDIA_EXT_AUDIO:
        return "audio"
    return None
def _infer_media_kind_from_ref(ref: str) -> str | None:
    if not ref:
        return None
    s = ref.strip()
    if not s:
        return None
    # http(s)/file/path 都可直接用 Path.suffix 推断
    try:
        ext = Path(s).suffix
    except Exception:
        ext = ""
    return _infer_media_kind_from_ext(ext)


def _extract_rkey(blob: bytes | None) -> str | None:
    if not blob:
        return None
    m = _RKEY_RE.search(blob)
    if not m:
        return None
    try:
        return m.group(1).decode("utf-8", errors="strict")
    except Exception:
        return m.group(1).decode("utf-8", errors="ignore")


def _extract_download_rel_and_specs(blob: bytes | None) -> tuple[str | None, list[int]]:
    if not blob:
        return None, []
    matches = list(_DOWNLOAD_RE.finditer(blob))
    if not matches:
        return None, []

    # 同一条消息里可能会出现多个 spec（如 198/720），取最大 spec。
    appid = matches[0].group(1).decode("ascii", errors="ignore")
    fileid = matches[0].group(2).decode("ascii", errors="ignore")
    specs: list[int] = []
    for m in matches:
        try:
            specs.append(int(m.group(3)))
        except Exception:
            continue
    spec = max(specs) if specs else 0
    rel = f"/download?appid={appid}&fileid={fileid}&spec={spec if spec > 0 else 0}"
    return rel, specs


def _download_rel_to_url(rel: str, rkey: str | None) -> str:
    base = "https://multimedia.nt.qq.com.cn"
    url = base + (rel or "")
    if rkey and "rkey=" not in url:
        url += ("&" if "?" in url else "?") + "rkey=" + rkey
    return url


def _extract_md5_filenames(blob: bytes | None, *, max_items: int = 4) -> list[str]:
    if not blob:
        return []
    out: list[str] = []
    for m in _MD5_NAME_RE.finditer(blob):
        if len(out) >= max(1, int(max_items)):
            break
        md5 = m.group(1).decode("ascii", errors="ignore")
        suf = m.group(2).decode("ascii", errors="ignore") if m.group(2) else ""
        ext = m.group(3).decode("ascii", errors="ignore")
        name = f"{md5}{('_' + suf) if suf else ''}.{ext}".lower()
        if name not in out:
            out.append(name)
    return out


def _base_md5_from_filename(name: str | None) -> str | None:
    """从 `<md5>_<spec>.jpg` / `<md5>.jpg` 提取 base md5（32hex, lower）。"""

    s = (name or "").strip().lower()
    if not s:
        return None
    stem = s.split(".", 1)[0]
    base = stem.split("_", 1)[0]
    if re.fullmatch(r"[0-9a-f]{32}", base):
        return base
    return None


def _extract_cache_names(blob: bytes | None, *, max_items: int = 6) -> list[str]:
    if not blob:
        return []
    out: list[str] = []
    data = blob[:4096]
    for m in _CACHE_NAME_RE.finditer(data):
        if len(out) >= max(1, int(max_items)):
            break
        raw = m.group(1)
        try:
            s = raw.decode("utf-8", errors="strict")
        except Exception:
            s = raw.decode("utf-8", errors="ignore")
        s = s.strip()
        if not s:
            continue
        if s not in out:
            out.append(s)
    return out


def _infer_media_kind_from_file_magic(p: Path) -> str | None:
    """用文件魔数推断媒体类型（处理无扩展名的 Cache_* 等）。"""

    try:
        with p.open("rb") as f:
            head = f.read(64)
    except Exception:
        return None

    # 图片
    if len(head) >= 3 and head[:3] == b"\xFF\xD8\xFF":
        return "image"
    if len(head) >= 8 and head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image"
    if len(head) >= 6 and (head[:6] == b"GIF87a" or head[:6] == b"GIF89a"):
        return "image"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image"

    # 视频（MP4/MOV/3GP 等通常包含 ftyp box）
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video"

    # 音频
    if head.startswith((b"#!AMR", b"#!SILK")):
        return "audio"
    if len(head) >= 4 and head[:4] == b"OggS":
        return "audio"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio"
    if len(head) >= 4 and head[:4] == b"fLaC":
        return "audio"
    if len(head) >= 3 and head[:3] == b"ID3":
        return "audio"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return "audio"

    return None


def _is_likely_peer_uin_alt(value: int) -> bool:
    return value >= 10_000


def _is_likely_group_conv(conv_id: int | None, conv_uin: int | None) -> bool:
    """
    旧启发式：convId 高位包含类型位。

    注意：该规则在一些样本中更像“消息 UID/序列”的编码，而非会话维度的 groupId。
    当前仅保留用于调试展示（不再作为核心映射依据）。
    """

    if not conv_id or not conv_uin:
        return False
    if conv_id <= 0 or conv_uin <= 0:
        return False
    high = conv_id >> 56
    if high != 1:
        return False
    low_mask = (1 << 56) - 1
    low = conv_id & low_mask
    return low == conv_uin


class NtqqDbService:
    """
    Web 端“只读调试服务”：
    - 负责定位 beacon_db/nt_msg.db
    - 推导 key + 打开 SQLCipher（backend 自动择优）
    - 提供会话/消息/表结构查询（尽量 Keyset Paging）
    """

    def __init__(self, *, cfg: AppConfig | None = None) -> None:
        self._lock = threading.RLock()

        # 配置优先于环境变量（支持 WebUI 动态修改并持久化）。
        self._cfg = cfg
        if cfg is not None:
            self._env_db_path = (cfg.db_path or "").strip()
            self._env_beacon_path = (cfg.beacon_db_path or "").strip()
            self._env_nt_uid = (cfg.nt_uid or "").strip()
            self._env_key = (cfg.key or "").strip()
            self._env_hmac = (cfg.hmac or "").strip()
            self._env_plaintext_header_size = (cfg.plaintext_header_size or "").strip()
        else:
            # 兼容旧用法：仅环境变量
            self._env_db_path = os.getenv("QQDX_DB_PATH") or ""
            self._env_beacon_path = os.getenv("QQDX_BEACON_DB_PATH") or ""
            self._env_nt_uid = os.getenv("QQDX_NT_UID") or ""
            self._env_key = os.getenv("QQDX_KEY") or ""
            self._env_hmac = os.getenv("QQDX_HMAC") or ""
            self._env_plaintext_header_size = os.getenv("QQDX_PLAINTEXT_HEADER_SIZE") or ""

        self._backend: SqlCipherBackend | None = None
        self._backend_name: str | None = None
        self._derive: ntqq_key.NtqqDerivationResult | None = None
        self._cipher_config: CipherConfig | None = None
        self._db_path: Path | None = None
        self._beacon_path: Path | None = None
        self._nt_db_dir: Path | None = None
        self._error: str | None = None

        # Side DBs（同目录，通常与 nt_msg.db 使用相同 key）：用于群名/媒体索引等增强展示。
        # 注意：仍然必须只读打开（SqlCipherBackend 内部已强制 ro + query_only）。
        self._group_info_backend: SqlCipherBackend | None = None
        self._files_in_chat_backend: SqlCipherBackend | None = None
        self._buddy_msg_fts_backend: SqlCipherBackend | None = None
        self._group_msg_fts_backend: SqlCipherBackend | None = None
        self._profile_info_backend: SqlCipherBackend | None = None

        # 映射缓存：避免频繁跨库查询
        self._group_name_cache: dict[int, str | None] = {}
        self._group_member_name_cache: dict[tuple[int, str], str | None] = {}
        self._uid_display_name_cache: dict[str, str | None] = {}
        self._c2c_peer_uid_by_conv_key_cache: dict[int, str | None] = {}

        self._schema_cache: dict[str, set[str]] = {}
        self._table_exists_cache: dict[str, bool] = {}
        self._message_source_cache: dict[int, MessageSource] = {}
        self._malformed_message_sessions: set[int] = set()
        self._malformed_message_virtual_sessions: set[str] = set()

        # 媒体路径解析缓存（只读）：用于图片/视频本地预览
        self._media_path_cache: dict[str, str | None] = {}
        self._media_dirs: list[Path] = []

        # 媒体内容哈希索引：md5(hex,lower) -> 本地文件路径
        # 用于解决：消息里给的是 <md5>.jpg，但本地实际缓存为无扩展名的 Cache_* 文件。
        self._media_md5_index: dict[str, str] = {}
        # md5 miss 负缓存（避免同一张图反复触发扫描）
        self._media_md5_negative: dict[str, float] = {}
        # 按需解析队列（单线程后台扫描，避免抢占 I/O）
        self._media_scan_queue: queue.Queue[str] = queue.Queue()
        self._media_scan_pending: set[str] = set()
        # 扫描提示：md5 -> {expected_size, kind, ...}（仅在手动触发深度解析时写入）
        self._media_scan_hints: dict[str, dict[str, Any]] = {}
        self._media_scan_stop: threading.Event = threading.Event()
        self._media_index_running: bool = False
        self._media_index_scanned: int = 0
        self._media_index_errors: int = 0
        self._media_index_started_at: float = 0.0
        self._media_index_finished_at: float = 0.0

        # 扫描预算（按需解析：每个 md5 一个小预算，避免“点开会话就扫盘”）
        if cfg is not None:
            self._media_scan_max_files = max(200, int(cfg.media_scan_max_files or 20000))
            self._media_scan_max_seconds = max(0.2, float(cfg.media_scan_max_seconds or 6.0))
            self._media_negative_ttl_s = max(1.0, float(cfg.media_negative_ttl_s or 120.0))
        else:
            self._media_scan_max_files = int(os.getenv("QQDX_MEDIA_SCAN_MAX_FILES") or "20000")
            self._media_scan_max_seconds = float(os.getenv("QQDX_MEDIA_SCAN_MAX_SECONDS") or "6.0")
            self._media_negative_ttl_s = float(os.getenv("QQDX_MEDIA_NEGATIVE_TTL_S") or "120")

    def close(self) -> None:
        with self._lock:
            try:
                self._media_scan_stop.set()
            except Exception:
                pass
            if self._backend is not None:
                try:
                    self._backend.close()
                except Exception:
                    pass
            if self._group_info_backend is not None:
                try:
                    self._group_info_backend.close()
                except Exception:
                    pass
            if self._files_in_chat_backend is not None:
                try:
                    self._files_in_chat_backend.close()
                except Exception:
                    pass
            if self._buddy_msg_fts_backend is not None:
                try:
                    self._buddy_msg_fts_backend.close()
                except Exception:
                    pass
            if self._group_msg_fts_backend is not None:
                try:
                    self._group_msg_fts_backend.close()
                except Exception:
                    pass
            if self._profile_info_backend is not None:
                try:
                    self._profile_info_backend.close()
                except Exception:
                    pass
            self._backend = None
            self._backend_name = None
            self._derive = None
            self._cipher_config = None
            self._db_path = None
            self._beacon_path = None
            self._nt_db_dir = None
            self._error = None
            self._group_info_backend = None
            self._files_in_chat_backend = None
            self._buddy_msg_fts_backend = None
            self._group_msg_fts_backend = None
            self._profile_info_backend = None
            self._schema_cache.clear()
            self._table_exists_cache.clear()
            self._message_source_cache.clear()
            self._malformed_message_sessions.clear()
            self._malformed_message_virtual_sessions.clear()
            self._group_name_cache.clear()
            self._group_member_name_cache.clear()
            self._uid_display_name_cache.clear()
            self._c2c_peer_uid_by_conv_key_cache.clear()
            self._media_path_cache.clear()
            self._media_dirs.clear()
            self._media_md5_index.clear()
            self._media_md5_negative.clear()
            self._media_scan_pending.clear()
            self._media_scan_hints.clear()
            self._media_scan_queue = queue.Queue()
            self._media_scan_stop = threading.Event()
            self._media_index_running = False
            self._media_index_scanned = 0
            self._media_index_errors = 0
            self._media_index_started_at = 0.0
            self._media_index_finished_at = 0.0

    def status(self) -> ServiceStatus:
        with self._lock:
            d = self._derive
            return ServiceStatus(
                ready=self._backend is not None,
                backend=self._backend_name,
                db_path=str(self._db_path) if self._db_path else None,
                beacon_db_path=str(self._beacon_path) if self._beacon_path else None,
                nt_uid_masked=_mask(d.nt_uid) if d else None,
                rand_masked=_mask(d.rand) if d else None,
                key_masked=_mask(d.key) if d else None,
                hmac=(self._env_hmac.strip() or (d.cipher_hmac_algorithm_hint if d else None) or None),
                plaintext_header_size=(int(self._env_plaintext_header_size) if self._env_plaintext_header_size.strip().isdigit() else (d.plaintext_header_size if d else None)),
                error=self._error,
                media_index_running=bool(self._media_index_running),
                media_index_indexed=int(len(self._media_md5_index)),
                media_index_scanned=int(self._media_index_scanned),
                media_index_errors=int(self._media_index_errors),
            )

    def diagnostics_media_dirs(self, *, limit: int = 80) -> dict[str, Any]:
        """
        诊断用：返回媒体扫描目录列表（用于排查“图片一直 miss/深度解析找不到”）。

        说明：
        - 仅做目录探测（exists/is_dir），不递归扫描
        - limit 用于避免页面/JSON 过大
        """
        try:
            lim = max(1, min(int(limit), 400))
        except Exception:
            lim = 80
        dirs = self._ensure_media_dirs()
        return {"total": int(len(dirs)), "items": [str(p) for p in dirs[:lim]]}

    def ensure_ready(self) -> None:
        with self._lock:
            if self._backend is not None:
                return
            self._error = None

            try:
                beacon, db, nt_uid = self._discover_paths()
                self._beacon_path = beacon
                self._db_path = db
                self._nt_db_dir = db.parent if db else None

                # 1) key 推导（可被 env 覆盖）
                if self._env_key.strip():
                    # 显式 key：仍然尽量读取 header 做 hmac/plaintext_header_size 提示
                    header = ntqq_key.read_file_header(db, 4096)
                    rand = ntqq_key.extract_rand_from_nt_msg_db_header(header)
                    hmac_hint = ntqq_key.extract_cipher_hmac_algorithm_hint(header)
                    header_size = ntqq_key.detect_plaintext_header_size(db)
                    qq_uid_hash = ntqq_key.derive_qq_uid_hash(nt_uid)
                    qq_path_hash = ntqq_key.derive_qq_path_hash(qq_uid_hash)
                    self._derive = ntqq_key.NtqqDerivationResult(
                        nt_uid=nt_uid,
                        qq_uid_hash=qq_uid_hash,
                        qq_path_hash=qq_path_hash,
                        rand=rand,
                        cipher_hmac_algorithm_hint=hmac_hint,
                        plaintext_header_size=header_size,
                        key=self._env_key.strip(),
                    )
                else:
                    self._derive = ntqq_key.derive_from_paths(
                        beacon_db_path=beacon,
                        nt_msg_db_path=db,
                        nt_uid=nt_uid,
                    )

                d = self._derive
                assert d is not None

                # 2) SQLCipher backend 打开
                hmac = (self._env_hmac.strip() or d.cipher_hmac_algorithm_hint or "").strip() or None
                plaintext_header_size = (
                    int(self._env_plaintext_header_size)
                    if self._env_plaintext_header_size.strip().isdigit()
                    else d.plaintext_header_size
                )
                cfg = CipherConfig(
                    hmac_algorithm=hmac,
                    plaintext_header_size=plaintext_header_size,
                )
                self._backend = choose_backend(db_path=db, key=d.key, config=cfg)
                self._backend_name = self._backend.__class__.__name__
                self._cipher_config = cfg

                # 媒体索引：绝不在启动阶段做全量扫描。
                # 图片/视频通过前端懒加载触发 /api/media/resolve 按需解析。
            except Exception as e:
                self._error = f"{type(e).__name__}: {e}"
                self._backend = None
                self._backend_name = None
                self._cipher_config = None
                raise


    def _side_db_path(self, filename: str) -> Path | None:
        """同目录 side db 定位（只做存在性检查，不做扫描）。"""

        name = (filename or "").strip()
        if not name:
            return None
        base = self._nt_db_dir
        if base is None:
            return None
        p = base / name
        try:
            if p.exists() and p.is_file():
                return p
        except Exception:
            return None
        return None

    def _ensure_side_backend(self, *, kind: str) -> SqlCipherBackend | None:
        """按需打开 side db backend（只读）。"""

        with self._lock:
            if kind == "group_info":
                if self._group_info_backend is not None:
                    return self._group_info_backend
                path = self._side_db_path("group_info.db")
            elif kind == "files_in_chat":
                if self._files_in_chat_backend is not None:
                    return self._files_in_chat_backend
                path = self._side_db_path("files_in_chat.db")
            elif kind == "buddy_msg_fts":
                if self._buddy_msg_fts_backend is not None:
                    return self._buddy_msg_fts_backend
                path = self._side_db_path("buddy_msg_fts.db")
            elif kind == "group_msg_fts":
                if self._group_msg_fts_backend is not None:
                    return self._group_msg_fts_backend
                path = self._side_db_path("group_msg_fts.db")
            elif kind == "profile_info":
                if self._profile_info_backend is not None:
                    return self._profile_info_backend
                path = self._side_db_path("profile_info.db")
            else:
                raise ValueError(f"未知 side db kind: {kind}")

            if path is None:
                return None
            if self._derive is None or self._cipher_config is None:
                self.ensure_ready()
            assert self._derive is not None
            assert self._cipher_config is not None

            backend = choose_backend(db_path=path, key=self._derive.key, config=self._cipher_config)
            if kind == "group_info":
                self._group_info_backend = backend
            elif kind == "files_in_chat":
                self._files_in_chat_backend = backend
            elif kind == "buddy_msg_fts":
                self._buddy_msg_fts_backend = backend
            elif kind == "group_msg_fts":
                self._group_msg_fts_backend = backend
            elif kind == "profile_info":
                self._profile_info_backend = backend
            return backend

    def get_uid_display_name(self, uid: str | None) -> str | None:
        """通过 profile_info.db 映射 uid -> 昵称（仅用于 UI 展示）。

        说明：
        - profile_info_v6.[1000] = uid
        - profile_info_v6.[20002] = nick
        """

        u = (uid or "").strip()
        if not u:
            return None

        with self._lock:
            if u in self._uid_display_name_cache:
                return self._uid_display_name_cache.get(u)

        backend = self._ensure_side_backend(kind="profile_info")
        if backend is None:
            with self._lock:
                self._uid_display_name_cache[u] = None
            return None

        name: str | None = None
        try:
            rows = backend.query(
                "SELECT [20002] AS nick FROM [profile_info_v6] WHERE [1000]=? LIMIT 1",
                [u],
            )
            raw = rows[0].get("nick") if rows else None
            name = _str_or_none(raw)
        except Exception:
            name = None

        with self._lock:
            if len(self._uid_display_name_cache) > 30_000:
                self._uid_display_name_cache.clear()
            self._uid_display_name_cache[u] = name
        return name

    def _get_c2c_peer_uid_by_conv_key(self, conv_key: int) -> str | None:
        """通过 buddy_msg_fts.db 反查 c2c convKey -> peerUid。

        约束：
        - buddy_msg_fts.db 体积通常较小，可接受按需查询
        - 若未命中/缺失 side db，则返回 None
        """

        ck = _int_or_none(conv_key)
        if ck is None or ck <= 0:
            return None

        with self._lock:
            if ck in self._c2c_peer_uid_by_conv_key_cache:
                return self._c2c_peer_uid_by_conv_key_cache.get(ck)

        backend = self._ensure_side_backend(kind="buddy_msg_fts")
        if backend is None:
            with self._lock:
                self._c2c_peer_uid_by_conv_key_cache[ck] = None
            return None

        peer_uid: str | None = None
        try:
            rows = backend.query(
                "SELECT [40021] AS peerUid FROM [buddy_msg_fts] WHERE [40027]=? ORDER BY [40050] DESC LIMIT 1",
                [int(ck)],
            )
            peer_uid = _str_or_none(rows[0].get("peerUid")) if rows else None
        except Exception:
            peer_uid = None

        with self._lock:
            if len(self._c2c_peer_uid_by_conv_key_cache) > 60_000:
                self._c2c_peer_uid_by_conv_key_cache.clear()
            self._c2c_peer_uid_by_conv_key_cache[ck] = peer_uid
        return peer_uid

    def build_virtual_session(self, *, kind: str, conv_key: int) -> dict[str, Any]:
        """构造“虚拟会话”（不依赖 recent_contact_v3_table）。

        用途：
        - 用于定位“私聊不在 recent 列表里”的会话
        - 允许通过 convKey 直接打开消息分页
        """

        k = (kind or "").strip().lower()
        ck = _int_or_none(conv_key) or 0
        if ck <= 0:
            raise ValueError("conv_key 必须 > 0")
        if k not in {"c2c", "group"}:
            raise ValueError(f"未知 kind: {kind}")

        token = f"conv:{k}:{ck}"
        if k == "group":
            title = self.get_group_name(int(ck)) or f"群 {ck}"
            return {
                "rowid": token,
                "title": title,
                "preview": "",
                "time": "",
                "peer": f"g_{ck}",
                "chat_type": 2,
                "group_uin": int(ck),
                "conv_key": int(ck),
                "is_group": True,
                "is_shadow": False,
                "is_virtual": True,
                "raw": {
                    "virtual": True,
                    "kind": "group",
                    "convKey(40027)": int(ck),
                },
            }

        peer_uid = self._get_c2c_peer_uid_by_conv_key(int(ck))
        title = self.get_uid_display_name(peer_uid) or peer_uid or f"私聊 {ck}"
        return {
            "rowid": token,
            "title": title,
            "preview": "",
            "time": "",
            "peer": peer_uid or str(ck),
            "chat_type": 1,
            "group_uin": None,
            "conv_key": int(ck),
            "is_group": False,
            "is_shadow": False,
            "is_virtual": True,
            "raw": {
                "virtual": True,
                "kind": "c2c",
                "convKey(40027)": int(ck),
                "peerUid(40021)": peer_uid,
            },
        }

    @staticmethod
    def _sanitize_group_name(name: str | None) -> str | None:
        """清理群名中的控制字符/格式标记（仅用于 UI 展示）。"""

        if not name:
            return None
        s = str(name).strip()
        if not s:
            return None

        # 常见样本："<$ÿĀ>喵喵屋<$ÿĀ>"，去掉类似 "<$...>" 包裹
        try:
            s = re.sub(r"<\$[^>]{0,48}>", "", s)
        except Exception:
            pass

        # 去掉不可打印字符
        out = []
        for ch in s:
            if ch == "\u0000":
                continue
            if ch.isprintable() or ch.isspace():
                out.append(ch)
        s2 = "".join(out).strip()
        return s2 or None

    def get_group_name(self, group_uin: int) -> str | None:
        """通过 group_info.db 映射群号 -> 群名。"""

        gid = _int_or_none(group_uin)
        if gid is None or gid <= 0:
            return None

        with self._lock:
            if gid in self._group_name_cache:
                return self._group_name_cache.get(gid)

        backend = self._ensure_side_backend(kind="group_info")
        if backend is None:
            with self._lock:
                self._group_name_cache[gid] = None
            return None

        name: str | None = None
        try:
            rows = backend.query(
                "SELECT [60007] AS group_name FROM [group_list] WHERE [60001]=? LIMIT 1",
                [int(gid)],
            )
            raw = rows[0].get("group_name") if rows else None
            name = self._sanitize_group_name(_str_or_none(raw))
        except Exception:
            name = None

        with self._lock:
            # 调试工具不做复杂 LRU：超过阈值直接清空
            if len(self._group_name_cache) > 4096:
                self._group_name_cache.clear()
            self._group_name_cache[gid] = name
        return name

    def get_group_member_name(self, group_uin: int, member_uid: str | None) -> str | None:
        """通过 group_info.db 映射 (群号, memberUid) -> 群成员显示名。

        说明：
        - 群成员表 `group_member3` 主键通常是 ([60001]=group_uin, [1000]=member_uid)，可索引命中。
        - 优先返回名片/群昵称，其次返回昵称；仅用于 UI 展示。
        """

        gid = _int_or_none(group_uin)
        uid = (member_uid or "").strip()
        if gid is None or gid <= 0 or not uid:
            return None

        key = (int(gid), uid)
        with self._lock:
            if key in self._group_member_name_cache:
                return self._group_member_name_cache.get(key)

        backend = self._ensure_side_backend(kind="group_info")
        if backend is None:
            with self._lock:
                # 缓存 miss，避免重复探测
                self._group_member_name_cache[key] = None
            return None

        name: str | None = None
        try:
            rows = backend.query(
                "SELECT [64003] AS card, [20002] AS nick "
                "FROM [group_member3] WHERE [60001]=? AND [1000]=? LIMIT 1",
                [int(gid), uid],
            )
            if rows:
                card = _str_or_none(rows[0].get("card"))
                nick = _str_or_none(rows[0].get("nick"))
                name = card or nick
                if name:
                    name = self._sanitize_group_name(name) or name
        except Exception:
            name = None

        with self._lock:
            if len(self._group_member_name_cache) > 60_000:
                self._group_member_name_cache.clear()
            self._group_member_name_cache[key] = name
        return name

    def _discover_paths(self) -> tuple[Path, Path, str]:
        """
        自动定位（可被 env 覆盖）：
        - beacon_db：/data/user*/com.tencent.mobileqq/databases/beacon_db_com.tencent.mobileqq
        - nt_uid：优先 env，否则从 beacon_db 扫描
        - nt_msg.db：/data/user*/com.tencent.mobileqq/databases/nt_db/nt_qq_<pathHash>/nt_msg.db
        """

        # 1) env 覆盖
        beacon = Path(self._env_beacon_path) if self._env_beacon_path.strip() else None
        if beacon and (not beacon.exists() or not beacon.is_file()):
            raise FileNotFoundError(f"QQDX_BEACON_DB_PATH 不存在或不是文件：{beacon}")

        db = Path(self._env_db_path) if self._env_db_path.strip() else None
        if db and (not db.exists() or not db.is_file()):
            raise FileNotFoundError(f"QQDX_DB_PATH 不存在或不是文件：{db}")

        nt_uid = self._env_nt_uid.strip() or None

        # 2) 先从 files/uid 目录提取 nt_uid（更稳定，且不依赖 beacon_db schema）
        if nt_uid is None:
            db_path_hash = ntqq_key.try_extract_path_hash_from_nt_msg_db_path(db) if db else None
            uid_candidates: list[tuple[int, str]] = []
            for app_dir in ntqq_key.iter_qq_app_dir_candidates():
                uid_candidates.extend(ntqq_key.scan_nt_uid_candidates_in_uid_dir(app_dir))

            if uid_candidates:
                # 若已知 db 的 pathHash，则优先选能匹配的那一个
                if db_path_hash:
                    for _, cand_uid in uid_candidates:
                        qq_uid_hash = ntqq_key.derive_qq_uid_hash(cand_uid)
                        qq_path_hash = ntqq_key.derive_qq_path_hash(qq_uid_hash)
                        if qq_path_hash == db_path_hash:
                            nt_uid = cand_uid
                            break

                # 否则：选能定位到最大 nt_msg.db 的那个（多账号场景）
                if nt_uid is None:
                    best: tuple[int, float, str] | None = None  # (size, mtime, nt_uid)
                    for _, cand_uid in uid_candidates:
                        qq_uid_hash = ntqq_key.derive_qq_uid_hash(cand_uid)
                        qq_path_hash = ntqq_key.derive_qq_path_hash(qq_uid_hash)
                        for app_dir in ntqq_key.iter_qq_app_dir_candidates():
                            p = app_dir / "databases" / "nt_db" / f"nt_qq_{qq_path_hash}" / "nt_msg.db"
                            if not (p.exists() and p.is_file()):
                                continue
                            try:
                                st = p.stat()
                                score = (int(st.st_size), float(st.st_mtime), cand_uid)
                            except OSError:
                                score = (0, 0.0, cand_uid)
                            if best is None or score[:2] > best[:2]:
                                best = score
                    if best is not None:
                        nt_uid = best[2]

        # 3) 再找 beacon（兜底）
        if beacon is None and nt_uid is None:
            for app_dir in ntqq_key.iter_qq_app_dir_candidates():
                p = app_dir / "databases" / "beacon_db_com.tencent.mobileqq"
                if p.exists() and p.is_file():
                    beacon = p
                    break

        # 4) 从 beacon_db 提取 nt_uid（兜底）
        if nt_uid is None:
            if beacon is None:
                raise RuntimeError("未指定 QQDX_NT_UID 且未找到 files/uid 或 beacon_db；请填 QQDX_NT_UID 或 QQDX_BEACON_DB_PATH")
            try:
                nt_uid = ntqq_key.read_nt_uid_from_beacon_db(beacon)
            except Exception:
                # 兜底：regex 扫描（弱匹配）
                cands = ntqq_key.scan_nt_uid_candidates_in_file(beacon)
                if not cands:
                    raise
                nt_uid = sorted(cands)[0]

        # 5) 找 nt_msg.db
        if db is None:
            qq_uid_hash = ntqq_key.derive_qq_uid_hash(nt_uid)
            qq_path_hash = ntqq_key.derive_qq_path_hash(qq_uid_hash)

            candidates: list[tuple[int, float, Path]] = []
            for app_dir in ntqq_key.iter_qq_app_dir_candidates():
                p = app_dir / "databases" / "nt_db" / f"nt_qq_{qq_path_hash}" / "nt_msg.db"
                if not (p.exists() and p.is_file()):
                    continue
                try:
                    st = p.stat()
                    candidates.append((int(st.st_size), float(st.st_mtime), p))
                except OSError:
                    candidates.append((0, 0.0, p))

            if not candidates:
                raise FileNotFoundError(f"未找到可用的 nt_msg.db（pathHash={qq_path_hash}）。请设置 QQDX_DB_PATH")

            # 优先大文件，其次 mtime 新
            candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
            db = candidates[0][2]

        if beacon is None:
            # derive_from_paths 在显式提供 nt_uid 时不读 beacon，但这里仍返回一个占位
            beacon = Path("/dev/null")

        return beacon, db, nt_uid

    def _query(self, sql: str, args: list[Any] | None = None) -> list[dict[str, Any]]:
        if self._backend is None:
            self.ensure_ready()
        assert self._backend is not None
        return self._backend.query(sql, args)

    def table_exists(self, table: str) -> bool:
        with self._lock:
            cached = self._table_exists_cache.get(table)
            if cached is not None:
                return cached
            rows = self._query(
                "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
                [table],
            )
            ok = bool(rows)
            self._table_exists_cache[table] = ok
            return ok

    def table_columns(self, table: str) -> set[str]:
        with self._lock:
            cached = self._schema_cache.get(table)
            if cached is not None:
                return cached
            rows = self._query(f"PRAGMA table_info({ntqq_key.quote_ident(table)})")
            cols = {str(r.get("name")) for r in rows if r.get("name")}
            self._schema_cache[table] = cols
            return cols

    def list_tables(self) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT name, type, sql FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name",
        )
        return rows

    def get_table_info(self, table: str) -> dict[str, Any]:
        if not self.table_exists(table):
            raise KeyError(f"表不存在：{table}")
        cols = self._query(f"PRAGMA table_info({ntqq_key.quote_ident(table)})")
        idx_list = self._query(f"PRAGMA index_list({ntqq_key.quote_ident(table)})")
        idx_detail: list[dict[str, Any]] = []
        for idx in idx_list:
            name = idx.get("name")
            if not name:
                continue
            idx_info = self._query(f"PRAGMA index_info({ntqq_key.quote_ident(str(name))})")
            idx_detail.append({"name": name, "info": idx_info, "raw": idx})
        create_sql = self._query("SELECT sql FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", [table])
        max_rowid = self._query(f"SELECT max(rowid) AS max_rowid FROM {ntqq_key.quote_ident(table)}")
        return {
            "table": table,
            "columns": cols,
            "indexes": idx_detail,
            "create_sql": (create_sql[0]["sql"] if create_sql else None),
            "max_rowid": (max_rowid[0]["max_rowid"] if max_rowid else None),
        }

    def sample_rows(self, table: str, *, limit: int = 20) -> list[dict[str, Any]]:
        if not self.table_exists(table):
            raise KeyError(f"表不存在：{table}")
        safe_limit = max(1, min(int(limit), 200))
        # 采样时避免把大 BLOB 拉出来：对常见内容列只输出 length/hex prefix
        cols = sorted(self.table_columns(table))
        blob_cols = {c for c in cols if c in {"40800", "40850", "40851", "40600", "40601", "40605"}}

        select_parts = ["rowid AS _rowid"]
        for c in cols:
            if c in blob_cols:
                select_parts.append(f"length({_qident(c)}) AS {_qident(c + '__len')}")
                select_parts.append(f"hex(substr({_qident(c)}, 1, 16)) AS {_qident(c + '__hex16')}")
            else:
                select_parts.append(f"{_qident(c)} AS {_qident(c)}")

        select_sql = ",\n  ".join(select_parts)
        sql = f"SELECT\n  {select_sql}\nFROM {_qident(table)}\nORDER BY rowid DESC\nLIMIT ?"
        return self._query(sql, [safe_limit])

    def list_sessions(
        self,
        *,
        limit: int = 60,
        after_last_time: int = 0,
        after_rowid: int = 0,
        query: str | None = None,
        include_channels: bool = False,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        # chatType=2 的 recent 在部分库里会出现“群员影子会话”（同一个群被拆成多个行）。
        # 这里做聚合去重会减少展示条目数量，因此先多取一些行再去重。
        fetch_limit = min(600, safe_limit * 3)
        args: list[Any] = []

        where = [
            f"{_qident('40050')} IS NOT NULL",
            '('
            f"({_qident('40021')} IS NOT NULL AND LENGTH({_qident('40021')}) > 0)"
            f" OR ({_qident('40030')} IS NOT NULL AND {_qident('40030')} > 0)"
            f" OR ({_qident('40027')} IS NOT NULL AND {_qident('40027')} > 0)"
            ')',
        ]
        if not include_channels:
            where.append(f"{_qident('40010')} != 16")

        if after_last_time > 0 and after_rowid > 0:
            where.append(f"({_qident('40050')} < ? OR ({_qident('40050')} = ? AND rowid < ?))")
            args.extend([int(after_last_time), int(after_last_time), int(after_rowid)])

        q = (query or "").strip()
        if q:
            where.append(
                "("
                f"instr({_qident('40093')}, ?) > 0 OR instr({_qident('40094')}, ?) > 0 "
                f"OR instr({_qident('40095')}, ?) > 0 OR instr({_qident('41135')}, ?) > 0 "
                f"OR instr({_qident('40021')}, ?) > 0"
                ")",
            )
            args.extend([q, q, q, q, q])

        args.append(fetch_limit)
        where_sql = " AND ".join(where)

        sql = f"""
            SELECT
              rowid AS _rowid,
              {_qident('40010')} AS chatType,
              {_qident('40001')} AS sessionId,
              {_qident('40003')} AS lastSeq,
              {_qident('40005')} AS lastMsgId,
              {_qident('40021')} AS peerUid,
              {_qident('40027')} AS peerUinAlt,
              {_qident('40030')} AS peerUin,
              {_qident('40002')} AS convUin,
              {_qident('40006')} AS convId,
              {_qident('40050')} AS lastTime,
              hex(substr({_qident('40051')}, 1, 1024)) AS lastMessageHex,
              {_qident('41110')} AS avatarPath,
              {_qident('40093')} AS sendNickName,
              {_qident('40094')} AS displayName,
              {_qident('40095')} AS remarkName,
              {_qident('41135')} AS groupNickName
            FROM recent_contact_v3_table
            WHERE {where_sql}
            ORDER BY {_qident('40050')} DESC, rowid DESC
            LIMIT ?
        """.strip()

        rows = self._query(sql, args)
        parsed: list[SessionRow] = [self._parse_session_row(r) for r in rows]

        # ✅ 聚合 chatType=2 的群会话：按消息表的 conversationKey(40027) 去重
        #
        # 背景：recent_contact_v3_table 的 peerUid/convUin/convId 在不同版本/不同会话形态下语义不稳定，
        # 容易出现“群员影子会话”“群被拆成私聊”的错觉。
        #
        # 当前选择最稳的会话主键：从“最后一条消息”（rowid=sessionId）里取出 conversationKey(40027)，
        # 再用它作为群会话去重键（与消息分页 where 完全一致）。
        group_session_ids: list[int] = []
        for s in parsed:
            if s.chat_type != 2:
                continue
            if not s.session_id or s.session_id <= 0:
                continue
            group_session_ids.append(int(s.session_id))

        # 去重保持顺序
        seen_sid: set[int] = set()
        uniq_sids: list[int] = []
        for sid in group_session_ids:
            if sid in seen_sid:
                continue
            seen_sid.add(sid)
            uniq_sids.append(sid)

        def chunks(values: list[int], *, size: int) -> list[list[int]]:
            return [values[i : i + size] for i in range(0, len(values), size)]

        def query_conv_key_by_rowid(table: str, rowids: list[int]) -> dict[int, int]:
            if not rowids:
                return {}
            if not self.table_exists(table):
                return {}
            cols = self.table_columns(table)
            if "40027" not in cols:
                return {}

            out: dict[int, int] = {}
            for ch in chunks(rowids, size=240):
                placeholders = ",".join(["?"] * len(ch))
                sql2 = f"SELECT rowid AS rid, {_qident('40027')} AS k FROM {_qident(table)} WHERE rowid IN ({placeholders})"
                for r in self._query(sql2, list(ch)):
                    rid = _int_or_none(r.get("rid"))
                    k = _int_or_none(r.get("k"))
                    if rid is None or rid <= 0:
                        continue
                    if k is None or k <= 0:
                        continue
                    out[int(rid)] = int(k)
            return out

        conv_key_by_sid = query_conv_key_by_rowid("group_msg_table", uniq_sids)

        group_counts: dict[int, int] = {}
        best_display: dict[int, str] = {}
        best_group_nick: dict[int, str] = {}
        for s in parsed:
            if s.chat_type != 2:
                continue
            if not s.session_id or s.session_id <= 0:
                continue
            ck = conv_key_by_sid.get(int(s.session_id))
            if not ck:
                continue
            group_counts[ck] = group_counts.get(ck, 0) + 1
            if s.display_name:
                cur = best_display.get(ck)
                if cur is None or len(s.display_name) > len(cur):
                    best_display[ck] = s.display_name
            if s.group_nick_name:
                cur = best_group_nick.get(ck)
                if cur is None or len(s.group_nick_name) > len(cur):
                    best_group_nick[ck] = s.group_nick_name

        seen_ck: set[int] = set()
        aggregated: list[tuple[SessionRow, int | None]] = []
        for s in parsed:
            if s.chat_type == 2 and s.session_id and s.session_id > 0:
                ck = conv_key_by_sid.get(int(s.session_id))
                if ck and ck > 0:
                    if ck in seen_ck:
                        continue
                    seen_ck.add(ck)

                    # 用同组中更像“群名”的字段覆盖（只影响 UI 展示，不影响消息定位）
                    new_s = s
                    bd = best_display.get(ck)
                    bg = best_group_nick.get(ck)
                    if bd and bd != new_s.display_name:
                        new_s = replace(new_s, display_name=bd)
                    if bg and bg != new_s.group_nick_name:
                        new_s = replace(new_s, group_nick_name=bg)

                    aggregated.append((new_s, int(ck)))
                else:
                    aggregated.append((s, None))
            else:
                aggregated.append((s, None))

            if len(aggregated) >= safe_limit:
                break

        sessions: list[dict[str, Any]] = []
        for s, ck in aggregated:
            item = self._session_to_sidebar_item(s)
            if ck is not None and ck > 0:
                item["conv_key"] = int(ck)
                item["peer"] = f"g_{ck}"
                item["group_uin"] = int(ck)
                # 若 conv_key 本身就是群号，则用 group_info.db 覆盖标题（更稳定）
                try:
                    gn = self.get_group_name(int(ck))
                except Exception:
                    gn = None
                if gn:
                    item["title"] = gn
                    item["group_uin"] = int(ck)

                # 若 peerUid 是数字且不等于 conv_key，可视为“影子/拆分来源”的强信号
                if s.peer_uid and str(s.peer_uid).strip().isdigit():
                    try:
                        item["is_shadow"] = (int(str(s.peer_uid).strip()) != int(ck))
                    except Exception:
                        pass
                item["shadow_count"] = max(0, int(group_counts.get(int(ck), 1)) - 1)
            sessions.append(item)
        return sessions

    def list_channels(
        self,
        *,
        limit: int = 120,
        after_last_time: int = 0,
        after_rowid: int = 0,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        chatType=16（频道）会话列表（占位）：
        - 只做列表与源数据查看，消息表定位/内容解析留到专项适配。
        """
        safe_limit = max(1, min(int(limit), 200))
        args: list[Any] = []

        where = [
            f"{_qident('40050')} IS NOT NULL",
            f"{_qident('40010')} = 16",
        ]

        if after_last_time > 0 and after_rowid > 0:
            where.append(f"({_qident('40050')} < ? OR ({_qident('40050')} = ? AND rowid < ?))")
            args.extend([int(after_last_time), int(after_last_time), int(after_rowid)])

        q = (query or "").strip()
        if q:
            where.append(
                "("
                f"instr({_qident('40093')}, ?) > 0 OR instr({_qident('40094')}, ?) > 0 "
                f"OR instr({_qident('40095')}, ?) > 0 OR instr({_qident('41135')}, ?) > 0 "
                f"OR instr({_qident('40021')}, ?) > 0"
                ")",
            )
            args.extend([q, q, q, q, q])

        args.append(safe_limit)
        where_sql = " AND ".join(where)

        sql = f"""
            SELECT
              rowid AS _rowid,
              {_qident('40010')} AS chatType,
              {_qident('40001')} AS sessionId,
              {_qident('40003')} AS lastSeq,
              {_qident('40005')} AS lastMsgId,
              {_qident('40021')} AS peerUid,
              {_qident('40027')} AS peerUinAlt,
              {_qident('40030')} AS peerUin,
              {_qident('40002')} AS convUin,
              {_qident('40006')} AS convId,
              {_qident('40050')} AS lastTime,
              hex(substr({_qident('40051')}, 1, 1024)) AS lastMessageHex,
              {_qident('41110')} AS avatarPath,
              {_qident('40093')} AS sendNickName,
              {_qident('40094')} AS displayName,
              {_qident('40095')} AS remarkName,
              {_qident('41135')} AS groupNickName
            FROM recent_contact_v3_table
            WHERE {where_sql}
            ORDER BY {_qident('40050')} DESC, rowid DESC
            LIMIT ?
        """.strip()

        rows = self._query(sql, args)
        out: list[dict[str, Any]] = []
        for r in rows:
            s = self._parse_session_row(r)
            out.append(self._session_to_sidebar_item(s))
        return out

    def get_session_row(self, recent_rowid: int) -> SessionRow:
        rows = self._query(
            f"""
            SELECT
              rowid AS _rowid,
              {_qident('40010')} AS chatType,
              {_qident('40001')} AS sessionId,
              {_qident('40003')} AS lastSeq,
              {_qident('40005')} AS lastMsgId,
              {_qident('40021')} AS peerUid,
              {_qident('40027')} AS peerUinAlt,
              {_qident('40030')} AS peerUin,
              {_qident('40002')} AS convUin,
              {_qident('40006')} AS convId,
              {_qident('40050')} AS lastTime,
              hex(substr({_qident('40051')}, 1, 1024)) AS lastMessageHex,
              {_qident('41110')} AS avatarPath,
              {_qident('40093')} AS sendNickName,
              {_qident('40094')} AS displayName,
              {_qident('40095')} AS remarkName,
              {_qident('41135')} AS groupNickName
            FROM recent_contact_v3_table
            WHERE rowid = ?
            LIMIT 1
            """.strip(),
            [int(recent_rowid)],
        )
        if not rows:
            raise KeyError(f"未找到会话：rowid={recent_rowid}")
        return self._parse_session_row(rows[0])

    def _parse_session_row(self, r: dict[str, Any]) -> SessionRow:
        return SessionRow(
            rowid=int(r.get("_rowid")),
            chat_type=int(r.get("chatType") or 0),
            peer_uid=_str_or_none(r.get("peerUid")),
            peer_uin_alt=_int_or_none(r.get("peerUinAlt")),
            peer_uin=_int_or_none(r.get("peerUin")),
            conv_uin=_int_or_none(r.get("convUin")),
            conv_id=_int_or_none(r.get("convId")),
            session_id=_int_or_none(r.get("sessionId")),
            last_seq=_int_or_none(r.get("lastSeq")),
            last_msg_id=_int_or_none(r.get("lastMsgId")),
            last_time=int(r.get("lastTime") or 0),
            avatar_path=_str_or_none(r.get("avatarPath")),
            send_nick_name=_str_or_none(r.get("sendNickName")),
            display_name=_str_or_none(r.get("displayName")),
            remark_name=_str_or_none(r.get("remarkName")),
            group_nick_name=_str_or_none(r.get("groupNickName")),
            last_message_hex_prefix=_str_or_none(r.get("lastMessageHex")),
        )

    def _resolve_peer_display(self, s: SessionRow) -> str:
        # peer key 选择策略：优先 40021（uid），其次 40030（uin），最后才考虑 40027（需过滤 1/2/3）
        if s.peer_uid:
            return s.peer_uid
        if s.peer_uin and s.peer_uin > 0:
            return str(s.peer_uin)
        if s.peer_uin_alt and s.peer_uin_alt > 0 and _is_likely_peer_uin_alt(s.peer_uin_alt):
            return str(s.peer_uin_alt)
        return str(s.rowid)

    def _session_to_sidebar_item(self, s: SessionRow) -> dict[str, Any]:
        is_group = s.chat_type == 2
        is_conv_group = is_group and _is_likely_group_conv(s.conv_id, s.conv_uin)
        peer_base = self._resolve_peer_display(s)

        def is_plausible_uin(v: int) -> bool:
            # QQ uin/群号常见范围（启发式）：太小/太大基本不是
            return 10_000 <= v <= 20_000_000_000

        peer = peer_base
        is_shadow = False
        if is_group:
            group_id: str | None = None

            # 优先：peerUid(40021) 若能在 group_info.db 命中，则它更像‘真实群号’
            # 说明：recent_contact_v3_table 的 convUin/convId 在部分版本是内部 conv 标识，不适合直接当群号展示。
            if s.peer_uid and str(s.peer_uid).strip().isdigit():
                try:
                    cand_gid = int(str(s.peer_uid).strip())
                except Exception:
                    cand_gid = 0
                if cand_gid > 0 and self.get_group_name(cand_gid):
                    group_id = str(cand_gid)

            if group_id is None:
                if is_conv_group and s.conv_uin and s.conv_uin > 0:
                    group_id = str(int(s.conv_uin))
                    if s.peer_uid and str(s.peer_uid).strip() and str(s.peer_uid).strip() != group_id:
                        is_shadow = True
                else:
                    if s.conv_uin and s.conv_uin > 0 and is_plausible_uin(int(s.conv_uin)):
                        # convUin 很像群号但 peerUid 不同：优先按群号展示（拆分影子）
                        if s.peer_uid and str(s.peer_uid).strip().isdigit() and int(str(s.peer_uid).strip()) != int(s.conv_uin):
                            group_id = str(int(s.conv_uin))
                            is_shadow = True
                        else:
                            group_id = str(int(s.conv_uin))
                    if group_id is None and s.peer_uid:
                        group_id = str(s.peer_uid).strip()
                    if group_id is None and s.conv_uin and s.conv_uin > 0:
                        group_id = str(int(s.conv_uin))

            if group_id:
                peer = f"g_{group_id}" if not str(group_id).startswith("g_") else str(group_id)
            else:
                peer = f"g_{peer_base}" if not str(peer_base).startswith("g_") else peer_base

        # 标题倾向：displayName(40094) > groupNickName(41135) > 备注 > 昵称 > peer
        # 说明：在 chatType=2（群）里，40093 常是“最后发言者”，不能当群名展示。
        group_uin: int | None = None
        if is_group:
            title = s.display_name or s.group_nick_name or s.remark_name or (f"群({peer})" if peer.startswith("g_") else "群") or peer

            # group_info 群名（权威）覆盖：
            # - recent_contact_v3_table 的 displayName/groupNickName 在部分版本缺失/错位
            # - peerUid(40021) 在“真正群会话”里通常就是群号，可直接映射
            cand: int | None = None
            if s.peer_uid and str(s.peer_uid).strip().isdigit():
                try:
                    cand = int(str(s.peer_uid).strip())
                except Exception:
                    cand = None
            if cand is None and peer.startswith("g_") and peer[2:].isdigit():
                try:
                    cand = int(peer[2:])
                except Exception:
                    cand = None
            if cand is not None and cand > 0:
                gn = self.get_group_name(cand)
                if gn:
                    title = gn
                    group_uin = cand
        else:
            title = s.display_name or s.group_nick_name or s.remark_name or s.send_nick_name or peer
        last_msg_bytes = _hex_to_bytes(s.last_message_hex_prefix)
        preview = extract_best_text(last_msg_bytes, max_chars=48) if last_msg_bytes else None
        if is_group and preview and s.send_nick_name:
            # 群预览：尽量带上最后发言者
            preview = f"{s.send_nick_name}: {preview}"

        # 时间显示：仅用于 UI，尽量轻
        t = time.strftime("%m-%d %H:%M", time.localtime(s.last_time)) if s.last_time else ""

        return {
            "rowid": s.rowid,
            "title": title,
            "preview": preview or "",
            "time": t,
            "peer": peer,
            "chat_type": s.chat_type,
            "group_uin": group_uin,
            "conv_uin": s.conv_uin,
            "conv_id": s.conv_id,
            "session_id": s.session_id,
            "last_seq": s.last_seq,
            "last_msg_id": s.last_msg_id,
            "is_group": is_group,
            "is_shadow": is_shadow,
            "raw": {
                "peerUid(40021)": s.peer_uid,
                "peerUinAlt(40027)": s.peer_uin_alt,
                "peerUin(40030)": s.peer_uin,
                "convUin(40002)": s.conv_uin,
                "convId(40006)": s.conv_id,
                "sessionId(40001)": s.session_id,
                "lastSeq(40003)": s.last_seq,
                "lastMsgId(40005)": s.last_msg_id,
                "displayName(40094)": s.display_name,
                "groupNickName(41135)": s.group_nick_name,
                "remarkName(40095)": s.remark_name,
                "sendNickName(40093)": s.send_nick_name,
            },
        }

    def resolve_message_source(self, s: SessionRow, *, mode: str = "fast") -> MessageSource:
        """定位某个 recent 会话对应的消息表与 where 条件。

        性能原则：
        - 默认只走 O(1)/可索引路径，避免在超大消息表上全表扫描导致“点会话一直加载”。
        - 若确实需要慢兜底，必须显式 mode='slow'，且仅允许做有界窗口探测。

        关键修复：
        - 群聊（chatType=2）：会话主键是群号/群 uin，落在 group_msg_table.[40027]。
          recent_contact_v3_table 的 convUin/peerUid 在部分版本可能指向“最后发言者/群员”，不能直接当群号。
        - 私聊（chatType!=2）：recent.sessionId(40001) **不等于** c2c_msg_table.rowid，必须用 recent 的最后消息标识
          (convUin(40002) + lastSeq(40003) / lastMsgId(40005)) 反查 c2c_msg_table.[40027] 作为分页键。
        """

        with self._lock:
            cached = self._message_source_cache.get(s.rowid)
            if cached is not None:
                return cached

        has_c2c = self.table_exists("c2c_msg_table")
        has_group = self.table_exists("group_msg_table")
        if not has_c2c and not has_group:
            raise RuntimeError("未发现 c2c_msg_table/group_msg_table")

        c2c_cols = self.table_columns("c2c_msg_table") if has_c2c else set()
        group_cols = self.table_columns("group_msg_table") if has_group else set()

        def pick_time(cols: set[str]) -> str | None:
            if "40050" in cols:
                return "40050"
            if "40051" in cols:
                return "40051"
            return None

        c2c_time = pick_time(c2c_cols)
        group_time = pick_time(group_cols)

        chat_type = int(s.chat_type or 0)
        peer_uid = (s.peer_uid or "").strip() or None
        peer_uin = _int_or_none(s.peer_uin)
        conv_uin = _int_or_none(s.conv_uin)
        last_seq = _int_or_none(s.last_seq)
        last_msg_id = _int_or_none(s.last_msg_id)

        def cache_and_return(src: MessageSource) -> MessageSource:
            with self._lock:
                self._message_source_cache[s.rowid] = src
            return src

        def verify_conv_key(
            table: str,
            cols: set[str],
            *,
            time_col: str | None,
            conv_key: int,
        ) -> MessageSource | None:
            if "40027" not in cols:
                return None
            sql = f"SELECT 1 AS ok FROM {_qident(table)} WHERE {_qident('40027')} = ? LIMIT 1"
            rows = self._query(sql, [int(conv_key)])
            if not rows:
                return None
            return MessageSource(table, f"{_qident('40027')} = ?", [int(conv_key)], time_col, cols)

        # ---------------------------
        # 群聊：group_msg_table WHERE [40027] = <群号>
        # ---------------------------
        if chat_type == 2:
            if not has_group:
                raise RuntimeError("缺少 group_msg_table（无法读取群聊消息）")

            candidates: list[int] = []

            # 1) peerUid(40021)：若是数字，优先作为候选
            if peer_uid and peer_uid.isdigit():
                try:
                    candidates.append(int(peer_uid))
                except Exception:
                    pass

            # 2) convUin(40002) / peerUin(40030)：有些版本可能会填群号，但不保证
            if conv_uin and conv_uin > 0:
                candidates.append(int(conv_uin))
            if peer_uin and peer_uin > 0:
                candidates.append(int(peer_uin))

            # 3) sessionId(40001)：在不少样本里等于 group_msg_table 的 rowid（最后一条消息）。
            #    用它去 group_msg_table 反查真正群号（[40027]）。
            if s.session_id and s.session_id > 0 and "40027" in group_cols:
                try:
                    rows = self._query(
                        f"SELECT {_qident('40027')} AS k FROM {_qident('group_msg_table')} WHERE rowid = ? LIMIT 1",
                        [int(s.session_id)],
                    )
                    k = _int_or_none(rows[0].get("k")) if rows else None
                    if k and k > 0:
                        candidates.append(int(k))
                except Exception:
                    pass

            # 去重保持顺序
            seen: set[int] = set()
            uniq: list[int] = []
            for gid in candidates:
                if gid <= 0:
                    continue
                if gid in seen:
                    continue
                seen.add(gid)
                uniq.append(gid)

            # 更偏好能在 group_info.db 命中的 gid（降低“群员影子会话”误判）
            try:
                uniq.sort(key=lambda gid: 0 if self.get_group_name(int(gid)) else 1)
            except Exception:
                pass

            for gid in uniq:
                src0 = verify_conv_key("group_msg_table", group_cols, time_col=group_time, conv_key=int(gid))
                if src0 is not None:
                    return cache_and_return(src0)

            raise RuntimeError(
                f"未能定位群消息表（mode={mode}, chatType=2, rowId={s.rowid}, peerUid={peer_uid}, convUin={s.conv_uin}, convId={s.conv_id}, sessionId={s.session_id}）",
            )

        # ---------------------------
        # 私聊：c2c_msg_table WHERE [40027] = <convKey(小整数)>
        # ---------------------------
        if not has_c2c:
            raise RuntimeError("缺少 c2c_msg_table（无法读取私聊消息）")

        # 反查：recent.convUin(40002) + lastSeq(40003)/lastMsgId(40005) -> convKey(40027)
        def pick_conv_key_by_last_marker(*, col: str, value: int) -> int | None:
            if conv_uin is None or conv_uin <= 0:
                return None
            if "40027" not in c2c_cols or "40002" not in c2c_cols or col not in c2c_cols:
                return None

            # ORDER BY rowid DESC：倾向于从尾部快速命中“最近消息”
            sql = (
                f"SELECT {_qident('40027')} AS k FROM {_qident('c2c_msg_table')} "
                f"WHERE {_qident('40002')} = ? AND {_qident(col)} = ? "
                f"ORDER BY rowid DESC LIMIT 1"
            )
            rows = self._query(sql, [int(conv_uin), int(value)])
            k = _int_or_none(rows[0].get("k")) if rows else None
            return int(k) if (k and k > 0) else None

        # 1) convUin + lastSeq(40003)（优先）
        if last_seq and last_seq > 0:
            k = pick_conv_key_by_last_marker(col="40003", value=int(last_seq))
            if k:
                return cache_and_return(
                    MessageSource("c2c_msg_table", f"{_qident('40027')} = ?", [int(k)], c2c_time, c2c_cols),
                )

        # 2) convUin + lastMsgId(40005)（兜底）
        if last_msg_id and last_msg_id > 0:
            k = pick_conv_key_by_last_marker(col="40005", value=int(last_msg_id))
            if k:
                return cache_and_return(
                    MessageSource("c2c_msg_table", f"{_qident('40027')} = ?", [int(k)], c2c_time, c2c_cols),
                )

        # 3) slow：允许做有限窗口探测（仍然避免全表扫描）
        if (mode or "fast").strip().lower() == "slow":
            window = 80_000
            if s.session_id and s.session_id > 0:
                anchor = int(s.session_id)
                lo = max(0, anchor - window)
                hi = anchor + window

                def probe_by_hint(*, col: str, value: int) -> int | None:
                    if conv_uin is None or conv_uin <= 0:
                        return None
                    if "40027" not in c2c_cols or "40002" not in c2c_cols or col not in c2c_cols:
                        return None
                    sql = (
                        f"SELECT {_qident('40027')} AS k FROM {_qident('c2c_msg_table')} "
                        f"WHERE rowid BETWEEN ? AND ? AND {_qident('40002')} = ? AND {_qident(col)} = ? "
                        f"ORDER BY rowid DESC LIMIT 1"
                    )
                    rows = self._query(sql, [lo, hi, int(conv_uin), int(value)])
                    k = _int_or_none(rows[0].get("k")) if rows else None
                    return int(k) if (k and k > 0) else None

                # 优先 seq，再 msgId
                if last_seq and last_seq > 0:
                    k = probe_by_hint(col="40003", value=int(last_seq))
                    if k:
                        return cache_and_return(
                            MessageSource("c2c_msg_table", f"{_qident('40027')} = ?", [int(k)], c2c_time, c2c_cols),
                        )
                if last_msg_id and last_msg_id > 0:
                    k = probe_by_hint(col="40005", value=int(last_msg_id))
                    if k:
                        return cache_and_return(
                            MessageSource("c2c_msg_table", f"{_qident('40027')} = ?", [int(k)], c2c_time, c2c_cols),
                        )

        raise RuntimeError(
            f"未能定位消息表（mode={mode}, chatType={chat_type}, rowId={s.rowid}, peerUid={peer_uid}, convUin={s.conv_uin}, convId={s.conv_id}, sessionId={s.session_id}, lastSeq={s.last_seq}, lastMsgId={s.last_msg_id}）",
        )

    def _ensure_media_dirs(self) -> list[Path]:

        with self._lock:
            if self._media_dirs:
                return self._media_dirs

            # 仅做轻量目录探测：
            # - 不递归扫描（避免冷启动 I/O 爆炸）
            # - 只做“存在性检查 + 一层账号目录补全”
            fixed_candidates = [
                # QQfile_recv
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/QQfile_recv/.thumbnails',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/QQfile_recv',
                # Android 11+ Scoped Storage：部分媒体会落在 /Android/media
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/QQfile_recv/.thumbnails',
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/QQfile_recv',

                # MobileQQ（主路径）
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/chatpic/chatimg/.thumbnails',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/chatpic/chatimg',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/chatpic/chatthumb',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/chatpic/chatraw',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/thumb',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/photo',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/diskcache',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/shortvideo',
                # Android 11+ Scoped Storage：/Android/media 变体
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ/chatpic/chatimg/.thumbnails',
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ/chatpic/chatimg',
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ/chatpic/chatthumb',
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ/chatpic/chatraw',
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ/thumb',
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ/photo',
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ/diskcache',
                '/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ/shortvideo',

                # 外置缓存（NT/频道/播放器等可能写入此处）
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/cache/superplayer',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/cache/download',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/cache/file',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/cache/record',
                '/storage/emulated/0/Android/data/com.tencent.mobileqq/files/luggage/videocache',

                # 旧目录（部分机型/版本仍会写）
                '/storage/emulated/0/tencent/MobileQQ/chatpic/chatimg/.thumbnails',
                '/storage/emulated/0/tencent/MobileQQ/chatpic/chatimg',
                '/storage/emulated/0/tencent/MobileQQ/shortvideo',

                # App 内部缓存（可能存在“可直接打开”的媒体文件）
                '/data/user/0/com.tencent.mobileqq/cache/image_manager_disk_cache',
                '/data/user/0/com.tencent.mobileqq/cache/proavatar_disk_cache',
                '/data/user/0/com.tencent.mobileqq/cache/proavatar_download_cache',
                '/data/user/0/com.tencent.mobileqq/files/kt_disk_cache',
                '/data/user/0/com.tencent.mobileqq/files',
                '/data/user/0/com.tencent.mobileqq/cache',
            ]

            # MobileQQ 根目录下常见的“账号子目录”（只扫一层）：
            # /.../Tencent/MobileQQ/<uin>/ptt
            base_roots = [
                Path('/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ'),
                Path('/storage/emulated/0/Android/media/com.tencent.mobileqq/Tencent/MobileQQ'),
                Path('/storage/emulated/0/tencent/MobileQQ'),
            ]
            uin_rel_dirs = [
                'ptt',
                'shortvideo',
            ]

            out: list[Path] = []
            seen: set[str] = set()

            def add_dir(p: Path) -> None:
                try:
                    if not (p.exists() and p.is_dir()):
                        return
                    key = str(p)
                    if key in seen:
                        return
                    seen.add(key)
                    out.append(p)
                except Exception:
                    return

            for s in fixed_candidates:
                add_dir(Path(s))

            for base in base_roots:
                if not (base.exists() and base.is_dir()):
                    continue
                try:
                    for child in base.iterdir():
                        # 账号目录一般是纯数字（uin），我们只做一层扫描
                        if not child.is_dir():
                            continue
                        name = child.name
                        if not name.isdigit():
                            continue
                        if not (5 <= len(name) <= 16):
                            continue
                        for rel in uin_rel_dirs:
                            add_dir(child / rel)
                except Exception:
                    continue

            # 用户配置：media_roots 同时影响 /media 白名单与“深度解析”扫盘范围。
            # 注意：若配置过宽（例如 /storage/emulated/0），深度解析可能会变慢；建议只填 QQ 相关目录。
            raw_roots = ""
            try:
                if self._cfg is not None and (self._cfg.media_roots or "").strip():
                    raw_roots = (self._cfg.media_roots or "").strip()
                else:
                    raw_roots = (os.getenv("QQDX_MEDIA_ROOTS") or "").strip()
            except Exception:
                raw_roots = (os.getenv("QQDX_MEDIA_ROOTS") or "").strip()

            if raw_roots:
                for s in [p.strip() for p in raw_roots.split(":") if p.strip()]:
                    if not s.startswith("/"):
                        continue
                    add_dir(Path(s))

            self._media_dirs = out
            return out

    def _is_media_file_quick(self, p: Path) -> bool:
        """轻量魔数判断：用于避免对非媒体文件计算 md5。"""

        try:
            with p.open("rb") as f:
                head = f.read(64)
        except Exception:
            return False

        # JPEG/PNG/GIF/WEBP
        if len(head) >= 3 and head[:3] == b"\xFF\xD8\xFF":
            return True
        if len(head) >= 8 and head[:8] == b"\x89PNG\r\n\x1a\n":
            return True
        if len(head) >= 6 and (head[:6] == b"GIF87a" or head[:6] == b"GIF89a"):
            return True
        if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return True

        # MP4/MOV/3GP 等：ftyp box
        if len(head) >= 12 and head[4:8] == b"ftyp":
            return True

        # 音频：AMR / SILK / OGG(OPUS) / WAV / FLAC / MP3
        if head.startswith((b"#!AMR", b"#!SILK")):
            return True
        if len(head) >= 4 and head[:4] == b"OggS":
            return True
        if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
            return True
        if len(head) >= 4 and head[:4] == b"fLaC":
            return True
        if len(head) >= 3 and head[:3] == b"ID3":
            return True
        if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
            return True

        return False

    def _iter_media_files_for_scan(self, root: Path, *, preferred_bucket: str | None = None):
        """按需扫描用：尽量先扫“更可能命中”的子集。

        性能目标：不做全盘扫描（会炸 I/O），但要在有限预算内尽可能命中最近聊天的媒体。

        策略：
        - 扁平目录（diskcache/ptt/内部 cache）：按 mtime 倒序遍历（更贴近“最近使用”）
        - 桶目录（chatpic/chatimg/chatraw/chatthumb）：
          1) 若给定 preferred_bucket（通常是 md5[:3]），先扫对应桶
          2) 再按 bucket 目录 mtime 倒序扫描剩余桶
        """

        s = str(root)

        def _iter_flat_by_mtime():
            try:
                items: list[tuple[float, Path]] = []
                for child in root.iterdir():
                    if not child.is_file():
                        continue
                    try:
                        items.append((float(child.stat().st_mtime), child))
                    except Exception:
                        items.append((0.0, child))
                items.sort(key=lambda x: x[0], reverse=True)
                for _, p in items:
                    yield p
            except Exception:
                return

        # App 内部 disk cache：通常是扁平目录
        if (
            "image_manager_disk_cache" in s
            or "proavatar_disk_cache" in s
            or "proavatar_download_cache" in s
            or "kt_disk_cache" in s
        ):
            yield from _iter_flat_by_mtime()
            return

        # 外置 diskcache：扁平目录，且量大，必须按 mtime 扫（否则预算都耗在旧文件上）
        if "/Tencent/MobileQQ/diskcache" in s or s.endswith("/diskcache"):
            yield from _iter_flat_by_mtime()
            return

        # 语音：ptt 目录通常也是扁平目录
        if "/ptt" in s or s.endswith("/ptt"):
            yield from _iter_flat_by_mtime()
            return

        is_bucketed = (
            "/Tencent/MobileQQ/chatpic/chatimg" in s
            or "/Tencent/MobileQQ/chatpic/chatthumb" in s
            or "/Tencent/MobileQQ/chatpic/chatraw" in s
        )
        if not is_bucketed:
            try:
                # 非桶目录：直接 rglob（由调用方做预算截断）
                for p in root.rglob("*"):
                    if p.is_file():
                        yield p
                return
            except Exception:
                return

        pref = (preferred_bucket or "").strip().lower()
        if pref:
            try:
                d = root / pref
                if d.exists() and d.is_dir():
                    for ent in d.iterdir():
                        if ent.is_file():
                            yield ent
            except Exception:
                pass

        # 桶目录：只扫一层 bucket，并按 mtime 降序（更贴近“最近会话”）
        buckets: list[tuple[float, Path]] = []
        try:
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                # 排除 .thumbnails 这类目录（它们命中率低、数量大）
                if child.name.startswith("."):
                    continue
                if pref and child.name.lower() == pref:
                    continue
                try:
                    buckets.append((float(child.stat().st_mtime), child))
                except Exception:
                    buckets.append((0.0, child))
        except Exception:
            return

        buckets.sort(key=lambda x: x[0], reverse=True)

        for _, b in buckets:
            try:
                for ent in b.iterdir():
                    if ent.is_file():
                        yield ent
            except Exception:
                continue
        return
    def _scan_media_for_md5(
        self,
        target_md5: str,
        *,
        kind: str | None = None,
        expected_size: int | None = None,
    ) -> str | None:
        """在有限预算内扫描本地媒体缓存，尝试把 md5 命中到真实 Cache_* 文件路径。"""

        import hashlib

        md5 = (target_md5 or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{32}", md5):
            return None

        # 扫描根目录优先级：图片先 thumb/img/raw；视频先 shortvideo
        roots = []
        for d in self._ensure_media_dirs():
            s = str(d)
            # 内部 disk cache（命中率高，且不依赖外置存储）
            if (
                "image_manager_disk_cache" in s
                or "proavatar_disk_cache" in s
                or "proavatar_download_cache" in s
                or "kt_disk_cache" in s
            ):
                roots.append(d)
                continue

            # 外置存储：仅扫描我们在 _ensure_media_dirs() 里显式列出的 QQ 目录
            if s.startswith("/storage/") or s.startswith("/sdcard/"):
                roots.append(d)
                continue

        def score(p: Path) -> int:
            s = str(p)
            if kind == "video":
                if "superplayer" in s or "videocache" in s:
                    return 0
                if "shortvideo" in s:
                    return 1
            if kind == "audio":
                if "/ptt" in s or s.endswith("/ptt"):
                    return 0
            if "image_manager_disk_cache" in s:
                return 0
            if "kt_disk_cache" in s:
                return 0
            if "proavatar_disk_cache" in s or "proavatar_download_cache" in s:
                return 1
            if "/Tencent/MobileQQ/diskcache" in s or s.endswith("/diskcache"):
                return 2
            if "chatthumb" in s:
                return 2
            if "/Tencent/MobileQQ/photo" in s:
                return 3
            if "/Tencent/MobileQQ/thumb" in s:
                return 4
            if "chatimg" in s:
                return 5
            if "chatraw" in s:
                return 6
            if "shortvideo" in s:
                return 7
            return 9

        roots.sort(key=score)

        deadline = time.monotonic() + max(0.2, float(self._media_scan_max_seconds))
        max_files = max(200, int(self._media_scan_max_files))

        scanned_media = 0
        for root in roots:
            if time.monotonic() >= deadline or scanned_media >= max_files:
                break

            files = self._iter_media_files_for_scan(root, preferred_bucket=md5[:3])
            for p in files:
                if time.monotonic() >= deadline or scanned_media >= max_files:
                    break

                try:
                    st = p.stat()
                    if st.st_size <= 0:
                        continue
                    if expected_size is not None and expected_size > 0 and int(st.st_size) != int(expected_size):
                        continue
                    # 避免极端大文件导致卡死（视频也不应太大）
                    if st.st_size > 350 * 1024 * 1024:
                        continue

                    if not self._is_media_file_quick(p):
                        continue

                    h = hashlib.md5()
                    with p.open("rb") as f:
                        for chunk in iter(lambda: f.read(1024 * 128), b""):
                            h.update(chunk)
                    got = h.hexdigest().lower()
                    scanned_media += 1

                    with self._lock:
                        self._media_index_scanned += 1
                        self._media_md5_index.setdefault(got, str(p))

                    if got == md5:
                        return str(p)
                except Exception:
                    with self._lock:
                        self._media_index_errors += 1
                    continue

        return None

    def _start_media_resolver_if_needed(self) -> None:
        with self._lock:
            if self._media_index_running:
                return
            self._media_index_running = True
            self._media_index_started_at = time.time()
            self._media_index_finished_at = 0.0

        def worker() -> None:
            try:
                while not self._media_scan_stop.is_set():
                    try:
                        md5 = self._media_scan_queue.get(timeout=0.6)
                    except queue.Empty:
                        with self._lock:
                            # 队列空且无 pending：自动停机
                            if not self._media_scan_pending:
                                return
                        continue

                    try:
                        # 可能已被其它请求命中
                        with self._lock:
                            hit = self._media_md5_index.get(md5)
                        if hit and Path(hit).exists():
                            continue

                        with self._lock:
                            hint = dict(self._media_scan_hints.get(md5) or {})
                        kind_hint = _str_or_none(hint.get("kind"))
                        expected = _int_or_none(hint.get("expected_size"))

                        found = self._scan_media_for_md5(md5, kind=kind_hint, expected_size=expected)
                        if found:
                            with self._lock:
                                self._media_md5_index[md5] = found
                        else:
                            with self._lock:
                                self._media_md5_negative[md5] = time.time()
                    except Exception:
                        with self._lock:
                            self._media_index_errors += 1
                    finally:
                        with self._lock:
                            self._media_scan_pending.discard(md5)
                            self._media_scan_hints.pop(md5, None)
            finally:
                with self._lock:
                    self._media_index_running = False
                    self._media_index_finished_at = time.time()

        t = threading.Thread(target=worker, name="qqdx-media-resolver", daemon=True)
        t.start()

    def _resolve_local_media_path(self, filename: str, *, specs: list[int]) -> str | None:
        raw = (filename or "").strip()
        if not raw:
            return None
        name_key = raw.lower()

        with self._lock:
            if name_key in self._media_path_cache:
                return self._media_path_cache.get(name_key)

        # 基于 spec 派生常见缩略图命名：<md5>_<spec>.ext / <md5>_0.ext
        lower = raw.lower()
        stem, ext = (lower.rsplit(".", 1) + [""])[:2]
        ext = ("." + ext) if ext else ""
        candidates = [raw]
        if raw != lower:
            candidates.append(lower)

        # md5 形态（32hex）优先派生
        if len(stem) == 32 and all(ch in "0123456789abcdef" for ch in stem) and ext:
            for suf in sorted({0, 1, 198, 200, 360, 720, 750, 1080, *[int(x) for x in specs if isinstance(x, int) and x > 0]}):
                candidates.append(f"{stem}_{suf}{ext}")

            # 部分目录/文件名会使用大写 MD5（例如消息 BLOB 中出现 $0B13...JPG）
            upper = stem.upper()
            candidates.append(f"{upper}{ext}")
            for suf in sorted({0, 1, 198, 200, 360, 720, 750, 1080, *[int(x) for x in specs if isinstance(x, int) and x > 0]}):
                candidates.append(f"{upper}_{suf}{ext}")

        # 去重保持顺序
        seen = set()
        uniq: list[str] = []
        for c in candidates:
            if c in seen:
                continue
            seen.add(c)
            uniq.append(c)

        dirs = self._ensure_media_dirs()
        found: str | None = None
        md5_dir1 = stem[:2] if len(stem) >= 2 else ''
        md5_dir2 = stem[2:4] if len(stem) >= 4 else ''
        md5_dir3 = stem[:3] if len(stem) >= 3 else ''

        for d in dirs:
            for c in uniq:
                try:
                    # 常见散列目录形态：
                    # - <dir>/<md5[:3]>/<file>（部分 QQ 目录使用 3 位哈希分桶）
                    # - <dir>/<md5[:2]>/<md5[2:4]>/<file>
                    candidates_paths = [d / c]
                    if md5_dir3:
                        candidates_paths.append(d / md5_dir3 / c)
                    if md5_dir1:
                        candidates_paths.append(d / md5_dir1 / c)
                        if md5_dir2:
                            candidates_paths.append(d / md5_dir1 / md5_dir2 / c)

                    for p in candidates_paths:
                        if p.exists() and p.is_file():
                            found = str(p)
                            break
                    if found:
                        break
                except Exception:
                    continue
            if found:
                break


        # 额外路径策略：md5->Cache_* 映射（必须走“按需解析”，这里绝不触发扫盘）
        base_md5 = stem.split('_', 1)[0]
        is_md5_name = (len(base_md5) == 32 and all(ch in '0123456789abcdef' for ch in base_md5))
        if (found is None) and is_md5_name:
            with self._lock:
                hit = self._media_md5_index.get(base_md5)
            if hit:
                try:
                    hp = Path(hit)
                    if hp.exists() and hp.is_file():
                        found = str(hp)
                except Exception:
                    pass

        with self._lock:
            # 控制缓存大小：调试工具不做复杂 LRU，超过阈值直接清空
            if len(self._media_path_cache) > 4096:
                self._media_path_cache.clear()
            if found is not None:
                self._media_path_cache[name_key] = found
            else:
                # 若是 md5 文件名且索引仍在构建，miss 结果可能会变化：不缓存 None
                if not (is_md5_name and self._media_index_running):
                    self._media_path_cache[name_key] = None
        return found


    def _files_in_chat_find_rows_for_md5(
        self,
        md5: str,
        *,
        conv_key: int | None = None,
        time_sec: int | None = None,
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        """在 files_in_chat.db 中查找媒体元数据（不做扫盘）。

        优先级：
        1) [45406] = base64(md5_bytes)（多数图片/语音/视频可命中，且可索引）
        2) instr(lower([45402]), md5) > 0（文件名包含 md5 的兜底）

        可选过滤：
        - conv_key：会话维度过滤（[40027]）
        - time_sec：时间窗口过滤（[40050]，默认 ±7 天）
        """

        backend = self._ensure_side_backend(kind="files_in_chat")
        if backend is None:
            return []

        m = (md5 or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{32}", m):
            return []

        args_extra: list[Any] = []
        where_extra: list[str] = []
        if conv_key is not None and int(conv_key) > 0:
            where_extra.append("[40027] = ?")
            args_extra.append(int(conv_key))

        if time_sec is not None and int(time_sec) > 0:
            # 时间窗口：消息时间可能存在偏移/不一致；这里取一个相对保守的窗口
            t0 = int(time_sec)
            delta = 7 * 24 * 3600
            where_extra.append("[40050] BETWEEN ? AND ?")
            args_extra.extend([t0 - delta, t0 + delta])

        extra_sql = (" AND " + " AND ".join(where_extra)) if where_extra else ""
        safe_limit = max(1, min(int(limit), 200))

        # 1) fid 精确匹配：base64(md5_bytes)
        fid = ""
        try:
            fid = base64.b64encode(bytes.fromhex(m)).decode("ascii")
        except Exception:
            fid = ""

        rows: list[dict[str, Any]] = []
        if fid:
            try:
                rows = backend.query(
                    "SELECT "
                    "  [45001] AS id, [40027] AS convKey, [40050] AS timeSec, [40010] AS chatType, "
                    "  [45402] AS name, [45403] AS path, [45404] AS thumb, [45405] AS size, [45406] AS fid "
                    "FROM [files_in_chat_table] "
                    "WHERE [45406] = ?" + extra_sql + " "
                    "ORDER BY [45001] DESC LIMIT ?",
                    [fid, *args_extra, safe_limit],
                )
            except Exception:
                rows = []

        # 2) 文件名包含 md5 的兜底
        if not rows:
            try:
                rows = backend.query(
                    "SELECT "
                    "  [45001] AS id, [40027] AS convKey, [40050] AS timeSec, [40010] AS chatType, "
                    "  [45402] AS name, [45403] AS path, [45404] AS thumb, [45405] AS size, [45406] AS fid "
                    "FROM [files_in_chat_table] "
                    "WHERE instr(lower([45402]), ?) > 0" + extra_sql + " "
                    "ORDER BY [45001] DESC LIMIT ?",
                    [m, *args_extra, safe_limit],
                )
            except Exception:
                rows = []

        return rows

    def resolve_media_by_md5(
        self,
        md5: str,
        *,
        kind: str | None = None,
        force_scan: bool = False,
        conv_key: int | None = None,
        time_sec: int | None = None,
        expected_size: int | None = None,
    ) -> dict[str, Any]:
        """按需解析本地媒体：md5(hex) -> 可访问的 /media?path=...

        性能原则：
        - 默认只做“确定性快速命中”（文件名/side db 路径/缩略图），不触发扫盘
        - 只有显式 force_scan=true 才允许进入后台有界扫描（避免点开会话就把设备 I/O 打满）
        """

        m = (md5 or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{32}", m):
            raise ValueError("md5 必须是 32 位 hex")

        # 1) 已命中索引（md5->Cache_* 路径）
        with self._lock:
            hit = self._media_md5_index.get(m)
        if hit:
            try:
                p = Path(hit)
                if p.exists() and p.is_file():
                    return {
                        "status": "hit",
                        "md5": m,
                        "path": str(p),
                        "src": _media_ref_to_src(str(p)),
                        "via": "index",
                    }
            except Exception:
                pass

        # 2) 快速：文件名即 md5（极快，不需要任何扫盘）
        # 2.0) 无扩展名：部分缓存会直接用 md5 做文件名
        local0 = self._resolve_local_media_path(m, specs=[])
        if local0:
            with self._lock:
                self._media_md5_index.setdefault(m, local0)
            return {
                "status": "hit",
                "md5": m,
                "path": local0,
                "src": _media_ref_to_src(local0),
                "via": "filename.bare",
            }

        exts = ["jpg", "jpeg", "png", "webp", "gif", "bmp", "mp4", "mov", "mkv", "3gp", "webm", "amr", "silk", "opus", "mp3", "m4a", "aac", "wav", "flac"]
        if kind == "video":
            exts = ["mp4", "mov", "mkv", "3gp", "webm", "jpg", "png", "webp"]
        if kind == "audio":
            exts = ["amr", "silk", "opus", "mp3", "m4a", "aac", "wav", "flac", "jpg", "png", "webp"]
        for ext in exts:
            fn = f"{m}.{ext}"
            local = self._resolve_local_media_path(fn, specs=[])
            if local:
                with self._lock:
                    self._media_md5_index.setdefault(m, local)
                return {
                    "status": "hit",
                    "md5": m,
                    "path": local,
                    "src": _media_ref_to_src(local),
                    "via": "filename",
                }

        # 3) files_in_chat.db：尝试用元数据直接命中本地路径/缩略图
        meta_rows = self._files_in_chat_find_rows_for_md5(m, conv_key=conv_key, time_sec=time_sec)
        if (not meta_rows) and (conv_key is not None or time_sec is not None):
            # 兼容：不同表/不同版本的 convKey 语义可能不一致，过滤过严会导致误判 miss
            meta_rows = self._files_in_chat_find_rows_for_md5(m, conv_key=None, time_sec=None)
        best: dict[str, Any] | None = None
        if meta_rows:
            if time_sec is not None and int(time_sec) > 0:
                t0 = int(time_sec)

                def dist(r: dict[str, Any]) -> int:
                    try:
                        return abs(int(r.get("timeSec") or 0) - t0)
                    except Exception:
                        return 1 << 60

                best = min(meta_rows, key=dist)
            else:
                best = meta_rows[0]

        def _hit(path_str: str, *, via: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
            with self._lock:
                self._media_md5_index.setdefault(m, path_str)
            out = {
                "status": "hit",
                "md5": m,
                "path": path_str,
                "src": _media_ref_to_src(path_str),
                "via": via,
            }
            if extra:
                out.update(extra)
            return out

        if best:
            p0 = _str_or_none(best.get("path"))
            tp0 = _str_or_none(best.get("thumb"))
            name0 = _str_or_none(best.get("name"))

            # 3.1) 缩略图优先（体积更小，打开更快）
            if tp0:
                try:
                    tp = Path(tp0)
                    if tp.exists() and tp.is_file():
                        return _hit(str(tp), via="files_in_chat.thumb", extra={"meta": best})
                except Exception:
                    pass

            # 3.2) 绝对路径直读
            if p0:
                try:
                    p = Path(p0)
                    if p.exists() and p.is_file():
                        return _hit(str(p), via="files_in_chat.path", extra={"meta": best})
                except Exception:
                    pass

            # 3.3) name(45402) 可能是 <MD5>.jpg / xxx.mp4：尝试在常见目录定位
            if name0:
                # files_in_chat 里常见大写 MD5，这里交给 _resolve_local_media_path 做派生
                local = self._resolve_local_media_path(str(name0).strip(), specs=[])
                if local:
                    return _hit(local, via="files_in_chat.name", extra={"meta": best})

        # 4) 默认不触发扫盘：直接 miss（避免点开会话就把 I/O 打满）
        if not bool(force_scan):
            slim_meta = None
            if best:
                slim_meta = {
                    "id": best.get("id"),
                    "convKey": best.get("convKey"),
                    "timeSec": best.get("timeSec"),
                    "chatType": best.get("chatType"),
                    "name": best.get("name"),
                    "size": best.get("size"),
                }
            return {
                "status": "miss",
                "md5": m,
                "reason": "no_local_cache",
                "files_in_chat_rows": len(meta_rows),
                "files_in_chat_best": slim_meta,
            }

        # 5) 手动触发深度解析：后台有界扫描（md5->Cache_*）
        now = time.time()
        with self._lock:
            miss_at = self._media_md5_negative.get(m)
        if miss_at and (now - float(miss_at)) < float(self._media_negative_ttl_s):
            retry_after = max(1, int(float(self._media_negative_ttl_s) - (now - float(miss_at))))
            return {
                "status": "miss",
                "md5": m,
                "reason": "cooldown",
                "retry_after_s": retry_after,
            }

        expected_size_v: int | None = _int_or_none(expected_size)
        if (expected_size_v is None or expected_size_v <= 0) and best:
            expected_size_v = _int_or_none(best.get("size"))

        with self._lock:
            # 清理过期 miss
            for k, ts in list(self._media_md5_negative.items()):
                if (now - float(ts)) > float(self._media_negative_ttl_s):
                    self._media_md5_negative.pop(k, None)

            # 写入扫描提示（由 worker 消费）
            hint: dict[str, Any] = {}
            if expected_size_v and expected_size_v > 0:
                hint["expected_size"] = int(expected_size_v)
            if kind:
                hint["kind"] = str(kind)
            if hint:
                self._media_scan_hints[m] = hint

            if m not in self._media_scan_pending:
                self._media_scan_pending.add(m)
                try:
                    self._media_scan_queue.put_nowait(m)
                except Exception:
                    pass
                self._start_media_resolver_if_needed()

        st = self.status()
        return {
            "status": "pending",
            "md5": m,
            "media_index_running": bool(st.media_index_running),
            "media_index_scanned": int(st.media_index_scanned),
            "media_index_indexed": int(st.media_index_indexed),
            "media_index_errors": int(st.media_index_errors),
        }


    def _extract_media_for_message(
        self,
        blob: bytes | None,
        *,
        text_hint: str | None = None,
    ) -> MediaExtract:
        """从消息内容中解析媒体。

        返回 (media_kind, media_ref, media_src)：
        - media_kind: image/video
        - media_ref : 原始引用（URL / 本地路径 / download 链接），用于复制与调试
        - media_src : 可直接用于 <img>/<video> 的 src（可能为空）

        约束：
        - 绝不做“全盘递归扫描”来找媒体（避免卡死）
        - 只做轻量前缀解析 + 已知目录的存在性探测
        """

        hint = (text_hint or '').strip() or None

        if not blob and not hint:
            return MediaExtract(None, None, None, None, [], False)

        # 0) 先尝试直接从文本提示中拿到可用引用（某些消息提取文本只剩下 /download?...）
        if hint:
            # 直接 URL/路径 + 扩展名
            if hint.startswith(('http://', 'https://', 'file://', '/')) and _MEDIA_EXT_RE.search(hint):
                src = _media_ref_to_src(hint)
                kind = _infer_media_kind_from_ref(hint) or 'image'
                return MediaExtract(kind, hint, src, None, [], False)

        # 1) 直接路径/URL（最快）
        if blob:
            direct = _extract_first_media_ref(blob)
            if direct:
                src = _media_ref_to_src(direct)
                kind = _infer_media_kind_from_ref(direct)
                if (not kind) and (direct.startswith('/') or direct.startswith('file://')):
                    p0 = direct[len('file://') :] if direct.startswith('file://') else direct
                    try:
                        p = Path(p0)
                        if p.exists() and p.is_file():
                            kind = _infer_media_kind_from_file_magic(p)
                    except Exception:
                        pass
                return MediaExtract(kind or 'image', direct, src, None, [], False)


        # 1.5) diskcache Cache_* 直读：从 BLOB 前缀抽取 Cache_ 文件名，并在常见目录快速定位
        #      （避免 md5 扫盘带来的冷启动 I/O）。
        if blob:
            for name in _extract_cache_names(blob):
                local = self._resolve_local_media_path(name, specs=[])
                if local:
                    k = _infer_media_kind_from_file_magic(Path(local)) or _infer_media_kind_from_ref(local) or (
                        _infer_media_kind_from_ref(hint) if hint else None
                    )
                    return MediaExtract(k or 'image', local, _media_ref_to_src(local), None, [], False)


        # 2) 从 BLOB 中提取 md5 文件名，优先本地缓存命中
        rel: str | None = None
        specs: list[int] = []
        md5_files: list[str] = []
        if blob:
            rel, specs = _extract_download_rel_and_specs(blob)
            md5_files = _extract_md5_filenames(blob)

        # 2.1) 若 BLOB 没扫到 rel，则尝试从 hint 抽取 /download?... 片段
        if not rel and hint:
            lower = hint.lower()
            i = lower.find('/download?appid=')
            if i >= 0:
                rel = hint[i:].strip().strip("\"'<>")
                # 若是完整 URL，归一化为 path?query
                if rel.startswith(('http://', 'https://')) and ('multimedia.nt.qq.com.cn' in rel):
                    try:
                        from urllib.parse import urlparse

                        u = urlparse(rel)
                        rel = (u.path or '') + (('?' + u.query) if u.query else '')
                    except Exception:
                        pass

        kind_from_md5 = _infer_media_kind_from_ref(md5_files[0]) if md5_files else None

        # 3) 兜底：拼接 download URL（通常需要 rkey，且可能过期）
        if rel:
            rkey = _extract_rkey(blob) if blob else None
            if (not rkey) and hint:
                try:
                    rkey = _extract_rkey(hint.encode('utf-8', errors='ignore'))
                except Exception:
                    rkey = None

            # 从 rel 中提取 fileid，并尝试解析出 md5/size（用于本地缓存懒解析）
            fileid: str | None = None
            appid: int | None = None
            expected_size: int | None = None
            sha1: str | None = None
            md5_from_fileid: str | None = None
            try:
                m0 = re.search(r"fileid=([A-Za-z0-9_-]{20,})", rel)
                fileid = m0.group(1) if m0 else None
            except Exception:
                fileid = None
            if fileid:
                try:
                    info = parse_ntqq_download_fileid(fileid)
                except Exception:
                    info = None
                if info:
                    md5_from_fileid = info.md5
                    expected_size = info.size
                    sha1 = info.sha1
                    appid = info.appid

            url = _download_rel_to_url(rel, rkey)
            kind = (kind_from_md5 if 'kind_from_md5' in locals() else None) or (_infer_media_kind_from_ref(hint) if hint else None)
            base_name = _base_md5_from_filename(md5_files[0]) if md5_files else None
            md5_to_use = md5_from_fileid or base_name
            # rkey 为空时，浏览器直连大概率会返回 invalid rkey；此时只给 ref 以便复制/调试。
            return MediaExtract(
                kind,
                url,
                (url if rkey else None),
                md5_to_use,
                specs,
                bool(not rkey),
                fileid=fileid,
                expected_size=expected_size,
                sha1=sha1,
                appid=appid,
            )

        base = _base_md5_from_filename(md5_files[0]) if md5_files else None
        return MediaExtract((kind_from_md5 if 'kind_from_md5' in locals() else None), None, None, base, specs, False)

    def list_messages(
        self,
        recent_rowid: int,
        *,
        limit: int = 60,
        after_seq: int = 0,
        after_rowid: int = 0,
        mode: str = "fast",
    ) -> dict[str, Any]:
        s = self.get_session_row(recent_rowid)
        src = self.resolve_message_source(s, mode=mode)

        conv_key = _int_or_none(src.where_args[0]) if (len(src.where_args) == 1) else None

        safe_limit = max(1, min(int(limit), 200))
        args = list(src.where_args)
        where_sql = f"WHERE {src.where_sql}"
        cols = src.columns
        has_seq = "40003" in cols
        if has_seq and after_seq > 0 and after_rowid > 0:
            where_sql += f" AND ({_qident('40003')} < ? OR ({_qident('40003')} = ? AND rowid < ?))"
            args.extend([int(after_seq), int(after_seq), int(after_rowid)])
        elif after_rowid > 0:
            where_sql += " AND rowid < ?"
            args.append(int(after_rowid))
        args.append(safe_limit)

        time_expr = f"coalesce({_qident(src.time_column)},0)" if src.time_column else "0"

        include_content = (recent_rowid not in self._malformed_message_sessions)
        has_content = "40800" in cols
        content_bytes_expr = f"length({_qident('40800')})" if (include_content and has_content) else "NULL"
        content_hex_expr = f"hex(substr({_qident('40800')}, 1, 1024))" if (include_content and has_content) else "NULL"
        seq_expr = f"{_qident('40003')}" if has_seq else "NULL"
        order_by = f"ORDER BY {seq_expr} DESC, rowid DESC" if has_seq else "ORDER BY rowid DESC"

        sql = f"""
            SELECT
              rowid AS _rowid,
              {seq_expr} AS msgSeq,
              {time_expr} AS msgTime,
              {_qident("40011") if "40011" in cols else "NULL"} AS msgType,
              {_qident("40013") if "40013" in cols else "NULL"} AS sendType,
              {_qident("40020") if "40020" in cols else "NULL"} AS senderUid,
              {_qident("40090") if "40090" in cols else "NULL"} AS sendMemberName,
              {_qident("40093") if "40093" in cols else "NULL"} AS sendNickName,
              {_qident("40033") if "40033" in cols else "NULL"} AS senderUin,
              {content_bytes_expr} AS contentBytes,
              {content_hex_expr} AS contentHex
            FROM {_qident(src.table)}
            {where_sql}
            {order_by}
            LIMIT ?
        """.strip()

        def is_malformed_error(e: Exception) -> bool:
            msg = str(e).lower()
            return ("disk image is malformed" in msg) or ("diskimage is malformed" in msg) or ("malformed" in msg)

        try:
            rows = self._query(sql, args)
        except Exception as e:
            if include_content and is_malformed_error(e):
                # 记录一次：后续直接跳过内容读取，避免每次先慢失败
                self._malformed_message_sessions.add(recent_rowid)
                rows = self._query(sql.replace(content_bytes_expr, "NULL").replace(content_hex_expr, "NULL"), args)
            else:
                raise


        # 群成员名批量预取（避免每条消息 N+1 查询 group_info.db）
        if src.table == "group_msg_table" and conv_key:
            backend_g = self._ensure_side_backend(kind="group_info")
            if backend_g is not None:
                need: set[str] = set()
                gid = int(conv_key)

                for r in rows:
                    sender_uid = _str_or_none(r.get("senderUid"))
                    if not sender_uid:
                        continue
                    send_member = _str_or_none(r.get("sendMemberName"))
                    send_nick = _str_or_none(r.get("sendNickName"))
                    sender_name = send_member or send_nick or sender_uid or "未知"
                    if send_member:
                        continue
                    if sender_name != "未知" and sender_name != sender_uid:
                        continue

                    key = (gid, sender_uid)
                    with self._lock:
                        if key in self._group_member_name_cache:
                            continue
                    need.add(sender_uid)

                # 单页最多 60 条：IN (...) 足够安全；过多则截断（避免构造超长 SQL）
                if need:
                    uids = list(need)
                    if len(uids) > 80:
                        uids = uids[:80]
                    qs = ",".join(["?"] * len(uids))
                    found: set[str] = set()
                    try:
                        res = backend_g.query(
                            f"SELECT [1000] AS uid, [64003] AS card, [20002] AS nick FROM [group_member3] WHERE [60001]=? AND [1000] IN ({qs})",
                            [gid, *uids],
                        )
                    except Exception:
                        res = []

                    for row in res:
                        uid = _str_or_none(row.get("uid"))
                        if not uid:
                            continue
                        card = _str_or_none(row.get("card"))
                        nick = _str_or_none(row.get("nick"))
                        name = card or nick
                        if name:
                            name = self._sanitize_group_name(name) or name
                        with self._lock:
                            if len(self._group_member_name_cache) > 60_000:
                                self._group_member_name_cache.clear()
                            self._group_member_name_cache[(gid, uid)] = name
                        found.add(uid)

                    # miss 也缓存，避免本页重复探测
                    for uid in uids:
                        if uid in found:
                            continue
                        with self._lock:
                            self._group_member_name_cache.setdefault((gid, uid), None)


        messages: list[dict[str, Any]] = []
        next_after_rowid = 0
        next_after_seq = 0
        for r in rows:
            row_id = int(r.get("_rowid"))
            next_after_rowid = row_id
            next_after_seq = _int_or_none(r.get("msgSeq")) or next_after_seq
            t = int(r.get("msgTime") or 0)
            time_text = time.strftime("%H:%M", time.localtime(t)) if t else ""

            msg_type = _int_or_none(r.get("msgType"))
            sender_uid = _str_or_none(r.get("senderUid"))
            send_member = _str_or_none(r.get("sendMemberName"))
            send_nick = _str_or_none(r.get("sendNickName"))
            sender_name = send_member or send_nick or sender_uid or "未知"

            # 群聊发送者名兜底：当 40090/40093 缺失时，尝试用 (group_uin, senderUid) 去 group_info.db 反查
            if src.table == "group_msg_table" and conv_key and sender_uid:
                if (not send_member) and (sender_name == "未知" or sender_name == sender_uid):
                    try:
                        resolved = self.get_group_member_name(int(conv_key), sender_uid)
                    except Exception:
                        resolved = None
                    if resolved:
                        sender_name = resolved

            content_bytes = _int_or_none(r.get("contentBytes"))
            blob = _hex_to_bytes(_str_or_none(r.get("contentHex")))

            # 群聊用户名兜底：尝试从 gtip/xml-like 内容里提取 nm="昵称"
            if blob and (sender_name == "未知" or (sender_uid and sender_name == sender_uid)):
                nm = _extract_utf8_attr_value(blob, attr_name=b"nm")
                if nm:
                    sender_name = nm

            extracted = extract_best_text(blob, max_chars=520) if blob else None
            ascii_probe = _bytes_to_ascii_lower_probe(blob)

            adapted = adapt(
                msg_type=msg_type,
                blob_prefix_ascii_lower=ascii_probe,
                content_bytes=content_bytes,
                extracted_text=extracted,
            )
            media = self._extract_media_for_message(blob, text_hint=(extracted or adapted.preview))

            # UI 字段
            messages.append(
                {
                    "type": (media.kind or ("text" if (adapted.preview and not adapted.preview.startswith("[")) else "unknown")),
                    "sender": sender_name,
                    "time": time_text,
                    "time_sec": t,
                    "content": adapted.preview or adapted.summary or "",
                    "is_outgoing": bool(_int_or_none(r.get("sendType")) == 1),
                    "rowid": row_id,
                    "conv_key": conv_key,
                    "msg_type": msg_type,
                    "media_kind": media.kind,
                    "media_src": media.src,
                    "media_ref": media.ref,
                    "media_md5": media.md5,
                    "media_specs": media.specs,
                    "media_remote_needs_rkey": bool(media.remote_needs_rkey),
                    "media_fileid": media.fileid,
                    "media_appid": media.appid,
                    "media_expected_size": media.expected_size,
                    "media_sha1": media.sha1,
                },
            )

        # UI 习惯：最下面是最新消息
        messages.reverse()

        session_item = self._session_to_sidebar_item(s)
        if len(src.where_args) == 1:
            ck = _int_or_none(src.where_args[0])
            if ck and ck > 0:
                session_item["conv_key"] = int(ck)
                if s.chat_type == 2:
                    session_item["peer"] = f"g_{ck}"
                if s.peer_uid and str(s.peer_uid).strip().isdigit():
                    try:
                        session_item["is_shadow"] = (int(str(s.peer_uid).strip()) != int(ck))
                    except Exception:
                        pass

        return {
            "session": session_item,
            "source": {
                "table": src.table,
                "where_sql": src.where_sql,
                "where_args": src.where_args,
                "time_column": src.time_column,
                "seq_column": ("40003" if has_seq else None),
            },
            "messages": messages,
            "next_after_rowid": next_after_rowid,
            "next_after_seq": next_after_seq,
            "end_reached": len(rows) == 0,
        }

    def search_messages(
        self,
        recent_rowid: int,
        *,
        query: str,
        limit: int = 60,
        after_seq: int = 0,
        after_rowid: int = 0,
        max_scan: int = 2500,
        mode: str = "fast",
    ) -> dict[str, Any]:
        """
        在单个会话内做“近似搜索”（调试优先）：
        - 消息正文在 BLOB 内，无法用 SQL LIKE 直接命中
        - 这里采用：分页拉取 -> Python 侧用 preview/summary 过滤

        性能策略：
        - 限制最大扫描条数 max_scan，避免对超大群无限扫描导致卡死
        - 仍保持 keyset paging：通过 after_rowid 继续往更旧消息扫描
        """
        q = (query or "").strip()
        if not q:
            return self.list_messages(recent_rowid, limit=limit, after_rowid=after_rowid, mode=mode)

        safe_limit = max(1, min(int(limit), 200))
        safe_scan = max(safe_limit, min(int(max_scan), 50_000))

        matched: list[dict[str, Any]] = []
        scanned = 0
        next_after_rowid = int(after_rowid)
        next_after_seq = int(after_seq)
        end_reached = False

        # 逐页扫描，直到收集足够命中或触发 scan 上限
        while len(matched) < safe_limit and scanned < safe_scan:
            page = self.list_messages(
                recent_rowid,
                limit=min(200, safe_limit * 3),
                after_seq=next_after_seq,
                after_rowid=next_after_rowid,
                mode=mode,
            )
            msgs = page.get("messages") or []
            if not msgs:
                end_reached = True
                break

            # list_messages 的 messages 已按 rowid DESC；next_after_rowid 为最后一条的 rowid
            next_after_rowid = int(page.get("next_after_rowid") or 0)
            next_after_seq = int(page.get("next_after_seq") or 0)

            for m in msgs:
                scanned += 1
                hay = f"{m.get('sender','')} {m.get('content','')}"
                if q in hay:
                    matched.append(m)
                    if len(matched) >= safe_limit:
                        break
                if scanned >= safe_scan:
                    break

            if page.get("end_reached"):
                end_reached = True
                break
            if next_after_rowid <= 0:
                end_reached = True
                break

        # 复用 list_messages 的 session/source 信息（避免重复定位消息表）
        base = self.list_messages(recent_rowid, limit=1, after_seq=0, after_rowid=0, mode=mode)
        base["messages"] = matched
        base["next_after_rowid"] = next_after_rowid
        base["next_after_seq"] = next_after_seq
        base["end_reached"] = end_reached
        base["search"] = {
            "query": q,
            "scanned": scanned,
            "max_scan": safe_scan,
        }
        return base

    def get_session_raw(self, recent_rowid: int) -> dict[str, Any]:
        """
        返回会话“源数据”（用于适配/回传样本）。
        """
        s = self.get_session_row(recent_rowid)
        item = self._session_to_sidebar_item(s)
        out: dict[str, Any] = {
            "rowid": s.rowid,
            "chatType(40010)": s.chat_type,
            "peerUid(40021)": s.peer_uid,
            "peerUinAlt(40027)": s.peer_uin_alt,
            "peerUin(40030)": s.peer_uin,
            "convUin(40002)": s.conv_uin,
            "convId(40006)": s.conv_id,
            "sessionId(40001)": s.session_id,
            "lastTime(40050)": s.last_time,
            "avatarPath(41110)": s.avatar_path,
            "sendNickName(40093)": s.send_nick_name,
            "displayName(40094)": s.display_name,
            "remarkName(40095)": s.remark_name,
            "groupNickName(41135)": s.group_nick_name,
            "ui": item,
        }
        try:
            src = self.resolve_message_source(s)
            if s.chat_type == 2 and len(src.where_args) == 1:
                ck = _int_or_none(src.where_args[0])
                if ck and ck > 0:
                    out["convKey(40027)"] = int(ck)
                    out_ui = out.get("ui")
                    if isinstance(out_ui, dict):
                        out_ui["conv_key"] = int(ck)
                        out_ui["peer"] = f"g_{ck}"
                        if s.peer_uid and str(s.peer_uid).strip().isdigit():
                            try:
                                out_ui["is_shadow"] = (int(str(s.peer_uid).strip()) != int(ck))
                            except Exception:
                                pass
            out["messageSource"] = {
                "table": src.table,
                "where_sql": src.where_sql,
                "where_args": src.where_args,
                "time_column": src.time_column,
            }
        except Exception as e:
            out["messageSourceError"] = f"{type(e).__name__}: {e}"
        return out

    def get_message_raw(
        self,
        recent_rowid: int,
        msg_rowid: int,
        *,
        blob_prefix_bytes: int = 256,
        include_content_blob_prefix: bool = True,
    ) -> dict[str, Any]:
        """
        返回消息行“源数据”（只读、安全采样）：
        - 不拉全量 BLOB，只取 length + hex(prefix)
        - 默认会尽量包含 40800 的 prefix（若该会话已标记 malformed，则可关掉）
        """
        s = self.get_session_row(recent_rowid)
        src = self.resolve_message_source(s)
        cols = src.columns

        # 常见 BLOB 列（保守）：未来可按 schema 进一步自动识别
        blob_cols = {"40600", "40601", "40605", "40800", "40850", "40851"}

        def is_blob_col(c: str) -> bool:
            if c in blob_cols:
                return True
            # 消息表通常是数值列名：以 406/408 开头多为 blob
            return c.startswith("406") or c.startswith("408")

        select_parts: list[str] = [
            "rowid AS _rowid",
        ]
        for c in sorted(cols):
            if is_blob_col(c):
                # length 通常不触发 overflow 读取；prefix 可能触发，所以下面会 catch
                select_parts.append(f"length({_qident(c)}) AS {_qident(c + '__len')}")
                # 若该会话曾触发 malformed，则默认不读 40800 的 prefix，避免每次先慢失败
                if include_content_blob_prefix and (c != "40800" or (recent_rowid not in self._malformed_message_sessions)):
                    select_parts.append(
                        f"hex(substr({_qident(c)}, 1, {int(max(16, min(blob_prefix_bytes, 4096))) })) AS {_qident(c + '__hex')}",
                    )
            else:
                select_parts.append(f"{_qident(c)} AS {_qident(c)}")

        select_sql = ",\n  ".join(select_parts)
        where_sql = f"WHERE {src.where_sql} AND rowid = ?"
        args = list(src.where_args) + [int(msg_rowid)]
        sql = f"SELECT\n  {select_sql}\nFROM {_qident(src.table)}\n{where_sql}\nLIMIT 1"

        try:
            rows = self._query(sql, args)
        except Exception as e:
            # 若 prefix 读取触发 malformed，降级为“只取 length”
            msg = str(e).lower()
            if ("malformed" in msg) and include_content_blob_prefix:
                select_parts2: list[str] = ["rowid AS _rowid"]
                for c in sorted(cols):
                    if is_blob_col(c):
                        select_parts2.append(f"length({_qident(c)}) AS {_qident(c + '__len')}")
                    else:
                        select_parts2.append(f"{_qident(c)} AS {_qident(c)}")
                select_sql2 = ",\n  ".join(select_parts2)
                sql2 = f"SELECT\n  {select_sql2}\nFROM {_qident(src.table)}\n{where_sql}\nLIMIT 1"
                rows = self._query(sql2, args)
            else:
                raise

        if not rows:
            raise KeyError(f"未找到消息：recent_rowid={recent_rowid}, msg_rowid={msg_rowid}")

        row = rows[0]
        out: dict[str, Any] = {
            "recent_rowid": recent_rowid,
            "msg_rowid": int(row.get("_rowid") or msg_rowid),
            "table": src.table,
            "where_sql": src.where_sql,
            "where_args": src.where_args,
            "columns": row,
        }

        # 尝试生成一个预览（用于快速人工判断）
        hex_key = "40800__hex"
        blob = _hex_to_bytes(_str_or_none(row.get(hex_key)))
        extracted = extract_best_text(blob, max_chars=520) if blob else None
        ascii_probe = _bytes_to_ascii_lower_probe(blob)
        msg_type = _int_or_none(row.get("40011"))
        content_bytes = _int_or_none(row.get("40800__len"))
        adapted = adapt(
            msg_type=msg_type,
            blob_prefix_ascii_lower=ascii_probe,
            content_bytes=content_bytes,
            extracted_text=extracted,
        )
        out["preview"] = {
            "msg_type": msg_type,
            "extracted_text": extracted,
            "adapted": {"preview": adapted.preview, "summary": adapted.summary},
        }
        return out

    def list_messages_virtual(
        self,
        *,
        kind: str,
        conv_key: int,
        limit: int = 60,
        after_seq: int = 0,
        after_rowid: int = 0,
        mode: str = "fast",
    ) -> dict[str, Any]:
        """按 convKey 直接分页读取消息（不依赖 recent_contact_v3_table）。

        设计目标：
        - 解决“私聊/会话不在 recent 列表里，导致搜不到/点不开”的调试场景
        - 仍然坚持只读 + keyset paging（不做 offset 扫描）
        """

        k = (kind or "").strip().lower()
        ck = _int_or_none(conv_key) or 0
        if ck <= 0:
            raise ValueError("conv_key 必须 > 0")

        if k == "c2c":
            table = "c2c_msg_table"
        elif k == "group":
            table = "group_msg_table"
        else:
            raise ValueError(f"未知 kind: {kind}")

        if not self.table_exists(table):
            raise RuntimeError(f"缺少 {table}（无法读取该会话消息）")

        cols = self.table_columns(table)
        if "40027" not in cols:
            raise RuntimeError(f"{table} 缺少 conversationKey(40027)")

        def pick_time(cols0: set[str]) -> str | None:
            if "40050" in cols0:
                return "40050"
            if "40051" in cols0:
                return "40051"
            return None

        time_col = pick_time(cols)
        src = MessageSource(table, f"{_qident('40027')} = ?", [int(ck)], time_col, cols)
        session_item = self.build_virtual_session(kind=k, conv_key=int(ck))

        safe_limit = max(1, min(int(limit), 200))
        args = list(src.where_args)
        where_sql = f"WHERE {src.where_sql}"

        has_seq = "40003" in cols
        if has_seq and after_seq > 0 and after_rowid > 0:
            where_sql += f" AND ({_qident('40003')} < ? OR ({_qident('40003')} = ? AND rowid < ?))"
            args.extend([int(after_seq), int(after_seq), int(after_rowid)])
        elif after_rowid > 0:
            where_sql += " AND rowid < ?"
            args.append(int(after_rowid))
        args.append(safe_limit)

        time_expr = f"coalesce({_qident(src.time_column)},0)" if src.time_column else "0"

        key = str(session_item.get("rowid") or f"{k}:{ck}")
        include_content = (key not in self._malformed_message_virtual_sessions)
        has_content = "40800" in cols
        content_bytes_expr = f"length({_qident('40800')})" if (include_content and has_content) else "NULL"
        content_hex_expr = f"hex(substr({_qident('40800')}, 1, 1024))" if (include_content and has_content) else "NULL"
        seq_expr = f"{_qident('40003')}" if has_seq else "NULL"
        order_by = f"ORDER BY {seq_expr} DESC, rowid DESC" if has_seq else "ORDER BY rowid DESC"

        sql = f"""
            SELECT
              rowid AS _rowid,
              {seq_expr} AS msgSeq,
              {time_expr} AS msgTime,
              {_qident('40011') if '40011' in cols else 'NULL'} AS msgType,
              {_qident('40013') if '40013' in cols else 'NULL'} AS sendType,
              {_qident('40020') if '40020' in cols else 'NULL'} AS senderUid,
              {_qident('40090') if '40090' in cols else 'NULL'} AS sendMemberName,
              {_qident('40093') if '40093' in cols else 'NULL'} AS sendNickName,
              {_qident('40033') if '40033' in cols else 'NULL'} AS senderUin,
              {content_bytes_expr} AS contentBytes,
              {content_hex_expr} AS contentHex
            FROM {_qident(src.table)}
            {where_sql}
            {order_by}
            LIMIT ?
        """.strip()

        def is_malformed_error(e: Exception) -> bool:
            msg = str(e).lower()
            return ("disk image is malformed" in msg) or ("diskimage is malformed" in msg) or ("malformed" in msg)

        try:
            rows = self._query(sql, args)
        except Exception as e:
            if include_content and is_malformed_error(e):
                # 记录一次：后续直接跳过内容读取，避免每次先慢失败
                self._malformed_message_virtual_sessions.add(key)
                rows = self._query(sql.replace(content_bytes_expr, "NULL").replace(content_hex_expr, "NULL"), args)
            else:
                raise

        # 群成员名批量预取（避免每条消息 N+1 查询 group_info.db）
        if src.table == "group_msg_table" and ck:
            backend_g = self._ensure_side_backend(kind="group_info")
            if backend_g is not None:
                need: set[str] = set()
                gid = int(ck)

                for r in rows:
                    sender_uid = _str_or_none(r.get("senderUid"))
                    if not sender_uid:
                        continue
                    send_member = _str_or_none(r.get("sendMemberName"))
                    send_nick = _str_or_none(r.get("sendNickName"))
                    sender_name = send_member or send_nick or sender_uid or "未知"
                    if send_member:
                        continue
                    if sender_name != "未知" and sender_name != sender_uid:
                        continue

                    key0 = (gid, sender_uid)
                    with self._lock:
                        if key0 in self._group_member_name_cache:
                            continue
                    need.add(sender_uid)

                if need:
                    uids = list(need)
                    if len(uids) > 80:
                        uids = uids[:80]
                    qs = ",".join(["?"] * len(uids))
                    found: set[str] = set()
                    try:
                        res = backend_g.query(
                            f"SELECT [1000] AS uid, [64003] AS card, [20002] AS nick FROM [group_member3] WHERE [60001]=? AND [1000] IN ({qs})",
                            [gid, *uids],
                        )
                    except Exception:
                        res = []

                    for row in res:
                        uid = _str_or_none(row.get("uid"))
                        if not uid:
                            continue
                        card = _str_or_none(row.get("card"))
                        nick = _str_or_none(row.get("nick"))
                        name = card or nick
                        if name:
                            name = self._sanitize_group_name(name) or name
                        with self._lock:
                            if len(self._group_member_name_cache) > 60_000:
                                self._group_member_name_cache.clear()
                            self._group_member_name_cache[(gid, uid)] = name
                        found.add(uid)

                    for uid in uids:
                        if uid in found:
                            continue
                        with self._lock:
                            self._group_member_name_cache.setdefault((gid, uid), None)

        messages: list[dict[str, Any]] = []
        next_after_rowid = 0
        next_after_seq = 0
        for r in rows:
            row_id = int(r.get("_rowid"))
            next_after_rowid = row_id
            next_after_seq = _int_or_none(r.get("msgSeq")) or next_after_seq
            t = int(r.get("msgTime") or 0)
            time_text = time.strftime("%H:%M", time.localtime(t)) if t else ""

            msg_type = _int_or_none(r.get("msgType"))
            sender_uid = _str_or_none(r.get("senderUid"))
            send_member = _str_or_none(r.get("sendMemberName"))
            send_nick = _str_or_none(r.get("sendNickName"))
            sender_name = send_member or send_nick or sender_uid or "未知"

            # 群聊发送者名兜底：当 40090/40093 缺失时，尝试用 (group_uin, senderUid) 去 group_info.db 反查
            if src.table == "group_msg_table" and ck and sender_uid:
                if (not send_member) and (sender_name == "未知" or sender_name == sender_uid):
                    try:
                        resolved = self.get_group_member_name(int(ck), sender_uid)
                    except Exception:
                        resolved = None
                    if resolved:
                        sender_name = resolved

            content_bytes = _int_or_none(r.get("contentBytes"))
            blob = _hex_to_bytes(_str_or_none(r.get("contentHex")))

            # 群聊用户名兜底：尝试从 gtip/xml-like 内容里提取 nm="昵称"
            if blob and (sender_name == "未知" or (sender_uid and sender_name == sender_uid)):
                nm = _extract_utf8_attr_value(blob, attr_name=b"nm")
                if nm:
                    sender_name = nm

            extracted = extract_best_text(blob, max_chars=520) if blob else None
            ascii_probe = _bytes_to_ascii_lower_probe(blob)

            adapted = adapt(
                msg_type=msg_type,
                blob_prefix_ascii_lower=ascii_probe,
                content_bytes=content_bytes,
                extracted_text=extracted,
            )
            media = self._extract_media_for_message(blob, text_hint=(extracted or adapted.preview))

            messages.append(
                {
                    "type": (media.kind or ("text" if (adapted.preview and not adapted.preview.startswith("[")) else "unknown")),
                    "sender": sender_name,
                    "time": time_text,
                    "time_sec": t,
                    "content": adapted.preview or adapted.summary or "",
                    "is_outgoing": bool(_int_or_none(r.get("sendType")) == 1),
                    "rowid": row_id,
                    "conv_key": int(ck),
                    "msg_type": msg_type,
                    "media_kind": media.kind,
                    "media_src": media.src,
                    "media_ref": media.ref,
                    "media_md5": media.md5,
                    "media_specs": media.specs,
                    "media_remote_needs_rkey": bool(media.remote_needs_rkey),
                    "media_fileid": media.fileid,
                    "media_appid": media.appid,
                    "media_expected_size": media.expected_size,
                    "media_sha1": media.sha1,
                },
            )

        # UI 习惯：最下面是最新消息
        messages.reverse()

        return {
            "session": session_item,
            "source": {
                "table": src.table,
                "where_sql": src.where_sql,
                "where_args": src.where_args,
                "time_column": src.time_column,
                "seq_column": ("40003" if has_seq else None),
            },
            "messages": messages,
            "next_after_rowid": next_after_rowid,
            "next_after_seq": next_after_seq,
            "end_reached": len(rows) == 0,
        }

    def get_message_raw_virtual(
        self,
        *,
        kind: str,
        conv_key: int,
        msg_rowid: int,
        blob_prefix_bytes: int = 256,
        include_content_blob_prefix: bool = True,
    ) -> dict[str, Any]:
        """返回“虚拟会话”的消息行源数据（只读、安全采样）。"""

        k = (kind or "").strip().lower()
        ck = _int_or_none(conv_key) or 0
        rid = _int_or_none(msg_rowid) or 0
        if ck <= 0 or rid <= 0:
            raise ValueError("conv_key/msg_rowid 必须 > 0")

        if k == "c2c":
            table = "c2c_msg_table"
        elif k == "group":
            table = "group_msg_table"
        else:
            raise ValueError(f"未知 kind: {kind}")

        if not self.table_exists(table):
            raise RuntimeError(f"缺少 {table}")

        cols = sorted(self.table_columns(table))
        blob_cols = {"40600", "40601", "40605", "40800", "40850", "40851"}

        select_parts = ["rowid AS _rowid"]
        for c in cols:
            if c in blob_cols:
                # 允许跳过 40800，避免 malformed 会话每次展开都慢失败
                if (not include_content_blob_prefix) and c == "40800":
                    select_parts.append(f"length({_qident(c)}) AS {_qident(c + '__len')}")
                    select_parts.append(f"NULL AS {_qident(c + '__hex')}")
                else:
                    select_parts.append(f"length({_qident(c)}) AS {_qident(c + '__len')}")
                    n = max(16, min(int(blob_prefix_bytes), 4096))
                    select_parts.append(f"hex(substr({_qident(c)}, 1, {n})) AS {_qident(c + '__hex')}")
            else:
                select_parts.append(f"{_qident(c)} AS {_qident(c)}")

        sql = f"SELECT {', '.join(select_parts)} FROM {_qident(table)} WHERE rowid = ? AND {_qident('40027')} = ? LIMIT 1"
        rows = self._query(sql, [int(rid), int(ck)])
        if not rows:
            raise KeyError(f"消息不存在：{table} rowid={rid} convKey={ck}")

        return {
            "kind": k,
            "conv_key": int(ck),
            "table": table,
            "row": rows[0],
        }

    def search_contacts(self, *, query: str, limit: int = 50) -> list[dict[str, Any]]:
        """搜索联系人/好友（用于定位“私聊不在 recent 列表里”的对象）。"""

        q = (query or "").strip()
        if not q:
            return []

        backend = self._ensure_side_backend(kind="profile_info")
        if backend is None:
            return []

        safe_limit = max(1, min(int(limit), 200))
        try:
            rows = backend.query(
                "SELECT p.[1000] AS uid, p.[20002] AS nick, b.[1001] AS remark, b.[1002] AS uin "
                "FROM [profile_info_v6] p "
                "LEFT JOIN [buddy_list] b ON b.[1000]=p.[1000] "
                "WHERE instr(p.[20002], ?) > 0 OR instr(b.[1001], ?) > 0 OR instr(p.[1000], ?) > 0 "
                "LIMIT ?",
                [q, q, q, safe_limit],
            )
        except Exception:
            rows = []

        # 批量映射 uid -> convKey（使用 buddy_msg_fts，小表可扫描）
        uids: list[str] = []
        for r in rows:
            u = _str_or_none(r.get("uid"))
            if u:
                uids.append(u)

        conv_by_uid: dict[str, int] = {}
        buddy = self._ensure_side_backend(kind="buddy_msg_fts")
        if buddy is not None and uids:
            def chunks(values: list[str], size: int = 80) -> list[list[str]]:
                return [values[i : i + size] for i in range(0, len(values), size)]

            for ch in chunks(uids, size=80):
                qs = ",".join(["?"] * len(ch))
                try:
                    res = buddy.query(
                        "SELECT [40021] AS peerUid, [40027] AS convKey, max([40050]) AS lastTime "
                        f"FROM [buddy_msg_fts] WHERE [40021] IN ({qs}) GROUP BY [40021], [40027]",
                        list(ch),
                    )
                except Exception:
                    res = []

                best: dict[str, tuple[int, int]] = {}
                for row in res:
                    pu = _str_or_none(row.get("peerUid"))
                    ck2 = _int_or_none(row.get("convKey"))
                    lt = _int_or_none(row.get("lastTime"))
                    if not pu or not ck2 or ck2 <= 0:
                        continue
                    t = int(lt or 0)
                    cur = best.get(pu)
                    if cur is None or t > cur[0]:
                        best[pu] = (t, int(ck2))

                for pu, (_t, ck2) in best.items():
                    conv_by_uid[pu] = int(ck2)

        out: list[dict[str, Any]] = []
        for r in rows:
            uid = _str_or_none(r.get("uid"))
            if not uid:
                continue
            nick = _str_or_none(r.get("nick"))
            remark = _str_or_none(r.get("remark"))
            uin = _int_or_none(r.get("uin"))
            ck2 = conv_by_uid.get(uid)
            out.append(
                {
                    "uid": uid,
                    "nick": nick,
                    "remark": remark,
                    "uin": uin,
                    "conv_key": ck2,
                    "display": remark or nick or uid,
                },
            )

        return out

    def search_buddy_messages(
        self,
        *,
        query: str,
        limit: int = 80,
        after_time: int = 0,
        after_rowid: int = 0,
    ) -> dict[str, Any]:
        """在 buddy_msg_fts.db 中搜索私聊消息文本（无 tokenizer 依赖，按需扫描小表）。"""

        q = (query or "").strip()
        if not q:
            return {"query": "", "rows": [], "next_after_time": 0, "next_after_rowid": 0, "end_reached": True}

        backend = self._ensure_side_backend(kind="buddy_msg_fts")
        if backend is None:
            return {"query": q, "rows": [], "next_after_time": 0, "next_after_rowid": 0, "end_reached": True}

        safe_limit = max(1, min(int(limit), 200))
        args: list[Any] = []
        like = " OR ".join([f"instr({_qident(c)}, ?) > 0" for c in ["41701", "41702", "41703", "41704", "41705", "41706", "41707"]])
        args.extend([q] * 7)

        where = f"({like})"
        if after_time > 0 and after_rowid > 0:
            where += f" AND ({_qident('40050')} < ? OR ({_qident('40050')} = ? AND rowid < ?))"
            args.extend([int(after_time), int(after_time), int(after_rowid)])

        args.append(safe_limit)

        sql = (
            "SELECT rowid AS rowid, [40027] AS convKey, [40021] AS peerUid, [40020] AS senderUid, "
            "[40050] AS timeSec, [41701] AS t1, [41702] AS t2, [41703] AS t3, [41704] AS t4, [41705] AS t5, [41706] AS t6, [41707] AS t7 "
            "FROM [buddy_msg_fts] "
            f"WHERE {where} "
            "ORDER BY [40050] DESC, rowid DESC "
            "LIMIT ?"
        )

        rows = backend.query(sql, args)

        # 批量预取昵称（避免 N+1）
        uids: set[str] = set()
        for r in rows:
            pu = _str_or_none(r.get("peerUid"))
            su = _str_or_none(r.get("senderUid"))
            if pu:
                uids.add(pu)
            if su:
                uids.add(su)

        profile = self._ensure_side_backend(kind="profile_info")
        if profile is not None and uids:
            ulist = list(uids)

            def chunks(values: list[str], size: int = 200) -> list[list[str]]:
                return [values[i : i + size] for i in range(0, len(values), size)]

            for ch in chunks(ulist, size=200):
                qs = ",".join(["?"] * len(ch))
                try:
                    res = profile.query(
                        f"SELECT [1000] AS uid, [20002] AS nick FROM [profile_info_v6] WHERE [1000] IN ({qs})",
                        list(ch),
                    )
                except Exception:
                    res = []

                with self._lock:
                    for row in res:
                        uid = _str_or_none(row.get("uid"))
                        nick = _str_or_none(row.get("nick"))
                        if uid:
                            self._uid_display_name_cache.setdefault(uid, nick)

        out_rows: list[dict[str, Any]] = []
        next_after_time = 0
        next_after_rowid2 = 0
        for r in rows:
            rid = _int_or_none(r.get("rowid")) or 0
            t = _int_or_none(r.get("timeSec")) or 0
            next_after_time = t
            next_after_rowid2 = rid

            ck2 = _int_or_none(r.get("convKey")) or 0
            peer_uid = _str_or_none(r.get("peerUid"))
            sender_uid = _str_or_none(r.get("senderUid"))

            texts = [
                _str_or_none(r.get("t1")),
                _str_or_none(r.get("t2")),
                _str_or_none(r.get("t3")),
                _str_or_none(r.get("t4")),
                _str_or_none(r.get("t5")),
                _str_or_none(r.get("t6")),
                _str_or_none(r.get("t7")),
            ]
            content = next((x for x in texts if x), "")
            if len(content) > 520:
                content = content[:520] + "…"

            peer_name = self.get_uid_display_name(peer_uid) or peer_uid or "未知"
            sender_name = self.get_uid_display_name(sender_uid) or sender_uid or "未知"
            time_text = time.strftime("%m-%d %H:%M", time.localtime(int(t))) if t else ""

            out_rows.append(
                {
                    "rowid": rid,
                    "conv_key": ck2,
                    "peer_uid": peer_uid,
                    "peer_name": peer_name,
                    "sender_uid": sender_uid,
                    "sender_name": sender_name,
                    "time_sec": t,
                    "time": time_text,
                    "content": content,
                },
            )

        return {
            "query": q,
            "rows": out_rows,
            "next_after_time": int(next_after_time),
            "next_after_rowid": int(next_after_rowid2),
            "end_reached": len(rows) == 0,
        }

    def browse_table(
        self,
        table: str,
        *,
        limit: int = 50,
        after_rowid: int = 0,
    ) -> dict[str, Any]:
        """
        通用表浏览（调试用，尽量避免大 BLOB）：
        - 默认按 rowid DESC keyset 分页
        - 对 blob 列输出 length + hex(prefix)
        """
        if not self.table_exists(table):
            raise KeyError(f"表不存在：{table}")
        safe_limit = max(1, min(int(limit), 200))
        cols = sorted(self.table_columns(table))
        blob_cols = {c for c in cols if c in {"40800", "40850", "40851", "40600", "40601", "40605", "40051"}}

        select_parts = ["rowid AS _rowid"]
        for c in cols:
            if c in blob_cols:
                select_parts.append(f"length({_qident(c)}) AS {_qident(c + '__len')}")
                select_parts.append(f"hex(substr({_qident(c)}, 1, 64)) AS {_qident(c + '__hex')}")
            else:
                select_parts.append(f"{_qident(c)} AS {_qident(c)}")

        where = ""
        args: list[Any] = []
        if after_rowid and int(after_rowid) > 0:
            where = "WHERE rowid < ?"
            args.append(int(after_rowid))
        args.append(safe_limit)

        sql = (
            "SELECT\n  "
            + ",\n  ".join(select_parts)
            + f"\nFROM {_qident(table)}\n{where}\nORDER BY rowid DESC\nLIMIT ?"
        )
        rows = self._query(sql, args)
        next_after = int(rows[-1].get("_rowid")) if rows else 0
        return {
            "table": table,
            "rows": rows,
            "next_after_rowid": next_after,
            "end_reached": len(rows) == 0,
        }

    def execute_readonly_sql(self, sql: str, *, limit: int = 200) -> list[dict[str, Any]]:
        """
        调试控制台：执行只读 SQL。

        安全约束（最小化误操作）：
        - 只允许以 SELECT / PRAGMA / WITH 开头
        - 自动加 LIMIT（若调用方未写 LIMIT）
        """
        s = (sql or "").strip().rstrip(";")
        if not s:
            return []
        head = s.lstrip().split(None, 1)[0].lower() if s.strip() else ""
        if head not in {"select", "pragma", "with"}:
            raise ValueError("仅允许执行 SELECT / PRAGMA / WITH 语句")

        safe_limit = max(1, min(int(limit), 2000))
        # 简易检测：若包含 limit 关键字，则不强行追加（避免破坏语义）
        if " limit " not in (" " + s.lower() + " "):
            s = f"{s} LIMIT {safe_limit}"
        return self._query(s)
