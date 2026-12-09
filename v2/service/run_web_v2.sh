#!/bin/bash
# 2.0.0 专用启动脚本（systemd）。前台 exec，日志由 unit 重定向到 logs/v2.log。
#
# 复用 1.0.0 的解释器与 unlimited_svg 包：2.0.0 改的是"切在哪"，
# 图像/SVG 修复/推理/历史这些底层没必要各装一份，软链过来即可。
# 1.0.0 那边修 bug 时 2.0.0 自动受益，不会再出现两份代码各修一遍的情况。
set -u
APP=/opt/unlimited-svg-v2
V1=/opt/unlimited-svg-vllm

export PORT="${PORT:-9030}"
export VLLM_URL="${VLLM_URL:-http://127.0.0.1:10000}"
export PYTHONPATH="$APP:$V1"
# 与 9040 共用一张卡：并发别开满，否则两边互相排队、首字超时。
export TILE_WORKERS="${TILE_WORKERS:-2}"

cd "$APP" || exit 1
exec "$V1/venv/bin/python" -u "$APP/web_v2.py"
