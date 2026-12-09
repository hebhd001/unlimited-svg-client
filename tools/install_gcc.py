#!/usr/bin/env python3
"""在无外网的服务器上装 gcc：本机从华为云镜像拉 RPM，上传后用 rpm 装。

Triton 编译内核需要 C 编译器，而服务器与两个实例都没有 gcc。
循环：rpm -ivh → 解析 "Failed dependencies" → 补下缺失包 → 再装。
"""

import re
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import rssh

BASE = "https://mirrors.huaweicloud.com/openeuler/openEuler-24.03-LTS-SP4/OS/x86_64/Packages/"
LOCAL = Path("D:/00-WorkBuddy/baidu-svg/_stage/rpms")
REMOTE = "/opt/unlimited-svg-vllm/rpms"

WANT = [
    "binutils", "cpp", "gcc", "gcc-c++", "glibc-devel", "kernel-headers",
    "libstdc++-devel", "libxcrypt-devel", "gmp", "mpfr", "libmpc", "libgomp",
    "zlib-devel",
]


def fetch_index():
    req = urllib.request.Request(BASE, headers={"User-Agent": "curl/8"})
    html = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")
    names = re.findall(r">([A-Za-z0-9_.+\-]+\.rpm)<", html)
    return sorted(set(names))


def pick(index, pkg):
    """在索引里挑该包名最新（版本号最大）的 x86_64 rpm。"""
    pat = re.compile(rf"^{re.escape(pkg)}-([0-9][^-]*)-")
    cands = [n for n in index if pat.match(n) and n.endswith("x86_64.rpm")]
    if not cands:
        cands = [n for n in index if n.startswith(pkg + "-") and n.endswith(".rpm")
                 and "x86_64" in n]
    return cands[-1] if cands else None


def download(index, pkg, got):
    fn = pick(index, pkg)
    if not fn or fn in got:
        return None
    dst = LOCAL / fn
    if not dst.exists():
        url = BASE + fn
        print(f"    下载 {fn}")
        with urllib.request.urlopen(url, timeout=120) as r, open(dst, "wb") as f:
            f.write(r.read())
    got.add(fn)
    return fn


def main():
    LOCAL.mkdir(parents=True, exist_ok=True)
    print("拉取 SP4 索引…")
    index = fetch_index()
    print(f"  索引 {len(index)} 个 rpm")

    got = set()
    for pkg in WANT:
        download(index, pkg, got)
    print(f"首批 {len(got)} 个包")

    client = rssh.connect()
    try:
        rssh.run(client, f"mkdir -p {REMOTE}", quiet=True)
        for fn in sorted(got):
            rssh.put(client, str(LOCAL / fn), f"{REMOTE}/{fn}", mkdir=False)

        for rnd in range(1, 9):
            code, out, err = rssh.run(
                client,
                f"echo 123456 | sudo -S -p '' rpm -ivh --replacepkgs --test {REMOTE}/*.rpm 2>&1 | "
                f"grep -E 'Failed dependencies|is needed by|^\\s+[a-zA-Z]' | head -40",
                quiet=True, timeout=600)
            # 缺失项形如： libmpc.so.3()(64bit) is needed by gcc-...
            #            gmp >= 6.0 is needed by mpfr-...
            missing = set()
            for line in (out + err).splitlines():
                line = line.strip()
                m = re.match(r"^([A-Za-z][A-Za-z0-9_.+\-]*)\s*(>=|<=|=|>|<)?.*is needed by", line)
                if m:
                    missing.add(m.group(1))
            # 本地已下的这些文件对应的包名（避免重复）
            have_pkgs = {re.match(r"^([A-Za-z0-9_.+\-]+?)-\d", fn).group(1) for fn in got
                         if re.match(r"^([A-Za-z0-9_.+\-]+?)-\d", fn)}

            todo = []
            for name in sorted(missing):
                base = name.split(".")[0]          # libmpc.so.3 → libmpc
                base = re.sub(r"\(.*\)$", "", base)
                if base in have_pkgs or name in have_pkgs:
                    continue
                todo.append(base)

            if not todo:
                print("依赖已满足，正式安装…")
                code, out, err = rssh.run(
                    client,
                    f"echo 123456 | sudo -S -p '' rpm -ivh --replacepkgs {REMOTE}/*.rpm 2>&1 | tail -25",
                    quiet=True, timeout=900)
                print(out[-2500:] or err[-1500:])
                chk = rssh.run(client, "gcc --version 2>&1 | head -2; g++ --version 2>&1 | head -1",
                               quiet=True)[1]
                print(chk)
                return 0 if "gcc (GCC)" in chk else 1

            print(f"--- 第 {rnd} 轮，补 {todo}")
            for base in todo:
                fn = download(index, base, got)
                if not fn:
                    print(f"    {base}: 索引里找不到")
                    continue
                rssh.put(client, str(LOCAL / fn), f"{REMOTE}/{fn}", mkdir=False)
        print("轮次用尽")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
