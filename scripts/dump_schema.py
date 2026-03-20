#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

# 允许直接运行（不要求安装为包）
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core import ntqq_key  # noqa: E402
from qqdecryptx_web.core.ntqq_key import (  # noqa: E402
    derive_from_paths,
    iter_qq_app_dir_candidates,
    read_nt_uid_from_beacon_db,
    scan_nt_uid_candidates_in_uid_dir,
    try_extract_path_hash_from_nt_msg_db_path,
)
from qqdecryptx_web.core.sqlcipher import CipherConfig, choose_backend  # noqa: E402


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="QQDecryptX Web: 导出 SQLCipher 数据库 schema 到 Markdown")
    ap.add_argument("--db", type=str, default=os.getenv("QQDX_DB_PATH") or "", help="nt_msg.db 路径（优先）")
    ap.add_argument("--beacon", type=str, default=os.getenv("QQDX_BEACON_DB_PATH") or "", help="beacon_db 路径（可选）")
    ap.add_argument("--nt-uid", type=str, default=os.getenv("QQDX_NT_UID") or "", help="nt_uid（可选，跳过 beacon_db 扫描）")
    ap.add_argument("--key", type=str, default=os.getenv("QQDX_KEY") or "", help="显式 SQLCipher key（可选）")
    ap.add_argument("--hmac", type=str, default=os.getenv("QQDX_HMAC") or "", help="HMAC 算法提示（可选）")
    ap.add_argument(
        "--plaintext-header-size",
        type=int,
        default=int(os.getenv("QQDX_PLAINTEXT_HEADER_SIZE") or "0") or None,
        help="cipher_plaintext_header_size（可选）",
    )
    ap.add_argument("--out", type=str, default="docs/schema.md", help="输出 Markdown 路径")
    ap.add_argument("--sample", action="store_true", help="是否对每张表采样少量行（会更慢）")
    ap.add_argument("--sample-rows", type=int, default=8, help="每张表采样行数（--sample 生效）")
    return ap.parse_args(argv)


def _discover_beacon_db(beacon_path: str) -> Path | None:
    beacon = Path(beacon_path) if beacon_path else None
    if beacon and (not beacon.exists() or not beacon.is_file()):
        raise FileNotFoundError(f"--beacon 不存在或不是文件：{beacon}")

    if beacon is not None:
        return beacon

    for app_dir in iter_qq_app_dir_candidates():
        p = app_dir / "databases" / "beacon_db_com.tencent.mobileqq"
        if p.exists() and p.is_file():
            return p

    return None


def _discover_nt_uid(*, nt_uid: str, db: Path | None, beacon: Path | None) -> str:
    if nt_uid.strip():
        return nt_uid.strip()

    # 1) files/uid（更稳定）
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
                    qq_uid_hash = ntqq_key.derive_qq_uid_hash(u)
                    qq_path_hash = ntqq_key.derive_qq_path_hash(qq_uid_hash)
                    if qq_path_hash == db_path_hash:
                        return u

        # 多账号：选能定位到最大 nt_msg.db 的那个
        best: tuple[int, float, str] | None = None
        for u in uniq:
            qq_uid_hash = ntqq_key.derive_qq_uid_hash(u)
            qq_path_hash = ntqq_key.derive_qq_path_hash(qq_uid_hash)
            for app_dir in iter_qq_app_dir_candidates():
                p = app_dir / "databases" / "nt_db" / f"nt_qq_{qq_path_hash}" / "nt_msg.db"
                if not (p.exists() and p.is_file()):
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

    # 2) beacon_db（兜底）
    if beacon is not None:
        return read_nt_uid_from_beacon_db(beacon)

    raise RuntimeError("未指定 --nt-uid 且未找到 files/uid 或 beacon_db")


def _discover_db(db_path: str, nt_uid: str, beacon: Path | None) -> Path:
    db = Path(db_path) if db_path else None
    if db and (not db.exists() or not db.is_file()):
        raise FileNotFoundError(f"--db 不存在或不是文件：{db}")
    if db is not None:
        return db

    # 自动定位：用 nt_uid 推导 pathHash 以定位 nt_msg.db
    if not nt_uid:
        raise RuntimeError("未能定位 nt_uid，无法推导 nt_msg.db；请传 --db 或 --nt-uid/--beacon")

    qq_uid_hash = ntqq_key.derive_qq_uid_hash(nt_uid)
    qq_path_hash = ntqq_key.derive_qq_path_hash(qq_uid_hash)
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
        raise FileNotFoundError(f"未找到 nt_msg.db（pathHash={qq_path_hash}）。请用 --db 显式指定。")
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]


def _discover_beacon_and_db(db_path: str, beacon_path: str, nt_uid: str) -> tuple[Path | None, Path, str]:
    beacon = _discover_beacon_db(beacon_path)
    # 注意：即便你显式指定了 --db，也可能仍需要自动发现 nt_uid 用于推导 key
    db = Path(db_path) if db_path else None
    if db and (not db.exists() or not db.is_file()):
        raise FileNotFoundError(f"--db 不存在或不是文件：{db}")

    discovered_uid = _discover_nt_uid(nt_uid=nt_uid, db=db, beacon=beacon)
    discovered_db = _discover_db(db_path, discovered_uid, beacon)
    return beacon, discovered_db, discovered_uid


