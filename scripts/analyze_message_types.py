#!/usr/bin/env python3
from __future__ import annotations

"""
消息类型（msgType=40011）分布统计 + 抽样采集（只读，快速）。

目标：
- 分别对 group_msg_table 与 c2c_msg_table：
  - 扫描最近 N 行（默认 5000），统计 msgType 分布
  - 为每个 msgType 抽样若干条（默认 3）：
    - rowid / time / sender 字段
    - 40800(content) 的 bytes 长度
    - 40800 前缀（仅 prefix）做：
      - Protobuf 启发式文本提取
      - ASCII probe（便于识别 jpg/amr/ptt/url 等）

性能/稳定性约束：
- 默认只扫描窗口，不做全表 group by（避免大表全扫）
- 默认只读 BLOB 前缀；若遇到 “disk image is malformed” 则对单条降级（不读 BLOB）

用法示例（Termux + root）：
  cd tools/qqdecryptx_web
  su -c '.venv/bin/python scripts/analyze_message_types.py --limit 5000 --per-type 3'
"""

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

# 允许直接 `python scripts/...py` 运行（不要求安装为包）
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core.ntqq_key import (  # noqa: E402
    derive_from_paths,
    derive_qq_path_hash,
    derive_qq_uid_hash,
    iter_qq_app_dir_candidates,
    read_nt_uid_from_beacon_db,
    scan_nt_uid_candidates_in_file,
    scan_nt_uid_candidates_in_uid_dir,
)
from qqdecryptx_web.core.proto_text import extract_best_text  # noqa: E402
from qqdecryptx_web.core.sqlcipher import CipherConfig, choose_backend  # noqa: E402


def _qident(name: str) -> str:
    # 避免 DQS（双引号字符串）导致列名被当常量
    return "[" + str(name).replace("]", "]]") + "]"


def _mask(s: str, *, left: int = 6, right: int = 4) -> str:
    if not s:
        return ""
    s = str(s)
    if len(s) <= left + right + 3:
        return s
    return f"{s[:left]}...{s[-right:]}"


def _mask_digits(s: str) -> str:
    s = (s or "").strip()
    if not s:
        return ""
    if not s.isdigit():
        return _mask(s)
    if len(s) <= 6:
        return s
    return s[:3] + "..." + s[-2:]


def _hex_to_bytes(hex_str: str | None) -> bytes | None:
    if not hex_str:
        return None
    s = str(hex_str).strip()
    if not s:
        return None
    try:
        return bytes.fromhex(s)
    except Exception:
        return None


def _bytes_to_ascii_lower_probe(data: bytes | None, *, max_chars: int = 512) -> str | None:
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


def _is_printable_ascii(b: int) -> bool:
    return 0x20 <= b <= 0x7E


def _extract_ascii_runs(data: bytes, *, min_len: int = 5, max_items: int = 24) -> list[str]:
    out: list[str] = []
    i = 0
    n = len(data)
    while i < n and len(out) < max_items:
        while i < n and not _is_printable_ascii(data[i]):
            i += 1
        if i >= n:
            break
        j = i
        while j < n and _is_printable_ascii(data[j]):
            j += 1
        if j - i >= min_len:
            s = data[i:j].decode("ascii", "ignore").strip()
            if s:
                out.append(s if len(s) <= 160 else s[:160] + "…")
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


def _chunks(values: list[Any], *, size: int) -> Iterable[list[Any]]:
    for i in range(0, len(values), size):
        yield values[i : i + size]


def _table_exists(backend, table: str) -> bool:
    r = backend.query("SELECT name FROM sqlite_master WHERE type='table' AND name = ? LIMIT 1", [table])
    return bool(r and r[0].get("name") == table)


def _pick_first_existing(paths: list[Path]) -> Path | None:
    for p in paths:
        if p.exists() and p.is_file():
            return p
    return None


def _find_beacon_db(app_dir: Path) -> Path | None:
    p = app_dir / "databases" / "beacon_db_com.tencent.mobileqq"
    return p if p.exists() and p.is_file() else None


def _find_nt_msg_db(app_dir: Path, qq_path_hash: str) -> Path | None:
    p = app_dir / "databases" / "nt_db" / f"nt_qq_{qq_path_hash}" / "nt_msg.db"
    return p if p.exists() and p.is_file() else None


