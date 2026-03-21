from __future__ import annotations

import json
import re
import anyio
import mimetypes
import os
import stat
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

from .core.app_config import AppConfig, load_config, save_config, update_config
from .core.sqlcipher import detect_sqlcipher_backends
from .core.service import NtqqDbService

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"

app = Starlette()

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def _calc_static_ver() -> str:
    """给静态资源加版本号，避免浏览器缓存导致 JS/CSS 不更新。"""
    try:
        js = (STATIC_DIR / 'app.js').stat().st_mtime_ns
        css = (STATIC_DIR / 'app.css').stat().st_mtime_ns
        return f'{js:x}-{css:x}'
    except Exception:
        return str(int(time.time()))


STATIC_VER = _calc_static_ver()
templates.env.globals['static_ver'] = STATIC_VER

_cfg, _cfg_path = load_config()

# 全局状态（允许被 /settings 动态更新）
app.state.cfg_lock = threading.RLock()
app.state.config = _cfg
app.state.config_path = _cfg_path
app.state.db_limiter = anyio.CapacityLimiter(int(_cfg.db_concurrency or 1))
app.state.svc = NtqqDbService(cfg=_cfg)


_MD5_HEX_RE = re.compile(r"^[0-9a-f]{32}$")

_CONV_TOKEN_RE = re.compile(r"^conv:(c2c|group):(\d+)$")


def _get_cfg(request: Request) -> AppConfig:
    with request.app.state.cfg_lock:
        return request.app.state.config


def _get_cfg_path(request: Request) -> Path:
    with request.app.state.cfg_lock:
        return request.app.state.config_path


def _get_svc(request: Request) -> NtqqDbService:
    with request.app.state.cfg_lock:
        return request.app.state.svc


def _get_db_limiter(request: Request) -> anyio.CapacityLimiter:
    with request.app.state.cfg_lock:
        return request.app.state.db_limiter



# ---------------------------
# Media proxy (read-only)
# ---------------------------

_ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
_ALLOWED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".3gp", ".webm"}
_ALLOWED_AUDIO_EXTS = {".amr", ".silk", ".opus", ".ogg", ".mp3", ".m4a", ".aac", ".wav", ".flac"}
_AUDIO_MIME_BY_EXT = {
    ".amr": "audio/amr",
    ".silk": "audio/silk",
    ".opus": "audio/opus",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
}
_IMAGE_MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

_DEFAULT_MEDIA_ROOTS = [
    "/data/user/0/com.tencent.mobileqq",
    "/data/user_de/0/com.tencent.mobileqq",
    "/data/data/com.tencent.mobileqq",
    "/storage/emulated/0/Android/data/com.tencent.mobileqq",
    "/sdcard/Android/data/com.tencent.mobileqq",
    "/storage/emulated/0/Android/media/com.tencent.mobileqq",
    "/sdcard/Android/media/com.tencent.mobileqq",
    "/storage/emulated/0/tencent",
    "/sdcard/tencent",
]

_BOOL_TRUE = {"1", "true", "yes", "on"}
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_EXT_BY_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "video/mp4": ".mp4",
    "audio/amr": ".amr",
    "audio/silk": ".silk",
    "audio/opus": ".opus",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/wav": ".wav",
    "audio/flac": ".flac",
}


def _parse_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in _BOOL_TRUE


def _sanitize_download_name(name: str | None) -> str | None:
    """生成安全的下载文件名（避免 header 注入与奇怪字符）。"""

    if not name:
        return None
    s = str(name).strip()
    if not s:
        return None

    # 去掉路径部分
    s = s.split("/")[-1].split("\\")[-1]
    s = s.replace("\r", "").replace("\n", "")
    s = _SAFE_NAME_RE.sub("_", s).strip("._")
    if not s:
        return None

    # 限制长度：保留扩展名
    if len(s) > 120:
        base, dot, ext = s.rpartition(".")
        if dot and ext and 1 <= len(ext) <= 8:
            base = base[: max(1, 120 - (len(ext) + 1))]
            s = base + "." + ext
        else:
            s = s[:120]

    return s


def _iter_media_roots() -> list[Path]:
    """
    允许访问的媒体根目录：
    - 默认仅允许 QQ 相关目录
    - 允许通过配置文件（或 env `QQDX_MEDIA_ROOTS`）覆盖（冒号分隔）
    """
    raw = ""
    try:
        with app.state.cfg_lock:
            raw = (app.state.config.media_roots or "").strip()
    except Exception:
        raw = ""
    if not raw:
        raw = (os.getenv("QQDX_MEDIA_ROOTS") or "").strip()
    roots = [p.strip() for p in raw.split(":") if p.strip()] if raw else list(_DEFAULT_MEDIA_ROOTS)
    out: list[Path] = []
    for r in roots:
        if not r.startswith("/"):
            continue
        out.append(Path(r))
    return out


