from __future__ import annotations

import json
import os
import stat
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class AppConfig:
    """
    QQDecryptX Web 的可持久化配置（优先于环境变量）。

    设计目标：
    - 让“默认可用”（例如默认开启媒体预览）
    - 允许 WebUI 修改并持久化
    - 尽量兼容原有 QQDX_* 环境变量（首次生成配置时会读取）
    """

    version: int = 1

    # Web
    host: str = "0.0.0.0"
    port: int = 8000

    # Runtime
    db_concurrency: int = 1

    # SQLCipher / DB
    db_path: str = ""
    beacon_db_path: str = ""
    nt_uid: str = ""
    key: str = ""
    hmac: str = ""
    plaintext_header_size: str = ""

    # Media
    media_preview: bool = True
    # 冒号分隔的绝对路径列表；为空表示使用内置白名单
    media_roots: str = ""
    media_scan_max_files: int = 20000
    media_scan_max_seconds: float = 6.0
    media_negative_ttl_s: float = 120.0

    def to_public_dict(self) -> dict[str, Any]:
        """用于 UI 展示的安全字典（隐藏 key）。"""

        d = asdict(self)
        if d.get("key"):
            d["key"] = "***"
        return d


def _project_root() -> Path:
    # qqdecryptx_web/core/app_config.py -> project root = parents[2]
    return Path(__file__).resolve().parents[2]


def default_config_path() -> Path:
    env = (os.getenv("QQDX_CONFIG_PATH") or "").strip()
    if env:
        try:
            p = Path(env).expanduser()
            return p if p.is_absolute() else (_project_root() / p)
        except Exception:
            pass
    return _project_root() / "qqdx_config.json"


def _coerce_int(v: Any, default: int, *, lo: int | None = None, hi: int | None = None) -> int:
    try:
        i = int(v)
    except Exception:
        i = int(default)
    if lo is not None:
        i = max(int(lo), i)
    if hi is not None:
        i = min(int(hi), i)
    return i


def _coerce_float(v: Any, default: float, *, lo: float | None = None, hi: float | None = None) -> float:
    try:
        f = float(v)
    except Exception:
        f = float(default)
    if lo is not None:
        f = max(float(lo), f)
    if hi is not None:
        f = min(float(hi), f)
    return f


def _coerce_str(v: Any, default: str = "") -> str:
    if v is None:
        return default
    try:
        return str(v).strip()
    except Exception:
        return default


def _coerce_bool(v: Any, default: bool = False) -> bool:
    if isinstance(v, bool):
        return v
    s = _coerce_str(v, "")
    if not s:
        return bool(default)
    return s.lower() in {"1", "true", "yes", "on"}


def _from_dict(d: dict[str, Any]) -> AppConfig:
    cfg = AppConfig()
    cfg.version = _coerce_int(d.get("version"), cfg.version, lo=1, hi=999)
    cfg.host = _coerce_str(d.get("host"), cfg.host) or cfg.host
    cfg.port = _coerce_int(d.get("port"), cfg.port, lo=1, hi=65535)
    cfg.db_concurrency = _coerce_int(d.get("db_concurrency"), cfg.db_concurrency, lo=1, hi=32)

    cfg.db_path = _coerce_str(d.get("db_path"), cfg.db_path)
    cfg.beacon_db_path = _coerce_str(d.get("beacon_db_path"), cfg.beacon_db_path)
    cfg.nt_uid = _coerce_str(d.get("nt_uid"), cfg.nt_uid)
    cfg.key = _coerce_str(d.get("key"), cfg.key)
    cfg.hmac = _coerce_str(d.get("hmac"), cfg.hmac)
    cfg.plaintext_header_size = _coerce_str(d.get("plaintext_header_size"), cfg.plaintext_header_size)

    cfg.media_preview = _coerce_bool(d.get("media_preview"), cfg.media_preview)
    cfg.media_roots = _coerce_str(d.get("media_roots"), cfg.media_roots)
    cfg.media_scan_max_files = _coerce_int(d.get("media_scan_max_files"), cfg.media_scan_max_files, lo=200, hi=2_000_000)
    cfg.media_scan_max_seconds = _coerce_float(d.get("media_scan_max_seconds"), cfg.media_scan_max_seconds, lo=0.2, hi=120.0)
    cfg.media_negative_ttl_s = _coerce_float(d.get("media_negative_ttl_s"), cfg.media_negative_ttl_s, lo=1.0, hi=24 * 3600.0)
    return cfg


