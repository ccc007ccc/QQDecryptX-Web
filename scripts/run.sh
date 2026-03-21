#!/usr/bin/env sh
set -eu

ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# 首次运行：生成 .env（可选）
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp ".env.example" ".env"
fi

PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  if [ -x "./.venv/bin/python" ]; then
    PY="./.venv/bin/python"
  elif command -v python >/dev/null 2>&1; then
    PY="python"
  elif command -v python3 >/dev/null 2>&1; then
    PY="python3"
  else
    echo "未找到 python/python3（可先安装 Python 或创建虚拟环境）" 1>&2
    exit 1
  fi
fi

# 默认会自动提权（root 是最常见场景），无需额外参数。
# 需要开发模式可额外传入：--reload
# 若不需要 root（例如分析拷贝到可读目录的 DB），可传入：--no-root
exec "$PY" -m qqdecryptx_web "$@"
