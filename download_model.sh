#!/usr/bin/env bash
# 下载权重（约 6.2GB）——优先 ModelScope（国内快），失败回退 HF 镜像
# 用法: bash download_model.sh [目标目录]   默认 ./models/Unlimited-SVG
set -euo pipefail

DEST="${1:-./models/Unlimited-SVG}"
mkdir -p "$DEST"

verify() {
  local f="$DEST/model-00001-of-000001.safetensors"
  if [ -f "$f" ]; then
    local size
    size=$(stat -c %s "$f" 2>/dev/null || echo 0)
    echo "权重文件: $f  ($(awk -v s="$size" 'BEGIN{printf "%.2f GB", s/1024/1024/1024}'), 期望 6.21 GB)"
    [ "$size" -gt 6000000000 ] && return 0 || { echo "!! 体积不对，可能没下完"; return 1; }
  fi
  echo "!! 没找到 safetensors"; return 1
}

echo "==> 尝试 1: ModelScope（百度官方同步源，国内最快）"
if command -v modelscope >/dev/null 2>&1; then
  modelscope download --model baidu/Unlimited-SVG --local_dir "$DEST" && verify && exit 0
elif command -v uv >/dev/null 2>&1; then
  uvx --from modelscope modelscope download --model baidu/Unlimited-SVG --local_dir "$DEST" && verify && exit 0
else
  echo "   modelscope CLI 不可用，跳过"
fi

echo "==> 尝试 2: HuggingFace 镜像"
export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
export HF_HUB_ENABLE_HF_TRANSFER=1
PYBIN=""
for c in .venv-svg-hf/bin/python .venv-svg-vllm/bin/python; do
  [ -x "$c" ] && PYBIN="$c" && break
done
if [ -n "$PYBIN" ]; then
  "$PYBIN" - <<PY
from huggingface_hub import snapshot_download
p = snapshot_download("baidu/Unlimited-SVG", local_dir="$DEST")
print("saved to", p)
PY
  verify && exit 0
fi

echo
echo "两条路都没成。手动方案（任选）："
echo "  pip install modelscope && modelscope download --model baidu/Unlimited-SVG --local_dir $DEST"
echo "  HF_ENDPOINT=https://hf-mirror.com hf download baidu/Unlimited-SVG --local-dir $DEST"
echo "  或开代理后: HF_ENDPOINT=https://huggingface.co hf download baidu/Unlimited-SVG --local-dir $DEST"
exit 1
