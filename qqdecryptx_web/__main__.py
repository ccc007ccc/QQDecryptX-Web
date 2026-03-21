from __future__ import annotations

import argparse
import os
import shlex
import shutil
import sys
from pathlib import Path
from typing import NoReturn

import uvicorn

from .core.app_config import load_config


def _is_root() -> bool:
    try:
        return int(os.geteuid()) == 0
    except Exception:
        return False


def _project_root() -> Path:
    # qqdecryptx_web/__main__.py -> project root = parents[1]
    return Path(__file__).resolve().parents[1]


def _find_root_runner() -> str | None:
    # 优先 sudo（Termux 的 tsu 通常会提供 sudo，并且能保留 Termux 的 PATH），再退回 su。
    # 备注：Termux 的 tsu 本体不支持 `-c`，因此这里不直接调用 tsu。
    for name in ("sudo", "su"):
        if shutil.which(name):
            return name
    return None


def _reexec_as_root(argv: list[str]) -> NoReturn:
    runner = _find_root_runner()
    if not runner:
        print("未找到 su/sudo，无法自动提权；请手动在 root shell 下启动。", file=sys.stderr)
        raise SystemExit(2)

    # 去掉 --root/--no-root，避免递归/矛盾
    args = [a for a in argv if a not in {"--root", "--no-root"}]

    py = sys.executable
    root = _project_root()

    # sudo：尽量保留 Termux 环境（sqlcipher/其它依赖往往在 Termux PATH 里）
    if runner == "sudo":
        try:
            os.chdir(root)
        except Exception:
            pass
        os.execvp(runner, [runner, "-E", py, *args])

    # su：Android 的 su 往往会重置 PATH，导致找不到 Termux 的 sqlcipher 等命令。
    # 这里显式注入 PATH/LD_LIBRARY_PATH 等关键变量，尽量贴近 Termux 运行环境。
    env_parts: list[str] = []
    for k in ("PATH", "LD_LIBRARY_PATH", "TMPDIR", "HOME", "PREFIX"):
        v = (os.getenv(k) or "").strip()
        if not v:
            continue
        env_parts.append(f"export {k}={shlex.quote(v)}")
    env_prefix = ("; ".join(env_parts) + "; ") if env_parts else ""

    cmd = env_prefix + f"cd {shlex.quote(str(root))} && {shlex.quote(py)} " + " ".join(
        shlex.quote(a) for a in args
    )
    os.execvp(runner, [runner, "-c", cmd])


def main(argv: list[str] | None = None) -> int:
    argv = list(argv or sys.argv[1:])

    p = argparse.ArgumentParser(prog="python -m qqdecryptx_web", add_help=True)
    p.add_argument("--root", action="store_true", help="强制使用 su/sudo 以 root 启动（默认已启用）")
    p.add_argument("--no-root", action="store_true", help="禁用自动提权（用于数据库/媒体在可读路径）")
    p.add_argument("--host", default="", help="监听地址（为空则使用配置文件）")
    p.add_argument("--port", type=int, default=0, help="监听端口（为 0 则使用配置文件）")
    p.add_argument("--reload", action="store_true", help="开发模式自动重载")
    p.add_argument("--no-reload", action="store_true", help="禁用自动重载（覆盖 --reload）")
    ns = p.parse_args(argv)

    # 默认自动提权（root 是本工具最常见场景）；如不需要可加 --no-root。
    if (not ns.no_root) and (not _is_root()):
        _reexec_as_root(["-m", "qqdecryptx_web", *argv])
        return 0

    cfg, _ = load_config()
    host = (ns.host or cfg.host or "0.0.0.0").strip() or "0.0.0.0"
    port = int(ns.port or cfg.port or 8000) or 8000

    reload_enabled = bool(ns.reload)
    if ns.no_reload:
        reload_enabled = False

    uvicorn.run(
        "qqdecryptx_web.webapp:app",
        host=host,
        port=port,
        reload=reload_enabled,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
