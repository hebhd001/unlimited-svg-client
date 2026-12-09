#!/bin/bash
# vLLM 版网页（9040）启停。vLLM 本体用 start_vllm.sh，这个只管前端。
# 用法: bash start_web_vllm.sh [start|stop|restart|status|log]
set -u

APP=/opt/unlimited-svg-vllm
PY="$APP/venv/bin/python"
PORT="${PORT:-9040}"

# 已经装成 systemd 服务（WSL 一启动就自己起），这里再 setsid 起一份会抢 9040 端口、
# 还会让 systemd 不断重启，所以只给指令，不动进程。
if [ -f /etc/systemd/system/unlimited-svg-web.service ]; then
    echo "这个环境已由 systemd 托管，别再用脚本直接起进程。"
    echo "  sudo systemctl start|stop|restart|status unlimited-svg-web.service"
    echo "  sudo journalctl -u unlimited-svg-web.service -f   # 或 tail -f $APP/logs/web.log"
    exit 0
fi
cd "$APP" || exit 1
mkdir -p logs

# 按端口找属主进程：venv 的 python 是 /usr/bin/python3.11 的软链，
# 光看 exe 分辨不出 venv；cmdline 又是相对路径，容易和 bash -c 混淆。端口最可靠。
pids() {
    ss -lptnH "sport = :$PORT" 2>/dev/null | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u
}

stop_it() {
    local p; p=$(pids)
    [ -n "$p" ] && { echo "停止网页: $p"; kill -9 $p 2>/dev/null; sleep 1; }
}

start_it() {
    stop_it
    PORT="$PORT" setsid nohup "$PY" -u web_vllm.py > logs/web.log 2>&1 < /dev/null &
    sleep 3
    echo "已启动 :$PORT"
    curl -s -m 5 -o /dev/null -w "  自检 HTTP %{http_code}\n" "http://127.0.0.1:$PORT/" || true
}

case "${1:-start}" in
    start|restart) start_it ;;
    stop)  stop_it; echo 已停止 ;;
    status)
        p=$(pids)
        if [ -n "$p" ]; then
            echo "运行中 pid=$p"
            curl -s -m 5 "http://127.0.0.1:$PORT/health" | head -c 200; echo
        else
            echo 未运行
        fi ;;
    log) tail -f logs/web.log ;;
    *) echo "用法: bash start_web_vllm.sh [start|stop|restart|status|log]"; exit 1 ;;
esac