def _is_under_root(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except Exception:
        return False


def _validate_media_path(path_str: str) -> Path:
    if not path_str or "\x00" in path_str:
        raise HTTPException(status_code=400, detail="path 为空或包含非法字符")

    p = Path(path_str)
    if not p.is_absolute():
        raise HTTPException(status_code=400, detail="仅允许绝对路径")

    try:
        resolved = p.resolve(strict=True)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="文件不存在")
    except PermissionError:
        raise HTTPException(status_code=403, detail="无权限访问该路径（PermissionError）")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"非法路径：{type(e).__name__}: {e}")

    try:
        st = resolved.stat()
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="文件不存在")
    except PermissionError:
        raise HTTPException(status_code=403, detail="无权限读取目标文件（PermissionError）")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"无法读取文件属性：{type(e).__name__}: {e}")
    if not stat.S_ISREG(int(st.st_mode)):
        raise HTTPException(status_code=400, detail="目标不是普通文件")

    roots = [_r.resolve(strict=False) for _r in _iter_media_roots()]
    ok = any(_is_under_root(resolved, root) for root in roots)
    if not ok:
        raise HTTPException(status_code=403, detail="path 不在允许的根目录内")

    return resolved


def _parse_range_header(range_header: str, *, file_size: int) -> tuple[int, int] | None:
    """解析 HTTP Range（仅支持单段 bytes=）。"""
    if not range_header:
        return None
    h = range_header.strip()
    if not h.lower().startswith('bytes='):
        return None
    spec = h[6:].split(',', 1)[0].strip()
    if '-' not in spec:
        return None
    start_s, end_s = spec.split('-', 1)
    try:
        if start_s == '':
            # suffix: bytes=-500
            suffix = int(end_s)
            if suffix <= 0:
                return None
            start = max(0, file_size - suffix)
            end = file_size - 1
            return start, end

        start = int(start_s)
        if start < 0:
            return None
        end = (int(end_s) if end_s else (file_size - 1))
        if end < start:
            return None
        end = min(end, file_size - 1)
        if start >= file_size:
            return None
        return start, end
    except Exception:
        return None


def _iter_file_range(p: Path, *, start: int, end: int, chunk_size: int = 1024 * 1024):
    with p.open('rb') as f:
        f.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = f.read(min(int(chunk_size), remaining))
            if not chunk:
                break
            yield chunk
            remaining -= len(chunk)


def _detect_media_type_by_magic(p: Path) -> str | None:
    """对无扩展名/不可信扩展名的文件做轻量魔数识别。"""

    try:
        with p.open('rb') as f:
            head = f.read(64)
    except Exception:
        return None

    # JPEG
    if len(head) >= 3 and head[:3] == b"\xFF\xD8\xFF":
        return 'image/jpeg'

    # PNG
    if len(head) >= 8 and head[:8] == b"\x89PNG\r\n\x1a\n":
        return 'image/png'

    # GIF
    if len(head) >= 6 and (head[:6] == b'GIF87a' or head[:6] == b'GIF89a'):
        return 'image/gif'

    # WEBP
    if len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'image/webp'

    # MP4/MOV/3GP 等通常包含 ftyp box
    if len(head) >= 12 and head[4:8] == b'ftyp':
        return 'video/mp4'

    # AMR
    if head.startswith(b"#!AMR"):
        return 'audio/amr'

    # SILK
    if head.startswith(b"#!SILK"):
        return 'audio/silk'

    # OGG/OPUS
    if len(head) >= 4 and head[:4] == b'OggS':
        return 'audio/ogg'

    # WAV
    if len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WAVE':
        return 'audio/wav'

    # FLAC
    if len(head) >= 4 and head[:4] == b'fLaC':
        return 'audio/flac'

    # MP3 (ID3 or frame sync)
    if len(head) >= 3 and head[:3] == b'ID3':
        return 'audio/mpeg'
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return 'audio/mpeg'

    return None


def _on_shutdown() -> None:
    try:
        with app.state.cfg_lock:
            s = app.state.svc
        s.close()
    except Exception:
        pass

app.add_event_handler("shutdown", _on_shutdown)


def _render_error(
    request: Request,
    *,
    title: str,
    details: str,
    sessions: list[dict] | None = None,
    active_rowid: int | None = None,
) -> HTMLResponse:
    return templates.TemplateResponse(
        "error.html",
        _template_ctx(
            request,
            title=title,
            details=details,
            pre_id="error-details",
            sessions=sessions or [],
            active_rowid=active_rowid,
        ),
    )


