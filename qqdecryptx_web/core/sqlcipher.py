from __future__ import annotations

import abc
import base64
import json
import os
import select
import shutil
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True, slots=True)
class CipherConfig:
    """
    SQLCipher 打开参数（尽量贴近 Android 端配置）。

    注意：
    - 这里不做“全量枚举回退”，只按调用方给定值执行。
    - 目标是调试结构，不是保证任何设备/版本都能打开。
    """

    page_size: int = 4096
    kdf_iter: int = 4000
    kdf_algorithm: str = "PBKDF2_HMAC_SHA512"
    hmac_algorithm: str | None = None
    cipher: str = "aes-256-cbc"
    plaintext_header_size: int | None = None
    query_only: bool = True


SQLITE_FILE_MAGIC: bytes = b"SQLite format 3\x00"
SQLITE_NT_HEADER_MAGIC: bytes = b"SQLite header 3\x00"
NT_DB_MARKER: bytes = b"QQ_NT DB"


def _sql_quote(value: str) -> str:
    # SQL 单引号字面量，防止 key/pragmas 里出现引号导致语法错误
    return "'" + value.replace("'", "''") + "'"


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return "X'" + bytes(value).hex() + "'"
    return _sql_quote(str(value))


def _bind_params(sql: str, args: list[Any] | None) -> str:
    """
    CLI 后端用的简易参数绑定：
    - 仅支持 `?` 占位符
    - 不解析字符串字面量内的 `?`（调试脚本用，保持简单）
    """
    if not args:
        return sql
    parts = sql.split("?")
    if len(parts) - 1 != len(args):
        raise ValueError(f"参数数量不匹配：sql 有 {len(parts) - 1} 个 ?，args={len(args)}")
    out = []
    for i, p in enumerate(parts):
        out.append(p)
        if i < len(args):
            out.append(_sql_literal(args[i]))
    return "".join(out)


def _to_jsonable(value: Any, *, blob_prefix: int = 256) -> Any:
    if isinstance(value, (bytes, bytearray)):
        b = bytes(value)
        prefix = b[:blob_prefix]
        return {
            "__type__": "blob",
            "len": len(b),
            "base64_prefix": base64.b64encode(prefix).decode("ascii"),
            "prefix_len": len(prefix),
        }
    return value


class SqlCipherBackend(abc.ABC):
    @abc.abstractmethod
    def query(self, sql: str, args: list[Any] | None = None) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abc.abstractmethod
    def close(self) -> None:
        raise NotImplementedError

    def __enter__(self) -> "SqlCipherBackend":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        self.close()


def detect_sqlcipher_backends() -> dict[str, Any]:
    """
    轻量依赖检测：用于 WebUI/脚本提示下一步安装。

    返回示例：
    - sqlcipher_cli: "/data/data/.../sqlcipher" | None
    - pysqlcipher3: true/false
    - sqlcipher3: true/false
    """

    out: dict[str, Any] = {
        "sqlcipher_cli": _find_sqlcipher_bin(),
        "pysqlcipher3": False,
        "sqlcipher3": False,
    }
    try:
        from pysqlcipher3 import dbapi2 as _  # noqa: F401

        out["pysqlcipher3"] = True
    except Exception:
        out["pysqlcipher3"] = False
    try:
        import sqlcipher3 as _  # type: ignore  # noqa: F401

        out["sqlcipher3"] = True
    except Exception:
        out["sqlcipher3"] = False
    return out


def _find_sqlcipher_bin(explicit: str | None = None) -> str | None:
    """
    在不同环境下定位 sqlcipher 可执行文件。

    背景：
    - Termux 下安装的 sqlcipher 位于 $PREFIX/bin
    - 但用 `su -c` 启动服务时 root 的 PATH 往往不包含 Termux 前缀，导致 which 失败
    """
    candidates: list[str] = []

    if explicit:
        candidates.append(explicit)

    env = (os.getenv("QQDX_SQLCIPHER_BIN") or os.getenv("SQLCIPHER_BIN") or "").strip()
    if env:
        candidates.append(env)

    w = shutil.which("sqlcipher")
    if w:
        candidates.append(w)

    # Termux 常见前缀（在 root 环境下仍可直接访问）
    candidates.extend(
        [
            "/data/data/com.termux/files/usr/bin/sqlcipher",
            "/data/user/0/com.termux/files/usr/bin/sqlcipher",
        ],
    )

    for c in candidates:
        try:
            p = Path(c)
            if p.exists() and p.is_file() and os.access(p, os.X_OK):
                return str(p)
        except Exception:
            continue

    return None


