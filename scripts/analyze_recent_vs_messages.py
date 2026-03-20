#!/usr/bin/env python3
from __future__ import annotations

"""
QQDecryptX Web: “群员被拆成私聊”根因分析脚本（只读）。

核心思路（按你的要求）：
1) 从 recent_contact_v3_table 采样 chatType=2 的前 N 行（按 lastTime DESC）。
2) 对每行使用 sessionId(40001) 作为 rowid，分别在 group_msg_table / c2c_msg_table 命中一条“lastMsg”。
3) 读取 lastMsg 的关键列：(40027, 40002, 40021, 40010, 40011) 并做分类：
   A) lastMsg.40027 == recent.peerUid
   B) lastMsg.40027 != recent.peerUid 且 lastMsg.40002 == recent.convUin
   C) 命中不到消息表（或 sessionId 缺失）

注意：
- 该脚本不会读取消息内容 BLOB（40800），避免触发 disk image malformed 的慢失败路径。
- 需要能打开 SQLCipher：pysqlcipher3/sqlcipher3 或者系统可用 sqlcipher CLI。
- 在 Android/Termux 环境下通常需要 root 权限运行，否则无法读取 QQ 数据库文件。
"""

import argparse
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 允许直接运行（不要求 pip 安装为包）
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core import ntqq_key  # noqa: E402
from qqdecryptx_web.core.sqlcipher import CipherConfig, choose_backend  # noqa: E402


def _qident(name: str) -> str:
    # 使用方括号引用列名，避免双引号在某些 sqlite 配置下歧义
    return "[" + str(name).replace("]", "]]") + "]"


def _mask(s: str, *, left: int = 6, right: int = 4) -> str:
    if not s:
        return ""
    if len(s) <= left + right + 3:
        return s
    return f"{s[:left]}...{s[-right:]}"


def _int_or_none(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except Exception:
        return None


def _str(v: Any) -> str:
    if v is None:
        return ""
    return str(v).strip()


def _norm_id(v: Any) -> str:
    # 统一用于比较的“ID 字符串”：去空白、保留数字/字母/下划线/减号
    s = _str(v)
    return s


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="QQDecryptX Web: recent(chatType=2) vs message(rowid=sessionId) 对齐分析（只读）")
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
    ap.add_argument("--limit", type=int, default=200, help="采样 recent(chatType=2) 行数")
    ap.add_argument("--print-each", action="store_true", help="是否打印每条样本（默认只打印分类汇总 + 每类前若干条）")
    ap.add_argument("--sample-per-class", type=int, default=12, help="每个分类输出的示例条数")
    return ap.parse_args(argv)


def _discover_beacon_db(explicit: str) -> Path | None:
    if explicit.strip():
        p = Path(explicit)
        if not (p.exists() and p.is_file()):
            raise FileNotFoundError(f"--beacon 不存在或不是文件：{p}")
        return p
    for app_dir in ntqq_key.iter_qq_app_dir_candidates():
        p = app_dir / "databases" / "beacon_db_com.tencent.mobileqq"
        if p.exists() and p.is_file():
            return p
    return None


def _discover_nt_uid(explicit: str, beacon: Path | None) -> str:
    if explicit.strip():
        return explicit.strip()
    if beacon is None:
        raise RuntimeError("未指定 --nt-uid 且未找到 beacon_db；请显式传 --nt-uid 或 --beacon")
    return ntqq_key.read_nt_uid_from_beacon_db(beacon)


def _discover_db(explicit: str, nt_uid: str) -> Path:
    if explicit.strip():
        p = Path(explicit)
        if not (p.exists() and p.is_file()):
            raise FileNotFoundError(f"--db 不存在或不是文件：{p}")
        return p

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
        raise FileNotFoundError(f"未找到 nt_msg.db（pathHash={qq_path_hash}），请用 --db 显式指定")
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]