def _safe_json(obj) -> str:  # noqa: ANN001
    try:
        return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    except Exception:
        return str(obj)


def _to_int(value: str | None, default: int = 0) -> int:
    try:
        return int(value) if value is not None else default
    except Exception:
        return default


def _template_ctx(request: Request, **extra) -> dict:
    """统一模板上下文，避免到处重复 status/config 传参。"""

    svc = _get_svc(request)
    st = svc.status()
    cfg = _get_cfg(request)
    out = {
        "request": request,
        "status": st,
        "status_dict": asdict(st),
        "app_config": cfg,
        "config_path": str(_get_cfg_path(request)),
    }
    out.update(extra)
    return out


def _apply_config(cfg: AppConfig, *, save: bool = True) -> None:
    """
    应用新配置到全局状态：
    - 更新 app.state.config / limiter / service
    - 可选：落盘保存
    """

    old: NtqqDbService | None = None
    with app.state.cfg_lock:
        if save:
            save_config(cfg, app.state.config_path)
        old = app.state.svc
        app.state.config = cfg
        app.state.db_limiter = anyio.CapacityLimiter(int(cfg.db_concurrency or 1))
        app.state.svc = NtqqDbService(cfg=cfg)

    # 释放锁后再关闭旧服务，避免阻塞其它请求
    try:
        if old is not None:
            old.close()
    except Exception:
        pass


def index(request: Request) -> HTMLResponse:
    svc = _get_svc(request)
    q = (request.query_params.get("q") or "").strip() or None
    sessions: list[dict] = []
    error: str | None = None
    note: str | None = None

    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=120, query=q)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        note = (
            "数据库未就绪：请按 README 安装 SQLCipher 后端（sqlcipher CLI 或 Python 后端），"
            "并在 /settings（或配置文件）中配置 db_path / beacon_db_path。"
        )

    return templates.TemplateResponse(
        "index.html",
        _template_ctx(
            request,
            sessions=sessions,
            active_rowid=None,
            error=error,
            note=note,
            q=q or "",
        ),
    )


def channels(request: Request) -> HTMLResponse:
    """
    频道会话页（chatType=16）：
    - 只读/调试定位：仅列 recent_contact_v3_table 的会话条目
    - 暂不支持消息详情（点击条目会进入占位页/源数据）
    """

    svc = _get_svc(request)
    q_raw = (request.query_params.get("q") or "").strip()

    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=120, query=None)
        channels_items = svc.list_channels(limit=120, query=q_raw or None)
    except Exception as e:
        sessions = []
        try:
            sessions = svc.list_sessions(limit=60, query=None)
        except Exception:
            sessions = []
        return _render_error(
            request,
            title="加载失败",
            details=_safe_json({"error": f"{type(e).__name__}: {e}", "path": "/channels"}),
            sessions=sessions,
            active_rowid=None,
        )

    return templates.TemplateResponse(
        "channels.html",
        _template_ctx(
            request,
            sessions=sessions,
            active_rowid=None,
            channels=channels_items,
            q=q_raw,
        ),
    )


def conv_view(request: Request) -> HTMLResponse:
    """通过 convKey 打开“虚拟会话”。

    说明：
    - 该路径不依赖 recent_contact_v3_table
    - 主要用于定位“私聊不在会话列表/搜索不到”的样本
    """

    svc = _get_svc(request)
    kind = str(request.path_params.get("kind") or "")
    conv_key = request.path_params.get("conv_key")
    conv_key_i = int(conv_key) if isinstance(conv_key, int) else _to_int(str(conv_key), 0)

    k = (kind or "").strip().lower()
    if k not in {"c2c", "group"}:
        raise HTTPException(status_code=404, detail=f"未知 conv kind: {kind}")

    after_rowid = _to_int(request.query_params.get("after_rowid"), 0)
    after_seq = _to_int(request.query_params.get("after_seq"), 0)
    if after_rowid <= 0 and after_seq <= 0:
        after_rowid = _to_int(request.query_params.get("after"), 0)

    q = (request.query_params.get("q") or "").strip() or None
    deep = _to_int(request.query_params.get("deep"), 0) == 1
    mode = (request.query_params.get("mode") or "fast").strip() or "fast"

    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=120, query=None)
        session_item = svc.build_virtual_session(kind=k, conv_key=int(conv_key_i))
    except Exception as e:
        sessions = []
        try:
            sessions = svc.list_sessions(limit=120, query=None)
        except Exception:
            sessions = []
        return _render_error(
            request,
            title="加载失败",
            details=_safe_json({"error": f"{type(e).__name__}: {e}", "kind": k, "conv_key": conv_key_i}),
            sessions=sessions,
            active_rowid=None,
        )

    return templates.TemplateResponse(
        "session_async.html",
        _template_ctx(
            request,
            sessions=sessions,
            active_rowid=None,
            session=session_item,
            messages=[],
            source=None,
            next_after_rowid=0,
            next_after_seq=0,
            end_reached=False,
            q=q or "",
            deep=deep,
            mode=mode,
            after_rowid=after_rowid,
            after_seq=after_seq,
            search=None,
        ),
    )


