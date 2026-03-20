#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core.service import NtqqDbService  # noqa: E402


_HEX64_RE = re.compile(rb"(?<![0-9a-f])[0-9a-f]{64}(?:\.0)?(?![0-9a-f])")
_CACHE_RE = re.compile(rb"cache_[0-9a-zA-Z_-]{6,96}")
_PATH_RE = re.compile(rb"(?:/storage/|/sdcard/|/data/)[\x20-\x7e]{6,260}")
_URL_RE = re.compile(rb"https?://[\x21-\x7e]{6,260}")
_DOWNLOAD_RE = re.compile(rb"/download\?appid=\d+&fileid=[A-Za-z0-9_-]+&spec=\d+")


def _to_bytes(hex_str: str | None) -> bytes:
    if not hex_str:
        return b""
    try:
        return bytes.fromhex(hex_str)
    except Exception:
        return b""


def _base64url_decode(s: str) -> bytes:
    t = s.strip()
    if not t:
        return b""
    pad = "=" * ((4 - len(t) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(t + pad)
    except Exception:
        return b""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Probe a single message blob prefix for interesting tokens")
    ap.add_argument("--table", default="group_msg_table")
    ap.add_argument("--rowid", type=int, required=True)
    ap.add_argument("--prefix", type=int, default=65536)
    args = ap.parse_args(argv)

    table = (args.table or "").strip() or "group_msg_table"
    rowid = int(args.rowid)
    n = max(256, min(int(args.prefix), 1024 * 1024))

    svc = NtqqDbService()
    svc.ensure_ready()

    sql = f"SELECT [40011] AS msgType, length([40800]) AS bytes, hex(substr([40800],1,{n})) AS h FROM [{table}] WHERE rowid=? LIMIT 1"
    rows = svc._query(sql, [rowid])
    if not rows:
        print("no row")
        return 2
    r = rows[0]
    b = _to_bytes(r.get("h"))
    low = b.lower()

    print({"table": table, "rowid": rowid, "msgType": r.get("msgType"), "bytes": r.get("bytes"), "prefix_bytes": len(b)})

    tokens: list[str] = []

    def add(x: bytes):
        if not x:
            return
        try:
            s = x.decode("utf-8", errors="ignore").strip()
        except Exception:
            return
        if not s:
            return
        if s not in tokens:
            tokens.append(s)

    for m in _DOWNLOAD_RE.finditer(b):
        add(m.group(0))
    for m in _URL_RE.finditer(b):
        add(m.group(0))
    for m in _PATH_RE.finditer(b):
        add(m.group(0))
    for m in _CACHE_RE.finditer(low):
        add(m.group(0))
    for m in _HEX64_RE.finditer(low):
        add(m.group(0))

    if b"multimedia.nt.qq.com.cn" in low:
        add(b"<multimedia.nt.qq.com.cn>")
    if b"image_manager_disk_cache" in low:
        add(b"<image_manager_disk_cache>")
    if b"kt_disk_cache" in low:
        add(b"<kt_disk_cache>")

    print("tokens=", len(tokens))
    for t in tokens[:60]:
        print("-", t)

    # decode all fileid=... occurrences and dump their inner fields heuristically
    fileids = []
    for m in re.finditer(rb"fileid=([A-Za-z0-9_-]{20,})", b):
        try:
            fid = m.group(1).decode("ascii", errors="ignore")
        except Exception:
            continue
        if fid and fid not in fileids:
            fileids.append(fid)

    if fileids:
        print("\nfileids:")
        for fid in fileids[:5]:
            raw = _base64url_decode(fid)
            print("-", fid, "len", len(raw), "hex", raw.hex()[:120])

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
