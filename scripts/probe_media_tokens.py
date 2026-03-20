#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import asdict
from pathlib import Path

# allow direct run
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core.service import NtqqDbService  # noqa: E402

_HEX64_RE = re.compile(rb"(?<![0-9a-f])[0-9a-f]{64}(?:\.0)?(?![0-9a-f])")
_HEX32_RE = re.compile(rb"(?<![0-9a-f])[0-9a-f]{32}(?:_[0-9]{1,4})?\.(?:jpg|jpeg|png|gif|webp|bmp|mp4|mov|mkv|3gp|webm|amr|silk|opus|mp3|m4a|aac|wav|flac)(?![0-9a-f])")
_CACHE_RE = re.compile(rb"cache_[0-9a-zA-Z_-]{6,96}")
_PATH_RE = re.compile(rb"(?:/storage/|/sdcard/|/data/)[\x20-\x7e]{6,200}")
_DOWNLOAD_RE = re.compile(rb"/download\?appid=\d+&fileid=[A-Za-z0-9_-]+&spec=\d+")


def _to_bytes(hex_str: str | None) -> bytes:
    if not hex_str:
        return b""
    try:
        return bytes.fromhex(hex_str)
    except Exception:
        return b""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Probe message blob prefixes for media tokens")
    ap.add_argument("--recent-rowid", type=int, default=0, help="recent_contact_v3_table rowid")
    ap.add_argument("--limit", type=int, default=80)
    ap.add_argument("--scan-sessions", type=int, default=15)
    args = ap.parse_args(argv)

    svc = NtqqDbService()
    svc.ensure_ready()

    sessions = svc.list_sessions(limit=max(1, int(args.scan_sessions)), query=None)
    print(f"sessions={len(sessions)}")

    targets = []
    if args.recent_rowid > 0:
        targets = [int(args.recent_rowid)]
    else:
        # pick sessions whose preview hints media
        for s in sessions:
            p = (s.get("preview") or "")
            if "[图片]" in p or "图片" in p or "[视频]" in p or "视频" in p or "[语音]" in p:
                targets.append(int(s.get("rowid") or 0))
        targets = [t for t in targets if t > 0]
        targets = targets[:5] if targets else [int(sessions[0].get("rowid") or 0)]

    for rid in targets:
        print("\n== session ==")
        print(f"recent_rowid={rid}")
        row = svc.get_session_row(rid)
        print(asdict(row))

        try:
            page = svc.list_messages(rid, limit=max(1, int(args.limit)), after_rowid=0, after_seq=0, mode="fast")
        except Exception as e:
            print("list_messages failed:", type(e).__name__, e)
            continue

        msgs = page.get("messages") or []
        print(f"messages={len(msgs)}")

        # raw rows (include contentHex in source) are not returned to UI; re-query small subset with raw endpoint helper
        # Here we only parse tokens from media_ref/media_md5 already extracted.
        for i, m in enumerate(msgs[: min(len(msgs), 25)]):
            media_md5 = (m.get("media_md5") or "")
            media_ref = (m.get("media_ref") or "")
            content = (m.get("content") or "")
            kind = (m.get("media_kind") or "")
            if not (media_md5 or media_ref or ("download?appid" in content)):
                continue
            print(f"- i={i} rowid={m.get('rowid')} msgType={m.get('msg_type')} kind={kind} md5={media_md5} ref={media_ref} content={content[:80]}")

    # deeper: sample raw message blob prefix by querying source table directly
    print("\n== raw token scan (prefix bytes) ==")
    for rid in targets:
        try:
            row = svc.get_session_row(rid)
            src = svc.resolve_message_source(row, mode="fast")
        except Exception as e:
            print(f"recent_rowid={rid} resolve_source failed: {e}")
            continue

        args0 = list(src.where_args)
        sql = (
            f"SELECT rowid AS _rowid, [40011] AS msgType, length([40800]) AS n, hex(substr([40800],1,4096)) AS h "
            f"FROM [{src.table}] WHERE {src.where_sql} ORDER BY rowid DESC LIMIT 30"
        )
        try:
            rows = svc._query(sql, args0)
        except Exception as e:
            print(f"recent_rowid={rid} raw query failed: {e}")
            continue

        hit = 0
        for r in rows:
            b = _to_bytes(r.get("h"))
            if not b:
                continue
            lower = b.lower()
            toks = set()
            for m in _DOWNLOAD_RE.finditer(lower):
                toks.add(m.group(0)[:180])
            for m in _CACHE_RE.finditer(lower):
                toks.add(m.group(0)[:180])
            for m in _HEX32_RE.finditer(lower):
                toks.add(m.group(0)[:180])
            for m in _HEX64_RE.finditer(lower):
                toks.add(m.group(0)[:180])
            if b"image_manager_disk_cache" in lower or b"kt_disk_cache" in lower:
                toks.add(b"<cache-dir-mention>")
            if not toks:
                continue
            hit += 1
            if hit > 20:
                break
            tlist = sorted({t.decode('utf-8', errors='ignore') for t in toks if t})
            print({"rowid": r.get("_rowid"), "msgType": r.get("msgType"), "bytes": r.get("n"), "tokens": tlist[:12]})

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
