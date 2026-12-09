#!/usr/bin/env bash
# 路线 B：vLLM 推理环境（主力路线，5090 上比 Transformers 快 5~10 倍）
# 用法: bash setup_vllm.sh
set -euo pipefail

PY=.venv-svg-vllm/bin/python

if ! command -v uv >/dev/null 2>&1; then
  echo "未安装 uv: curl -LsSf https://astral.sh/uv/install.sh | sh && source \$HOME/.local/bin/env"
  exit 1
fi

echo "==> 创建 venv (python 3.12)"
uv venv .venv-svg-vllm --python 3.12

echo "==> 安装 vLLM（官方钉版组合）"
if ! uv pip install --python "$PY" \
      vllm==0.33.0 torch==2.14.0 nvidia-cudnn-cu13==9.24.0.43 \
      openai pillow; then
  echo "!! 官方钉版解析失败，回退到让 uv 按 cu128 后端自选 torch："
  uv pip install --python "$PY" vllm==0.33.0 --torch-backend=cu128 openai pillow
fi

echo "==> 打 2048 补丁（关键！不打补丁 vLLM 内部按 1024 切图，画质/坐标精度都会退化）"
# 注意：重装或升级 vLLM 后必须重跑这一段
"$PY" - <<'PY'
import re, sysconfig
from pathlib import Path

path = Path(sysconfig.get_path("purelib")) / "vllm/transformers_utils/processors/deepseek_ocr.py"
if not path.exists():
    raise SystemExit(f"补丁目标不存在: {path}\n（vLLM 版本变了，路径可能已改，检查后手动改 BASE_SIZE/IMAGE_SIZE/CROP_MODE）")

source = path.read_text()
for name, value in {"BASE_SIZE": 2048, "IMAGE_SIZE": 2048, "CROP_MODE": False}.items():
    source, count = re.subn(rf"^{name} = .+$", f"{name} = {value}", source, flags=re.M)
    if count != 1:
        raise SystemExit(f"无法配置 {name}（匹配到 {count} 处），请手动检查 {path}")
tmp = path.with_suffix(".py.tmp")
tmp.write_text(source)
tmp.replace(path)
print("补丁完成: BASE_SIZE=2048 IMAGE_SIZE=2048 CROP_MODE=False")
PY

echo "==> 自检"
"$PY" - <<'PY'
import torch, vllm
print("vllm", vllm.__version__, "| torch", torch.__version__, "| cuda", torch.version.cuda)
cap = torch.cuda.get_device_capability()
print("device:", torch.cuda.get_device_name(0), f"sm_{cap[0]}{cap[1]}")
if cap[0] < 12:
    print("!! 没识别到 Blackwell，vLLM 可能无法加载 sm_120 kernel")
PY

cat <<'EOF'

完成。启动服务（新终端，注意 LD_LIBRARY_PATH 不能漏）：

VLLM_CUDNN_LIB="$PWD/.venv-svg-vllm/lib/python3.12/site-packages/nvidia/cudnn/lib"
LD_LIBRARY_PATH="$VLLM_CUDNN_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  CUDA_VISIBLE_DEVICES=0 VLLM_USE_V2_MODEL_RUNNER=0 TRITON_ALLOW_NON_CONSTEXPR_GLOBALS=1 \
  .venv-svg-vllm/bin/vllm serve ./models/Unlimited-SVG \
  --served-model-name Unlimited-SVG --trust-remote-code \
  --no-enable-prefix-caching --mm-processor-cache-gb 0 \
  --limit-mm-per-prompt '{"image":1}' --max-model-len 32768 --max-num-seqs 1 \
  --gpu-memory-utilization 0.8 \
  --compilation-config '{"cudagraph_mode":"FULL_DECODE_ONLY","cudagraph_capture_sizes":[1,2,4,8]}' \
  --host 127.0.0.1 --port 10000
EOF
