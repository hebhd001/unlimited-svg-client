#!/bin/bash
# vLLM 服务启停（内部监听 127.0.0.1:10000，网页在 9040）
# 用法: bash start_vllm.sh [start|stop|restart|status|log]
set -u

APP=/opt/unlimited-svg-vllm
PATTERN="vllm"" serve"      # 拆开写，避免脚本自身被 pgrep 匹配
PORT="${VLLM_PORT:-10000}"
# 并发请求数：网页端默认 1 路（TILE_WORKERS=1），vLLM 这边放行 1 条序列即可。
# 为什么要留 1：并发是拿显存换速度，4 路要 4 份 KV + 4 条 cudagraph，
# 24G 的 5090 刚好够，8~16G 的卡直接 OOM。要并发就两边一起抬：
#   MAX_SEQS=4 TILE_WORKERS=4 systemctl restart unlimited-svg-vllm
MAX_SEQS="${MAX_SEQS:-1}"
# 单请求上下文上限：32768 是模型天花板，单块用不到（图 1.3k + 输出 2~6k）
MAX_LEN="${MAX_LEN:-16384}"
# 显存口径见 run_vllm.sh：utilization 是比例预算，扣权重后余量全给 KV，
# 所以单路也得钉死 KV 池，总占用才能从 19~20 GiB 降到约 9 GiB。
# 2G ≈ 130k token，单路 16384 只用 1.0 GiB。退回比例模式：KV_MEM=""
KV_MEM="${KV_MEM-2G}"
# 仅当 KV_MEM 为空时生效：0.8 是 24G 卡经验值，小卡 OOM 可降 0.7
GPU_UTIL="${GPU_UTIL:-0.8}"
if [ -n "$KV_MEM" ]; then
    MEM_ARGS=(--kv-cache-memory-bytes "$KV_MEM")
else
    MEM_ARGS=(--gpu-memory-utilization "$GPU_UTIL")
fi
# cudagraph 抓几条：抓来的每条都常驻显存（几十 MB），并发 1 时只抓 batch=1
if [ "$MAX_SEQS" -le 1 ]; then CAP_SIZES="[1]"; else CAP_SIZES="[1,2,4,8]"; fi
# pip 装的 CUDA 13 工具链统一落在 nvidia/cu13，nvcc 在里面；
# Triton 要用它把内核编成 cubin，所以必须给出 CUDA_HOME。
NVROOT="$APP/venv/lib/python3.11/site-packages/nvidia"
CUDA_HOME="$NVROOT/cu13"
CUDNN="$NVROOT/cudnn/lib"

# flashinfer JIT 的链接行是 -lcudart -lcuda -lnvrtc，但 pip 的 nvidia-*-cu13
# 只提供带版本号的 .so，需要用 cuda-shim 里的软链目录补上（relink_vllm.sh 生成）。
SHIM="$APP/cuda-shim"

# 已装成 systemd 服务（WSL 一启动就自己起），脚本再起一份会抢 10000 端口、
# 还会被 systemd 反复拉起，所以这里只给指令，不动进程。
if [ -f /etc/systemd/system/unlimited-svg-vllm.service ]; then
    echo "这个环境已由 systemd 托管，别再用脚本直接起进程。"
    echo "  sudo systemctl start|stop|restart|status unlimited-svg-vllm.service"
    echo "  sudo journalctl -u unlimited-svg-vllm.service -f   # 或 tail -f $APP/logs/vllm.log"
    exit 0
fi

cd "$APP" || { echo "找不到 $APP"; exit 1; }
mkdir -p logs

running() { pgrep -f "$PATTERN" | head -5; }

stop_it() {
    local pids
    pids=$(running)
    if [ -n "$pids" ]; then
        echo "停止 vLLM: $pids"
        for p in $pids; do
            kill -9 -"$p" 2>/dev/null      # 整组杀（setsid 建的会话，组内还有 EngineCore）
            kill -9 "$p" 2>/dev/null
        done
        sleep 2
    fi
    # EngineCore 是独立进程：父进程被 kill 后它会变孤儿，显存不还（实测残留 3.7G，
    # 让 nvidia-smi 从 20.2G 涨到 23.4G）。这里补一刀，避免重启后越积越多。
    pkill -9 -f 'VLLM::EngineCore' 2>/dev/null
    pkill -9 -f 'vllm.v1.engine' 2>/dev/null
    sleep 1
}

start_it() {
    stop_it
    echo "启动 vLLM（首次要编译 cudagraph，约 2~4 分钟）..."
    setsid nohup env \
        CUDA_HOME="$CUDA_HOME" \
        PATH="$APP/venv/bin:$CUDA_HOME/bin:$PATH" \
        LD_LIBRARY_PATH="$CUDNN:$CUDA_HOME/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
        LIBRARY_PATH="$SHIM:$CUDA_HOME/lib:/usr/lib/wsl/lib" \
        CUDA_VISIBLE_DEVICES=0 \
        MAX_JOBS=1 \
        OMP_NUM_THREADS=4 \
        VLLM_USE_V2_MODEL_RUNNER=0 \
        TRITON_ALLOW_NON_CONSTEXPR_GLOBALS=1 \
        "$APP/venv/bin/vllm" serve "$APP/models/Unlimited-SVG" \
        --served-model-name Unlimited-SVG \
        --trust-remote-code \
        --no-enable-prefix-caching \
        --mm-processor-cache-gb 0 \
        --limit-mm-per-prompt '{"image":1}' \
        --max-model-len "$MAX_LEN" \
        --max-num-seqs "$MAX_SEQS" \
        "${MEM_ARGS[@]}" \
        --compilation-config "{\"cudagraph_mode\":\"FULL_DECODE_ONLY\",\"cudagraph_capture_sizes\":$CAP_SIZES}" \
        --host 127.0.0.1 --port "$PORT" \
        > logs/vllm.log 2>&1 < /dev/null &
    sleep 3
    echo "已提交启动，日志: $APP/logs/vllm.log"
}

case "${1:-start}" in
    start)   start_it ;;
    stop)    stop_it; echo 已停止 ;;
    restart) start_it ;;
    status)
        pid=$(running | head -1)
        if [ -n "$pid" ]; then
            echo "运行中 pid=$pid"
            curl -s -m 5 "http://127.0.0.1:$PORT/v1/models" || echo "（API 尚未就绪）"
            echo
        else
            echo "未运行"
        fi
        ;;
    log) tail -f "$APP/logs/vllm.log" ;;
    *) echo "用法: bash start_vllm.sh [start|stop|restart|status|log]"; exit 1 ;;
esac
