#!/usr/bin/env bash
# Unlimited-SVG 环境体检：在动手装之前先跑这个
# 用法: bash check_env.sh
set -u
ok()   { printf "  [OK]   %s\n" "$1"; }
warn() { printf "  [WARN] %s\n" "$1"; }
bad()  { printf "  [FAIL] %s\n" "$1"; }

echo "== 1. 系统 =="
uname -srm
if [ -r /etc/os-release ]; then . /etc/os-release; echo "  ${PRETTY_NAME:-unknown}"; fi
[ "$(uname -m)" = "x86_64" ] && ok "x86_64" || bad "非 x86_64，官方只支持 x86-64"

echo "== 2. GPU / 驱动 =="
if ! command -v nvidia-smi >/dev/null 2>&1; then
  bad "找不到 nvidia-smi（驱动没装，或在 WSL 里没透传）"
else
  nvidia-smi --query-gpu=name,memory.total,driver_version,power.limit --format=csv,noheader
  DRV=$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -1 | cut -d. -f1)
  CUDAVER=$(nvidia-smi | sed -n 's/.*CUDA Version: \([0-9.]*\).*/\1/p' | head -1)
  [ "${DRV:-0}" -ge 570 ] && ok "驱动 $DRV（>=570，支持 Blackwell）" || warn "驱动 $DRV 偏旧，5090 建议 >=570（推荐 580+）"
  MAJ=${CUDAVER%%.*}; MIN=${CUDAVER#*.}; MIN=${MIN%%.*}
  if [ "${MAJ:-0}" -gt 12 ] || { [ "${MAJ:-0}" -eq 12 ] && [ "${MIN:-0}" -ge 8 ]; }; then
    ok "CUDA Runtime $CUDAVER（>=12.8）"
  else
    bad "CUDA $CUDAVER < 12.8，5090 (sm_120) 跑不了"
  fi
fi

echo "== 3. 内存 =="
MEMG=$(free -g | awk '/^Mem:/{print $2}')
[ "${MEMG:-0}" -ge 30 ] && ok "内存 ${MEMG}GB" || warn "内存 ${MEMG}GB，建议 >=32GB（官方单分片加载路径会把 6.7GB 权重读进内存）"

echo "== 4. 磁盘 =="
AVAIL=$(df -BG . | awk 'NR==2{gsub("G","",$4);print $4}')
[ "${AVAIL:-0}" -ge 60 ] && ok "当前目录可用 ${AVAIL}GB" || bad "可用仅 ${AVAIL}GB，至少需要 60GB"

echo "== 5. 基础工具 =="
command -v uv >/dev/null 2>&1 && ok "uv $(uv --version 2>/dev/null | awk '{print $2}')" || warn "uv 未装: curl -LsSf https://astral.sh/uv/install.sh | sh && source \$HOME/.local/bin/env"
command -v git >/dev/null 2>&1 && ok "git" || warn "git 未装"
command -v python3 >/dev/null 2>&1 && echo "  系统 python3: $(python3 --version 2>&1)" || warn "python3 未装"

echo "== 6. 已建环境的 torch / sm_120 复核 =="
for V in .venv-svg-hf .venv-svg-vllm; do
  if [ -x "$V/bin/python" ]; then
    echo "  --- $V ---"
    "$V/bin/python" - <<'PY'
import sys
try:
    import torch
except Exception as e:
    print("  [FAIL] import torch 失败:", e); sys.exit()
print(f"  torch {torch.__version__} | cuda {torch.version.cuda} | available {torch.cuda.is_available()}")
if torch.cuda.is_available():
    cap = torch.cuda.get_device_capability()
    print(f"  device capability sm_{cap[0]}{cap[1]}  ({torch.cuda.get_device_name(0)})")
    if cap[0] < 12:
        print("  [FAIL] 没识别到 Blackwell，多半装到了旧 CUDA 轮子")
    try:
        x = torch.randn(512, 512, device="cuda", dtype=torch.bfloat16)
        y = x @ x
        torch.cuda.synchronize()
        print(f"  [OK] BF16 matmul 可执行 (sum={y.sum().item():.3f})")
    except Exception as e:
        print("  [FAIL] BF16 算子在 GPU 上跑不了:", e)
        print("         => 典型 sm_120 + 旧 CUDA 轮子，重装 cu128 版 torch")
PY
  fi
done
[ -x .venv-svg-hf/bin/python ] || [ -x .venv-svg-vllm/bin/python ] || echo "  （还没建环境，跳过）"

echo
echo "体检完成。FAIL 项必须先解决，WARN 项按需处理。"
