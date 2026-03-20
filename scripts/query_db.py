#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# 允许直接运行（不要求安装为包）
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


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Run SQL on nt_msg.db or side db and print JSON")
    ap.add_argument("--db", default="", help="side db filename under nt_db dir; empty => nt_msg.db")
    ap.add_argument("--sql", required=True, help="SQL to execute")
    ap.add_argument("--limit", type=int, default=50)
    args = ap.parse_args(argv)

    svc = NtqqDbService()
    svc.ensure_ready()

    st = svc.status()
    db_main = Path(st.db_path) if st.db_path else None
    if not db_main or not db_main.exists():
        print("no main db")
        return 2

    db_path = db_main
    if args.db:
        p = db_main.parent / args.db
        if not p.exists():
            print(f"db not found: {p}")
            return 3
        db_path = p

    d = svc._derive
    cfg = svc._cipher_config
    assert d and cfg

    be = choose_backend(db_path, d.key, cfg)
    try:
        sql = args.sql.strip()
        if args.limit and "limit" not in sql.lower():
            sql = sql.rstrip(";") + f" LIMIT {max(1, int(args.limit))};"
        rows = be.query(sql)
        print(_json(rows))
    finally:
        try:
            be.close()
        except Exception:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
