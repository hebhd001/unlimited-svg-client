#!/usr/bin/env python3
"""让服务器上的离线依赖解析收敛。

循环：服务器端 pip --dry-run（marker 按真实 py3.11 求值）
      → 解析出仍缺的包（含版本约束）
      → 本机从镜像下载 wheel（多镜像回退）
      → 上传
      → 再来一轮，直到 dry-run 通过。
"""

import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import dl_deps
import rssh

APP = "/opt/unlimited-svg-vllm"
WHEELS_LOCAL = Path("D:/00-WorkBuddy/baidu-svg/_stage/vllm_wheels")
WHEELS_REMOTE = f"{APP}/wheels"

SPECS = ("'vllm==0.33.0' 'torch==2.14.0' 'torchvision==0.29.0' "
         "'torchaudio==2.11.0' 'openai==3.60.0' 'pillow==13.0.0'")

DRYRUN = (f"cd {APP} && venv/bin/python -m pip install --dry-run --no-index "
          f"--only-binary=:all: --find-links=wheels {SPECS}")

PAT = re.compile(r"satisfies the requirement ([A-Za-z0-9_.\-]+)(\[[^\]]*\])?([^;\s]*)")


def wheel_files(name: str):
    base = name.replace("-", "_").lower()
    return sorted(p for p in WHEELS_LOCAL.glob("*.whl")
                  if p.name.lower().startswith(base + "-"))


def main():
    client = rssh.connect()
    try:
        for rnd in range(1, 21):
            out = rssh.run(client, DRYRUN + " 2>&1 | grep -E '^ERROR|Would install' | head -8",
                           quiet=True)[1]
            if "Would install" in out:
                print("解析通过：", out.strip().splitlines()[-1][:300])
                return 0

            raw = rssh.run(client, DRYRUN + " 2>&1 | grep '^ERROR' | head -4", quiet=True)[1]
            needs = []
            for line in raw.splitlines():
                m = PAT.search(line)
                if m:
                    needs.append((m.group(1), (m.group(3) or "").strip()))
            if not needs:
                print("无法识别缺失包：\n", raw[:1200])
                return 1
            print(f"--- 第 {rnd} 轮: " + ", ".join(n + v for n, v in dict.fromkeys(needs)))

            for name, ver in dict.fromkeys(needs):
                before = {p.name for p in wheel_files(name)}
                ok, log = dl_deps.pip_download(name + ver, WHEELS_LOCAL.resolve())
                after = wheel_files(name)
                if not ok and not after:
                    print(f"    {name}: 下载失败 {[l for l in log.splitlines() if 'ERROR' in l][:1]}")
                    return 1
                new = [p for p in after if p.name not in before] or after
                wheel = new[-1].name
                print(f"    {name}{ver}: {wheel}")

                remote_list = rssh.run(client, f"ls {WHEELS_REMOTE}", quiet=True)[1].split()
                if wheel not in remote_list:
                    rssh.put(client, str(WHEELS_LOCAL / wheel),
                             f"{WHEELS_REMOTE}/{wheel}", mkdir=False)
                    print(f"    {name}: 已上传")
                else:
                    print(f"    {name}: 服务器已有")
            time.sleep(1)
        print("超过最大轮次仍未收敛")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