def _get_table_columns(backend, table: str) -> set[str]:
    try:
        cols = backend.query(f"PRAGMA table_info({_qident(table)})")
    except Exception:
        return set()
    out: set[str] = set()
    for r in cols:
        name = r.get("name")
        if name is None:
            continue
        s = str(name).strip()
        if s:
            out.add(s)
    return out


@dataclass(frozen=True, slots=True)
class RecentRow:
    recent_rowid: int
    session_id: int | None
    peer_uid: str
    conv_uin: int | None
    conv_id: int | None
    last_time: int | None
    send_nick: str
    group_nick: str


@dataclass(frozen=True, slots=True)
class LastMsgRow:
    table: str
    msg_rowid: int
    c40027: Any
    c40002: Any
    c40021: Any
    c40010: Any
    c40011: Any


def _fetch_lastmsg_by_rowid(
    backend,
    *,
    table: str,
    rowid: int,
    available_cols: set[str],
) -> LastMsgRow | None:
    want = ["40027", "40002", "40021", "40010", "40011"]
    select_parts = ["rowid AS _rowid"]
    for c in want:
        if c in available_cols:
            select_parts.append(f'{_qident(c)} AS c{c}')
        else:
            select_parts.append(f"NULL AS c{c}")
    sql = f"SELECT {', '.join(select_parts)} FROM {_qident(table)} WHERE rowid = ? LIMIT 1"
    rows = backend.query(sql, [int(rowid)])
    if not rows:
        return None
    r = rows[0]
    return LastMsgRow(
        table=table,
        msg_rowid=int(r.get("_rowid") or 0),
        c40027=r.get("c40027"),
        c40002=r.get("c40002"),
        c40021=r.get("c40021"),
        c40010=r.get("c40010"),
        c40011=r.get("c40011"),
    )


def _fmt_recent(r: RecentRow) -> str:
    return (
        f"recentRowId={r.recent_rowid} sessionId={r.session_id} "
        f"peerUid={r.peer_uid} convUin={r.conv_uin} convId={r.conv_id} "
        f"groupNick={r.group_nick!r} sendNick={r.send_nick!r} lastTime={r.last_time}"
    )


