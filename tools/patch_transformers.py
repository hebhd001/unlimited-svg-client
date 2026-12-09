#!/usr/bin/env python3
"""修复 transformers 4.46.x 对「无 __metadata__ 的 safetensors」的崩溃

问题：
    transformers/modeling_utils.py 的 load_state_dict():
        metadata = f.metadata()          # baidu/Unlimited-SVG 这里是 None
        if metadata.get("format") ...    # AttributeError: 'NoneType' has no attribute 'get'

影响：官方权重是单分片且没写 __metadata__，任何走 from_pretrained 的正常
加载都会直接崩。百度官方脚本靠「整表 load_file 进 CPU 内存」绕开，代价是
6.2GB 权重翻倍占用，15GB 内存机器 swap 抖动卡死（实测卡 20 分钟、GPU 0%）。

修法：metadata 为 None 时按标准 pt 格式处理（语义正确——没有 metadata 的
safetensors 就是裸 tensor 存档），检查照常进行。幂等，可重复执行。

用法: python3 patch_transformers.py /path/to/venv/lib/python3.11/site-packages/transformers/modeling_utils.py
"""

import pathlib
import re
import shutil
import sys

MARK = "patched: 无 __metadata__"

PAT = re.compile(
    r"^([ \t]*)if metadata\.get\(\"format\"\) not in \[\"pt\", \"tf\", \"flax\", \"mlx\"\]:",
    re.MULTILINE,
)


def main():
    if len(sys.argv) < 2:
        sys.exit("用法: python3 patch_transformers.py <modeling_utils.py>")
    p = pathlib.Path(sys.argv[1])
    if not p.is_file():
        sys.exit(f"文件不存在: {p}")

    txt = p.read_text(encoding="utf-8")
    if MARK in txt:
        print("[skip] 已打过补丁")
        return 0

    m = PAT.search(txt)
    if not m:
        print("[FAIL] 未匹配到目标行，transformers 版本可能不同，请手工检查")
        return 2

    ind = m.group(1)
    repl = (f'{ind}metadata = metadata or {{"format": "pt"}}  # {MARK}\n'
            f'{ind}if metadata.get("format") not in ["pt", "tf", "flax", "mlx"]:')

    bak = p.with_suffix(".py.bak")
    if not bak.exists():
        shutil.copy2(p, bak)
        print(f"[info] 已备份: {bak}")

    txt = txt[:m.start()] + repl + txt[m.end():]
    p.write_text(txt, encoding="utf-8")
    print(f"[ok] 补丁完成: {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
