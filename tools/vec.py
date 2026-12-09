"""线条精确复刻：位图 -> 贝塞尔矢量（完全不经过模型）。

和"让模型重绘"是两条路：
  重绘 = 模型理解内容后重新画，形状会走样；
  复刻 = 直接描原图的墨迹边界，形状贴着原图走，只有平滑与简化。

做法（potrace 同路数）：
  1. 灰度 -> S 倍上采样 -> 中值轻去噪 -> Otsu 反相二值化
  2. 连通域面积过滤掉 JPEG 噪点
  3. findContours(RETR_CCOMP) 取外轮廓 + 洞
  4. approxPolyDP 简化 -> 转角判定角点 -> 角点之间用 Catmull-Rom 转三次贝塞尔
  5. evenodd 填充，洞自动挖空；按原图蓝/墨两色分层
坐标严格是原图像素，viewBox 就是 W H，不做 1024 归一化。

用法（服务器 venv）：
    V=/opt/unlimited-svg-vllm/venv/bin/python
    $V tools/vec.py input/test2.jpg out.svg [--scale 2] [--eps 0.6]
"""
import argparse
import sys

import cv2
import numpy as np

DARK = "#3b4a5a"      # 墨线
BLUE = "#2c5b91"      # 标签框蓝


def load_rgb(path):
    """读图，RGBA 合成到白底。"""
    raw = np.fromfile(path, dtype=np.uint8)
    im = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
    if im is None:
        raise SystemExit(f"读不了：{path}")
    if im.ndim == 2:
        return cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    if im.shape[2] == 4:
        b, g, r, a = cv2.split(im)
        af = (a.astype(np.float32) / 255.0)[..., None]
        fg = cv2.merge([b, g, r]).astype(np.float32)
        im = fg * af + 255.0 * (1.0 - af)
        return im.astype(np.uint8)
    return im[:, :, :3]


def layers(im, scale, med, otsu_bias, blue_lo=32, blue_b=70):
    """按颜色分成两层：蓝（标签框）与墨（线条/黑字），返回上采样坐标的二值图。

    关键点：标签框和引线是连在一起的，按连通域判色会整片判错；
    直接按像素的 B-R 蓝度分层，白色文字天然成为蓝框的洞。
    """
    gray0 = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    b = im[:, :, 0].astype(np.int16) - im[:, :, 2].astype(np.int16)
    # 字是纯白（V 很高），框是中等亮度蓝。用亮度卡一道，白字才不会被蓝"咬"细。
    blue = np.where((b >= blue_lo) & (im[:, :, 0] >= blue_b) & (gray0 < 236),
                    255, 0).astype(np.uint8)

    if scale != 1:
        gray = cv2.resize(gray0, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        blue = cv2.resize(blue, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
        blue = np.where(blue >= 100, 255, 0).astype(np.uint8)
    else:
        gray = gray0
    if med >= 3:
        k = med if med % 2 else med + 1
        gray = cv2.medianBlur(gray, k)
    # 框边被 JPEG 抗锯齿咬出细缝，闭运算补回；不做模糊，模糊会吃掉笔画
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))

    t, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    t = float(np.clip(t + otsu_bias, 0, 255))
    dark = np.where((gray < t) & (blue == 0), 255, 0).astype(np.uint8)
    return dark, blue, t


def drop_specks(bw, min_px):
    """去掉面积过小的连通域（噪点），但保留被噪点包围的实心块。"""
    n, lab, stats, _ = cv2.connectedComponentsWithStats(bw, 8)
    if n <= 1:
        return bw
    keep = np.zeros(n, np.uint8)
    keep[1:] = (stats[1:, cv2.CC_STAT_AREA] >= min_px)
    if not keep.any():
        return bw
    return (keep[lab] * 255).astype(np.uint8)


def _norm(v):
    n = float(np.hypot(v[0], v[1]))
    return v / n if n > 1e-9 else np.array([0.0, 0.0])


def simplify(pts, eps):
    """闭合轮廓的多边形简化，返回 Nx2。"""
    ap = cv2.approxPolyDP(pts.reshape(-1, 1, 2), eps, True).reshape(-1, 2)
    return ap.astype(np.float64)


