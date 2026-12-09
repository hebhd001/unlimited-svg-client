"""彩色分层描摹：量化颜色 → 每层单独描轮廓 → 按亮度从浅到深叠放。

比单色描摹多两件事：
  1. 保留原图配色（蓝色标签框、白字、黑线都在各自层里）；
  2. 先 3× 上采样再二值化，小字（10px 级）的轮廓不会被压成糊块。

用法：
    venv/bin/python tools/trace_color.py in.jpg out.svg [k] [eps] [scale]
"""
import sys

import cv2
import numpy as np


def trace_color(path, out, k=6, eps=0.35, scale=3, max_px=6_000_000):
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    h, w = img.shape[:2]
    if h * w > max_px:                       # 巨图先缩小，否则上采样会吃满内存
        f = (max_px / (h * w)) ** 0.5
        img = cv2.resize(img, (int(w * f), int(h * f)), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]
    W, H = w, h                              # 输出坐标系仍用原尺寸

    up = cv2.resize(img, (w * scale, h * scale), interpolation=cv2.INTER_CUBIC)
    up = cv2.bilateralFilter(up, 7, 35, 35)  # 上采样会把 JPEG 噪点放大，先压一下

    # 量化成 k 个颜色
    Z = up.reshape(-1, 3).astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centers = cv2.kmeans(Z, k, None, crit, 4, cv2.KMEANS_PP_CENTERS)
    centers = centers.astype(np.uint8)
    labels = labels.reshape(up.shape[:2])

    # 亮的先画，暗的后画（墨线压在上面）
    order = np.argsort(-centers.astype(int).sum(axis=1))
    paths, colors = [], []
    for idx in order:
        mask = ((labels == idx).astype(np.uint8)) * 255
        b, g, r = int(centers[idx][0]), int(centers[idx][1]), int(centers[idx][2])
        if (b + g + r) / 3 > 245:            # 接近纯白的当背景，不描
            continue
        d = _layer(mask, eps * scale, scale)
        if d:
            paths.append(d)
            colors.append(f"#{r:02x}{g:02x}{b:02x}")

    if not paths:
        raise SystemExit("没有可描的层")
    body = "".join(f'<path d="{d}" fill="{c}"/>' for d, c in zip(paths, colors))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
           f'viewBox="0 0 {W} {H}"><rect width="{W}" height="{H}" fill="#fff"/>'
           f'<g fill-rule="evenodd">{body}</g></svg>')
    open(out, "w", encoding="utf-8").write(svg)
    print(f"{path} {W}x{H} k={k} 层={len(paths)} {len(svg)/1024:.1f}KB 色={colors}")
    return svg


def _layer(mask, eps, scale, min_area=6):
    cs, hier = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hier is None:
        return ""
    hier = hier[0]
    out = []
    for i, c in enumerate(cs):
        if hier[i][3] != -1 or cv2.contourArea(c) < min_area:
            continue
        out.append(_poly(c, eps, scale))
        j = hier[i][2]
        while j != -1:                       # 洞（白字、镂空）也要描，否则被填实
            if cv2.contourArea(cs[j]) >= min_area:
                out.append(_poly(cs[j], eps, scale))
            j = hier[j][0]
    return "".join(out)


def _poly(c, eps, scale):
    ap = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
    if len(ap) < 3:
        return ""
    pts = ap / float(scale)                  # 回到原图坐标系
    pts = np.round(pts, 1)
    head = f"M{pts[0][0]:g} {pts[0][1]:g}"
    return head + "".join(f" {x:g} {y:g}" for x, y in pts[1:]) + "Z"


if __name__ == "__main__":
    a = sys.argv
    trace_color(a[1], a[2],
                int(a[3]) if len(a) > 3 else 6,
                float(a[4]) if len(a) > 4 else 0.35,
                int(a[5]) if len(a) > 5 else 3)
