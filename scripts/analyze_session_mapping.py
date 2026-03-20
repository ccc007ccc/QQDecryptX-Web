#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

# 允许直接 `python scripts/analyze_session_mapping.py` 运行（不要求安装为包）
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core import ntqq_key  # noqa: E402
from qqdecryptx_web.core.ntqq_key import (  # noqa: E402
    derive_from_paths,
    derive_qq_path_hash,
    derive_qq_uid_hash,
    iter_qq_app_dir_candidates,
    read_nt_uid_from_beacon_db,
    scan_nt_uid_candidates_in_uid_dir,
    try_extract_path_hash_from_nt_msg_db_path,
)
from qqdecryptx_web.core.sqlcipher import CipherConfig, choose_backend  # noqa: E402


def _qident(name: str) -> str:
    # 与 service.py 一致：使用方括号避免 DQS 双引号字符串歧义
    return "[" + str(name).replace("]", "]]") + "]"


def _mask(s: str, *, left: int = 6, right: int = 4) -> str:
    if not s:
        return ""
    if len(s) <= left + right + 3:
        return s
    return f"{s[:left]}...{s[-right:]}"


def _chunks(values: list[Any], *, size: int) -> Iterable[list[Any]]:
    for i in range(0, len(values), size):
        yield values[i : i + size]


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="QQDecryptX Web: 会话/消息表映射分析（只读）")
    ap.add_argument("--db", type=str, default=os.getenv("QQDX_DB_PATH") or "", help="nt_msg.db 路径（优先）")
    ap.add_argument("--beacon", type=str, default=os.getenv("QQDX_BEACON_DB_PATH") or "", help="beacon_db 路径（可选）")
    ap.add_argument("--nt-uid", type=str, default=os.getenv("QQDX_NT_UID") or "", help="nt_uid（可选）")
    ap.add_argument("--key", type=str, default=os.getenv("QQDX_KEY") or "", help="显式 SQLCipher key（可选）")
    ap.add_argument("--hmac", type=str, default=os.getenv("QQDX_HMAC") or "", help="HMAC 算法提示（可选）")
    ap.add_argument(
        "--plaintext-header-size",
        type=int,
        default=int(os.getenv("QQDX_PLAINTEXT_HEADER_SIZE") or "0") or None,
        help="cipher_plaintext_header_size（可选）",
    )
    ap.add_argument("--limit", type=int, default=120, help="采样 recent_contact_v3_table 行数")
    ap.add_argument("--rowid-window", type=int, default=2_000_000, help="快速命中窗口：id > max(id) - window")
    ap.add_argument("--chunk-size", type=int, default=240, help="IN (...) 分块大小（避免过长 SQL）")
    ap.add_argument("--also-unbounded", action="store_true", help="额外做一次不带窗口的命中统计（更准但更慢）")
    ap.add_argument("--only-chat-type", type=int, default=0, help="仅分析指定 chatType（0=不过滤）")
    return ap.parse_args(argv)


def _discover_beacon_db(explicit: str) -> Path | None:
    if explicit.strip():
        p = Path(explicit)
        if not (p.exists() and p.is_file()):
            raise FileNotFoundError(f"--beacon 不存在或不是文件：{p}")
        return p
    for app_dir in iter_qq_app_dir_candidates():
        p = app_dir / "databases" / "beacon_db_com.tencent.mobileqq"
        if p.exists() and p.is_file():
            return p
    return None


def _discover_nt_uid(*, explicit: str, db: Path | None, beacon: Path | None) -> str:
    if explicit.strip():
        return explicit.strip()

    # 1) files/uid（最稳定）
    uid_candidates: list[str] = []
    for app_dir in iter_qq_app_dir_candidates():
        for _, u in scan_nt_uid_candidates_in_uid_dir(app_dir):
            uid_candidates.append(u)

    # 去重保持顺序
    seen = set()
    uniq: list[str] = []
    for u in uid_candidates:
        if u in seen:
            continue
        seen.add(u)
        uniq.append(u)

    if uniq:
        # 若已知 db 的 pathHash，则优先匹配
        if db is not None:
            db_path_hash = try_extract_path_hash_from_nt_msg_db_path(db)
            if db_path_hash:
                for u in uniq:
                    qq_uid_hash = derive_qq_uid_hash(u)
                    qq_path_hash = derive_qq_path_hash(qq_uid_hash)
                    if qq_path_hash == db_path_hash:
                        return u
        return uniq[0]

    # 2) beacon_db 兜底
    if beacon is not None:
        return read_nt_uid_from_beacon_db(beacon)

    raise RuntimeError("未指定 --nt-uid 且未找到 files/uid 或 beacon_db")