async def search_page(request: Request) -> HTMLResponse:
    """全局搜索（用于定位 missing session / message）。"""

    svc = _get_svc(request)
    q = (request.query_params.get("q") or "").strip()

    try:
        with anyio.fail_after(8.0):
            def work():
                svc.ensure_ready()
                sessions = svc.list_sessions(limit=120, query=None)
                contacts = svc.search_contacts(query=q, limit=50) if q else []
                msgs = svc.search_buddy_messages(query=q, limit=120) if q else {"query": "", "rows": [], "end_reached": True}
                return sessions, contacts, msgs

            sessions, contacts, msgs = await anyio.to_thread.run_sync(
                work,
                abandon_on_cancel=True,
                limiter=_get_db_limiter(request),
            )

        return templates.TemplateResponse(
            "search.html",
            _template_ctx(
                request,
                sessions=sessions,
                active_rowid=None,
                q=q,
                contacts=contacts,
                buddy_msgs=msgs,
            ),
        )
    except TimeoutError:
        return _render_error(
            request,
            title="搜索超时（>8s）",
            details=_safe_json({"q": q, "note": "建议缩短关键词，或先在会话页做本页过滤。"}),
            sessions=[],
            active_rowid=None,
        )
    except Exception as e:
        return _render_error(
            request,
            title="搜索失败",
            details=_safe_json({"error": f"{type(e).__name__}: {e}", "q": q}),
            sessions=[],
            active_rowid=None,
        )


async def api_session_messages(request: Request) -> JSONResponse:
    """会话消息分页 API（用于前端异步渲染）。

    设计目标：
    - /session 先秒开返回骨架页
    - 消息页通过该 API 拉取，失败也要“快速失败”而不是让浏览器一直转圈
    """

    svc = _get_svc(request)
    recent_row_id = str(request.path_params.get("recent_row_id") or "")

    after_rowid = _to_int(request.query_params.get("after_rowid"), 0)
    after_seq = _to_int(request.query_params.get("after_seq"), 0)
    if after_rowid <= 0 and after_seq <= 0:
        after_rowid = _to_int(request.query_params.get("after"), 0)

    q = (request.query_params.get("q") or "").strip() or None
    deep = _to_int(request.query_params.get("deep"), 0) == 1
    mode = (request.query_params.get("mode") or "fast").strip() or "fast"

    try:
        # 备注：sqlcipher CLI 后端自带 sentinel 读取超时；这里的 fail_after 仅做兜底。
        # 必须保证“快失败”，避免浏览器一直转圈。
        with anyio.fail_after(6.0):
            def work():
                svc.ensure_ready()
                token = (str(recent_row_id) or "").strip()
                m = _CONV_TOKEN_RE.match(token)
                if m:
                    kind = m.group(1)
                    conv_key = int(m.group(2))
                    return svc.list_messages_virtual(
                        kind=kind,
                        conv_key=conv_key,
                        limit=60,
                        after_seq=after_seq,
                        after_rowid=after_rowid,
                        mode=mode,
                    )

                rid = int(token)
                if deep and q:
                    return svc.search_messages(
                        recent_rowid=rid,
                        query=q,
                        limit=60,
                        after_seq=after_seq,
                        after_rowid=after_rowid,
                        mode=mode,
                    )
                return svc.list_messages(
                    recent_rowid=rid,
                    limit=60,
                    after_seq=after_seq,
                    after_rowid=after_rowid,
                    mode=mode,
                )

            page = await anyio.to_thread.run_sync(
                work,
                abandon_on_cancel=True,
                limiter=_get_db_limiter(request),
            )

        return JSONResponse(page)
    except TimeoutError:
        return JSONResponse(
            {
                "error": "TimeoutError: 会话消息加载超时（>6s）",
                "recent_row_id": recent_row_id,
                "after_seq": after_seq,
                "after_rowid": after_rowid,
                "q": q,
                "deep": deep,
                "mode": mode,
                "status": asdict(svc.status()),
            },
            status_code=504,
        )
    except Exception as e:
        return JSONResponse(
            {
                "error": f"{type(e).__name__}: {e}",
                "recent_row_id": recent_row_id,
                "after_seq": after_seq,
                "after_rowid": after_rowid,
                "q": q,
                "deep": deep,
                "mode": mode,
                "status": asdict(svc.status()),
            },
            status_code=500,
        )


