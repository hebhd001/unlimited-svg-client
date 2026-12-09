#!/usr/bin/env python3
"""递归下载 Linux/py3.11 完整依赖树的 wheel

痛点：pip 的 --platform 只影响 wheel 兼容标签匹配，**marker 仍按本机平台评估**。
本机是 Windows，于是 `triton-windows; sys_platform=="win32"`（来自 humming-kernels）
会去找 Windows 包，却按 linux 标签搜，必然失败；反过来
`cuda-toolkit; platform_system=="Linux"` 这类又会被整棵跳过。

本脚本：
  1. 把 marker 求值环境强制成 linux/x86_64/py3.11
  2. 逐个下载 wheel（--no-deps，按 linux 标签）
  3. 直接读 wheel 里的 METADATA 解析 Requires-Dist（含 extras）
  4. 广度优先展开，直到依赖闭合

用法:
    python tools/dl_deps.py -d _stage/vllm_wheels "vllm==0.33.0" "torch==2.14.0" ...
"""

import argparse
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from packaging.markers import default_environment
from packaging.requirements import Requirement

INDEX = "https://mirrors.ustc.edu.cn/pypi/simple"
# 个别包在单个镜像上会 403（镜像回源失败），按顺序回退
INDEXES = [
    "https://mirrors.ustc.edu.cn/pypi/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://repo.huaweicloud.com/repository/pypi/simple",
    "https://pypi.org/simple",
]

ENV = default_environment()
ENV.update({
    "sys_platform": "linux",
    "platform_system": "Linux",
    "platform_machine": "x86_64",
    "os_name": "posix",
    "platform_release": "5.15.0",
    "platform_version": "#1 SMP",
    "python_version": "3.11",
    "python_full_version": "3.11.6",
    "implementation_name": "cpython",
    "implementation_version": "3.11.6",
    "platform_python_implementation": "CPython",
})


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


# pip 的 --platform 是**字面匹配**，不做向上兼容推导：只写 2_28 就会漏掉
# 标了 2_18/2_27/2_31 的包（典型：nvidia-nccl-cu13、nvidia-cudnn-cu13、llguidance）。
# 服务器 glibc 2.38，2_17~2_40 全部可用，故全量列出。
PLATFORMS = ["manylinux2014_x86_64", "linux_x86_64"] + [
    f"manylinux_2_{m}_x86_64" for m in range(17, 41)
]


def pip_download(spec: str, dest: Path, indexes=None) -> tuple[bool, str]:
    last = ""
    for idx in (indexes or INDEXES):
        cmd = [sys.executable, "-m", "pip", "download", "--no-deps", "--only-binary=:all:"]
        for p in PLATFORMS:
            cmd += ["--platform", p]
        cmd += [
            "--python-version", "3.11", "--implementation", "cp",
            "--abi", "cp311", "--abi", "abi3", "--abi", "none",
            "-i", idx, "-d", str(dest), spec,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        log = (r.stdout or "") + (r.stderr or "")
        if r.returncode == 0:
            return True, log
        last = log
        if "403" not in log and "404" not in log and "No matching distribution" not in log:
            break
    return False, last


def wheel_for(dest: Path, name: str) -> Path | None:
    """在目录里找该包名的 wheel（可能有多个版本，取文件名排序最后一个）。"""
    n = norm(name)
    hits = []
    for p in dest.glob("*.whl"):
        parts = p.name.split("-")
        if not parts:
            continue
        if norm(parts[0]) == n:
            hits.append(p)
    return sorted(hits)[-1] if hits else None


def requires_of(whl: Path) -> list[str]:
    with zipfile.ZipFile(whl) as z:
        metas = [n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
        if not metas:
            return []
        text = z.read(metas[0]).decode("utf-8", "replace")
    out = []
    for line in text.splitlines():
        if line.startswith("Requires-Dist:"):
            out.append(line.split(":", 1)[1].strip())
    return out


def applies(raw: str) -> bool:
    """按 linux 环境判断这条依赖是否需要（含 extras 展开）。"""
    if ";" not in raw:
        return True
    body, marker = raw.split(";", 1)
    marker = marker.strip()
    if not marker:
        return True
    try:
        req = Requirement(raw)
    except Exception:
        return True
    extras = req.extras or {""}
    for ex in extras:
        env = dict(ENV)
        env["extra"] = ex
        try:
            if req.marker.evaluate(env):
                return True
        except Exception:
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tops", nargs="+", help="顶层包，如 vllm==0.33.0")
    ap.add_argument("-d", "--dest", default="_stage/vllm_wheels")
    ap.add_argument("--rounds", type=int, default=40)
    args = ap.parse_args()

    dest = Path(args.dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)

    queue = [(t, 0) for t in args.tops]
    done: dict[str, str] = {}
    failed: list[str] = []

    for _ in range(args.rounds):
        if not queue:
            break
        nxt: list[tuple[str, int]] = []
        for spec, depth in queue:
            try:
                req = Requirement(spec)
            except Exception:
                failed.append(f"{spec} (解析失败)")
                continue
            name = norm(req.name)
            if name in done:
                continue

            whl = wheel_for(dest, req.name)
            if whl is None:
                ok, log = pip_download(spec, dest)
                whl = wheel_for(dest, req.name)
                if not ok or whl is None:
                    tail = [l for l in log.splitlines() if l.strip()][-2:]
                    failed.append(f"{spec} :: {' | '.join(tail)[:160]}")
                    done[name] = "FAILED"
                    continue

            done[name] = whl.name
            print(f"[{len(done):3d}] {whl.name}", flush=True)

            for raw in requires_of(whl):
                if not applies(raw):
                    continue
                dep = raw.split(";")[0].strip()
                try:
                    dreq = Requirement(dep)
                except Exception:
                    continue
                if norm(dreq.name) in done:
                    continue
                dspec = dreq.name
                if dreq.specifier:
                    dspec += str(dreq.specifier)
                nxt.append((dspec, depth + 1))
        queue = nxt

    print(f"\n完成 {len([v for v in done.values() if v != 'FAILED'])} 个，失败 {len(failed)} 个")
    for f in failed:
        print("  FAIL", f)
    total = sum(p.stat().st_size for p in dest.glob("*.whl"))
    print(f"体积 {total / 1024 ** 3:.2f} GB，文件 {len(list(dest.glob('*.whl')))} 个")


if __name__ == "__main__":
    main()
