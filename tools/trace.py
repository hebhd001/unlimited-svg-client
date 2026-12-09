"""纯几何描摹（不经过模型）：二值化 + 轮廓 + 多边形简化 → SVG。

思路：线稿/图表这类图，"描"比"重绘"准确得多，而且不需要 GPU。
     文字也能被原样描出来（蓝色标签框是实心块，白字是它的洞）。

用法：
    venv/bin/python tools/trace.py in.jpg out.svg [eps]
"""
import sys

import cv2
import numpy as np


def trace(path, out, eps=0.8, max_px=4_000_000):
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    h, w = img.shape[:2]
    if h * w > max_px:                      # 太大的先缩，轮廓数量会爆炸
        k = (max_px / (h * w)) ** 0.5
        img = cv2.resize(img, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 5, 25, 25)
    # 前景 = 比背景暗的部分；自适应阈值能兼顾浅色区域
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # 去掉孤立噪点（面积 < 4 像素）
    n, lab, stats, _ = cv2.connectedComponentsWithStats(bw, 8)
    keep = np.zeros(n, np.uint8)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= 4:
            keep[i] = 1
    bw = keep[lab] * 255

    cs, hier = cv2.findContours(bw, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hier is None:
        raise SystemExit("没有找到轮廓")
    hier = hier[0]

    paths = []
    for i, c in enumerate(cs):
        if hier[i][3] != -1:                # 只从最外层开始，洞在下面挂
            continue
        if cv2.contourArea(c) < 3:
            continue
        d = _poly(c, eps)
        j = hier[i][2]                       # 第一个子轮廓（洞）
        while j != -1:
            if cv2.contourArea(cs[j]) >= 3:
                d += _poly(cs[j], eps)
            j = hier[j][0]
        paths.append(f'<path d="{d}"/>')

    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
           f'viewBox="0 0 {w} {h}"><rect width="{w}" height="{h}" fill="#fff"/>'
           f'<g fill="#111" fill-rule="evenodd">{"".join(paths)}</g></svg>')
    open(out, "w", encoding="utf-8").write(svg)
    print(f"{path} {w}x{h} 轮廓 {len(cs)} → 路径 {len(paths)}，{len(svg)/1024:.1f}KB")
    return svg


def _poly(c, eps):
    ap = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
    if len(ap) < 3:
        return ""
    head = f"M{ap[0][0]} {ap[0][1]}"
    body = "".join(f" {x} {y}" for x, y in ap[1:])
    return head + body + "Z"


if __name__ == "__main__":
    trace(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 0.8)