def _find_ntqqvfs_ext_so(explicit: str | None = None) -> str | None:
    """
    定位 ntqqvfs 扩展 so（用于 sqlcipher CLI 原地直读 NTQQ 前缀头数据库）。

    说明：
    - Android App 侧通过 JNI/System.loadLibrary 方式加载；
      而 CLI 侧需要可被 `.load` 的 SQLite 扩展入口（sqlite3_extension_init）。
    - 本仓库在 `native/` 下提供了 wrapper 源码与构建脚本。
    """
    candidates: list[str] = []

    if explicit:
        candidates.append(explicit)

    env = (os.getenv("QQDX_NTQQVFS_SO") or os.getenv("QQDX_NTQQVFS_EXT_SO") or "").strip()
    if env:
        candidates.append(env)

    # repo 默认路径：native/libntqqvfs_ext.so
    try:
        base = Path(__file__).resolve().parents[2]
        candidates.append(str(base / "native" / "libntqqvfs_ext.so"))
    except Exception:
        pass

    for c in candidates:
        try:
            p = Path(c)
            if p.exists() and p.is_file():
                return str(p)
        except Exception:
            continue

    return None


class PySqlcipherBackend(SqlCipherBackend):
    """
    Python DB-API 方式打开 SQLCipher：
    - 需要可用的 pysqlcipher3 / sqlcipher3（可选依赖）
    """

    def __init__(self, db_path: os.PathLike[str] | str, key: str, config: CipherConfig) -> None:
        self._db_path = str(db_path)
        self._key = key
        self._config = config
        self._conn = self._open()

    @staticmethod
    def is_available() -> bool:
        try:
            from pysqlcipher3 import dbapi2 as _  # noqa: F401

            return True
        except Exception:
            pass
        try:
            import sqlcipher3 as _  # noqa: F401

            return True
        except Exception:
            return False

    def _import_dbapi(self):
        try:
            from pysqlcipher3 import dbapi2 as dbapi

            return dbapi
        except Exception:
            import sqlcipher3 as dbapi  # type: ignore[no-redef]

            return dbapi

    def _open(self):
        dbapi = self._import_dbapi()

        # 只读优先：URI mode=ro
        uri = f"file:{self._db_path}?mode=ro"
        try:
            conn = dbapi.connect(uri, uri=True)
        except Exception:
            conn = dbapi.connect(self._db_path)

        try:
            self._apply_pragmas(conn, phase="pre_key")
            self._exec(conn, f"PRAGMA key = {_sql_quote(self._key)};")
            self._apply_pragmas(conn, phase="post_key")

            # 轻量校验：读 sqlite_master
            self._exec(conn, "SELECT count(*) FROM sqlite_master;")
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            raise

        return conn

    def _exec(self, conn, sql: str) -> None:
        cur = conn.cursor()
        cur.execute(sql)
        cur.fetchall()

    def _apply_pragmas(self, conn, *, phase: str) -> None:
        c = self._config
        cur = conn.cursor()

        # 关键：plaintext_header_size 影响头部定位，尽量在 key 前后都设置一遍（与 Android 端一致）
        if c.plaintext_header_size is not None:
            cur.execute(f"PRAGMA cipher_plaintext_header_size = {int(c.plaintext_header_size)};")

        cur.execute(f"PRAGMA cipher_page_size = {int(c.page_size)};")
        cur.execute(f"PRAGMA cipher_default_page_size = {int(c.page_size)};")
        cur.execute(f"PRAGMA kdf_iter = {int(c.kdf_iter)};")
        cur.execute(f"PRAGMA cipher_default_kdf_iter = {int(c.kdf_iter)};")
        cur.execute(f"PRAGMA cipher_default_kdf_algorithm = {c.kdf_algorithm};")
        cur.execute(f"PRAGMA cipher_kdf_algorithm = {c.kdf_algorithm};")
        cur.execute(f"PRAGMA cipher = {_sql_quote(c.cipher)};")

        if c.hmac_algorithm:
            cur.execute(f"PRAGMA cipher_hmac_algorithm = {c.hmac_algorithm};")
            cur.execute(f"PRAGMA cipher_default_hmac_algorithm = {c.hmac_algorithm};")

        if phase == "post_key" and c.query_only:
            cur.execute("PRAGMA query_only = ON;")

        cur.fetchall()

    def query(self, sql: str, args: list[Any] | None = None) -> list[dict[str, Any]]:
        cur = self._conn.cursor()
        if args:
            cur.execute(sql, args)
        else:
            cur.execute(sql)
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description or []]
        out: list[dict[str, Any]] = []
        for r in rows:
            # sqlite3.Row 或 tuple
            if isinstance(r, sqlite3.Row):
                d = {k: _to_jsonable(r[k]) for k in r.keys()}
            else:
                d = {cols[i]: _to_jsonable(r[i]) for i in range(len(cols))}
            out.append(d)
        return out

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