def _discover_db(explicit: str, nt_uid: str) -> Path:
    if explicit.strip():
        p = Path(explicit)
        if not (p.exists() and p.is_file()):
            raise FileNotFoundError(f"--db 不存在或不是文件：{p}")
        return p

    qq_uid_hash = derive_qq_uid_hash(nt_uid)
    qq_path_hash = derive_qq_path_hash(qq_uid_hash)
    candidates: list[tuple[int, float, Path]] = []
    for app_dir in iter_qq_app_dir_candidates():
        p = app_dir / "databases" / "nt_db" / f"nt_qq_{qq_path_hash}" / "nt_msg.db"
        if not (p.exists() and p.is_file()):
            continue
        try:
            st = p.stat()
            candidates.append((int(st.st_size), float(st.st_mtime), p))
        except OSError:
            candidates.append((0, 0.0, p))
    if not candidates:
        raise RuntimeError(f"未找到 nt_msg.db（pathHash={qq_path_hash}），请用 --db 显式指定")
    candidates.sort(reverse=True)
    return candidates[0][2]


@dataclass(frozen=True, slots=True)
class SessionSample:
    rowid: int
    chat_type: int
    peer_uid: str
    peer_uin: int | None
    session_id: int | None
    conv_uin: int | None
    conv_id: int | None
    last_time: int
    send_nick: str | None
    display_name: str | None


def _int_or_none(v: Any) -> int | None:
    if v is None:
        return None
    try:
        x = int(v)
    except Exception:
        return None
    return x


def _str(v: Any) -> str:
    if v is None:
        return ""
    return str(v).strip()