def _fmt_lastmsg(m: LastMsgRow) -> str:
    return (
        f"lastMsg@{m.table}(rowid={m.msg_rowid}) "
        f"40027={_norm_id(m.c40027)!r} 40002={_norm_id(m.c40002)!r} "
        f"40021={_norm_id(m.c40021)!r} 40010={_norm_id(m.c40010)!r} 40011={_norm_id(m.c40011)!r}"
    )


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    beacon = _discover_beacon_db(args.beacon)
    nt_uid = _discover_nt_uid(args.nt_uid, beacon)
    db = _discover_db(args.db, nt_uid)

    # key 推导（允许显式 key）
    if args.key.strip():
        key = args.key.strip()
        header = ntqq_key.read_file_header(db, 4096)
        hmac_hint = ntqq_key.extract_cipher_hmac_algorithm_hint(header)
        header_size = args.plaintext_header_size or ntqq_key.detect_plaintext_header_size(db)
    else:
        derived = ntqq_key.derive_from_paths(
            beacon_db_path=beacon or Path("/dev/null"),
            nt_msg_db_path=db,
            nt_uid=nt_uid,
        )
        key = derived.key
        hmac_hint = derived.cipher_hmac_algorithm_hint
        header_size = args.plaintext_header_size or derived.plaintext_header_size

    # env/arg 覆盖 HMAC
    if args.hmac.strip():
        hmac_hint = args.hmac.strip()

    cfg = CipherConfig(hmac_algorithm=hmac_hint or None, plaintext_header_size=header_size)

    print("== 输入 ==")
    print(f"db={db}")
    print(f"nt_uid={_mask(nt_uid)}")
    print(f"hmac={hmac_hint}")
    print(f"plaintext_header_size={header_size}")
    print(f"limit={args.limit}")

    with choose_backend(db_path=db, key=key, config=cfg) as backend:
        # 1) 采样 recent(chatType=2)
        safe_limit = max(1, min(int(args.limit), 2000))
        recent_sql = (
            "SELECT "
            "rowid AS recentRowId,"
            f"{_qident('40001')} AS sessionId,"
            f"{_qident('40021')} AS peerUid,"
            f"{_qident('40002')} AS convUin,"
            f"{_qident('40006')} AS convId,"
            f"{_qident('40050')} AS lastTime,"
            f"{_qident('40093')} AS sendNick,"
            f"{_qident('41135')} AS groupNick "
            "FROM recent_contact_v3_table "
            f"WHERE {_qident('40010')} = 2 "
            f"ORDER BY {_qident('40050')} DESC, rowid DESC "
            "LIMIT ?"
        )
        rows = backend.query(recent_sql, [safe_limit])

        recents: list[RecentRow] = []
        for r in rows:
            recents.append(
                RecentRow(
                    recent_rowid=int(r.get("recentRowId") or 0),
                    session_id=_int_or_none(r.get("sessionId")),
                    peer_uid=_norm_id(r.get("peerUid")),
                    conv_uin=_int_or_none(r.get("convUin")),
                    conv_id=_int_or_none(r.get("convId")),
                    last_time=_int_or_none(r.get("lastTime")),
                    send_nick=_norm_id(r.get("sendNick")),
                    group_nick=_norm_id(r.get("groupNick")),
                ),
            )

        has_group = bool(backend.query("SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", ["group_msg_table"]))
        has_c2c = bool(backend.query("SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", ["c2c_msg_table"]))
        group_cols = _get_table_columns(backend, "group_msg_table") if has_group else set()
        c2c_cols = _get_table_columns(backend, "c2c_msg_table") if has_c2c else set()

        print("\n== 表存在性 ==")
        print(f"group_msg_table={'YES' if has_group else 'NO'} cols={len(group_cols)}")
        print(f"c2c_msg_table={'YES' if has_c2c else 'NO'} cols={len(c2c_cols)}")

        # 2) 对齐分析 + 分类
        class_items: dict[str, list[tuple[RecentRow, LastMsgRow | None]]] = {"A": [], "B": [], "C": [], "D": []}
        counters = Counter()

        # convUin 聚合观测：同一个 convUin 下 peerUid 的多样性，是“拆成私聊”的信号
        conv_stats: dict[int, dict[str, Any]] = defaultdict(lambda: {"rows": 0, "peer_uids": set(), "A": 0, "B": 0, "C": 0, "D": 0})

        for rec in recents:
            msg: LastMsgRow | None = None
            if rec.session_id is not None and rec.session_id > 0 and (has_group or has_c2c):
                if has_group:
                    msg = _fetch_lastmsg_by_rowid(backend, table="group_msg_table", rowid=rec.session_id, available_cols=group_cols)
                if msg is None and has_c2c:
                    msg = _fetch_lastmsg_by_rowid(backend, table="c2c_msg_table", rowid=rec.session_id, available_cols=c2c_cols)

            cls = "C"
            if msg is None:
                cls = "C"
            else:
                m40027 = _norm_id(msg.c40027)
                peer_uid = _norm_id(rec.peer_uid)
                m40002 = _int_or_none(msg.c40002)
                conv_uin = rec.conv_uin

                if m40027 and peer_uid and m40027 == peer_uid:
                    cls = "A"
                elif (m40027 != peer_uid) and (m40002 is not None) and (conv_uin is not None) and (m40002 == conv_uin):
                    cls = "B"
                else:
                    # 命中消息表但不满足 A/B：先单列出来，避免误导
                    cls = "D"

            counters[cls] += 1
            class_items[cls].append((rec, msg))

            if rec.conv_uin is not None and rec.conv_uin > 0:
                st = conv_stats[int(rec.conv_uin)]
                st["rows"] += 1
                st["peer_uids"].add(rec.peer_uid)
                st[cls] += 1

            if args.print_each:
                print(f"[{cls}] {_fmt_recent(rec)}")
                if msg is not None:
                    print(f"     {_fmt_lastmsg(msg)}")

        total = len(recents)
        print("\n== 分类统计 ==")
        print(f"total={total}")
        for k in ("A", "B", "C", "D"):
            print(f"{k}={counters.get(k, 0)}")

        def dump_samples(k: str) -> None:
            items = class_items.get(k, [])
            if not items:
                return
            print(f"\n-- {k} 示例（最多 {args.sample_per_class} 条）--")
            for rec, msg in items[: max(0, int(args.sample_per_class))]:
                print(_fmt_recent(rec))
                if msg is not None:
                    print("  " + _fmt_lastmsg(msg))

        dump_samples("A")
        dump_samples("B")
        dump_samples("C")
        dump_samples("D")

        # 3) convUin 视角：展示“同群多个 peerUid”的强证据
        if conv_stats:
            print("\n== convUin 聚合观测（Top 12 by rows）==")
            top = sorted(conv_stats.items(), key=lambda kv: int(kv[1]["rows"]), reverse=True)[:12]
            for conv_uin, st in top:
                uniq_peers = len(st["peer_uids"])
                print(
                    f"convUin={conv_uin} rows={st['rows']} uniqPeerUid={uniq_peers} "
                    f"A={st['A']} B={st['B']} C={st['C']} D={st['D']}",
                )
                if uniq_peers > 1:
                    peers = sorted(list(st["peer_uids"]))[:8]
                    print("  peers(sample)=" + ", ".join(peers))

        # 4) 给出可执行的聚合规则建议（面向 Android/Web 均可）
        print("\n== 建议：会话聚合规则（可执行）==")
        print(
            "\n".join(
                [
                    "1) chatType=2 的“群会话”不要用 recent.peerUid(40021) 作为会话主键。",
                    "   - peerUid 在大量样本里更像“最后发言成员”，会导致一个群被拆成多个‘私聊’会话。",
                    "",
                    "2) 群会话主键建议改为：groupKey = convUin(40002) 优先，其次 convId(40006)。",
                    "   - 若 convId 符合 (convId>>56==1 且 low56==convUin)，则 convUin/convId 可互证为同一群。",
                    "",
                    "3) 聚合规则（Recent -> GroupSession）：",
                    "   - 对 recent_contact_v3_table 中 chatType=2 且 convUin>0 的行：按 convUin 分组。",
                    "   - 分组后的展示会话（群）只保留 1 条：",
                    "       * 标题：优先 groupNickName(41135)；否则显示 `群(g_<convUin>)`（不要回退到 sendNickName）。",
                    "       * 预览：可用 lastMessagePreview + 最后发言者（sendNickName/成员名）组合展示。",
                    "       * lastTime：取该 convUin 分组内 max(lastTime)。",
                    "",
                    "4) 成员影子会话（拆分来源）处理：",
                    "   - 若一个 convUin 分组内出现多个不同 peerUid，且样本多数落在分类 B：",
                    "       * 将这些行标记为 memberShadow=true，默认从主列表隐藏；",
                    "       * 在搜索结果可展示，但点击应跳转到对应群会话（groupKey=convUin）。",
                    "",
                    "5) 消息读取建议：",
                    "   - 读取群消息应优先使用 group_msg_table 通过 convUin/convId 过滤，避免通过 peerUid 过滤。",
                    "   - sessionId(40001) 若稳定指向 lastMsg.rowid，可用于定位“最后一条消息”；但不要作为‘群ID’。",
                    "",
                    "6) 若存在大量分类 C/D：",
                    "   - 说明 sessionId != message.rowid 或者消息表结构在该版本有差异；需要再扩展映射字段（例如 40001/40006/40002 的组合）。",
                ],
            ),
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

