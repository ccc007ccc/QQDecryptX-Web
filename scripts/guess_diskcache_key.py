#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", errors="ignore")).hexdigest()


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8", errors="ignore")).hexdigest()


def _exists(p: Path) -> bool:
    try:
        return p.exists() and p.is_file()
    except Exception:
        return False


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Guess image_manager_disk_cache key from known tokens")
    ap.add_argument("--md5", default="", help="32 hex")
    ap.add_argument("--fileid", default="", help="download fileid")
    ap.add_argument("--appid", default="1407")
    ap.add_argument("--spec", default="720")
    ap.add_argument("--url", default="", help="full download url without rkey")
    args = ap.parse_args(argv)

    md5hex = (args.md5 or "").strip().lower()
    fileid = (args.fileid or "").strip()
    appid = (args.appid or "").strip() or "1407"
    spec = (args.spec or "").strip() or "720"
    url = (args.url or "").strip()

    rel = ""
    if fileid:
        rel = f"/download?appid={appid}&fileid={fileid}&spec={spec}"
        if not url:
            url = "https://multimedia.nt.qq.com.cn" + rel

    candidates: list[str] = []

    def add(s: str):
        s2 = (s or "")
        if not s2:
            return
        if s2 not in candidates:
            candidates.append(s2)

    if md5hex and len(md5hex) == 32:
        add(md5hex)
        for ext in ["jpg", "jpeg", "png", "webp", "gif", "bmp"]:
            add(f"{md5hex}.{ext}")
            for suf in [0, 1, 198, 200, 360, 720, 750, 1080]:
                add(f"{md5hex}_{suf}.{ext}")
        add(md5hex.upper())
        add(md5hex.upper() + ".jpg")
        add(md5hex.upper() + "_720.jpg")

    if fileid:
        add(fileid)
    if rel:
        add(rel)
        add(rel.replace("&", "\\u0026"))
    if url:
        add(url)
        add(url.replace("&", "\\u0026"))

    cache_dirs = [
        Path("/data/user/0/com.tencent.mobileqq/cache/image_manager_disk_cache"),
        Path("/data/user/0/com.tencent.mobileqq/cache/proavatar_disk_cache"),
        Path("/data/user/0/com.tencent.mobileqq/cache/proavatar_download_cache"),
        Path("/data/user/0/com.tencent.mobileqq/files/kt_disk_cache"),
    ]

    print("== candidates ==")
    for s in candidates[:80]:
        print("-", s)

    print("\n== probes ==")
    hits = 0
    for s in candidates:
        sha = _sha256(s)
        md = _md5(s)
        # image_manager_disk_cache uses <64hex>.0
        for d in cache_dirs:
            if d.name == "image_manager_disk_cache":
                p = d / f"{sha}.0"
                if _exists(p):
                    hits += 1
                    print("HIT image_manager sha256", s, "->", p)
            # kt_disk_cache uses 32hex filenames
            if d.name == "kt_disk_cache":
                for name in [md, sha[:32], sha[32:], md5hex]:
                    if not name or len(name) != 32:
                        continue
                    p = d / name
                    if _exists(p):
                        hits += 1
                        print("HIT kt_disk_cache", s, "->", p)

    if hits == 0:
        print("no hits")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
