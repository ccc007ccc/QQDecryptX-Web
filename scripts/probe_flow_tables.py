#!/usr/bin/env python3
from __future__ import annotations

"""
最小 flow 表抽样解析脚本（只读）：

目标：
- 输出 group_msg_flow_table / c2c_msg_flow_table 的 schema 与若干样本行
- 从 41713 BLOB 前缀里抽取可见 ASCII / Protobuf 线索（uids/uin/昵称/时间/rowid）
- 为“用 flow 表生成正确会话列表”提供可验证的字段假设

用法示例：
  cd tools/qqdecryptx_web
  python scripts/probe_flow_tables.py --db /path/to/nt_msg.db --beacon /path/to/beacon_db

说明：
- 需要可用 SQLCipher backend：pysqlcipher3/sqlcipher3 或 sqlcipher CLI（二选一）
- 脚本默认只读取 BLOB 前缀，避免慢/避免触发 overflow 读导致的 malformed
"""

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core.ntqq_key import derive_from_paths  # noqa: E402
from qqdecryptx_web.core.sqlcipher import CipherConfig, choose_backend  # noqa: E402


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="QQDecryptX Web: flow 表抽样解析（只读）")
    ap.add_argument("--db", required=True, help="nt_msg.db 路径（SQLCipher）")
    ap.add_argument("--beacon", default=None, help="beacon_db 路径（可选，用于推导 key）")
    ap.add_argument("--nt-uid", default=None, help="显式指定 nt_uid（可选）")
    ap.add_argument("--key", default=None, help="显式指定 SQLCipher key（可选；提供则跳过推导）")
    ap.add_argument("--hmac", default=None, help="显式指定 HMAC 算法（如 HMAC_SHA1）")
    ap.add_argument("--plaintext-header-size", type=int, default=None, help="显式指定明文头长度（cipher_plaintext_header_size）")
    ap.add_argument("--limit", type=int, default=12, help="每张 flow 表抽样行数")
    ap.add_argument("--blob-prefix", type=int, default=4096, help="读取 41713 的 BLOB 前缀字节数（建议 1~16384）")
    return ap.parse_args(argv)


def is_printable_ascii(b: int) -> bool:
    return 0x20 <= b <= 0x7E


def extract_ascii_runs(data: bytes, *, min_len: int = 4, max_items: int = 64) -> list[str]:
    out: list[str] = []
    i = 0
    n = len(data)
    while i < n and len(out) < max_items:
        while i < n and not is_printable_ascii(data[i]):
            i += 1
        if i >= n:
            break
        j = i
        while j < n and is_printable_ascii(data[j]):
            j += 1
        if j - i >= min_len:
            s = data[i:j].decode("ascii", "ignore").strip()
            if s:
                out.append(s)
        i = j + 1
    # 去重保持顺序
    seen = set()
    uniq: list[str] = []
    for s in out:
        if s in seen:
            continue
        seen.add(s)
        uniq.append(s)
    return uniq


def read_varint(data: bytes, start: int) -> tuple[int, int] | None:
    i = start
    shift = 0
    result = 0
    while i < len(data) and shift < 64:
        b = data[i]
        i += 1
        result |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return result, i
        shift += 7
    return None


