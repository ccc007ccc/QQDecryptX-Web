#!/data/data/com.termux/files/usr/bin/sh
set -eu

# 构建 ntqqvfs CLI 扩展 so（供 sqlcipher CLI / QQDecryptX Web 使用）
#
# 输出：
#   tools/qqdecryptx_web/native/libntqqvfs_ext.so
#
# 说明：
# - 该扩展使用 sqlite3ext.h 的扩展 ABI，确保注册到 **同一份** sqlite3 实例。

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TOOLS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

OUT_DIR="$TOOLS_DIR/native"
OUT_SO="$OUT_DIR/libntqqvfs_ext.so"

SRC_EXT="$OUT_DIR/ntqqvfs_sqlite_ext.c"

if [ ! -f "$SRC_EXT" ]; then
  echo "E: missing source: $SRC_EXT" >&2
  exit 2
fi

mkdir -p "$OUT_DIR"

CC="${CC:-clang}"

echo "== build ntqqvfs_ext.so =="
echo "CC=$CC"
echo "OUT=$OUT_SO"

# 备注：
# - -llog: __android_log_print
# - -ldl : dlsym/dlopen
# - -Wl,-z,relro/-z,now: 安全强化（不影响功能）
"$CC" \
  -O2 -fPIC -shared \
  -Wall -Wextra -Wno-unused-parameter \
  -Wl,-z,relro -Wl,-z,now \
  -o "$OUT_SO" \
  "$SRC_EXT"

echo "OK: $OUT_SO"
