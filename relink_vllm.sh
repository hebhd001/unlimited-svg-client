#!/bin/bash
# 给 flashinfer JIT 的链接步骤补齐 CUDA 运行库搜索路径。
# pip 装的 nvidia-*-cu13 只带 libcudart.so.13 / libnvrtc.so.13，没有无版本号软链，
# 而 build.ninja 的链接行是 -lcudart -lcuda -lnvrtc，所以需要造一个 shim 目录。
set -u

APP=/opt/unlimited-svg-vllm
SITE=$APP/venv/lib/python3.11/site-packages
SHIM=$APP/cuda-shim

mkdir -p "$SHIM"
ln -sf "$SITE/nvidia/cu13/lib/libcudart.so.13" "$SHIM/libcudart.so"
ln -sf "$SITE/nvidia/cu13/lib/libnvrtc.so.13"  "$SHIM/libnvrtc.so"
ln -sf /usr/lib/wsl/lib/libcuda.so               "$SHIM/libcuda.so"

export LIBRARY_PATH="$SHIM:$SITE/nvidia/cu13/lib:/usr/lib/wsl/lib"
export PATH="$APP/venv/bin:$PATH"

OPTS=$HOME/.cache/flashinfer/0.7.2.post1/120f/cached_ops
echo "shim:"; ls -l "$SHIM"

for d in "$OPTS"/*/; do
    [ -f "$d/build.ninja" ] || continue
    name=$(basename "$d")
    # 已经有 .so 的跳过
    if ls "$d"/*.so >/dev/null 2>&1; then
        echo "[$name] 已有 so，跳过"
        continue
    fi
    echo "=== 链接 $name ==="
    ( cd "$d" && ninja -f build.ninja -j 1 2>&1 | tail -15
      echo "   ninja_exit=${PIPESTATUS[0]}"
      ls -lh ./*.so 2>/dev/null || echo "   仍无 so" )
done