def _looks_like_text(s: str) -> bool:
    if not s:
        return False
    if any(ord(ch) < 0x20 and ch not in ("\n", "\r", "\t") for ch in s):
        return False
    # 过长纯字母数字 token 往往是随机 id
    if len(s) >= 40 and s.isalnum():
        return False
    # 至少有一定“可读性”
    printable = sum(1 for ch in s if ch.isprintable())
    return printable >= max(1, len(s) // 2)


def protobuf_probe(data: bytes, *, max_scan: int = 32 * 1024, max_steps: int = 512, max_depth: int = 2) -> tuple[list[str], list[int]]:
    """
    极简 Protobuf 探针：
    - 收集 length-delimited 中可解码的 UTF-8 字符串（含 u_/g_ 等）
    - 收集数值（varint + fixed32 + fixed64），用于猜测 timeSec/rowId/convId 等
    """
    limit = min(len(data), max_scan)
    strings: list[str] = []
    varints: list[int] = []

    def walk(buf: bytes, depth: int) -> None:
        if depth > max_depth:
            return
        i = 0
        steps = 0
        while i < len(buf) and steps < max_steps:
            key_res = read_varint(buf, i)
            if key_res is None:
                return
            key, i2 = key_res
            i = i2
            wire = key & 0x7

            if wire == 0:  # varint
                v_res = read_varint(buf, i)
                if v_res is None:
                    return
                v, i = v_res
                varints.append(int(v))
            elif wire == 1:  # 64-bit
                if i + 8 > len(buf):
                    return
                # fixed64（小端）
                v = int.from_bytes(buf[i : i + 8], "little", signed=False)
                varints.append(v)
                i += 8
            elif wire == 2:  # len-delimited
                l_res = read_varint(buf, i)
                if l_res is None:
                    return
                ln, i = l_res
                ln = int(ln)
                if ln < 0 or i + ln > len(buf):
                    return
                chunk = buf[i : i + ln]
                i += ln

                # 尝试 UTF-8 解码
                try:
                    s = chunk[:2048].decode("utf-8", "strict").strip()
                except Exception:
                    s = ""
                if s and _looks_like_text(s):
                    strings.append(s if len(s) <= 240 else s[:240] + "…")

                # 嵌套扫描（小片段才递归）
                if ln >= 2 and ln <= 4096 and depth < max_depth:
                    walk(chunk, depth + 1)
            elif wire == 5:  # 32-bit
                if i + 4 > len(buf):
                    return
                v = int.from_bytes(buf[i : i + 4], "little", signed=False)
                varints.append(v)
                i += 4
            else:
                return
            steps += 1

    walk(data[:limit], 0)

    # 去重保持顺序
    def uniq(items: Iterable[str]) -> list[str]:
        seen = set()
        out: list[str] = []
        for x in items:
            if x in seen:
                continue
            seen.add(x)
            out.append(x)
        return out

    return uniq(strings), varints


UID_RE = re.compile(r"\b[ug]_[A-Za-z0-9_-]{6,}\b")
DIGITS_RE = re.compile(r"\b\d{6,}\b")


def classify_numbers(nums: Iterable[int]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {"timeSec?": [], "convId?": [], "uin?": [], "rowId?": [], "other": []}
    for v in nums:
        if v <= 0:
            continue
        if (v >> 56) == 1:
            out["convId?"].append(v)
            continue
        if 1_500_000_000 <= v <= 2_200_000_000:
            out["timeSec?"].append(v)
            continue
        if 10_000 <= v <= 20_000_000_000:
            out["uin?"].append(v)
            continue
        if v >= 100_000:
            out["rowId?"].append(v)
            continue
        out["other"].append(v)

    for k in out:
        out[k] = sorted(set(out[k]))[:32]
    return out


def table_exists(backend, table: str) -> bool:
    r = backend.query("SELECT name FROM sqlite_master WHERE type='table' AND name = ? LIMIT 1", [table])
    return bool(r and r[0].get("name") == table)


def pragma_table_info(backend, table: str) -> list[dict[str, Any]]:
    return backend.query(f"PRAGMA table_info({table})")


def list_columns(backend, table: str) -> list[str]:
    info = pragma_table_info(backend, table)
    cols = []
    for row in info:
        name = row.get("name")
        if name is not None:
            cols.append(str(name))
    return cols


def safe_ident(name: str) -> str:
    # 与 service.py 一致：使用方括号避免 DQS 双引号字符串歧义
    return "[" + name.replace("]", "]]") + "]"


def probe_flow_table(backend, table: str, *, limit: int, blob_prefix: int) -> None:
    print("\n" + "=" * 80)
    print(f"[table] {table}")
    if not table_exists(backend, table):
        print("  - 不存在")
        return

    cols = list_columns(backend, table)
    print(f"  - columns({len(cols)}): {', '.join(cols[:60])}{' ...' if len(cols) > 60 else ''}")

    want = [c for c in ("41711", "41712", "41713") if c in cols]
    if not want:
        print("  - 未发现 41711/41712/41713（请根据 schema 调整脚本）")
        return

    # 元信息：行数与 blob 长度范围（便于判断是否需要扩大 blob-prefix）
    try:
        meta = backend.query(
            f"SELECT count(*) AS n, min(length({safe_ident('41713')})) AS min_len, max(length({safe_ident('41713')})) AS max_len FROM {table}"
        )
        if meta:
            print(f"  - rows={meta[0].get('n')} blob_len=[{meta[0].get('min_len')}, {meta[0].get('max_len')}]")
    except Exception:
        # 某些 backend/cipher 组合下 min/max 可能触发慢查询或异常；不影响后续采样
        pass

    def sample(*, label: str, order_by_sql: str) -> None:
        select = [
            "rowid AS _rowid",
        ]
        if "41711" in cols:
            select.append(f'{safe_ident("41711")} AS c41711')
        if "41712" in cols:
            select.append(f'{safe_ident("41712")} AS c41712')
        if "41713" in cols:
            select.append(f'length({safe_ident("41713")}) AS c41713_len')
            select.append(f'hex(substr({safe_ident("41713")}, 1, {int(blob_prefix)})) AS c41713_hex')

        sql = f"SELECT {', '.join(select)} FROM {table} ORDER BY {order_by_sql} LIMIT {int(limit)}"
        rows = backend.query(sql)
        print(f"  - sample[{label}]: {len(rows)} rows (order={order_by_sql})")

        for idx, r in enumerate(rows):
            rowid = r.get("_rowid")
            v11 = r.get("c41711")
            v12 = r.get("c41712")
            blen = r.get("c41713_len")
            hex_str = (r.get("c41713_hex") or "").strip()

            print("\n" + "-" * 80)
            print(f"#{idx + 1} rowid={rowid} 41711={v11} 41712={v12} 41713.len={blen}")

            data = b""
            if hex_str:
                try:
                    data = bytes.fromhex(hex_str)
                except ValueError:
                    data = b""

            if not data:
                continue

            # 1) ASCII run 抽样（便于一眼看到 uid/gid/路径/扩展名）
            ascii_runs = extract_ascii_runs(data, min_len=5, max_items=64)
            uids = []
            digits = []
            for s in ascii_runs:
                uids.extend(UID_RE.findall(s))
                digits.extend(DIGITS_RE.findall(s))
            uids = list(dict.fromkeys(uids))[:16]
            digits = list(dict.fromkeys(digits))[:16]

            if ascii_runs:
                print("ascii.runs(sample):")
                for s in ascii_runs[:12]:
                    print("  -", s[:160])
            if uids:
                print("uids:", ", ".join(uids))
            if digits:
                print("digits:", ", ".join(digits))

            # 2) Protobuf 探针（字符串 + varint）
            strings, varints = protobuf_probe(data)
            if strings:
                print("protobuf.strings(sample):")
                for s in strings[:10]:
                    print("  -", s[:160])
            if varints:
                classified = classify_numbers(varints)
                print("protobuf.varints(classified):")
                for k, vs in classified.items():
                    if not vs:
                        continue
                    print(f"  - {k}: {', '.join(str(x) for x in vs[:12])}{' ...' if len(vs) > 12 else ''}")

            # 3) convId/convUin 线索（与 Android 侧一致：convId 高 8bit=1）
            for key_label, vv in (("41711", v11), ("41712", v12)):
                try:
                    iv = int(vv)
                except Exception:
                    continue
                if iv > 0 and (iv >> 56) == 1:
                    low = iv & ((1 << 56) - 1)
                    print(f"hint.{key_label}.convId: {iv} => convUin(low56)={low}")

    order_recent = "rowid DESC"
    if "41712" in cols:
        order_recent = f'{safe_ident("41712")} DESC, rowid DESC'
    order_largest = f'length({safe_ident("41713")}) DESC, rowid DESC'

    # 两类采样：最近 & blob 最大（便于看到更多结构/字符串）
    sample(label="recent", order_by_sql=order_recent)
    sample(label="largest_blob", order_by_sql=order_largest)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    db = Path(args.db)
    if not db.exists():
        print(f"nt_msg.db 不存在：{db}", file=sys.stderr)
        return 2

    key = args.key
    derived = None
    if not key:
        beacon = Path(args.beacon) if args.beacon else None
        if not beacon and not args.nt_uid:
            print("未提供 --key 且缺少 --beacon/--nt-uid，无法推导 key", file=sys.stderr)
            return 2
        beacon_for_api = beacon or db
        derived = derive_from_paths(
            beacon_db_path=beacon_for_api,
            nt_msg_db_path=db,
            nt_uid=args.nt_uid,
        )
        key = derived.key

    config = CipherConfig(
        hmac_algorithm=args.hmac or (derived.cipher_hmac_algorithm_hint if derived else None),
        plaintext_header_size=args.plaintext_header_size or (derived.plaintext_header_size if derived else None),
    )

    print("== open config ==")
    if derived:
        print(f"hmac_hint={derived.cipher_hmac_algorithm_hint} plaintext_header_size={derived.plaintext_header_size}")
    print(f"hmac={config.hmac_algorithm} plaintext_header_size={config.plaintext_header_size} query_only={config.query_only}")

    try:
        with choose_backend(db_path=db, key=key, config=config) as backend:
            probe_flow_table(backend, "group_msg_flow_table", limit=args.limit, blob_prefix=args.blob_prefix)
            probe_flow_table(backend, "c2c_msg_flow_table", limit=args.limit, blob_prefix=args.blob_prefix)
    except Exception as e:
        print("打开/查询失败：", type(e).__name__, str(e), file=sys.stderr)
        return 3

    print("\n== done ==")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