def corners(V, deg):
    """顶点转角超过 deg 度的记为角点（转角=相邻两段方向的夹角）。"""
    m = len(V)
    if m < 3:
        return np.ones(m, bool)
    flag = np.zeros(m, bool)
    th = np.radians(deg)
    for i in range(m):
        a = _norm(V[i] - V[i - 1])
        b = _norm(V[(i + 1) % m] - V[i])
        if not a.any() or not b.any():
            flag[i] = True
            continue
        cosang = float(np.clip(a @ b, -1.0, 1.0))
        if np.arccos(cosang) > th:
            flag[i] = True
    if not flag.any():
        flag[0] = True
    return flag


def _fmt(v, nd=1):
    s = f"{v:.{nd}f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def path_of(V, smooth, deg=45, nd=1):
    """顶点序列 -> path d。角点之间走三次贝塞尔，角点处走直线。"""
    m = len(V)
    if m < 3:
        return ""
    if not smooth:
        head = f"M{_fmt(V[0][0], nd)} {_fmt(V[0][1], nd)}"
        return head + "".join(f"L{_fmt(x, nd)} {_fmt(y, nd)}" for x, y in V[1:]) + "Z"

    flag = corners(V, deg)
    cp = [bool(f) for f in flag]
    out = [f"M{_fmt(V[0][0], nd)} {_fmt(V[0][1], nd)}"]
    for i in range(m):
        j = (i + 1) % m
        a, b = V[i], V[j]
        if cp[i] or cp[j] or i == 0 and j == m - 1:
            out.append(f"L{_fmt(b[0], nd)} {_fmt(b[1], nd)}")
            continue
        p0 = V[(i - 1) % m]
        p3 = V[(j + 1) % m]
        # 邻居是角点则退化，切线由角点自身决定（自然收束）
        if cp[(i - 1) % m]:
            p0 = a
        if cp[(j + 1) % m]:
            p3 = b
        c1 = a + (b - p0) / 6.0
        c2 = b - (p3 - a) / 6.0
        out.append(
            f"C{_fmt(c1[0], nd)} {_fmt(c1[1], nd)} "
            f"{_fmt(c2[0], nd)} {_fmt(c2[1], nd)} "
            f"{_fmt(b[0], nd)} {_fmt(b[1], nd)}"
        )
    out.append("Z")
    return "".join(out)


def cc_blue(im, c, S):
    """保留接口：整片判色已不用（标签框与引线连通会判错）。"""
    return False


def rect_path(x, y, w, h, r, nd=1):
    f = lambda v: _fmt(v, nd)
    r = max(0.0, min(r, min(w, h) / 2.0))
    return (f"M{f(x + r)} {f(y)}H{f(x + w - r)}"
            f"A{f(r)} {f(r)} 0 0 1 {f(x + w)} {f(y + r)}"
            f"V{f(y + h - r)}"
            f"A{f(r)} {f(r)} 0 0 1 {f(x + w - r)} {f(y + h)}"
            f"H{f(x + r)}"
            f"A{f(r)} {f(r)} 0 0 1 {f(x)} {f(y + h - r)}"
            f"V{f(y + r)}"
            f"A{f(r)} {f(r)} 0 0 1 {f(x + r)} {f(y)}Z")


