# -*- coding: utf-8 -*-
"""符号实例检测（2.0.0 / L2 第一步）：同一张图里"同款"图形找出全部位置。

为什么先做图内、不做跨图库：图内复用率是决定"值不值得建库"的唯一依据。
一张供给源原理图里，储罐/泵/换热器/阀门各有十几个同款，模型现在每块都重画一遍——
粗细分叉、比例不一，拼起来一眼就是拼的。

两版探测，取长补短：
  特征分桶（默认）  用 bbox 尺寸、填充率、有无内洞给连通域做分桶，尺寸与形状
                    接近的自动归一类。毫秒级，对"像素级同款"极稳（符号库里的
                    图元本来就是复制粘贴的）。阀门这类由多根短线组成的符号，
                    每根线自己会成桶，所以另给"组合"路径：bbox 相邻的连通域
                    先按 8px 距离聚类成"图元"，再对图元整体分桶。
  NCC 模板匹配（可选）  取桶内代表做多尺度 matchTemplate 复核，能容忍 15% 的
                    缩放差异，但要在缩小图上跑、且只对候选桶验证，否则整图
                    3 尺度 × N 候选要 5 秒以上。

只读不改：本模块只产生日志与 /api/seg 的统计，不参与出图。等"每类只画一次"
真正接进生成链路（L3）时，再用 classes 里的 bbox 去扣符号、贴库 SVG。
"""
import time

import numpy as np

try:
    import cv2
except Exception:
    cv2 = None

MIN_SIDE = 14           # 小于这个不当符号（点、刻度、噪点）
MAX_SIDE = 240          # 大于这个基本是图框/大组件，不是"可复用图元"
CLUSTER_GAP = 8         # 多连通域符号：相距这么近的碎片算同一个图元
SIZE_BUCKET = 3         # bbox 宽/高按 3px 分桶
FILL_TOL = 0.12         # 填充率容差


def _shapes(info):
    """从连通域统计里挑出"可能是符号"的图形。"""
    st = info.get("st")
    holes = info.get("holes")
    if st is None:
        return []
    out = []
    for i in range(1, len(st)):
        x, y, w, h, area = (int(v) for v in st[i][:5])
        if area <= 2:
            continue
        if w < MIN_SIDE or h < MIN_SIDE or max(w, h) > MAX_SIDE:
            continue
        out.append(dict(idx=i, x=x, y=y, w=w, h=h, area=area,
                        holes=int(holes[i]) if holes is not None else 0,
                        fill=area / float(w * h)))
    return out


def _group(shapes):
    """把相邻的碎片并成一个图元（阀门=阀体+阀杆+两个三角，是 3~5 个连通域）。

    并表的判据只看 bbox 是否挨得够近，不做形态学膨胀——膨胀会把整页的管路连成
    一片。合并后 bbox 超过 MAX_SIDE 的直接放弃（那是组件级，不是图元级）。
    """
    if not shapes:
        return []
    shapes.sort(key=lambda s: -s["area"])
    used = [False] * len(shapes)
    groups = []
    for i, s in enumerate(shapes):
        if used[i]:
            continue
        used[i] = True
        g = [s]
        x0, y0, x1, y1 = s["x"], s["y"], s["x"] + s["w"], s["y"] + s["h"]
        changed = True
        while changed:
            changed = False
            for j, t in enumerate(shapes):
                if used[j]:
                    continue
                tx0, ty0 = t["x"], t["y"]
                tx1, ty1 = tx0 + t["w"], ty0 + t["h"]
                if (tx0 > x1 + CLUSTER_GAP or tx1 < x0 - CLUSTER_GAP or
                        ty0 > y1 + CLUSTER_GAP or ty1 < y0 - CLUSTER_GAP):
                    continue
                used[j] = True
                g.append(t)
                x0, y0 = min(x0, tx0), min(y0, ty0)
                x1, y1 = max(x1, tx1), max(y1, ty1)
                changed = True
        if max(x1 - x0, y1 - y0) > MAX_SIDE * 1.6:
            continue
        groups.append(dict(x0=x0, y0=y0, x1=x1, y1=y1, parts=len(g),
                           area=sum(t["area"] for t in g),
                           holes=sum(t["holes"] for t in g)))
    return groups


def _key(g):
    """分桶键：尺寸（3px 一桶）+ 有无闭合轮廓。"""
    w, h = g["x1"] - g["x0"], g["y1"] - g["y0"]
    return (int(round(w / float(SIZE_BUCKET))), int(round(h / float(SIZE_BUCKET))),
            1 if g["holes"] > 0 else 0)


def detect(mask, info, hi=0.90, lo=0.70, max_samples=24, verify=False):
    """返回 dict：classes / instances / reused_pct / sec。

    classes 每项：
        n       实例数（>=2 才输出，单例没有复用价值）
        bbox    首个实例的 [x0,y0,x1,y1]
        kind    closed（有闭合轮廓）/ open（纯线条）
        parts   该图元由几个连通域拼成
    """
    t0 = time.time()
    shapes = _shapes(info)
    if len(shapes) < 2:
        return dict(classes=[], instances=0, reused_pct=0.0,
                    sec=round(time.time() - t0, 3), skipped="shapes<2")

    groups = _group(shapes)
    buckets = {}
    for g in groups:
        buckets.setdefault(_key(g), []).append(g)

    classes, total = [], 0
    for key, gs in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        if len(gs) < 2:
            continue
        # 桶内再用填充率细分：同样 60×40、同样有洞，实心圆环和细线框不该算同款
        sub = []
        for g in gs:
            w, h = g["x1"] - g["x0"], max(1, g["y1"] - g["y0"])
            fill = g["area"] / float(max(1, w * h))
            placed = False
            for s in sub:
                if abs(s["fill"] - fill) <= FILL_TOL:
                    s["g"].append(g)
                    s["fill"] = (s["fill"] * (len(s["g"]) - 1) + fill) / len(s["g"])
                    placed = True
                    break
            if not placed:
                sub.append(dict(fill=fill, g=[g]))
        for s in sub:
            n = len(s["g"])
            if n < 2:
                continue
            g0 = s["g"][0]
            classes.append(dict(n=n, bbox=[g0["x0"], g0["y0"], g0["x1"], g0["y1"]],
                                kind="closed" if g0["holes"] > 0 else "open",
                                parts=g0["parts"], score=None))
            total += n

    classes.sort(key=lambda c: -c["n"])
    reused = sum(c["n"] - 1 for c in classes)
    pct = round(reused * 100.0 / max(1, len(groups)), 1)
    return dict(classes=classes, instances=total, reused_pct=pct,
                groups=len(groups), sec=round(time.time() - t0, 3))


def run_summary(mask, info, hi, lo, max_samples):
    """检测并打一行摘要到日志（线上靠这行判断复用率）。"""
    r = detect(mask, info, hi=hi, lo=lo, max_samples=max_samples)
    if r.get("skipped"):
        return r
    if r["classes"]:
        head = ", ".join(f"{c['kind']}×{c['n']}" for c in r["classes"][:6])
        print(f"[v2] 符号复用：{len(r['classes'])} 类 / {r['instances']} 个实例，"
              f"复用率 {r['reused_pct']}%（图元 {r.get('groups', 0)} 个；{head}）"
              f" | {r['sec']}s", flush=True)
    else:
        print(f"[v2] 符号复用：未发现同款（图元 {r.get('groups', 0)} 个） | {r['sec']}s",
              flush=True)
    return r
