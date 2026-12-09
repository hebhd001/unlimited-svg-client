#!/bin/bash
# systemd 专用：前台 exec 起 vLLM（不要 setsid/nohup，日志交给 journald+重定向）。
# 环境与 start_vllm.sh 完全一致，改参数请两边一起改。
set -u
APP=/opt/unlimited-svg-vllm
NVROOT="$APP/venv/lib/python3.11/site-packages/nvidia"
CUDA_HOME="$NVROOT/cu13"
CUDNN="$NVROOT/cudnn/lib"
SHIM="$APP/cuda-shim"

export CUDA_HOME
export LD_LIBRARY_PATH="$CUDNN:$CUDA_HOME/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export LIBRARY_PATH="$SHIM:$CUDA_HOME/lib:/usr/lib/wsl/lib"
export PATH="$APP/venv/bin:$CUDA_HOME/bin:$PATH"
export CUDA_VISIBLE_DEVICES=0
export MAX_JOBS=1
export OMP_NUM_THREADS=4
export VLLM_USE_V2_MODEL_RUNNER=0
export TRITON_ALLOW_NON_CONSTEXPR_GLOBALS=1

# 并发默认 1：与网页端 TILE_WORKERS 默认值对齐（config.py）。
# 4 路要 4 份 KV + 4 条 cudagraph；要并发时在 unit 里加 Environment=MAX_SEQS=4
# 并把 TILE_WORKERS 也改成 4。
MAX_SEQS="${MAX_SEQS:-1}"
# 单请求上下文上限。32768 是模型的天花板，但单个切块用不到：
# 图像约 1.3k token + 输出实测 2~4k（最长的块也没过 6k），16384 已经 2 倍余量。
MAX_LEN="${MAX_LEN:-16384}"
# ---- 显存口径（这是"降显存"的关键）----
# --gpu-memory-utilization 是「总显存 × 比例」的预算，扣掉权重后**剩下的全部**
# 变成 KV 池 —— 所以把并发 4→1，KV 池一个字节都不会少（24G 卡仍占 12.2 GiB）。
# 单路真正需要的只是「1 条序列装得下」，故这里把 KV 池钉死：
#   --kv-cache-memory-bytes 非空时 vLLM **忽略** gpu-memory-utilization，
#   总占用 = 权重 6.24 + 激活 0.58 + graph 0.04 + KV 2.0 ≈ 9 GiB，不随卡大小漂。
# 2G ≈ 130k token 容量（本模型 61.4 KB/token），单路 16384 只用 1.0 GiB，留一倍余量。
# 想退回按比例：KV_MEM="" 并给 GPU_UTIL（如 0.8）。
KV_MEM="${KV_MEM-2G}"
GPU_UTIL="${GPU_UTIL:-0.8}"
if [ "$MAX_SEQS" -le 1 ]; then CAP_SIZES="[1]"; else CAP_SIZES="[1,2,4,8]"; fi
if [ -n "$KV_MEM" ]; then
    MEM_ARGS=(--kv-cache-memory-bytes "$KV_MEM")
else
    MEM_ARGS=(--gpu-memory-utilization "$GPU_UTIL")
fi

cd "$APP" || exit 1
exec "$APP/venv/bin/vllm" serve "$APP/models/Unlimited-SVG" \
    --served-model-name Unlimited-SVG \
    --trust-remote-code \
    --no-enable-prefix-caching \
    --mm-processor-cache-gb 0 \
    --limit-mm-per-prompt '{"image":1}' \
    --max-model-len "$MAX_LEN" \
    --max-num-seqs "$MAX_SEQS" \
    "${MEM_ARGS[@]}" \
    --compilation-config "{\"cudagraph_mode\":\"FULL_DECODE_ONLY\",\"cudagraph_capture_sizes\":$CAP_SIZES}" \
    --host 127.0.0.1 --port "${VLLM_PORT:-10000}"
