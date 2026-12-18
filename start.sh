#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

BACKEND_PORT="${NOVELVIDS_BACKEND_PORT:-9000}"
FRONTEND_PORT="${NOVELVIDS_FRONTEND_PORT:-3000}"

echo "========================================================"
echo "  猫影短剧 · NovelVids 本地一键启动 (macOS / Linux)"
echo "========================================================"
echo ""

if [ -x "$HOME/.local/bin/uv" ]; then
  export PATH="$HOME/.local/bin:$PATH"
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "[错误] 未检测到 uv（Python 环境管理工具）。"
  echo "请运行以下命令安装 uv："
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "[错误] 未检测到 Node.js / npm，请先安装 Node.js 20+：https://nodejs.org/"
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[提示] 未检测到 FFmpeg，工作台仍可正常启动；如需剪辑导出成片，建议安装 FFmpeg。"
  echo ""
fi

if [ ! -f "$ROOT/.env" ] && [ -f "$ROOT/.env.example" ]; then
  echo "[1/4] 首次运行，正在生成默认配置文件 .env ..."
  cp "$ROOT/.env.example" "$ROOT/.env"
fi

export UV_INDEX_URL="${UV_INDEX_URL:-https://mirrors.aliyun.com/pypi/simple}"
echo "[2/4] 正在同步后端 Python 环境与依赖..."
uv sync --frozen --no-dev

if [ ! -d "$ROOT/web/node_modules" ]; then
  echo "[3/4] 首次运行，正在安装前端依赖（web/node_modules）..."
  (
    cd "$ROOT/web"
    if [ -z "${NPM_CONFIG_REGISTRY:-}" ]; then
      npm ci --registry=https://registry.npmmirror.com
    else
      npm ci
    fi
  )
else
  echo "[3/4] 检测到前端依赖已就绪，跳过安装。"
fi

echo "[4/4] 正在启动猫影工作台..."
echo ""
echo "  前端访问地址：http://localhost:${FRONTEND_PORT}"
echo "  后端接口地址：http://127.0.0.1:${BACKEND_PORT}"
echo "  默认管理员账号：admin   初始密码：123456（可在 .env 中修改）"
echo "  按 Ctrl+C 可同时停止前后端服务。"
echo ""

export NOVELVIDS_DEV_BACKEND="http://127.0.0.1:${BACKEND_PORT}"
uv run uvicorn main:app --host 127.0.0.1 --port "$BACKEND_PORT" &
BACKEND_PID=$!

cleanup() {
  if kill -0 "$BACKEND_PID" >/dev/null 2>&1; then
    kill "$BACKEND_PID" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

(
  sleep 3
  URL="http://localhost:${FRONTEND_PORT}"
  if command -v open >/dev/null 2>&1; then
    open "$URL" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 || true
  fi
) &

cd "$ROOT/web"
npm run dev -- --host 127.0.0.1 --port "$FRONTEND_PORT"
