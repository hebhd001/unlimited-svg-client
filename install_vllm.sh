#!/bin/bash
# 在服务器上离线安装 vLLM（Python 3.11 / CUDA 13）
set -eo pipefail

APP="${APP:-/opt/unlimited-svg-vllm}"
WHEELS="$APP/wheels"
PY=python3

cd "$APP"

echo "=== 1. 虚拟环境 ==="
if [ ! -x venv/bin/python ]; then
    $PY -m venv venv
    echo "venv 已创建: $(venv/bin/python --version)"
else
    echo "venv 已存在: $(venv/bin/python --version)"
fi

echo "=== 2. 离线安装（wheels 共 $(ls "$WHEELS"/*.whl 2>/dev/null | wc -l) 个） ==="
venv/bin/python -m pip install --no-index --find-links="$WHEELS" --upgrade pip 2>&1 | tail -2 || true
venv/bin/python -m pip install --no-index --find-links="$WHEELS" \
    "vllm==0.33.0" "torch==2.14.0" "torchvision==0.29.0" "torchaudio==2.11.0" \
    "openai==3.60.0" "pillow==13.0.0" 2>&1 | tail -25

echo "=== 3. 验证 ==="
venv/bin/python - <<'PY'
import torch, sys
print("python", sys.version.split()[0])
print("torch", torch.__version__, "| cuda", torch.version.cuda)
print("available", torch.cuda.is_available())
if torch.cuda.is_available():
    cap = torch.cuda.get_device_capability()
    print("sm_%d%d" % cap, torch.cuda.get_device_name(0))
import vllm
print("vllm", vllm.__version__)
PY

echo "=== 4. 打 deepseek_ocr 补丁 ==="
venv/bin/python - <<'PY'
import re
import sysconfig
from pathlib import Path

path = Path(sysconfig.get_path("purelib")) / "vllm/transformers_utils/processors/deepseek_ocr.py"
if not path.exists():
    raise SystemExit(f"找不到处理器文件: {path}")

source = path.read_text()
before = {}
for name, value in {"BASE_SIZE": 2048, "IMAGE_SIZE": 2048, "CROP_MODE": False}.items():
    m = re.search(rf"^{name} = (.+)$", source, flags=re.M)
    before[name] = m.group(1) if m else "?"
    source, count = re.subn(rf"^{name} = .+$", f"{name} = {value}", source, flags=re.M)
    if count != 1:
        raise SystemExit(f"无法配置 {name}（匹配到 {count} 处）")

path.with_suffix(".py.orig").write_text(path.read_text())
path.write_text(source)
print("补丁完成:", before, "->", {"BASE_SIZE": 2048, "IMAGE_SIZE": 2048, "CROP_MODE": False})
PY

echo "=== 安装完成 ==="
