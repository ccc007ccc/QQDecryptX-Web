#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

# 允许直接 `python scripts/derive_and_smoke.py` 运行（不要求安装为包）
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from qqdecryptx_web.core.ntqq_key import (  # noqa: E402
    NtqqDerivationResult,
    derive_from_paths,
    derive_qq_uid_hash,
    derive_qq_path_hash,
    iter_qq_app_dir_candidates,
    read_nt_uid_from_beacon_db,
    scan_nt_uid_candidates_in_file,
    scan_nt_uid_candidates_in_uid_dir,
    try_extract_path_hash_from_nt_msg_db_path,
)
from qqdecryptx_web.core.sqlcipher import (  # noqa: E402
    CipherConfig,
    choose_backend,
)


def _mask(s: str, *, left: int = 6, right: int = 4) -> str:
    if len(s) <= left + right + 3:
        return s
    return f"{s[:left]}...{s[-right:]}"


def find_beacon_db(app_dir: Path) -> Path | None:
    p = app_dir / "databases" / "beacon_db_com.tencent.mobileqq"
    return p if p.exists() and p.is_file() else None


def find_nt_msg_db(app_dir: Path, qq_path_hash: str) -> Path | None:
    # NTQQ 常见路径：
    #   <app>/databases/nt_db/nt_qq_<pathHash>/nt_msg.db
    p = app_dir / "databases" / "nt_db" / f"nt_qq_{qq_path_hash}" / "nt_msg.db"
    return p if p.exists() and p.is_file() else None


def pick_first_existing(paths: list[Path]) -> Path | None:
    for p in paths:
        if p.exists() and p.is_file():
            return p
    return None


def discover_nt_uid(*, app_dirs: list[Path], beacon: Path | None, db: Path | None) -> str:
    """
    尝试在多种来源中定位 nt_uid（按稳定性优先级）：
    1) files/uid 目录（文件名包含 <uin>###<nt_uid>）
    2) beacon_db（普通 sqlite）
    3) beacon_db 的 regex 弱扫描
    """
    # 1) files/uid（可用时最稳定）
    db_path_hash = try_extract_path_hash_from_nt_msg_db_path(db) if db else None
    uid_candidates: list[str] = []
    for d in app_dirs:
        for _, nt_uid in scan_nt_uid_candidates_in_uid_dir(d):
            uid_candidates.append(nt_uid)

    # 去重保持顺序
    seen = set()
    uniq: list[str] = []
    for u in uid_candidates:
        if u in seen:
            continue
        seen.add(u)
        uniq.append(u)

    if uniq:
        if db_path_hash:
            for u in uniq:
                qq_uid_hash = derive_qq_uid_hash(u)
                qq_path_hash = derive_qq_path_hash(qq_uid_hash)
                if qq_path_hash == db_path_hash:
                    return u

        # 多账号：选能定位到最大 nt_msg.db 的那个
        best: tuple[int, float, str] | None = None
        for u in uniq:
            qq_uid_hash = derive_qq_uid_hash(u)
            qq_path_hash = derive_qq_path_hash(qq_uid_hash)
            for d in app_dirs:
                p = find_nt_msg_db(d, qq_path_hash)
                if not p:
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

        # 最后兜底：返回第一个
        return uniq[0]

    # 2) beacon_db（可选）
    if beacon and beacon.exists() and beacon.is_file():
        try:
            return read_nt_uid_from_beacon_db(beacon)
        except Exception:
            cands = scan_nt_uid_candidates_in_file(beacon)
            if cands:
                return sorted(cands)[0]

    raise RuntimeError("未能定位 nt_uid（files/uid 与 beacon_db 均不可用）")


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="QQDecryptX Web: 推导 NTQQ SQLCipher key 并做最小冒烟测试")
    ap.add_argument("--qq-app-dir", type=str, default=None, help="QQ App 数据目录（如 /data/user/0/com.tencent.mobileqq）")
    ap.add_argument("--db", type=str, default=None, help="显式指定 nt_msg.db 路径（优先）")
    ap.add_argument("--beacon", type=str, default=None, help="显式指定 beacon_db_com.tencent.mobileqq 路径（优先）")
    ap.add_argument("--nt-uid", type=str, default=None, help="显式指定 nt_uid（跳过 beacon_db 扫描）")
    ap.add_argument("--hmac", type=str, default=None, help="显式指定 HMAC 算法（如 HMAC_SHA1）")
    ap.add_argument("--plaintext-header-size", type=int, default=None, help="显式指定明文头长度（cipher_plaintext_header_size）")
    ap.add_argument("--show-key", action="store_true", help="打印完整 key（默认仅显示掩码）")
    return ap.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    # 1) 定位 app_dir（可选）
    app_dirs: list[Path] = []
    if args.qq_app_dir:
        app_dirs.append(Path(args.qq_app_dir))
    else:
        app_dirs.extend(list(iter_qq_app_dir_candidates()))

    # 2) 定位 beacon_db 与 nt_uid
    beacon = Path(args.beacon) if args.beacon else None
    if beacon is None:
        for d in app_dirs:
            b = find_beacon_db(d)
            if b:
                beacon = b
                break
    if args.nt_uid:
        nt_uid = args.nt_uid.strip()
    else:
        nt_uid = discover_nt_uid(app_dirs=app_dirs, beacon=beacon, db=(Path(args.db) if args.db else None))

    # 3) 定位 nt_msg.db（优先 --db）
    db = Path(args.db) if args.db else None
    if db is None:
        qq_uid_hash = derive_qq_uid_hash(nt_uid)
        qq_path_hash = derive_qq_path_hash(qq_uid_hash)
        candidates: list[Path] = []
        for d in app_dirs:
            p = find_nt_msg_db(d, qq_path_hash)
            if p:
                candidates.append(p)
        db = pick_first_existing(candidates)
        if db is None:
            raise SystemExit(f"未找到 nt_msg.db（pathHash={qq_path_hash}）。请用 --db 显式指定。")

    # 4) 推导 key
    if not beacon and not args.nt_uid:
        raise SystemExit("未找到 beacon_db 且未提供 --nt-uid，无法推导")
    beacon_for_api = beacon or db  # derive_from_paths 在 nt_uid 显式传入时不会读取 beacon

    result: NtqqDerivationResult = derive_from_paths(
        beacon_db_path=beacon_for_api,
        nt_msg_db_path=db,
        nt_uid=nt_uid,
    )

    print("== 推导结果 ==")
    print(f"nt_uid={_mask(result.nt_uid)}")
    print(f"qq_uid_hash={result.qq_uid_hash}")
    print(f"qq_path_hash={result.qq_path_hash}")
    print(f"rand={_mask(result.rand)}")
    print(f"hmac_hint={result.cipher_hmac_algorithm_hint}")
    print(f"plaintext_header_size={result.plaintext_header_size}")
    if args.show_key:
        print(f"key={result.key}")
    else:
        print(f"key={_mask(result.key)} (use --show-key to print full)")

    # 5) 冒烟：尝试打开并读 sqlite_master
    config = CipherConfig(
        hmac_algorithm=args.hmac or result.cipher_hmac_algorithm_hint,
        plaintext_header_size=args.plaintext_header_size or result.plaintext_header_size,
    )

    print("\n== SQLCipher 冒烟测试 ==")
    try:
        with choose_backend(db_path=db, key=result.key, config=config) as backend:
            rows = backend.query("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' LIMIT 5")
            print("sqlite_master sample:")
            for r in rows:
                print(" -", r.get("name"))
    except Exception as e:
        print("打开/查询失败：", type(e).__name__, str(e))
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