def _discover_nt_uid(*, app_dirs: list[Path], beacon: Path | None, db: Path | None) -> str:
    """
    尝试定位 nt_uid（按稳定性优先级）：
    1) files/uid 目录（文件名包含 <uin>###<nt_uid>）
    2) beacon_db（普通 sqlite）
    3) beacon_db 的 regex 弱扫描（兜底）
    """
    # 1) files/uid（可用时最稳定）
    uid_candidates: list[str] = []
    for d in app_dirs:
        for _, nt_uid in scan_nt_uid_candidates_in_uid_dir(d):
            uid_candidates.append(nt_uid)

    # 去重保持顺序
    seen = set()
    uniq: list[str] = []
    for u in uid_candidates:
        if u in seen:
            continue
        seen.add(u)
        uniq.append(u)

    if uniq:
        # 多账号：选能定位到最大 nt_msg.db 的那个
        best: tuple[int, float, str] | None = None
        for u in uniq:
            qq_uid_hash = derive_qq_uid_hash(u)
            qq_path_hash = derive_qq_path_hash(qq_uid_hash)
            for d in app_dirs:
                p = _find_nt_msg_db(d, qq_path_hash)
                if not p:
                    continue
                try:
                    st = p.stat()
                    score = (int(st.st_size), float(st.st_mtime), u)
                except OSError:
                    score = (0, 0.0, u)
                if best is None or score[:2] > best[:2]:
                    best = score
        if best is not None:
            return best[2]
        return uniq[0]

    # 2) beacon_db（可选）
    if beacon and beacon.exists() and beacon.is_file():
        try:
            return read_nt_uid_from_beacon_db(beacon)
        except Exception:
            cands = scan_nt_uid_candidates_in_file(beacon)
            if cands:
                return sorted(cands)[0]

    # 3) db 路径兜底：不给也行（仅在 key 已提供时可继续）
    raise RuntimeError("未能定位 nt_uid（files/uid 与 beacon_db 均不可用）")


def _discover_db(*, explicit: str | None, app_dirs: list[Path], nt_uid: str | None) -> Path:
    if explicit and explicit.strip():
        p = Path(explicit)
        if not (p.exists() and p.is_file()):
            raise FileNotFoundError(f"--db 不存在或不是文件：{p}")
        return p
    if not nt_uid:
        raise RuntimeError("未提供 --db 且缺少 nt_uid，无法定位 nt_msg.db")

    qq_uid_hash = derive_qq_uid_hash(nt_uid)
    qq_path_hash = derive_qq_path_hash(qq_uid_hash)
    candidates: list[tuple[int, float, Path]] = []
    for d in app_dirs:
        p = _find_nt_msg_db(d, qq_path_hash)
        if not p:
            continue
        try:
            st = p.stat()
            candidates.append((int(st.st_size), float(st.st_mtime), p))
        except OSError:
            candidates.append((0, 0.0, p))
    if not candidates:
        raise RuntimeError(f"未找到 nt_msg.db（pathHash={qq_path_hash}）。请用 --db 显式指定。")
    candidates.sort(reverse=True)
    return candidates[0][2]


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="QQDecryptX Web: msgType 分布统计 + 样本抽取（只读）")
    ap.add_argument("--qq-app-dir", type=str, default=None, help="QQ App 数据目录（如 /data/user/0/com.tencent.mobileqq）")
    ap.add_argument("--db", type=str, default=os.getenv("QQDX_DB_PATH") or None, help="显式指定 nt_msg.db 路径（优先）")
    ap.add_argument("--beacon", type=str, default=os.getenv("QQDX_BEACON_DB_PATH") or None, help="显式指定 beacon_db 路径（可选）")
    ap.add_argument("--nt-uid", type=str, default=os.getenv("QQDX_NT_UID") or None, help="显式指定 nt_uid（可选）")
    ap.add_argument("--key", type=str, default=os.getenv("QQDX_KEY") or None, help="显式指定 SQLCipher key（可选；提供则跳过推导）")
    ap.add_argument("--hmac", type=str, default=os.getenv("QQDX_HMAC") or None, help="显式指定 HMAC 算法（如 HMAC_SHA1）")
    ap.add_argument(
        "--plaintext-header-size",
        type=int,
        default=int(os.getenv("QQDX_PLAINTEXT_HEADER_SIZE") or "0") or None,
        help="显式指定 cipher_plaintext_header_size（可选）",
    )
    ap.add_argument("--limit", type=int, default=5000, help="每张表最多扫描最近多少行（默认 5000）")
    ap.add_argument("--per-type", type=int, default=3, help="每个 msgType 抽样条数（默认 3）")
    ap.add_argument("--prefix-bytes", type=int, default=1024, help="读取 40800 的 BLOB 前缀字节数（默认 1024）")
    ap.add_argument("--no-mask", action="store_true", help="不掩码输出（默认会对 uid/uin 做掩码）")
    ap.add_argument("--jsonl", action="store_true", help="样本以 JSONL 输出（更易复制回传）")
    return ap.parse_args(argv)