async def api_media_resolve(request: Request) -> JSONResponse:
    """按需解析本地媒体（md5 -> 本地 Cache_*）。

    说明：
    - NTQQ 的消息里常见的是 `<md5>.jpg`，但本地缓存文件名通常是 `Cache_*`，无法直接按文件名定位。
    - 远程 download URL 往往缺失/过期 rkey，直接打开会返回 `invalid rkey`。
    - 因此：媒体显示必须优先本地缓存命中；这里提供懒加载 + 后台有界扫描。
    """

    svc = _get_svc(request)
    md5 = (request.query_params.get("md5") or "").strip().lower()
    kind = (request.query_params.get("kind") or "").strip().lower() or None
    force = _to_int(request.query_params.get("force"), 0) == 1
    conv_key = _to_int(request.query_params.get("conv_key"), 0)
    time_sec = _to_int(request.query_params.get("time_sec"), 0)
    expected_size = _to_int(request.query_params.get("expected_size"), 0)
    conv_key_v = int(conv_key) if conv_key > 0 else None
    time_sec_v = int(time_sec) if time_sec > 0 else None
    expected_size_v = int(expected_size) if expected_size > 0 else None
    if not _MD5_HEX_RE.fullmatch(md5):
        raise HTTPException(status_code=400, detail="md5 必须是 32 位 hex")

    try:
        # 解析本地媒体不依赖 DB，但保持服务 ready 便于后续诊断信息一致
        svc.ensure_ready()
        with anyio.fail_after(2.0):
            def work():
                return svc.resolve_media_by_md5(
                    md5,
                    kind=kind,
                    force_scan=force,
                    conv_key=conv_key_v,
                    time_sec=time_sec_v,
                    expected_size=expected_size_v,
                )

            out = await anyio.to_thread.run_sync(
                work,
                abandon_on_cancel=True,
                limiter=_get_db_limiter(request),
            )
        # 若命中本地文件：提前做一次 /media 同款校验，避免前端拿到 src 但实际 403/无权限导致“空白破图”。
        try:
            if isinstance(out, dict) and (out.get("status") == "hit"):
                p = (out.get("path") or "").strip()
                if p:
                    _validate_media_path(p)
        except HTTPException as e:
            detail = getattr(e, "detail", None) or str(e)
            p = (out.get("path") or "").strip() if isinstance(out, dict) else ""

            reason = "proxy_denied"
            msg = str(detail or "")
            if int(getattr(e, "status_code", 0) or 0) == 403:
                reason = "not_allowed" if ("不在允许的根目录" in msg) else "permission"
            elif int(getattr(e, "status_code", 0) or 0) == 404:
                reason = "not_found"

            roots = [str(r) for r in _iter_media_roots()]
            out = {
                "status": "miss",
                "md5": md5,
                "reason": reason,
                "error": detail,
                "hit_path": p or None,
                "allowed_roots": roots[:12],
                "allowed_roots_total": len(roots),
            }

        return JSONResponse(out)
    except TimeoutError:
        return JSONResponse({"status": "pending", "md5": md5, "error": "TimeoutError: resolve 超时"}, status_code=504)
    except Exception as e:
        return JSONResponse({"status": "error", "md5": md5, "error": f"{type(e).__name__}: {e}"}, status_code=500)


