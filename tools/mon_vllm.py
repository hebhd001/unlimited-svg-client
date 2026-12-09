#!/usr/bin/env python
"""轮询 33010 上 vLLM 的启动进度：flashinfer 编译数 / 内存 / 就绪或失败。

用法: RS_PORT=33010 python tools/mon_vllm.py [最大轮数]
每 120 秒一轮，出现就绪或失败标记即退出。
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rssh  # noqa: E402

ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 120  # 120 轮 ≈ 4 小时
INTERVAL = int(os.environ.get("MON_INTERVAL", "120"))

CMD = (
    "echo O=$(find ~/.cache/flashinfer -name '*.o' 2>/dev/null | wc -l) "
    "SO=$(find ~/.cache/flashinfer -name 'fused_moe_120.so' 2>/dev/null | wc -l) "
    "J=$(pgrep -cf nvcc) "
    "P=$(pgrep -cf 'vllm serve'); "
    "free -m | awk '/Mem:/{print \"MEM=\"$3\"/\"$2} /Swap:/{print \"SWP=\"$3\"/\"$2}'; "
    "nvidia-smi --query-gpu=memory.used --format=csv,noheader 2>/dev/null || "
    "/usr/lib/wsl/lib/nvidia-smi --query-gpu=memory.used --format=csv,noheader; "
    "grep -cE 'Application startup complete|Ninja build failed|Engine core initialization failed' "
    "/opt/unlimited-svg-vllm/logs/vllm.log 2>/dev/null || echo 0; "
    "grep -E 'Application startup complete|Ninja build failed|Engine core initialization failed' "
    "/opt/unlimited-svg-vllm/logs/vllm.log 2>/dev/null | tail -2"
)


def main():
    client = None
    for i in range(1, ROUNDS + 1):
        try:
            if client is None:
                client = rssh.connect()
            code, out, _err = rssh.run(client, CMD, quiet=True)
        except Exception as e:                               # 连接断了就重建
            print(f"[{i}] 重连中: {e}", flush=True)
            client = None
            time.sleep(30)
            continue

        kv = dict(re.findall(r"(\b[A-Z]{1,3})=(\S+)", out))
        objs, so, nj, pv = kv.get("O", "?"), kv.get("SO", "?"), kv.get("J", "?"), kv.get("P", "?")
        mem, swp = kv.get("MEM", "?"), kv.get("SWP", "?")
        gpu = re.search(r"(\d+)\s*MiB", out)
        hits = kv.get("HITS", "")
        stamp = time.strftime("%H:%M:%S")
        print(f"[{i}] {stamp} 编译 {objs} 个 .o / so={so} / nvcc={nj} / vllm={pv} "
              f"内存 {mem}MB swap {swp}MB GPU {gpu.group(1) if gpu else '?'}MiB", flush=True)

        tail = out.strip().splitlines()[-2:]
        for line in tail:
            if re.search(r"startup complete|build failed|initialization failed", line):
                print("    >> " + line.strip()[:200], flush=True)

        if re.search(r"Application startup complete|Ninja build failed|Engine core initialization failed", out):
            print("=== 结束标记已出现，停止监控 ===", flush=True)
            break
        if pv == "0" and nj == "0" and i > 2:
            print("=== vllm 与 nvcc 都已退出，可能异常终止 ===", flush=True)
            break
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
