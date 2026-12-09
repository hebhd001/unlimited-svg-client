#!/bin/bash
# 启停 Unlimited-SVG 网页服务
# 用法: bash start_web.sh [start|stop|restart|status]
set -u

APP=/opt/unlimited-svg
PATTERN="python -u serv""er.py"   # 拆开写，避免本脚本自己被 pgrep 匹配
PORT="${PORT:-8000}"

cd "$APP" || { echo "找不到 $APP"; exit 1; }
mkdir -p logs

running() { pgrep -f "$PATTERN" | head -5; }

stop_it() {
    local pids
    pids=$(running)
    if [ -n "$pids" ]; then
        echo "停止旧实例: $pids"
        kill -9 $pids 2>/dev/null
        sleep 1
    fi
}

start_it() {
    stop_it
    setsid nohup env MODEL_PATH="$APP/models/Unlimited-SVG" PORT="$PORT" \
        "$APP/venv/bin/python" -u serv""er.py \
        > logs/web.log 2>&1 < /dev/null &
    sleep 2
    local pid
    pid=$(running | head -1)
    echo "已启动 pid=${pid:-?}  端口 $PORT"
}

case "${1:-start}" in
    start)   start_it ;;
    stop)    stop_it; echo 已停止 ;;
    restart) start_it ;;
    status)
        pid=$(running | head -1)
        if [ -n "$pid" ]; then
            echo "运行中 pid=$pid"
            curl -s -m 3 "http://127.0.0.1:$PORT/health" || true
            echo
        else
            echo "未运行"
        fi
        ;;
    *) echo "用法: bash start_web.sh [start|stop|restart|status]"; exit 1 ;;
esac