def session_view(request: Request) -> HTMLResponse:
    svc = _get_svc(request)
    recent_row_id = request.path_params.get("recent_row_id")
    recent_row_id_i = int(recent_row_id) if isinstance(recent_row_id, int) else _to_int(str(recent_row_id), 0)
    if recent_row_id_i <= 0:
        raise HTTPException(status_code=404, detail="recent_row_id 不合法")

    # 高性能 keyset paging：
    # - 优先用 msgSeq(40003) + rowid 作为游标（匹配 (40027,40003) 索引）
    # - 兼容旧参数 after（仅 rowid）
    after_rowid = _to_int(request.query_params.get("after_rowid"), 0)
    after_seq = _to_int(request.query_params.get("after_seq"), 0)
    if after_rowid <= 0 and after_seq <= 0:
        after_rowid = _to_int(request.query_params.get("after"), 0)
    q = (request.query_params.get("q") or "").strip() or None
    deep = _to_int(request.query_params.get("deep"), 0) == 1
    mode = (request.query_params.get("mode") or "fast").strip() or "fast"

    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=120, query=None)
        row = svc.get_session_row(int(recent_row_id_i))
        if int(row.chat_type or 0) == 16:
            # 频道：暂不支持消息详情，避免误触大表/错误映射导致的“点开很慢才失败”
            return _render_error(
                request,
                title="频道暂未适配消息详情（chatType=16）",
                details=_safe_json(
                    {
                        "note": "该会话被标记为 chatType=16（频道/特殊会话）。当前仅支持会话列表与源数据采样，消息详情暂不开放。",
                        "recent_row_id": recent_row_id_i,
                        "hint": {
                            "channels_page": "/channels",
                            "raw_session_json": f"/raw/session/{int(recent_row_id_i)}",
                            "sql_console": "/sql",
                        },
                        "session_row": asdict(row),
                    },
                ),
                sessions=sessions,
                active_rowid=recent_row_id_i,
            )

        # 只生成会话条目（骨架页秒开），消息由前端再调 /api 拉取
        session_item = svc._session_to_sidebar_item(row)
        # 骨架页必须秒开：不在这里做消息表探测/反查（否则会话点击会变慢甚至卡死）。
    except Exception as e:
        sessions = []
        try:
            sessions = svc.list_sessions(limit=120, query=None)
        except Exception:
            sessions = []
        return _render_error(
            request,
            title="加载失败",
            details=_safe_json(
                {
                    "error": f"{type(e).__name__}: {e}",
                    "recent_row_id": recent_row_id_i,
                    "after_seq": after_seq,
                    "after_rowid": after_rowid,
                    "q": q,
                    "deep": deep,
                    "mode": mode,
                },
            ),
            sessions=sessions,
            active_rowid=recent_row_id_i,
        )

    return templates.TemplateResponse(
        "session_async.html",
        _template_ctx(
            request,
            sessions=sessions,
            active_rowid=recent_row_id_i,
            session=session_item,
            messages=[],
            source=None,
            next_after_rowid=0,
            next_after_seq=0,
            end_reached=False,
            q=q or "",
            deep=deep,
            mode=mode,
            after_rowid=after_rowid,
            after_seq=after_seq,
            search=None,
        ),
    )


def diagnostics(request: Request) -> HTMLResponse:
    svc = _get_svc(request)
    sessions: list[dict] = []
    error: str | None = None
    deps: dict = {}
    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=60, query=None)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"

    try:
        deps = detect_sqlcipher_backends()
        deps.update(
            {
                "python": sys.version.split()[0],
                "python_executable": sys.executable,
                "cwd": os.getcwd(),
                "is_root": (int(os.geteuid()) == 0) if hasattr(os, "geteuid") else None,
                "config_path": str(_get_cfg_path(request)),
            },
        )
        try:
            deps["media_dirs"] = svc.diagnostics_media_dirs(limit=120)
        except Exception:
            pass
        if (not deps.get("sqlcipher_cli")) and (not deps.get("pysqlcipher3")) and (not deps.get("sqlcipher3")):
            deps["hint"] = "未检测到可用 SQLCipher 后端：可优先安装 sqlcipher CLI（Termux: pkg install sqlcipher）。"
        if deps.get("is_root") is False:
            deps["hint_root"] = "当前非 root：若需要读取 QQ 私有目录（/data/user/0/...），请重新启动（默认会自动提权），或用 ./scripts/run.sh。"
    except Exception:
        deps = {}

    return templates.TemplateResponse(
        "diagnostics.html",
        _template_ctx(
            request,
            sessions=sessions,
            active_rowid=None,
            error=error,
            deps=deps,
        ),
    )


def settings_page(request: Request) -> HTMLResponse:
    """设置页：修改并持久化 qqdx_config.json（优先于环境变量）。"""

    svc = _get_svc(request)
    sessions: list[dict] = []
    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=60, query=None)
    except Exception:
        sessions = []

    cfg = _get_cfg(request)
    return templates.TemplateResponse(
        "settings.html",
        _template_ctx(
            request,
            sessions=sessions,
            active_rowid=None,
            key_saved=bool((cfg.key or "").strip()),
        ),
    )


def api_settings_get(request: Request) -> JSONResponse:
    cfg = _get_cfg(request)
    return JSONResponse(
        {
            "config": cfg.to_public_dict(),
            "config_path": str(_get_cfg_path(request)),
        },
    )


