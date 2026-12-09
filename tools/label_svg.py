"""图形描摹 + 文字重排：交付版 SVG。

两条腿分开走路，这是唯一能同时保住"形状准"和"文字清"的做法：
  图形（墨线）-> vec.py 的轮廓 + 保角贝塞尔，形状贴原图；
  标签框      -> 识别外接框，重建成圆角矩形（JPEG 边缘是渐变，描不准）；
  框内文字    -> 不描（10px 字描出来必碎），用 <text> + textLength 贴合原框宽高重排。

用法（服务器）：
    V=/opt/unlimited-svg-vllm/venv/bin/python
    $V label_svg.py in.jpg out.svg --texts texts.json [--scale 4] [--eps 0.6]
texts.json 是按"从上到下（y 中心）"顺序的中文标签数组，如 ["扰流板","前缘缝翼",...]
"""
import argparse
import json
import sys

import cv2
import numpy as np

import vec

FONT = ("Source Han Sans SC, Noto Sans SC, PingFang SC, "
        "Microsoft YaHei, sans-serif")
PAD = 3.2          # 字与框边的留白（原图像素）


def detect_boxes(im, S=4):
    """返回原图坐标下的标签框列表，按 y 中心从上到下排序。"""
    _dark, blue, t = vec.layers(im, S, 3, 0)
    blue = vec.drop_specks(blue, 8)
    cs, _hier = cv2.findContours(blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for c in cs:
        x, y, w, h = cv2.boundingRect(c)
        if min(w, h) / S < 12:
            continue
        if cv2.contourArea(c) / float(w * h) < 0.85:
            continue
        boxes.append([x / S, y / S, w / S, h / S])
    boxes.sort(key=lambda b: b[1] + b[3] / 2.0)
    return boxes, t


def text_node(box, s):
    x, y, w, h = box
    n = max(1, len(s))
    # 字号同时受宽、高约束，取小的那个；再用 textLength 把宽度钉死到原框
    fs = min((w - 2 * PAD) / n, (h - 2 * PAD) / 0.86)
    fs = max(4.0, fs)
    cx, cy = x + w / 2.0, y + h / 2.0
    return (f'<text x="{vec._fmt(cx)}" y="{vec._fmt(cy)}" '
            f'font-family="{FONT}" font-size="{vec._fmt(fs)}" fill="#fff" '
            f'text-anchor="middle" dominant-baseline="central" '
            f'textLength="{vec._fmt(w - 2 * PAD)}" '
            f'lengthAdjust="spacingAndGlyphs">{s}</text>')


def build(src, dst, texts, scale=4, eps=0.6, deg=45, min_area=2.0):
    im = vec.load_rgb(src)
    H, W = im.shape[:2]
    S = scale
    boxes, t = detect_boxes(im, S)
    print(f"阈值 {t:.0f}，标签框 {len(boxes)} 个，文本 {len(texts)} 条")
    if len(texts) != len(boxes):
        print("！数量不一致，按位置顺序配对，缺的留空")

    dark_bw, _blue_bw, _t = vec.layers(im, S, 3, 0)
    min_a = max(3.0, min_area * S * S)
    dark_bw = vec.drop_specks(dark_bw, int(min_a))
    paths = vec.paths_of(dark_bw, eps, S, True, deg, min_a)

    g_shape = f'<g fill="#3b4a5a" fill-rule="evenodd">' + "".join(
        f'<path d="{d}"/>' for d in paths) + "</g>"

    g_box, g_txt = [], []
    for i, b in enumerate(boxes):
        x, y, w, h = b
        g_box.append(f'<path d="{vec.rect_path(x, y, w, h, min(7.0, 0.15 * min(w, h)))}"/>')
        if i < len(texts) and texts[i].strip():
            g_txt.append(text_node(b, texts[i].strip()))

    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
           f'viewBox="0 0 {W} {H}">'
           f'<rect width="{W}" height="{H}" fill="#fff"/>'
           f'{g_shape}'
           f'<g fill="#2c5b91">' + "".join(g_box) + "</g>"
           f'{"".join(g_txt)}'
           f'</svg>')
    with open(dst, "w", encoding="utf-8") as f:
        f.write(svg)
    print(f"{src} {W}x{H} -> 图形 {len(paths)} 路径、{len(g_box)} 框、"
          f"{len(g_txt)} 文字，{len(svg.encode('utf-8')) / 1024:.1f}KB")
    return svg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--texts", default="", help="标签文本 JSON，数组，按 y 从上到下")
    ap.add_argument("--scale", type=int, default=4)
    ap.add_argument("--eps", type=float, default=0.6)
    ap.add_argument("--deg", type=float, default=45)
    ap.add_argument("--dry", action="store_true", help="只打印检出的框，不生成")
    a = ap.parse_args()
    if a.dry:
        im = vec.load_rgb(a.src)
        boxes, t = detect_boxes(im, a.scale)
        print(f"阈值 {t:.0f}，共 {len(boxes)} 个框（按 y 中心排序）")
        for i, b in enumerate(boxes):
            print(f"  {i}: x={b[0]:.1f} y={b[1]:.1f} w={b[2]:.1f} h={b[3]:.1f} "
                  f"cx={b[0] + b[2] / 2:.0f} cy={b[1] + b[3] / 2:.0f}")
        return
    texts = json.load(open(a.texts, encoding="utf-8"))
    build(a.src, a.dst, texts, a.scale, a.eps, a.deg)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