class CliBackend(SqlCipherBackend):
    """
    sqlcipher 命令行后端（兜底）：
    - 通过长驻 sqlcipher 交互进程执行（避免每次 query 重启进程带来的巨大开销）
    - 优先 .mode json（可解析为 list[dict]）
    """

    def __init__(self, db_path: os.PathLike[str] | str, key: str, config: CipherConfig, *, sqlcipher_bin: str | None = None) -> None:
        self._db_path = str(db_path)
        self._key = key
        self._config = config
        self._bin = _find_sqlcipher_bin(sqlcipher_bin)
        if not self._bin:
            raise FileNotFoundError("未找到 sqlcipher 命令（CliBackend 不可用）")

        self._io_lock = threading.RLock()
        # 等锁也要有超时：避免上层取消/超时后线程永久阻塞在同一把锁上
        self._lock_timeout_s = float(os.getenv("QQDX_SQLCIPHER_CLI_LOCK_TIMEOUT_S") or "0.35")
        # 注意：我们用 os.read 直读 stdout fd（避免 TextIO 缓冲导致 select+readline 死锁/超时）。
        self._proc: subprocess.Popen[bytes] | None = None
        # stdout 残留 buffer（跨调用保留）：每次读之前先消费完整行。
        self._stdout_buf = bytearray()
        self._seq = 0
        # 交互体验优先：默认快速超时，避免某次慢查询把整个 Web UI 拖死。
        # 如需更长时间（例如深度扫描/旧消息查找），可通过 env 覆盖。
        self._read_timeout_s = float(os.getenv("QQDX_SQLCIPHER_CLI_TIMEOUT_S") or "5")
        self._init_timeout_s = float(os.getenv("QQDX_SQLCIPHER_CLI_INIT_TIMEOUT_S") or "8")
        self._busy_timeout_ms = int(os.getenv("QQDX_SQLCIPHER_BUSY_TIMEOUT_MS") or "800")
        self._max_output_bytes = int(os.getenv("QQDX_SQLCIPHER_CLI_MAX_OUTPUT_BYTES") or str(4 * 1024 * 1024))

        # NTQQ 的 nt_msg.db 典型形态是“自定义前缀头 + SQLCipher 主库”。
        # Android 侧通过自定义 VFS（ntqqvfs）做 offset 变换原地读取；
        # 这里在 CLI 中也采用同样机制，避免 block loop 设备在 Android 上的各种限制/不一致。
        self._use_ntqqvfs = False
        self._ntqqvfs_so: str | None = None

        # 运行时用的有效 config/db uri
        self._effective_config = self._config
        self._db_uri = f"file:{self._db_path}?mode=ro"

        if self._looks_like_ntqq_prefixed_db(self._db_path):
            so = _find_ntqqvfs_ext_so()
            if not so:
                raise FileNotFoundError(
                    "检测到 NTQQ 前缀头数据库，但未找到 ntqqvfs 扩展 so。\n"
                    "请先运行：scripts/build_ntqqvfs.sh\n"
                    "或设置环境变量 QQDX_NTQQVFS_SO 指向编译产物。",
                )
            self._use_ntqqvfs = True
            self._ntqqvfs_so = so
            self._db_uri = f"file:{self._db_path}?mode=ro&vfs=ntqqvfs"
            # VFS 已在文件层剥离前缀，不应再设置 cipher_plaintext_header_size
            self._effective_config = replace(self._config, plaintext_header_size=None)

        # 启动并初始化长驻进程（失败则在构造期抛出，便于上层快速感知）
        self._ensure_proc()

    @staticmethod
    def is_available() -> bool:
        return _find_sqlcipher_bin() is not None

    @staticmethod
    def _looks_like_ntqq_prefixed_db(db_path: str) -> bool:
        """
        对齐 native ntqqvfs 的启用条件：
        - 前 16 字节 = "SQLite header 3\\0"
        - 前 256 字节包含 "QQ_NT DB"
        """
        try:
            with open(db_path, "rb") as f:
                hdr = f.read(256)
            if len(hdr) < 32:
                return False
            if hdr[:16] != SQLITE_NT_HEADER_MAGIC:
                return False
            return NT_DB_MARKER in hdr
        except Exception:
            return False

    def _build_init_script(self, *, init_sentinel: str) -> str:
        c = self._effective_config

        def pragma(name: str, value: str) -> str:
            return f"PRAGMA {name} = {value};"

        lines = [
            # 交互模式下必须禁用 bail：一旦 SQL 出错会中断后续命令，导致 sentinel 不输出而卡死
            ".bail off",
            ".echo off",
            f".load {self._ntqqvfs_so} sqlite3_extension_init" if (self._use_ntqqvfs and self._ntqqvfs_so) else "",
            f".open {self._db_uri}",
            # 注意：Termux 的 sqlcipher shell 会把某些 PRAGMA 警告/提示打印到 stdout，
            # 会污染 JSON/tabs 结果解析。这里在设置 cipher 参数与 key 期间临时丢弃 stdout。
            ".output /dev/null",
            # 重要：避免 SQLite 等锁（WAL/写入）无限期等待导致“点开会话一直加载”
            pragma("busy_timeout", str(max(0, int(self._busy_timeout_ms)))),
            # 尽量避免 key 落到历史文件里（不同实现是否写 history 不确定，仍建议设置）
            pragma("cipher_plaintext_header_size", str(int(c.plaintext_header_size))) if c.plaintext_header_size is not None else "",
            pragma("cipher_page_size", str(int(c.page_size))),
            pragma("cipher_default_page_size", str(int(c.page_size))),
            pragma("kdf_iter", str(int(c.kdf_iter))),
            pragma("cipher_default_kdf_iter", str(int(c.kdf_iter))),
            pragma("cipher_default_kdf_algorithm", c.kdf_algorithm),
            pragma("cipher_kdf_algorithm", c.kdf_algorithm),
            pragma("cipher_hmac_algorithm", c.hmac_algorithm) if c.hmac_algorithm else "",
            pragma("cipher_default_hmac_algorithm", c.hmac_algorithm) if c.hmac_algorithm else "",
            pragma("cipher", _sql_quote(c.cipher)),
            f"PRAGMA key = {_sql_quote(self._key)};",
            # post-key 再来一遍（兼容不同实现）
            pragma("cipher_plaintext_header_size", str(int(c.plaintext_header_size))) if c.plaintext_header_size is not None else "",
            pragma("cipher_page_size", str(int(c.page_size))),
            pragma("cipher_default_page_size", str(int(c.page_size))),
            pragma("kdf_iter", str(int(c.kdf_iter))),
            pragma("cipher_default_kdf_iter", str(int(c.kdf_iter))),
            pragma("cipher_default_kdf_algorithm", c.kdf_algorithm),
            pragma("cipher_kdf_algorithm", c.kdf_algorithm),
            pragma("cipher_hmac_algorithm", c.hmac_algorithm) if c.hmac_algorithm else "",
            pragma("cipher_default_hmac_algorithm", c.hmac_algorithm) if c.hmac_algorithm else "",
            pragma("cipher", _sql_quote(c.cipher)),
            "PRAGMA query_only = ON;" if c.query_only else "",
            # 轻量自检：不输出结果，但能触发 key/参数错误
            "SELECT count(*) FROM sqlite_master;",
            ".output stdout",
            ".headers on",
            f".print {init_sentinel}",
        ]
        return "\n".join([x for x in lines if x]) + "\n"

    @staticmethod
    def _looks_fatal(text: str) -> bool:
        e = (text or "").lower()
        if not e:
            return False
        if "unable to open database" in e:
            return True
        if "no such vfs" in e:
            return True
        if "substitute in-memory database" in e:
            return True
        if "file is not a database" in e:
            return True
        if "database disk image is malformed" in e or "diskimage is malformed" in e:
            return True
        if "parse error" in e:
            return True
        if e.startswith("error:") or "\nerror:" in e:
            return True
        return False

    def _next_sentinel(self, tag: str) -> str:
        # sentinel 必须独占一行；加上序号避免并发/重入情况下的边界错误
        with self._io_lock:
            self._seq += 1
            n = self._seq
        return f"__QQDX_{tag}_END_{n}__"

    def _ensure_proc(self) -> None:
        with self._io_lock:
            if self._proc is not None and self._proc.poll() is None:
                return

            # 清理旧进程（若存在）
            self._kill_proc_locked()

            env = dict(os.environ)
            # 避免历史文件把 key 记录下来
            env.setdefault("SQLITE_HISTORY", "/dev/null")

            # 合并 stderr→stdout：我们用 sentinel 从 stdout 切分，避免 stderr 未消费导致死锁
            self._proc = subprocess.Popen(
                [self._bin, ":memory:"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=False,
                bufsize=0,
                env=env,
            )
            self._stdout_buf.clear()

            init_sentinel = self._next_sentinel("INIT")
            init_script = self._build_init_script(init_sentinel=init_sentinel)
            self._write_script_locked(init_script)
            out = self._read_until_sentinel_locked(init_sentinel, timeout_s=self._init_timeout_s)
            if self._looks_fatal(out):
                self._kill_proc_locked()
                raise RuntimeError(out.strip() or "sqlcipher 初始化失败")

    def _write_script_locked(self, script: str) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError("sqlcipher 进程未启动")
        data = script if script.endswith("\n") else (script + "\n")
        try:
            self._proc.stdin.write(data.encode("utf-8", errors="strict"))
            self._proc.stdin.flush()
        except BrokenPipeError as e:
            self._kill_proc_locked()
            raise RuntimeError("sqlcipher 进程已退出（BrokenPipe）") from e

    def _read_until_sentinel_locked(self, sentinel: str, *, timeout_s: float) -> str:
        if self._proc is None or self._proc.stdout is None:
            raise RuntimeError("sqlcipher 进程未启动")

        lines: list[str] = []
        out_bytes = 0
        deadline = time.monotonic() + max(0.5, float(timeout_s))
        fd = self._proc.stdout.fileno()

        while True:
            # 进程已退出：尽快报错
            if self._proc.poll() is not None:
                code = self._proc.poll()
                raise RuntimeError(f"sqlcipher 进程意外退出（code={code}）")

            # 1) 先消费 buffer 内的完整行（避免 fd 不可读但 buffer 已有数据导致超时）
            while True:
                nl = self._stdout_buf.find(b"\n")
                if nl < 0:
                    break
                # 保留换行符用于 bytes 计数（对齐旧行为）
                raw = bytes(self._stdout_buf[: nl + 1])
                del self._stdout_buf[: nl + 1]

                out_bytes += len(raw)
                if out_bytes > self._max_output_bytes:
                    self._kill_proc_locked()
                    raise RuntimeError(f"sqlcipher 输出过大（>{self._max_output_bytes} bytes），已终止以保护进程稳定性")

                try:
                    s = raw.decode("utf-8", errors="replace")
                except Exception:
                    s = raw.decode("utf-8", errors="ignore")
                # 去掉行尾换行与 CR（兼容 \r\n）
                s = s.rstrip("\n").rstrip("\r")
                if s == sentinel:
                    return "\n".join(lines).strip()
                lines.append(s)

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                # 超时：杀掉进程，避免后续请求全部卡死在同一个 sqlcipher 进程上
                self._kill_proc_locked()
                raise TimeoutError(f"sqlcipher 查询超时（>{timeout_s:.1f}s）：sentinel={sentinel}")

            r, _, _ = select.select([fd], [], [], min(1.0, remaining))
            if not r:
                continue

            chunk = os.read(fd, 8192)
            if chunk == b"":
                code = self._proc.poll()
                raise RuntimeError(f"sqlcipher 进程意外退出（code={code}）")

            self._stdout_buf.extend(chunk)
            # 保护：即使暂时没有换行，也限制累计输出，避免内存暴涨/卡死
            if out_bytes + len(self._stdout_buf) > self._max_output_bytes:
                self._kill_proc_locked()
                raise RuntimeError(f"sqlcipher 输出过大（>{self._max_output_bytes} bytes），已终止以保护进程稳定性")
            # 回到 loop 顶部继续消费行

    def _kill_proc_locked(self) -> None:
        p = self._proc
        self._proc = None
        self._stdout_buf.clear()
        if p is None:
            return
        try:
            if p.stdin:
                try:
                    p.stdin.write(b".exit\n")
                    p.stdin.flush()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            p.wait(timeout=1.5)
            return
        except Exception:
            pass
        try:
            p.terminate()
        except Exception:
            pass
        try:
            p.wait(timeout=1.5)
            return
        except Exception:
            pass
        try:
            p.kill()
        except Exception:
            pass
        try:
            p.wait(timeout=1.5)
        except Exception:
            pass

    def query(self, sql: str, args: list[Any] | None = None) -> list[dict[str, Any]]:
        sql_bound = _bind_params(sql, args)
        if not sql_bound.strip().endswith(";"):
            sql_bound = sql_bound.rstrip() + ";"

        if not self._io_lock.acquire(timeout=max(0.05, float(self._lock_timeout_s))):
            raise TimeoutError("sqlcipher backend busy（等待锁超时）")

        try:
            self._ensure_proc()

            # 1) 优先 JSON 模式
            sentinel = self._next_sentinel("JSON")
            script_json = "\n".join(
                [
                    ".output stdout",
                    ".headers on",
                    ".mode json",
                    sql_bound,
                    f".print {sentinel}",
                    "",
                ],
            )
            self._write_script_locked(script_json)
            out = self._read_until_sentinel_locked(sentinel, timeout_s=self._read_timeout_s)

            payload = out.strip()
            if payload:
                # 尝试直接解析；若混入噪声，则截取首个 [ 到最后一个 ]
                cand = payload
                if not (cand.startswith("[") and cand.endswith("]")):
                    s = cand.find("[")
                    e = cand.rfind("]")
                    if 0 <= s < e:
                        cand = cand[s : e + 1]
                try:
                    data = json.loads(cand)
                    if isinstance(data, list):
                        return [{k: _to_jsonable(v) for k, v in row.items()} for row in data if isinstance(row, dict)]
                except Exception:
                    pass

            if self._looks_fatal(payload):
                raise RuntimeError(payload.strip() or "sqlcipher 执行失败")

            # 2) tabs 兜底（比 csv 更不易和逗号冲突）
            sentinel2 = self._next_sentinel("TABS")
            script_tabs = "\n".join(
                [
                    ".output stdout",
                    ".headers on",
                    ".mode tabs",
                    sql_bound,
                    f".print {sentinel2}",
                    "",
                ],
            )
            self._write_script_locked(script_tabs)
            out2 = self._read_until_sentinel_locked(sentinel2, timeout_s=self._read_timeout_s)
            text = out2.strip("\n")

            if not text:
                return []
            if self._looks_fatal(text):
                raise RuntimeError(text.strip() or "sqlcipher 执行失败")

            sep = "\t"
            lines = text.splitlines()
            if not lines:
                return []
            header = lines[0].split(sep)
            rows: list[dict[str, Any]] = []
            for line in lines[1:]:
                cols = line.split(sep)
                row = {header[i]: cols[i] if i < len(cols) else None for i in range(len(header))}
                rows.append(row)
            return rows

        finally:
            self._io_lock.release()


    def close(self) -> None:
        with self._io_lock:
            self._kill_proc_locked()


def choose_backend(db_path: os.PathLike[str] | str, key: str, config: CipherConfig) -> SqlCipherBackend:
    """自动择优选择 SQLCipher 后端。

    关键约束：
    - NTQQ 的数据库文件通常带有“自定义前缀头”（文件头伪装为 SQLite header 3\0，并包含标识 QQ_NT DB）。
      这种形态在 Termux / Linux 上需要通过自定义 VFS（ntqqvfs）做 offset 变换才能原地只读打开。
    - Python DB-API 后端（pysqlcipher3/sqlcipher3）不具备加载该 VFS 扩展的能力，因此：
      **一旦检测到前缀头，就必须强制使用 CLI 后端**。

    优先级：
    1) prefixed db -> sqlcipher CLI（带 ntqqvfs 扩展）
    2) normal db  -> Python DB-API（pysqlcipher3/sqlcipher3）
    3) fallback   -> sqlcipher CLI
    """

    db_path_str = str(db_path)
    if CliBackend._looks_like_ntqq_prefixed_db(db_path_str):
        if CliBackend.is_available():
            return CliBackend(db_path=db_path, key=key, config=config)
        raise RuntimeError(
            "检测到 NTQQ 前缀头数据库，但未找到可用的 sqlcipher CLI。\n"
            "请先安装 sqlcipher（Termux: pkg install sqlcipher），并编译 ntqqvfs 扩展。",
        )

    if PySqlcipherBackend.is_available():
        return PySqlcipherBackend(db_path=db_path, key=key, config=config)
    if CliBackend.is_available():
        return CliBackend(db_path=db_path, key=key, config=config)
    raise RuntimeError("无可用 SQLCipher 后端：请安装 pysqlcipher3 或 sqlcipher CLI")
