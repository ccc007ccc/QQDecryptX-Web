#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import hashlib
import sys
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class FileIdInfo:
    appid: int | None
    size: int | None
    md5: str | None
    sha1: str | None


def _base64url_decode(s: str) -> bytes:
    t = (s or "").strip()
    if not t:
        return b""
    pad = "=" * ((4 - len(t) % 4) % 4)
    return base64.urlsafe_b64decode(t + pad)


def _read_varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = 0
    v = 0
    while i < len(buf):
        b0 = buf[i]
        i += 1
        v |= (b0 & 0x7F) << shift
        if (b0 & 0x80) == 0:
            return v, i
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")
    raise EOFError


def parse_fileid(fileid: str) -> FileIdInfo:
    b = _base64url_decode(fileid)
    appid = None
    size = None
    md5_hex = None
    sha1_hex = None

    i = 0
    while i < len(b):
        tag, i = _read_varint(b, i)
        fn = tag >> 3
        wt = tag & 7
        if wt == 0:
            v, i = _read_varint(b, i)
            if fn == 4:
                appid = int(v)
            if fn == 3:
                size = int(v)
        elif wt == 2:
            ln, i = _read_varint(b, i)
            data = b[i : i + ln]
            i += ln
            if fn == 11 and len(data) == 16:
                md5_hex = data.hex().lower()
            if fn == 2 and len(data) == 20:
                sha1_hex = data.hex().lower()
        else:
            break

    return FileIdInfo(appid=appid, size=size, md5=md5_hex, sha1=sha1_hex)


def md5_file(p: Path) -> str | None:
    h = hashlib.md5()
    try:
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 128), b""):
                h.update(chunk)
        return h.hexdigest().lower()
    except Exception:
        return None


def sha1_file(p: Path) -> str | None:
    h = hashlib.sha1()
    try:
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 128), b""):
                h.update(chunk)
        return h.hexdigest().lower()
    except Exception:
        return None


def iter_by_mtime(d: Path):
    items = []
    try:
        for p in d.iterdir():
            if not p.is_file():
                continue
            try:
                items.append((float(p.stat().st_mtime), p))
            except Exception:
                items.append((0.0, p))
    except Exception:
        return
    items.sort(key=lambda x: x[0], reverse=True)
    for _, p in items:
        yield p


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Find cached media by NTQQ download fileid (budgeted)")
    ap.add_argument("--fileid", required=True)
    ap.add_argument("--dir", action="append", default=[])
    ap.add_argument("--max-files", type=int, default=40000)
    ap.add_argument("--max-seconds", type=float, default=8.0)
    args = ap.parse_args(argv)

    info = parse_fileid(args.fileid)
    print("info", info)

    if not info.size or not info.md5:
        print("missing size/md5")
        return 2

    roots = [Path(x) for x in (args.dir or [])]
    if not roots:
        roots = [
            Path("/data/user/0/com.tencent.mobileqq/cache/image_manager_disk_cache"),
            Path("/data/user/0/com.tencent.mobileqq/files/kt_disk_cache"),
            Path("/storage/emulated/0/Android/data/com.tencent.mobileqq/Tencent/MobileQQ/diskcache"),
        ]

    deadline = time.monotonic() + max(0.5, float(args.max_seconds))
    max_files = max(200, int(args.max_files))

    scanned = 0
    for root in roots:
        if not (root.exists() and root.is_dir()):
            continue
        print("-- dir", root)
        for p in iter_by_mtime(root):
            if time.monotonic() >= deadline or scanned >= max_files:
                break
            scanned += 1
            try:
                st = p.stat()
            except Exception:
                continue
            if st.st_size != int(info.size):
                continue
            got = md5_file(p)
            if got == info.md5:
                print("HIT md5", p)
                return 0
            if info.sha1:
                got2 = sha1_file(p)
                if got2 == info.sha1:
                    print("HIT sha1", p)
                    return 0
        if time.monotonic() >= deadline or scanned >= max_files:
            break

    print("MISS scanned", scanned)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
