#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any


def _json(v: Any) -> str:
    try:
        return json.dumps(v, ensure_ascii=False, indent=2)
    except Exception:
        return str(v)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Inspect a plain SQLite db")
    ap.add_argument("--path", required=True)
    ap.add_argument("--sql", default="")
    ap.add_argument("--limit", type=int, default=50)
    args = ap.parse_args(argv)

    p = Path(args.path)
    if not (p.exists() and p.is_file()):
        print("not found", p)
        return 2

    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        if args.sql:
            sql = args.sql.strip()
            if args.limit and "limit" not in sql.lower():
                sql = sql.rstrip(";") + f" LIMIT {max(1,int(args.limit))};"
            cur.execute(sql)
            rows = [dict(r) for r in cur.fetchall()]
            print(_json(rows))
            return 0

        cur.execute("SELECT name,type,sql FROM sqlite_master ORDER BY type,name")
        rows = [dict(r) for r in cur.fetchall()]
        print(_json(rows[: max(1,int(args.limit))]))
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
