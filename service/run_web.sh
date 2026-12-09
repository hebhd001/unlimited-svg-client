#!/bin/bash
# systemd 专用：前台 exec 起网页（vLLM 那边由 unlimited-svg-vllm.service 负责）。
set -u
APP=/opt/unlimited-svg-vllm
export PORT="${PORT:-9040}"
cd "$APP" || exit 1
exec "$APP/venv/bin/python" -u web_vllm.py