def _query_in(
    backend,
    *,
    table: str,
    select_sql: str,
    where_prefix_sql: str,
    prefix_args: list[Any],
    values: list[Any],
    chunk_size: int,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not values:
        return out
    for ch in _chunks(values, size=chunk_size):
        placeholders = ",".join(["?"] * len(ch))
        sql = f"SELECT {select_sql} FROM {table} WHERE {where_prefix_sql} IN ({placeholders})"
        out.extend(backend.query(sql, prefix_args + ch))
    return out


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    beacon = _discover_beacon_db(args.beacon)
    db = Path(args.db) if args.db.strip() else None
    if db is not None and not (db.exists() and db.is_file()):
        raise SystemExit(f"--db 不存在或不是文件：{db}")

    nt_uid = _discover_nt_uid(explicit=args.nt_uid, db=db, beacon=beacon)
    db = _discover_db(args.db, nt_uid)

    # key 推导（允许显式 key）
    if args.key.strip():
        key = args.key.strip()
        header = ntqq_key.read_file_header(db, 4096)
        hmac_hint = ntqq_key.extract_cipher_hmac_algorithm_hint(header)
        header_size = args.plaintext_header_size or ntqq_key.detect_plaintext_header_size(db)
    else:
        beacon_for_api = beacon or db
        derived = derive_from_paths(beacon_db_path=beacon_for_api, nt_msg_db_path=db, nt_uid=nt_uid)
        key = derived.key
        hmac_hint = args.hmac.strip() or derived.cipher_hmac_algorithm_hint
        header_size = args.plaintext_header_size or derived.plaintext_header_size

    cfg = CipherConfig(hmac_algorithm=hmac_hint or None, plaintext_header_size=header_size)

    print("== 输入 ==")
    print(f"db={db}")
    print(f"nt_uid={_mask(nt_uid)}")
    print(f"hmac={hmac_hint}")
    print(f"plaintext_header_size={header_size}")
    print(f"limit={args.limit} rowid_window={args.rowid_window} also_unbounded={args.also_unbounded}")

    recent_cols_sql = (
        "rowid as _rowid,"
        f"{_qident('40010')} as chatType,"
        f"{_qident('40021')} as peerUid,"
        f"{_qident('40030')} as peerUin,"
        f"{_qident('40001')} as sessionId,"
        f"{_qident('40002')} as convUin,"
        f"{_qident('40006')} as convId,"
        f"{_qident('40050')} as lastTime,"
        f"{_qident('40093')} as sendNick,"
        f"{_qident('40094')} as displayName"
    )

    with choose_backend(db_path=db, key=key, config=cfg) as backend:
        where_ct = ""
        ct_args: list[Any] = []
        if int(args.only_chat_type) > 0:
            where_ct = f"AND {_qident('40010')} = ?"
            ct_args = [int(args.only_chat_type)]

        rows = backend.query(
            f"SELECT {recent_cols_sql} FROM recent_contact_v3_table "
            f"WHERE {_qident('40050')} IS NOT NULL {where_ct} "
            f"ORDER BY {_qident('40050')} DESC, rowid DESC LIMIT ?",
            ct_args + [max(1, min(int(args.limit), 500))],
        )

        sessions: list[SessionSample] = []
        for r in rows:
            sessions.append(
                SessionSample(
                    rowid=int(r.get("_rowid")),
                    chat_type=int(r.get("chatType") or 0),
                    peer_uid=_str(r.get("peerUid")),
                    peer_uin=_int_or_none(r.get("peerUin")),
                    session_id=_int_or_none(r.get("sessionId")),
                    conv_uin=_int_or_none(r.get("convUin")),
                    conv_id=_int_or_none(r.get("convId")),
                    last_time=int(r.get("lastTime") or 0),
                    send_nick=_str(r.get("sendNick")) or None,
                    display_name=_str(r.get("displayName")) or None,
                ),
            )

        print("\n== recent_contact_v3_table 采样 ==")
        print(f"sessions={len(sessions)}")
        hist = Counter(s.chat_type for s in sessions)
        for ct, n in hist.most_common():
            print(f"- chatType={ct}: {n}")

        # 只做轻量 max(id) 估算窗口阈值（避免全表扫描）
        def max_pk(table: str) -> int:
            try:
                m = backend.query(f"SELECT max({_qident('40001')}) as m FROM {table}")
                return int(m[0].get("m") or 0) if m else 0
            except Exception:
                return 0

        max_group = max_pk("group_msg_table")
        max_c2c = max_pk("c2c_msg_table")
        thr_group = max(0, max_group - int(args.rowid_window))
        thr_c2c = max(0, max_c2c - int(args.rowid_window))
        print("\n== 消息表窗口阈值 ==")
        print(f"group_msg_table.maxId={max_group} threshold={thr_group}")
        print(f"c2c_msg_table.maxId={max_c2c} threshold={thr_c2c}")

        # 将样本按 chatType 分桶，减少 query 次数
        bucket: dict[int, list[SessionSample]] = defaultdict(list)
        for s in sessions:
            bucket[s.chat_type].append(s)

        @dataclass(frozen=True, slots=True)
        class HitStats:
            table: str
            key: str
            window_hits: int
            unbounded_hits: int

        def analyze_table(table: str, *, threshold: int) -> list[HitStats]:
            stats: list[HitStats] = []

            def run_one(key_name: str, col: str, values_by_ct: dict[int, list[Any]]) -> HitStats:
                win_hits = 0
                unb_hits = 0
                for ct, vals in values_by_ct.items():
                    vals2 = [v for v in vals if v is not None]
                    if not vals2:
                        continue
                    # window
                    where_prefix = f"{_qident('40010')} = ? AND {_qident('40001')} > ? AND {_qident(col)}"
                    try:
                        res = _query_in(
                            backend,
                            table=table,
                            select_sql=f"DISTINCT {_qident(col)} as v",
                            where_prefix_sql=where_prefix,
                            prefix_args=[ct, threshold],
                            values=vals2,
                            chunk_size=int(args.chunk_size),
                        )
                        win_hits += len({r.get("v") for r in res})
                    except Exception as e:
                        print(
                            f"[WARN] window probe failed: table={table} key={key_name} chatType={ct} err={type(e).__name__}: {e}",
                            file=sys.stderr,
                        )

                    if args.also_unbounded:
                        where_prefix2 = f"{_qident('40010')} = ? AND {_qident(col)}"
                        try:
                            res2 = _query_in(
                                backend,
                                table=table,
                                select_sql=f"DISTINCT {_qident(col)} as v",
                                where_prefix_sql=where_prefix2,
                                prefix_args=[ct],
                                values=vals2,
                                chunk_size=int(args.chunk_size),
                            )
                            unb_hits += len({r.get("v") for r in res2})
                        except Exception as e:
                            print(
                                f"[WARN] unbounded probe failed: table={table} key={key_name} chatType={ct} err={type(e).__name__}: {e}",
                                file=sys.stderr,
                            )

                return HitStats(table=table, key=key_name, window_hits=win_hits, unbounded_hits=unb_hits)

            # 1) sessionId(40001)
            values_sid: dict[int, list[Any]] = {}
            for ct, ss in bucket.items():
                values_sid[ct] = [x.session_id for x in ss if x.session_id]
            stats.append(run_one("sessionId(40001)", "40001", values_sid))

            # 2) convId(40006)
            values_cid: dict[int, list[Any]] = {}
            for ct, ss in bucket.items():
                values_cid[ct] = [x.conv_id for x in ss if x.conv_id]
            stats.append(run_one("convId(40006)", "40006", values_cid))

            # 3) convUin(40002)
            values_cuin: dict[int, list[Any]] = {}
            for ct, ss in bucket.items():
                values_cuin[ct] = [x.conv_uin for x in ss if x.conv_uin]
            stats.append(run_one("convUin(40002)", "40002", values_cuin))

            # 4) peerUid(40021)
            values_puid: dict[int, list[Any]] = {}
            for ct, ss in bucket.items():
                values_puid[ct] = [x.peer_uid for x in ss if x.peer_uid]
            stats.append(run_one("peerUid(40021)", "40021", values_puid))

            # 5) peerUin(40030)
            values_puin: dict[int, list[Any]] = {}
            for ct, ss in bucket.items():
                values_puin[ct] = [x.peer_uin for x in ss if x.peer_uin]
            stats.append(run_one("peerUin(40030)", "40030", values_puin))

            return stats

        # 分析两张消息表
        print("\n== 快速命中统计（按 chatType 分桶）==")
        group_stats = analyze_table("group_msg_table", threshold=thr_group)
        c2c_stats = analyze_table("c2c_msg_table", threshold=thr_c2c)

        def show(stats: list[HitStats]) -> None:
            for st in stats:
                line = f"- {st.table} / {st.key}: windowHits={st.window_hits}"
                if args.also_unbounded:
                    line += f" unboundedHits={st.unbounded_hits}"
                print(line)

        show(group_stats)
        show(c2c_stats)

        # 额外输出：用 sessionId(40001) 归属来做“会话 → 消息表”分类示例
        def collect_session_id_hits(table: str, *, threshold: int) -> tuple[set[int], set[int]]:
            win: set[int] = set()
            unb: set[int] = set()
            for ct, ss in bucket.items():
                sids = [x.session_id for x in ss if x.session_id]
                if not sids:
                    continue

                where_prefix = f"{_qident('40010')} = ? AND {_qident('40001')} > ? AND {_qident('40001')}"
                try:
                    res = _query_in(
                        backend,
                        table=table,
                        select_sql=f"DISTINCT {_qident('40001')} as v",
                        where_prefix_sql=where_prefix,
                        prefix_args=[ct, threshold],
                        values=sids,
                        chunk_size=int(args.chunk_size),
                    )
                    for r in res:
                        v = _int_or_none(r.get("v"))
                        if v:
                            win.add(v)
                except Exception:
                    pass

                if args.also_unbounded:
                    where_prefix2 = f"{_qident('40010')} = ? AND {_qident('40001')}"
                    try:
                        res2 = _query_in(
                            backend,
                            table=table,
                            select_sql=f"DISTINCT {_qident('40001')} as v",
                            where_prefix_sql=where_prefix2,
                            prefix_args=[ct],
                            values=sids,
                            chunk_size=int(args.chunk_size),
                        )
                        for r in res2:
                            v = _int_or_none(r.get("v"))
                            if v:
                                unb.add(v)
                    except Exception:
                        pass

            return win, unb

        group_sid_win, group_sid_all = collect_session_id_hits("group_msg_table", threshold=thr_group)
        c2c_sid_win, c2c_sid_all = collect_session_id_hits("c2c_msg_table", threshold=thr_c2c)

        print("\n== 会话归属示例（按 sessionId(40001)）==")
        sample_n = min(20, len(sessions))
        for s in sessions[:sample_n]:
            sid = s.session_id or 0
            table = "unknown"
            if sid and (sid in group_sid_all or sid in group_sid_win):
                table = "group_msg_table"
            elif sid and (sid in c2c_sid_all or sid in c2c_sid_win):
                table = "c2c_msg_table"
            print(
                f"- rowid={s.rowid} chatType={s.chat_type} table={table} "
                f"sessionId={sid or ''} peerUid={s.peer_uid} "
                f"displayName={_mask(s.display_name or '')} sendNick={_mask(s.send_nick or '')}",
            )

        print("\n== 结论提示 ==")
        print("- 如果你要“秒开 + 不拆会话”，推荐：先用 sessionId(40001) 在消息表命中，读出 convKey(40027)；再用 (chatType, convKey) 分页拉取。")
        print("- convId/convUin 更像“最后一条消息的序列/UID”，通常只能命中单条消息，不能作为会话 where。")
        print("- chatType=2 的会话名通常在 displayName(40094)，sendNickName(40093) 更像“最后发言者”。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
