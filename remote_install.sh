#!/usr/bin/env bash
# 在服务器端离线安装 Unlimited-SVG 依赖
# 前提：/opt/unlimited-svg/{wheels,models} 已上传完毕
set -euo pipefail

ROOT=${ROOT:-/opt/unlimited-svg}
PY=$ROOT/venv/bin/python
WHEELS=$ROOT/wheels

echo "==> 1/5 创建 venv（系统 python3.11，官方建议 3.12，3.11 同样可用）"
if [ ! -x "$PY" ]; then
  python3 -m venv "$ROOT/venv"
fi
$PY --version

echo "==> 2/5 升级 pip（离线）"
$PY -m pip install --no-index --find-links="$WHEELS" --upgrade pip wheel 2>&1 | tail -2

echo "==> 3/5 安装 torch / torchvision（--no-deps，避免解析器跨平台找错包）"
$PY -m pip install --no-index --find-links="$WHEELS" --no-deps torch torchvision 2>&1 | tail -3

echo "==> 4/5 安装 CUDA 运行时库 + 其余依赖"
NV=$(ls "$WHEELS"/nvidia_*.whl 2>/dev/null || true)
if [ -n "$NV" ]; then
  # shellcheck disable=SC2086
  $PY -m pip install --no-index --find-links="$WHEELS" --no-deps $NV 2>&1 | tail -3
fi
$PY -m pip install --no-index --find-links="$WHEELS" \
  transformers==4.46.3 tokenizers==0.20.3 safetensors einops addict easydict \
  accelerate huggingface_hub pillow requests 2>&1 | tail -4

echo "==> 5/5 校验"
$PY - <<'PY'
import sys
import torch
print(f"python {sys.version.split()[0]} | torch {torch.__version__} | cuda build {torch.version.cuda}")
assert torch.cuda.is_available(), "CUDA 不可用"
cap = torch.cuda.get_device_capability()
free, total = torch.cuda.mem_get_info()
print(f"gpu    {torch.cuda.get_device_name(0)} sm_{cap[0]}{cap[1]} | 显存空闲 {free/1024**3:.1f}/{total/1024**3:.1f} GB")
assert cap[0] >= 12, f"未识别到 Blackwell（sm_{cap[0]}{cap[1]}）"
x = torch.randn(1024, 1024, device="cuda", dtype=torch.bfloat16)
y = x @ x
torch.cuda.synchronize()
print(f"bf16   matmul OK (checksum {y.sum().item():.1f})")
import transformers, safetensors, accelerate
print(f"transformers {transformers.__version__} | safetensors {safetensors.__version__} | accelerate {accelerate.__version__}")
print("环境就绪 ✓")
PY
