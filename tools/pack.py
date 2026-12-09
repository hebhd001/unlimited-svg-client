#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打一个「能直接交给同事」的源码包（不含模型权重、不含虚拟环境）。

    python tools/pack.py            # -> dist/unlimited-svg-src-<日期>.zip

规则是**白名单**：只有下面 _FILES / _DIRS 里点名的东西进包，其余一律不带。
黑名单最容易漏（`_stage` 16 GB、`input` 169 MB、`venv` 9.5 GB 都是从"顺手
-r 一下"漏进去的）。包里附 `清单.txt`：逐文件 md5 + 字节数，同事解压后
可自行核对，出问题能立刻定位是文件没传全还是改错了。

模型权重与 venv 不进包是有意的：它们有 6.3 GB / 9.5 GB，且都能用脚本重建
（`download_model.sh` / `setup_vllm.sh`）。交付的是"造环境的图纸"，不是环境。
"""
import hashlib
import os
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")

# 单文件白名单（相对仓库根）
_FILES = [
    "README.md",
    "web_vllm.py",
    # 部署脚本：手册第 4 章按这些脚本写的，缺一个就复现不了
    "check_env.sh",
    "download_model.sh",
    "install_vllm.sh",
    "setup_vllm.sh",
    "relink_vllm.sh",
    "start_vllm.sh",
    "start_web_vllm.sh",
    # 运维工具
    "tools/rssh.py",
    "tools/push.py",
    "tools/render.py",
    "tools/check_globals.py",
    "tools/dl_model.py",
    # 文档
    "docs/CHANGELOG.md",
    "docs/Unlimited-SVG-部署与运行管理手册-v1.4.0.md",
]

# 整目录白名单（递归，自动跳过 __pycache__ / *.pyc）
_DIRS = [
    "unlimited_svg",      # 后端 13 个模块
    "service",            # systemd 单元 + 启动脚本
]

_SKIP_DIR = {"__pycache__", ".pytest_cache"}
_SKIP_EXT = {".pyc", ".pyo", ".log"}


def walk(rel_dir):
    base = os.path.join(ROOT, rel_dir)
    for cur, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIR)
        for f in sorted(files):
            if os.path.splitext(f)[1] in _SKIP_EXT:
                continue
            full = os.path.join(cur, f)
            yield os.path.relpath(full, ROOT).replace("\\", "/"), full


def main():
    items = []
    for rel in _FILES:
        full = os.path.join(ROOT, rel)
        if not os.path.exists(full):
            sys.exit(f"白名单里的文件不存在：{rel}")
        items.append((rel, full))
    for d in _DIRS:
        if not os.path.isdir(os.path.join(ROOT, d)):
            sys.exit(f"白名单里的目录不存在：{d}")
        items.extend(walk(d))

    os.makedirs(DIST, exist_ok=True)
    name = "unlimited-svg-src-%s.zip" % time.strftime("%Y%m%d")
    out = os.path.join(DIST, name)

    lines = []
    total = 0
    for rel, full in items:
        raw = open(full, "rb").read()
        total += len(raw)
        lines.append("%s  %8d  %s" % (hashlib.md5(raw).hexdigest(), len(raw), rel))

    manifest = (
        "Unlimited-SVG 源码交付包\r\n"
        "生成时间：%s\r\n"
        "文件数：%d    解压后字节数：%d\r\n"
        "\r\n"
        "不含：模型权重（download_model.sh 重建）、venv（setup_vllm.sh 重建）、\r\n"
        "      _stage/（实验产物）、input/（测试素材）、history/、logs/。\r\n"
        "部署步骤见 docs/ 手册第 4 章。\r\n"
        "\r\n"
        "md5                               字节    路径\r\n"
        "--------------------------------  -------  ------------------------------------\r\n"
        + "\r\n".join(lines) + "\r\n"
    ) % (time.strftime("%Y-%m-%d %H:%M:%S"), len(items), total)

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel, full in items:
            z.write(full, "unlimited-svg/" + rel)
        z.writestr("unlimited-svg/清单.txt", manifest.encode("utf-8"))

    size = os.path.getsize(out)
    print("输出 %s" % os.path.relpath(out, ROOT))
    print("  %d 个文件，解压后 %.1f KB，压缩后 %.1f KB（%.2f:1）"
          % (len(items), total / 1024, size / 1024, total / max(1, size)))
    for rel, full in items:
        print("   ", rel)


if __name__ == "__main__":
    main()
