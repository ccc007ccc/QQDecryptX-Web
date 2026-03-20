#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

# 允许直接 `python scripts/inspect_side_dbs.py` 运行（不要求安装为包）
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core.service import NtqqDbService  # noqa: E402
from qqdecryptx_web.core.sqlcipher import choose_backend  # noqa: E402


def _json(v: Any) -> str:
    try:
        return json.dumps(v, ensure_ascii=False, indent=2)
    except Exception:
        return str(v)


def _table_cols(backend, table: str) -> list[str]:
    cols = backend.query(f"PRAGMA table_info([{table}])")
    out: list[str] = []
    for c in cols:
        n = (c.get("name") or "").strip()
        if n:
            out.append(n)
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Inspect NTQQ side db schema quickly")
    ap.add_argument("--db", default="", help="side db filename, e.g. files_in_chat.db")
    ap.add_argument("--list", action="store_true", help="list side db files under nt_db dir")
    ap.add_argument("--grep", default="", help="grep in sqlite_master.sql (regex, case-insensitive)")
    ap.add_argument("--table", default="", help="print columns for specific table")
    ap.add_argument("--limit", type=int, default=30)
    args = ap.parse_args(argv)

    svc = NtqqDbService()
    svc.ensure_ready()
    st = svc.status()

    print("== service ==")
    print(_json(asdict(st)))

    nt_dir = Path(st.db_path).parent if st.db_path else None
    if not nt_dir or not nt_dir.exists():
        print("no nt_db_dir")
        return 2

    if args.list:
        print("\n== side db files ==")
        for p in sorted(nt_dir.glob("*.db")):
            try:
                sz = p.stat().st_size
            except Exception:
                sz = 0
            print(f"- {p.name}\t{sz}")

    if not args.db:
        return 0

    p = nt_dir / args.db
    if not p.exists():
        print(f"db not found: {p}")
        return 3

    d = svc._derive
    cfg = svc._cipher_config
    assert d and cfg

    be = choose_backend(p, d.key, cfg)
    try:
        print(f"\n== open {p.name} ({type(be).__name__}) ==")
        rows = be.query("SELECT name,type,sql FROM sqlite_master ORDER BY type,name")
        print(f"sqlite_master rows={len(rows)}")

        if args.grep:
            pat = re.compile(args.grep, re.IGNORECASE)
            hits = []
            for r in rows:
                s = (r.get("sql") or "")
                if s and pat.search(s):
                    hits.append({"name": r.get("name"), "type": r.get("type"), "sql": s})
            print(f"\n== grep {args.grep!r} hits={len(hits)} ==")
            for h in hits[: max(1, int(args.limit))]:
                print("-", h.get("type"), h.get("name"))
                print("  ", (h.get("sql") or "").replace("\n", " ")[:240])

        tables = [r.get("name") for r in rows if r.get("type") == "table"]
        tables = [t for t in tables if isinstance(t, str) and t]
        print(f"\n== tables ({len(tables)}) ==")
        for t in tables[: max(1, int(args.limit))]:
            print("-", t)

        if args.table:
            cols = _table_cols(be, args.table)
            print(f"\n== columns {args.table} ({len(cols)}) ==")
            print(" ".join(cols))

    finally:
        try:
            be.close()
        except Exception:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
