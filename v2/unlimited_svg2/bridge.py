# -*- coding: utf-8 -*-
"""把 2.0.0 的切点接进 1.0.0 的推理链路（运行时替换，不改 1.0.0 任何源码）。

为什么用替换而不是 fork 一份 pipeline：
  1.0.0 的 pipeline 有 500 行，其中 80% 是护栏——看门狗、四类退化判据、撞上限降级、
  取消、历史落盘。这些是拿线上事故换来的，fork 一份等于把 500 行的坑重踩一遍。
  2.0.0 真正要改的只有一句：`xs, ys = quiet_cuts(im, cols, rows, cell_up)`。

python 的 `from .tiling import quiet_cuts` 在 import 时把函数绑进了 pipeline 的
模块命名空间，所以改 tiling.quiet_cuts 没用，必须改 pipeline.quiet_cuts。
只改这一个模块级名字，作用域就是这个进程（9030 独立进程），不影响 9040。

回滚：SEG=0 启动即完全不替换，等价于 1.0.0。
"""
import unlimited_svg.pipeline as P

from . import config
from .seg import quiet_cuts_v2

_installed = False


def install():
    """在 server 启动时调一次。幂等。"""
    global _installed
    if _installed:
        return True
    if not config.SEG_ON:
        print("[v2] SEG=0，切点保持 1.0.0 行为", flush=True)
        return False
    P.quiet_cuts = quiet_cuts_v2
    _installed = True
    print(f"[v2] 内容感知切点已接管（窗口 ±{config.SEG_WIN:.0%}）", flush=True)
    return True


def status():
    return {
        "seg": bool(_installed),
        "seg_win": config.SEG_WIN,
        "sym": config.SYM_ON,
        "shunt": config.SHUNT_ON,
    }
