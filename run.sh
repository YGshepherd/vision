#!/usr/bin/env bash
# 运行脚本：优先用项目 .venv，其次用系统 python3（香橙派上通常走这条）
#   ./run.sh scripts/run_camera.py --index 0
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

if [ -x ".venv/bin/python" ] && .venv/bin/python -c "import cv2" >/dev/null 2>&1; then
    exec .venv/bin/python "$@"
fi
if python3 -c "import cv2" >/dev/null 2>&1; then
    exec python3 "$@"
fi
echo "[x] 没有可用的 Python + OpenCV 环境，先运行 ./setup_env.sh" >&2
exit 1