@dataclass(frozen=True, slots=True)
class SampleRow:
    table: str
    rowid: int
    time_sec: int
    msg_type: int | None
    send_type: int | None
    sender_uid: str | None
    sender_uin: str | None
    member_name: str | None
    nick_name: str | None
    content_bytes: int | None
    prefix_bytes: int | None
    prefix_hex16: str | None
    extracted_text: str | None
    ascii_probe: str | None
    ascii_runs: list[str]
    blob_error: str | None


def _safe_int(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except Exception:
        return None


def _safe_str(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s if s else None


def _format_time(sec: int) -> str:
    if sec <= 0:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(sec))
    except Exception:
        return str(sec)


def _scan_recent_types(backend, table: str, *, limit: int, per_type: int) -> tuple[int, Counter[int], dict[int, list[int]]]:
    # 额外取 length(40800) 用于“优先抽样小 BLOB”，降低触发 overflow/慢失败的概率
    sql = (
        f"SELECT rowid AS rid, {_qident('40011')} AS msgType, length({_qident('40800')}) AS contentBytes "
        f"FROM {_qident(table)} ORDER BY rowid DESC LIMIT ?"
    )
    rows = backend.query(sql, [int(limit)])
    counts: Counter[int] = Counter()
    candidates: dict[int, list[tuple[int | None, int]]] = defaultdict(list)
    cap = max(int(per_type) * 8, 24)
    for r in rows:
        rid = _safe_int(r.get("rid"))
        mt = _safe_int(r.get("msgType"))
        if rid is None or mt is None:
            continue
        counts[mt] += 1
        if len(candidates[mt]) < cap:
            cb = _safe_int(r.get("contentBytes"))
            candidates[mt].append((cb, rid))

    # 每个 msgType：优先抽样 contentBytes 小的行（更快、更稳）
    picks: dict[int, list[int]] = {}
    for mt, items in candidates.items():
        # None（NULL）放最后；其余按 bytes 升序，再按 rowid 降序（偏向更近的样本）
        items_sorted = sorted(items, key=lambda x: (x[0] is None, (x[0] or 0), -x[1]))
        picks[mt] = [rid for _, rid in items_sorted[: max(1, int(per_type))]]

    return len(rows), counts, picks


def _is_malformed_error(e: Exception) -> bool:
    msg = str(e).lower()
    return ("disk image is malformed" in msg) or ("diskimage is malformed" in msg) or ("malformed" in msg)


def _fetch_sample_rows(
    backend,
    *,
    table: str,
    rowids: list[int],
    prefix_bytes: int,
) -> tuple[list[SampleRow], list[int]]:
    """
    对一组 rowid 读取样本（尽量一次性 IN 查询），遇到 malformed 时自动降级为逐条读取。

    返回：
    - samples：成功读取到的样本（可能包含 blob_error，但会尽量保留行元信息）
    - failed_rowids：完全读取失败的 rowid（极少数）
    """
    if not rowids:
        return [], []

    # 先尝试批量（带 blob prefix）
    def query_batch(with_blob: bool) -> list[dict[str, Any]]:
        placeholders = ",".join(["?"] * len(rowids))
        cols = [
            "rowid AS rid",
            f"coalesce({_qident('40050')},0) AS timeSec",
            f"{_qident('40011')} AS msgType",
            f"{_qident('40013')} AS sendType",
            f"{_qident('40020')} AS senderUid",
            f"{_qident('40033')} AS senderUin",
            f"{_qident('40090')} AS memberName",
            f"{_qident('40093')} AS nickName",
        ]
        if with_blob:
            cols.append(f"length({_qident('40800')}) AS contentBytes")
            cols.append(f"hex(substr({_qident('40800')}, 1, {int(prefix_bytes)})) AS contentHex")
        else:
            cols.append("NULL AS contentBytes")
            cols.append("NULL AS contentHex")

        sql = f"SELECT {', '.join(cols)} FROM {_qident(table)} WHERE rowid IN ({placeholders}) ORDER BY rowid DESC"
        return backend.query(sql, [int(x) for x in rowids])

    try:
        raw_rows = query_batch(with_blob=True)
        blob_error = None
    except Exception as e:
        if not _is_malformed_error(e):
            # 其它错误：直接抛出，避免静默吞掉真正的配置问题（key/hmac 等）
            raise
        # malformed：降级为不读 blob 的 batch
        blob_error = f"{type(e).__name__}: {e}"
        raw_rows = query_batch(with_blob=False)

    # 将 batch 结果转成 SampleRow；若 batch 因 malformed 不带 blob，则后续再逐条尝试补 blob
    samples: list[SampleRow] = []
    got_rowids: set[int] = set()
    for r in raw_rows:
        rid = _safe_int(r.get("rid"))
        if rid is None:
            continue
        got_rowids.add(rid)

        t = _safe_int(r.get("timeSec")) or 0
        msg_type = _safe_int(r.get("msgType"))
        send_type = _safe_int(r.get("sendType"))
        sender_uid = _safe_str(r.get("senderUid"))
        sender_uin = _safe_str(r.get("senderUin"))
        member_name = _safe_str(r.get("memberName"))
        nick_name = _safe_str(r.get("nickName"))
        content_bytes = _safe_int(r.get("contentBytes"))

        blob = _hex_to_bytes(_safe_str(r.get("contentHex")))
        extracted = extract_best_text(blob, max_chars=180) if blob else None
        ascii_probe = _bytes_to_ascii_lower_probe(blob, max_chars=320) if blob else None
        ascii_runs = _extract_ascii_runs(blob) if blob else []
        prefix_hex16 = (blob[:16].hex() if blob and len(blob) >= 16 else (blob.hex() if blob else None))

        samples.append(
            SampleRow(
                table=table,
                rowid=rid,
                time_sec=t,
                msg_type=msg_type,
                send_type=send_type,
                sender_uid=sender_uid,
                sender_uin=sender_uin,
                member_name=member_name,
                nick_name=nick_name,
                content_bytes=content_bytes,
                prefix_bytes=(len(blob) if blob else None),
                prefix_hex16=prefix_hex16,
                extracted_text=extracted,
                ascii_probe=ascii_probe,
                ascii_runs=ascii_runs,
                blob_error=blob_error,
            ),
        )

    failed = [rid for rid in rowids if rid not in got_rowids]

    return samples, failed


def _emit_sample(sample: SampleRow, *, mask: bool, jsonl: bool) -> None:
    sender_uid = sample.sender_uid or ""
    sender_uin = sample.sender_uin or ""
    member = sample.member_name or ""
    nick = sample.nick_name or ""

    if mask:
        sender_uid = _mask(sender_uid)
        sender_uin = _mask_digits(sender_uin)
        member = member if len(member) <= 2 else (member[:1] + "…")
        nick = nick if len(nick) <= 2 else (nick[:1] + "…")

    payload = {
        "table": sample.table,
        "rowid": sample.rowid,
        "timeSec": sample.time_sec,
        "time": _format_time(sample.time_sec),
        "msgType(40011)": sample.msg_type,
        "sendType(40013)": sample.send_type,
        "senderUid(40020)": sender_uid or None,
        "senderUin(40033)": sender_uin or None,
        "memberName(40090)": member or None,
        "nickName(40093)": nick or None,
        "contentBytes(40800.len)": sample.content_bytes,
        "blobPrefixBytes": sample.prefix_bytes,
        "blobPrefixHex16": sample.prefix_hex16,
        "text(protoProbe)": sample.extracted_text,
        "asciiProbe": (sample.ascii_probe[:180].strip() if sample.ascii_probe else None),
        "asciiRuns": sample.ascii_runs[:8],
        "blobError": sample.blob_error,
    }

    if jsonl:
        print(json.dumps(payload, ensure_ascii=False))
        return

    print(f"  - rowid={sample.rowid} time={payload['time']} msgType={sample.msg_type} sendType={sample.send_type}")
    print(f"    senderUid={payload['senderUid(40020)']} senderUin={payload['senderUin(40033)']} member={payload['memberName(40090)']} nick={payload['nickName(40093)']}")
    print(f"    bytes={payload['contentBytes(40800.len)']} prefix={payload['blobPrefixBytes']} hex16={payload['blobPrefixHex16']}")
    if payload["text(protoProbe)"]:
        print(f"    text={payload['text(protoProbe)']}")
    if payload["asciiProbe"]:
        print(f"    ascii={payload['asciiProbe']}")
    if payload["asciiRuns"]:
        print(f"    ascii_runs={payload['asciiRuns']}")
    if payload["blobError"]:
        print(f"    blob_error={payload['blobError']}")


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    # 1) app_dir candidates
    app_dirs: list[Path] = []
    if args.qq_app_dir:
        app_dirs.append(Path(args.qq_app_dir))
    else:
        app_dirs.extend(list(iter_qq_app_dir_candidates()))

    # 2) discover beacon (optional)
    beacon = Path(args.beacon) if (args.beacon and args.beacon.strip()) else None
    if beacon is None:
        for d in app_dirs:
            b = _find_beacon_db(d)
            if b:
                beacon = b
                break

    # 3) discover nt_uid (optional if key is explicitly provided)
    nt_uid = (args.nt_uid or "").strip() or None
    if nt_uid is None and not (args.key and args.key.strip()):
        nt_uid = _discover_nt_uid(app_dirs=app_dirs, beacon=beacon, db=(Path(args.db) if args.db else None))

    # 4) discover db
    db = _discover_db(explicit=args.db, app_dirs=app_dirs, nt_uid=nt_uid)

    # 5) derive or use key
    derive = None
    key = (args.key or "").strip() or None
    if not key:
        if not nt_uid:
            raise SystemExit("未提供 --key 且无法定位 nt_uid，无法推导 key")
        beacon_for_api = beacon or db  # derive_from_paths 在 nt_uid 显式传入时不会读取 beacon
        derive = derive_from_paths(beacon_db_path=beacon_for_api, nt_msg_db_path=db, nt_uid=nt_uid)
        key = derive.key

    # 6) open backend
    config = CipherConfig(
        hmac_algorithm=(args.hmac or (derive.cipher_hmac_algorithm_hint if derive else None)),
        plaintext_header_size=(args.plaintext_header_size or (derive.plaintext_header_size if derive else None)),
    )

    print("== msgType 分析配置 ==")
    print(f"db={db}")
    print(f"limit={args.limit} per_type={args.per_type} prefix_bytes={args.prefix_bytes} mask={'off' if args.no_mask else 'on'} jsonl={'on' if args.jsonl else 'off'}")
    if nt_uid:
        print(f"nt_uid={_mask(nt_uid)}")
    if derive:
        print(f"hmac_hint={derive.cipher_hmac_algorithm_hint} plaintext_header_size={derive.plaintext_header_size}")
    print(f"hmac={config.hmac_algorithm} plaintext_header_size={config.plaintext_header_size} query_only={config.query_only}")

    with choose_backend(db_path=db, key=key, config=config) as backend:
        # 仅提示后端名：choose_backend 内部会择优
        try:
            backend_name = type(backend).__name__
        except Exception:
            backend_name = "unknown"
        print(f"backend={backend_name}")

        for table in ("group_msg_table", "c2c_msg_table"):
            print("\n" + "=" * 80)
            print(f"[table] {table}")
            if not _table_exists(backend, table):
                print("  - 不存在")
                continue

            scanned, counts, picks = _scan_recent_types(backend, table, limit=max(1, int(args.limit)), per_type=max(1, int(args.per_type)))
            distinct = len(counts)
            total = sum(counts.values())
            print(f"  - scanned={scanned} with_msgType={total} distinct_msgType={distinct}")

            # 分布：按 count 降序
            print("  - distribution:")
            for mt, n in counts.most_common():
                print(f"    - msgType={mt} n={n}")

            # 抽样：按分布顺序输出，便于从常见类型开始适配
            print("  - samples:")
            for mt, _ in counts.most_common():
                rowids = picks.get(mt) or []
                if not rowids:
                    continue
                print(f"\n    [msgType={mt}] rows={len(rowids)}")
                try:
                    samples, failed = _fetch_sample_rows(
                        backend,
                        table=table,
                        rowids=rowids,
                        prefix_bytes=max(16, int(args.prefix_bytes)),
                    )
                except Exception as e:
                    print(f"      - 读取样本失败：{type(e).__name__}: {e}")
                    continue

                for s in samples:
                    _emit_sample(s, mask=(not args.no_mask), jsonl=bool(args.jsonl))
                if failed:
                    print(f"      - failed_rowids={failed}")

    print("\n== done ==")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
