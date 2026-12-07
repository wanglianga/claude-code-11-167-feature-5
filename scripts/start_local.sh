#!/usr/bin/env bash
# 本地一键启动（非 Docker）：准备后端 venv、前端依赖与构建，然后由 FastAPI 托管前端 dist。
# 用法：bash scripts/start_local.sh [port]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-8000}"
PY="/opt/python-3.12/bin/python3"
NODE_BIN="/opt/node-22/bin"
[ -x "$PY" ] || PY="$(command -v python3)"
export PATH="$NODE_BIN:$PATH"

echo "== [1/4] 后端虚拟环境与依赖 =="
if [ ! -d "$ROOT/backend/.venv" ]; then
  "$PY" -m venv "$ROOT/backend/.venv"
  "$ROOT/backend/.venv/bin/pip" install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
  "$ROOT/backend/.venv/bin/pip" install -r "$ROOT/backend/requirements.txt" \
    -i https://pypi.tuna.tsinghua.edu.cn/simple
fi

echo "== [2/4] 前端依赖 =="
if [ ! -d "$ROOT/frontend/node_modules" ]; then
  (cd "$ROOT/frontend" && npm install --registry=https://registry.npmmirror.com \
    --cache /tmp/cc-npm-cache --no-audit --no-fund)
fi

echo "== [3/4] 前端类型检查与构建 =="
(cd "$ROOT/frontend" && npm run typecheck && npm run build)

echo "== [4/4] 启动 FastAPI（端口 $PORT） =="
mkdir -p "$ROOT/data"
cd "$ROOT/backend"
exec "$ROOT/backend/.venv/bin/uvicorn" app.main:app \
  --app-dir "$ROOT/backend" --host 0.0.0.0 --port "$PORT"