async def api_settings_update(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except Exception:
        payload = None

    if not isinstance(payload, dict):
        return JSONResponse({"error": "InvalidRequest: body 必须是 JSON object"}, status_code=400)

    old = _get_cfg(request)
    new_cfg = update_config(old, payload)
    _apply_config(new_cfg, save=True)

    return JSONResponse(
        {
            "ok": True,
            "config": new_cfg.to_public_dict(),
            "config_path": str(_get_cfg_path(request)),
        },
    )


def tables(request: Request) -> HTMLResponse:
    svc = _get_svc(request)
    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=60, query=None)
        items = svc.list_tables()
        return templates.TemplateResponse(
            "tables.html",
            _template_ctx(
                request,
                sessions=sessions,
                active_rowid=None,
                tables=items,
            ),
        )
    except Exception as e:
        return _render_error(
            request,
            title="加载失败",
            details=_safe_json({"error": f"{type(e).__name__}: {e}", "path": "/tables"}),
            sessions=[],
            active_rowid=None,
        )


def table_view(request: Request) -> HTMLResponse:
    svc = _get_svc(request)
    table_name = str(request.path_params.get("table_name") or "")
    after = _to_int(request.query_params.get("after"), 0)
    limit = _to_int(request.query_params.get("limit"), 50)
    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=60, query=None)
        info = svc.get_table_info(table_name)
        page = svc.browse_table(table_name, limit=limit, after_rowid=after)
        return templates.TemplateResponse(
            "table.html",
            _template_ctx(
                request,
                sessions=sessions,
                active_rowid=None,
                table=table_name,
                info=info,
                rows=page.get("rows") or [],
                next_after_rowid=page.get("next_after_rowid") or 0,
                end_reached=bool(page.get("end_reached")),
                limit=limit,
                after=after,
            ),
        )
    except Exception as e:
        sessions: list[dict] = []
        try:
            sessions = svc.list_sessions(limit=60, query=None)
        except Exception:
            sessions = []
        return _render_error(
            request,
            title="加载失败",
            details=_safe_json({"error": f"{type(e).__name__}: {e}", "table": table_name, "after": after, "limit": limit}),
            sessions=sessions,
            active_rowid=None,
        )


def sql_console(request: Request) -> HTMLResponse:
    svc = _get_svc(request)
    # 兼容旧模板参数：q / sql
    sql = (request.query_params.get("sql") or request.query_params.get("q") or "").strip()
    limit = _to_int(request.query_params.get("limit"), 200)
    rows: list[dict] | None = None
    error: str | None = None

    sessions: list[dict] = []
    try:
        svc.ensure_ready()
        sessions = svc.list_sessions(limit=60, query=None)
        if sql:
            rows = svc.execute_readonly_sql(sql, limit=limit)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"

    return templates.TemplateResponse(
        "sql.html",
        _template_ctx(
            request,
            sessions=sessions,
            active_rowid=None,
            sql=sql,
            limit=limit,
            rows=rows,
            error=error,
        ),
    )


def raw_session(request: Request) -> JSONResponse:
    svc = _get_svc(request)
    recent_row_id = request.path_params.get("recent_row_id")
    recent_row_id_i = int(recent_row_id) if isinstance(recent_row_id, int) else _to_int(str(recent_row_id), 0)
    if recent_row_id_i <= 0:
        raise HTTPException(status_code=404, detail="recent_row_id 不合法")
    svc.ensure_ready()
    return JSONResponse(svc.get_session_raw(int(recent_row_id_i)))


def raw_message(request: Request) -> JSONResponse:
    svc = _get_svc(request)
    recent_row_id = str(request.path_params.get("recent_row_id") or "")
    msg_row_id = request.path_params.get("msg_row_id")
    msg_row_id_i = int(msg_row_id) if isinstance(msg_row_id, int) else _to_int(str(msg_row_id), 0)
    if msg_row_id_i <= 0:
        raise HTTPException(status_code=404, detail="msg_row_id 不合法")
    svc.ensure_ready()
    token = (str(recent_row_id) or "").strip()
    m = _CONV_TOKEN_RE.match(token)
    if m:
        kind = m.group(1)
        conv_key = int(m.group(2))
        return JSONResponse(svc.get_message_raw_virtual(kind=kind, conv_key=conv_key, msg_rowid=int(msg_row_id_i)))
    return JSONResponse(svc.get_message_raw(int(token), int(msg_row_id_i)))


def api_status(request: Request) -> JSONResponse:
    """
    给前端/脚本用的轻量状态：不强制 ensure_ready，避免每次都触发昂贵初始化。
    """
    svc = _get_svc(request)
    return JSONResponse(asdict(svc.status()))