def paths_of(bw, eps, S, smooth, deg, min_a, rounded=False):
    """二值图 -> path d 列表（每条外轮廓连同它的洞合成一条 path）。

    rounded=True：外轮廓接近矩形时直接重建圆角矩形。标签框这类硬边元素
    在 JPEG 里边缘是蓝→白渐变，二值化的边界会内缩成锯齿缺口，几何重建更准。
    """
    cs, hier = cv2.findContours(bw, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if hier is None or not cs:
        return []
    hier = hier[0]
    out = []
    for i, c in enumerate(cs):
        if hier[i][3] != -1:          # 洞跟着外轮廓走
            continue
        if cv2.contourArea(c) < min_a:
            continue

        d = ""
        if rounded:
            x, y, w, h = cv2.boundingRect(c)
            side = min(w, h) / S
            fill = cv2.contourArea(c) / float(w * h) if w > 0 and h > 0 else 0
            if side >= 12 and fill > 0.85:
                d = rect_path(x / S, y / S, w / S, h / S,
                              min(7.0, 0.15 * side))
        if not d:
            V = simplify(c, eps * S) / S
            if len(V) < 3:
                continue
            d = path_of(V, smooth, deg)
        if not d:
            continue

        # 挖洞：子轮廓内联到同一条 path，evenodd 生效
        j = hier[i][2]
        while j != -1:
            if cv2.contourArea(cs[j]) >= min_a:
                Vh = simplify(cs[j], eps * S) / S
                if len(Vh) >= 3:
                    d += path_of(Vh, smooth, deg)
            j = hier[j][0]
        out.append(d)
    return out


def build(path, out, scale=2, eps=0.6, smooth=True, deg=45,
          min_area=2.0, med=3, bias=0.0, color=True, max_px=40_000_000,
          eps_blue=0.25, blue_lo=32, blue_b=70):
    im = load_rgb(path)
    H, W = im.shape[:2]
    S = scale
    if H * W > max_px:
        raise SystemExit(f"图太大（{W}x{H}），先用 --scale 1 或分块")

    dark_bw, blue_bw, t = layers(im, S, med, bias, blue_lo, blue_b)
    min_a = max(3.0, min_area * S * S)
    min_b = max(3.0, min_area * S * S * 0.5)
    dark_bw = drop_specks(dark_bw, int(min_a))
    blue_bw = drop_specks(blue_bw, int(min_b))
    print(f"二值阈值 {t:.0f}，墨 {np.count_nonzero(dark_bw) * 100.0 / dark_bw.size:.1f}%"
          f"，蓝 {np.count_nonzero(blue_bw) * 100.0 / blue_bw.size:.1f}%")

    blue = paths_of(blue_bw, eps_blue, S, smooth, deg, min_b, rounded=True) if color else []
    dark = paths_of(dark_bw, eps, S, smooth, deg, min_a)

    body = ""
    if blue:                                  # 蓝在下，墨在上
        body += f'<g fill="{BLUE}" fill-rule="evenodd">' + "".join(
            f'<path d="{d}"/>' for d in blue) + "</g>"
    if dark:
        body += f'<g fill="{DARK}" fill-rule="evenodd">' + "".join(
            f'<path d="{d}"/>' for d in dark) + "</g>"

    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
           f'viewBox="0 0 {W} {H}"><rect width="{W}" height="{H}" fill="#fff"/>'
           f'{body}</svg>')
    with open(out, "w", encoding="utf-8") as f:
        f.write(svg)
    print(f"{path} {W}x{H} -> 墨 {len(dark)} 蓝 {len(blue)}，"
          f"{len(svg.encode('utf-8')) / 1024:.1f}KB")
    return svg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--scale", type=int, default=2)
    ap.add_argument("--eps", type=float, default=0.6)
    ap.add_argument("--deg", type=float, default=45)
    ap.add_argument("--min", dest="min_area", type=float, default=2.0)
    ap.add_argument("--med", type=int, default=3)
    ap.add_argument("--bias", type=float, default=0.0)
    ap.add_argument("--sharp", action="store_true", help="不平滑，纯折线")
    ap.add_argument("--mono", action="store_true", help="单色")
    ap.add_argument("--eps-blue", dest="eps_blue", type=float, default=0.25,
                    help="蓝层的简化容差（白字是洞，要比墨层细）")
    ap.add_argument("--blue-lo", dest="blue_lo", type=float, default=32)
    ap.add_argument("--blue-b", dest="blue_b", type=float, default=70)
    a = ap.parse_args()
    build(a.src, a.dst, a.scale, a.eps, not a.sharp, a.deg,
          a.min_area, a.med, a.bias, not a.mono,
          eps_blue=a.eps_blue, blue_lo=a.blue_lo, blue_b=a.blue_b)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
