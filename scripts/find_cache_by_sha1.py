#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time
from pathlib import Path


def iter_files_by_mtime(d: Path):
    try:
        items = []
        for p in d.iterdir():
            if not p.is_file():
                continue
            try:
                items.append((float(p.stat().st_mtime), p))
            except Exception:
                items.append((0.0, p))
        items.sort(key=lambda x: x[0], reverse=True)
        for _, p in items:
            yield p
    except Exception:
        return


def sha1_file(p: Path) -> str | None:
    h = hashlib.sha1()
    try:
        with p.open('rb') as f:
            for chunk in iter(lambda: f.read(1024 * 128), b''):
                h.update(chunk)
        return h.hexdigest().lower()
    except Exception:
        return None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description='Find local cache file by sha1 (budgeted)')
    ap.add_argument('--sha1', required=True)
    ap.add_argument('--dir', default='/data/user/0/com.tencent.mobileqq/cache/image_manager_disk_cache')
    ap.add_argument('--max-files', type=int, default=15000)
    ap.add_argument('--max-seconds', type=float, default=6.0)
    args = ap.parse_args(argv)

    target = (args.sha1 or '').strip().lower()
    if len(target) != 40 or any(c not in '0123456789abcdef' for c in target):
        print('sha1 must be 40 hex')
        return 2

    root = Path(args.dir)
    if not (root.exists() and root.is_dir()):
        print('dir not found', root)
        return 3

    deadline = time.monotonic() + max(0.2, float(args.max_seconds))
    max_files = max(100, int(args.max_files))

    scanned = 0
    for p in iter_files_by_mtime(root):
        if scanned >= max_files or time.monotonic() >= deadline:
            break
        scanned += 1
        got = sha1_file(p)
        if got == target:
            print('HIT', str(p), 'scanned', scanned)
            return 0

    print('MISS', 'scanned', scanned)
    return 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