def media_proxy(request: Request):
    """只读本地文件代理（用于图片/视频预览）。

    说明：
    - path 必须为绝对路径且落在允许的根目录下
    - 支持无扩展名的 QQ Cache_* 文件（通过魔数识别）
    - 支持 Range（解决 <video> 在部分浏览器/WebView 下无法拖动/无法播放的问题）
    """

    path = (request.query_params.get("path") or "").strip()
    if not path:
        raise HTTPException(status_code=400, detail="缺少 path 参数")

    download = _parse_bool(request.query_params.get("download"))
    requested_name = _sanitize_download_name(request.query_params.get("name"))

    resolved = _validate_media_path(path)
    ext = resolved.suffix.lower()

    # 先信任扩展名；否则用魔数兜底识别（QQ 的 Cache_* 文件常无扩展名）
    media_type = _IMAGE_MIME_BY_EXT.get(ext) or _AUDIO_MIME_BY_EXT.get(ext)
    if not media_type:
        media_type, _ = mimetypes.guess_type(str(resolved))
    if (ext and (ext not in _ALLOWED_IMAGE_EXTS) and (ext not in _ALLOWED_VIDEO_EXTS) and (ext not in _ALLOWED_AUDIO_EXTS)) or (not media_type):
        magic = _detect_media_type_by_magic(resolved)
        if magic:
            media_type = magic
        elif download:
            # 导出模式：允许未知类型（作为二进制下载），便于拿到原始 Cache_* 离线分析。
            media_type = "application/octet-stream"
        else:
            raise HTTPException(status_code=400, detail=f"不支持的媒体类型（ext={ext or '(none)'}）")

    filename: str | None = None
    if download:
        base = requested_name or _sanitize_download_name(resolved.name) or "media"
        if not Path(base).suffix:
            suf = (resolved.suffix or _EXT_BY_MIME.get(media_type or "")) or ""
            if suf:
                base = base + suf
        filename = base

    try:
        st = resolved.stat()
        file_size = int(st.st_size)
    except Exception:
        file_size = 0

    range_header = request.headers.get('range') or request.headers.get('Range')
    if range_header and file_size > 0:
        r = _parse_range_header(range_header, file_size=file_size)
        if r is not None:
            start, end = r
            headers = {
                'Content-Range': f'bytes {start}-{end}/{file_size}',
                'Accept-Ranges': 'bytes',
                'Content-Length': str(end - start + 1),
                'Cache-Control': 'public, max-age=3600',
                'X-Content-Type-Options': 'nosniff',
            }
            if download and filename:
                headers['Content-Disposition'] = f'attachment; filename="{filename}"'
            return StreamingResponse(
                _iter_file_range(resolved, start=start, end=end),
                status_code=206,
                media_type=media_type or 'application/octet-stream',
                headers=headers,
            )

    # 无 Range：直接 FileResponse（FastAPI/Starlette 通常也能处理 Range，但这里显式兜底）
    headers = {
        'Cache-Control': 'public, max-age=3600',
        'Accept-Ranges': 'bytes',
        'X-Content-Type-Options': 'nosniff',
    }
    if download and filename:
        return FileResponse(
            str(resolved),
            media_type=media_type or 'application/octet-stream',
            headers=headers,
            filename=filename,
            content_disposition_type='attachment',
        )
    return FileResponse(
        str(resolved),
        media_type=media_type or 'application/octet-stream',
        headers=headers,
    )


# ---------------------------
# Route registration (Starlette)
# ---------------------------

app.add_route("/", index, methods=["GET"])
app.add_route("/channels", channels, methods=["GET"])
app.add_route("/conv/{kind:str}/{conv_key:int}", conv_view, methods=["GET"])
app.add_route("/search", search_page, methods=["GET"])
app.add_route("/api/session/{recent_row_id}/messages", api_session_messages, methods=["GET"])
app.add_route("/api/media/resolve", api_media_resolve, methods=["GET"])
app.add_route("/session/{recent_row_id:int}", session_view, methods=["GET"])
app.add_route("/diagnostics", diagnostics, methods=["GET"])
app.add_route("/settings", settings_page, methods=["GET"])
app.add_route("/tables", tables, methods=["GET"])
app.add_route("/table/{table_name:str}", table_view, methods=["GET"])
app.add_route("/sql", sql_console, methods=["GET"])
app.add_route("/raw/session/{recent_row_id:int}", raw_session, methods=["GET"])
app.add_route("/raw/message/{recent_row_id}/{msg_row_id:int}", raw_message, methods=["GET"])
app.add_route("/api/status", api_status, methods=["GET"])
app.add_route("/api/settings", api_settings_get, methods=["GET"])
app.add_route("/api/settings", api_settings_update, methods=["POST"])
app.add_route("/media", media_proxy, methods=["GET"])
