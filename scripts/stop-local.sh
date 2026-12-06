#!/usr/bin/env bash
# 意向宝 macOS 停止脚本（对应 Windows 的 scripts/stop-local.ps1）
# 用法：scripts/stop-local.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RUNTIME_DIR="${INTENT_BAO_RUNTIME_DIR:-$PROJECT_ROOT/runtime}"

ok()   { printf '\033[32m[意向宝]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[意向宝]\033[0m %s\n' "$*"; }

PYTHON="$PROJECT_ROOT/server/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON=python3
result=0
for service in backend frontend asr; do
  [ -f "$RUNTIME_DIR/$service.pid" ] || [ -f "$RUNTIME_DIR/$service.meta.json" ] || continue
  if "$PYTHON" "$SCRIPT_DIR/local_service.py" stop "$RUNTIME_DIR" "$service"; then
    ok "$service 服务已停止。"
  else
    warn "$service 运行记录无法通过归属校验或停止失败，已保留标记供核对。"
    result=1
  fi
done
exit "$result"
