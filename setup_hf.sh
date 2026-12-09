#!/usr/bin/env bash
# 路线 A：Transformers 推理环境（为 RTX 5090 / sm_120 适配）
# 用法: bash setup_hf.sh
set -euo pipefail

PY=.venv-svg-hf/bin/python

if ! command -v uv >/dev/null 2>&1; then
  echo "未安装 uv，先装:"
  echo '  curl -LsSf https://astral.sh/uv/install.sh | sh && source $HOME/.local/bin/env'
  exit 1
fi

echo "==> 创建 venv (python 3.12)"
uv venv .venv-svg-hf --python 3.12

echo "==> 安装 PyTorch (cu128) —— 5090 必须走这里，不能用官方 README 的 torch==2.6.0"
# torch 2.7.0 是第一个带 sm_120 稳定轮子的版本；torchvision 0.22.0 与之配对
uv pip install --python "$PY" \
  --index-url https://download.pytorch.org/whl/cu128 \
  torch==2.7.0 torchvision==0.22.0

echo "==> 安装其余依赖（版本沿用官方，仅去掉 torch/torchvision 的旧钉版）"
uv pip install --python "$PY" \
  transformers==4.46.3 tokenizers==0.20.3 safetensors==0.8.0 \
  "pillow>=10" einops==0.8.2 addict==2.4.0 easydict==1.14 \
  accelerate==1.16.0 requests huggingface_hub==0.36.0

echo "==> 自检"
"$PY" - <<'PY'
import torch
print("torch", torch.__version__, "| cuda", torch.version.cuda)
assert torch.cuda.is_available(), "CUDA 不可用"
cap = torch.cuda.get_device_capability()
print("device:", torch.cuda.get_device_name(0), f"sm_{cap[0]}{cap[1]}")
assert cap[0] >= 12, "没识别到 Blackwell，装错轮子了"
x = torch.randn(512, 512, device="cuda", dtype=torch.bfloat16)
_ = x @ x; torch.cuda.synchronize()
print("BF16 自检通过")
PY

echo
echo "完成。运行方式:"
echo "  MODEL_PATH=./models/Unlimited-SVG CUDA_VISIBLE_DEVICES=0 $PY infer_hf.py test.png"