def _env_seed(cfg: AppConfig) -> AppConfig:
    """首次生成配置时，从 QQDX_* 环境变量填充（兼容老用法）。"""

    cfg.db_path = _coerce_str(os.getenv("QQDX_DB_PATH"), cfg.db_path)
    cfg.beacon_db_path = _coerce_str(os.getenv("QQDX_BEACON_DB_PATH"), cfg.beacon_db_path)
    cfg.nt_uid = _coerce_str(os.getenv("QQDX_NT_UID"), cfg.nt_uid)
    cfg.key = _coerce_str(os.getenv("QQDX_KEY"), cfg.key)
    cfg.hmac = _coerce_str(os.getenv("QQDX_HMAC"), cfg.hmac)
    cfg.plaintext_header_size = _coerce_str(os.getenv("QQDX_PLAINTEXT_HEADER_SIZE"), cfg.plaintext_header_size)

    cfg.db_concurrency = _coerce_int(os.getenv("QQDX_DB_CONCURRENCY"), cfg.db_concurrency, lo=1, hi=32)
    cfg.media_preview = _coerce_bool(os.getenv("QQDX_MEDIA_PREVIEW"), cfg.media_preview)
    cfg.media_roots = _coerce_str(os.getenv("QQDX_MEDIA_ROOTS"), cfg.media_roots)
    cfg.media_scan_max_files = _coerce_int(os.getenv("QQDX_MEDIA_SCAN_MAX_FILES"), cfg.media_scan_max_files, lo=200, hi=2_000_000)
    cfg.media_scan_max_seconds = _coerce_float(os.getenv("QQDX_MEDIA_SCAN_MAX_SECONDS"), cfg.media_scan_max_seconds, lo=0.2, hi=120.0)
    cfg.media_negative_ttl_s = _coerce_float(os.getenv("QQDX_MEDIA_NEGATIVE_TTL_S"), cfg.media_negative_ttl_s, lo=1.0, hi=24 * 3600.0)
    return cfg


def load_config(path: Path | None = None) -> tuple[AppConfig, Path]:
    """
    加载配置：
    - 若不存在：生成默认配置（并尝试用 env 种子填充），写入到磁盘
    - 若存在：读取并做类型纠正
    """

    p = path or default_config_path()
    try:
        if p.exists() and p.is_file():
            raw = p.read_text("utf-8")
            data = json.loads(raw) if raw.strip() else {}
            if isinstance(data, dict):
                return _from_dict(data), p
    except Exception:
        # 读取失败：回退到默认配置（不覆盖原文件，避免误伤）
        pass

    cfg = _env_seed(AppConfig())
    # 首次生成时写入，便于用户直接编辑/通过 WebUI 修改
    try:
        save_config(cfg, p, create_only=True)
    except Exception:
        pass
    return cfg, p


def save_config(cfg: AppConfig, path: Path | None = None, *, create_only: bool = False) -> Path:
    p = path or default_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)

    if create_only and p.exists():
        return p

    data = asdict(cfg)
    data["_saved_at"] = int(time.time())

    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    # 尽量把敏感配置限制为仅当前用户可读写
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass
    tmp.replace(p)
    try:
        os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass
    return p


def update_config(cfg: AppConfig, updates: dict[str, Any]) -> AppConfig:
    """
    基于用户输入更新配置（做最基本的类型校验）。

    约束：
    - 若 key 传入空字符串/None：保持原值（避免 WebUI 误清空）
    """

    d = asdict(cfg)
    for k, v in (updates or {}).items():
        if k not in d:
            continue
        if k == "key" and (v is None or str(v).strip() == ""):
            continue
        d[k] = v
    return _from_dict(d)