def _md_header(title: str) -> str:
    return f"\n## {title}\n\n"


def _to_int(v: Any) -> int | None:
    try:
        return int(v)
    except Exception:
        return None


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    beacon, db, nt_uid = _discover_beacon_and_db(args.db, args.beacon, args.nt_uid)

    if args.key:
        key = args.key.strip()
        # key 模式：不依赖 nt_uid/beacon，直接从 nt_msg.db 头部推断参数提示
        header = ntqq_key.read_file_header(db, 4096)
        hmac = args.hmac.strip() or ntqq_key.extract_cipher_hmac_algorithm_hint(header)
        header_size = args.plaintext_header_size or ntqq_key.detect_plaintext_header_size(db)
    else:
        derived = derive_from_paths(beacon_db_path=beacon or Path("/dev/null"), nt_msg_db_path=db, nt_uid=nt_uid or None)  # type: ignore[arg-type]
        key = derived.key
        hmac = args.hmac.strip() or derived.cipher_hmac_algorithm_hint
        header_size = args.plaintext_header_size or derived.plaintext_header_size

    cfg = CipherConfig(hmac_algorithm=hmac, plaintext_header_size=header_size)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    md: list[str] = []
    md.append("# NTQQ 数据库 Schema（自动导出）\n")
    md.append("- 数据库：`nt_msg.db`\n")
    md.append("- 路径：`$QQDX_DB_PATH`（示例）\n")
    md.append(f"- hmac：`{hmac}`\n")
    md.append(f"- plaintext_header_size：`{header_size}`\n")
    md.append("\n> 注意：这是调试用结构导出。大表（消息表）默认不会做全量统计。\n")

    with choose_backend(db_path=db, key=key, config=cfg) as backend:
        tables = backend.query(
            "SELECT name, type, sql FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name",
        )
        md.append(_md_header(f"对象列表（{len(tables)}）"))
        for t in tables:
            md.append(f"- `{t.get('name')}` ({t.get('type')})\n")

        for t in tables:
            name = str(t.get("name"))
            typ = str(t.get("type"))
            qname = ntqq_key.quote_ident(name)
            md.append(_md_header(f"{name} ({typ})"))
            create_sql = t.get("sql") or ""
            if create_sql:
                md.append("```sql\n")
                md.append(str(create_sql).strip() + "\n")
                md.append("```\n\n")

            cols = backend.query(f"PRAGMA table_info({qname})")
            md.append("**列**\n\n")
            md.append("| cid | name | type | notnull | dflt | pk |\n")
            md.append("|---:|---|---|---:|---|---:|\n")
            for c in cols:
                md.append(
                    f"| {c.get('cid')} | `{c.get('name')}` | `{c.get('type')}` | {c.get('notnull')} | {c.get('dflt_value')} | {c.get('pk')} |\n",
                )

            md.append("\n")
            idx_list = backend.query(f"PRAGMA index_list({qname})")
            if idx_list:
                md.append("**索引**\n\n")
                for idx in idx_list:
                    idx_name = idx.get("name")
                    md.append(f"- `{idx_name}` unique={idx.get('unique')} origin={idx.get('origin')}\n")
                    if idx_name:
                        info = backend.query(f"PRAGMA index_info({ntqq_key.quote_ident(str(idx_name))})")
                        if info:
                            md.append("  - cols: " + ", ".join(f"`{x.get('name')}`" for x in info if x.get("name")) + "\n")
                md.append("\n")

            # 轻量：max(rowid) 通常很快（走 B-Tree 右侧）
            try:
                mr = backend.query(f"SELECT max(rowid) AS max_rowid FROM {qname}")
                max_rowid = _to_int(mr[0].get("max_rowid")) if mr else None
                md.append(f"- max(rowid)：`{max_rowid}`\n\n")
            except Exception:
                md.append("- max(rowid)：（失败）\n\n")

            if args.sample:
                # 采样：避免大 BLOB 列
                col_names = [str(c.get("name")) for c in cols if c.get("name")]
                blob_like = {"40800", "40850", "40851", "40600", "40601", "40605"}
                select_parts = ["rowid AS _rowid"]
                for cn in col_names:
                    if cn in blob_like:
                        select_parts.append(f'length("{cn}") AS {cn}__len')
                        select_parts.append(f'hex(substr("{cn}", 1, 16)) AS {cn}__hex16')
                    else:
                        select_parts.append(f'"{cn}" AS "{cn}"')
                select_sql = ", ".join(select_parts)
                try:
                    rows = backend.query(
                        f"SELECT {select_sql} FROM {qname} ORDER BY rowid DESC LIMIT ?",
                        [max(1, min(int(args.sample_rows), 50))],
                    )
                    md.append("**采样**\n\n")
                    md.append("```json\n")
                    md.append(str(rows)[:8000] + "\n")
                    md.append("```\n\n")
                except Exception as e:
                    md.append(f"**采样失败**：`{type(e).__name__}: {e}`\n\n")

    out_path.write_text("".join(md), encoding="utf-8")
    print(f"已写入：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
