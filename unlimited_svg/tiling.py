# -*- coding: utf-8 -*-
"""切块与缝合。

静默切分（避开墨迹密集的线）→ 逐块送模型 → 按块坐标回贴 → 缝上跨块的断线。
坐标换算全部以"整图像素"为唯一基准，块内坐标只在 _path_geo 里短暂出现。
"""
import math
import re

from PIL import Image, ImageOps

from .config import TILE_NATIVE, TILE_OV

# 尾巴窄于这个值就并进前一块。不是"怕多一条缝"，是怕产生 150px 见方的小块：
# 那种块送进 1024 视口要放大 6~7 倍，模型会把它画成一块灰矩形（实测复查过）。
MINTIP = 128

def _ink_profile(im, axis: int):
    """每列/每行的"墨量"（0~255）：空白处≈0，文字/线条处高。

    纯 PIL 实现：灰度 → 反相 → 沿另一轴 BOX 缩到 1 像素，就是该列/行的平均墨量。
    再做个 5 点滑动平均，避免被单根 1px 竖线带偏。
    """
    g = ImageOps.grayscale(im)
    n = g.width if axis == 0 else g.height
    if n < 16:
        return [0.0] * max(n, 1)
    small = (g.resize((n, 1), Image.Resampling.BOX) if axis == 0
             else g.resize((1, n), Image.Resampling.BOX))
    vals = list(ImageOps.invert(small).getdata())   # 反相后=墨量（白=0，黑=255）
    k = 5
    if len(vals) < k:
        return vals
    pad = [vals[0]] * (k // 2) + vals + [vals[-1]] * (k // 2)
    return [sum(pad[i:i + k]) / k for i in range(len(vals))]

def eff_cell(cell: int, up: int = 1) -> int:
    """每块吃多少原生像素（默认 1024）。up 是"块再放大"的倍率，等效于把块再缩小。"""
    return max(64, int(cell or TILE_NATIVE) // max(1, int(up or 1)))

def plan_axis(n: int, cell: int):
    """一根轴上"切在哪儿"：从 0 起按 cell 严格步进，**只有最后一格不满才合并**。

    切点 = 0, cell, 2*cell, …（< n 的部分）+ n。中间每一格都恰好 cell，
    是真正的正方格；只有最后一段是余数，并进前一格（所以最后一块会
    比 cell 宽，这是用户接受的"合并"）。

    为什么不再用"余数不足 1/3 才并"：那条规则会放过 541、1160 这种
    半格尾巴，单独切出一条窄块 —— 541 宽的块要放大 1.9 倍才填满 1024
    视口，笔画比邻块粗，拼起来右缘的字明显发胖，而且格子一宽一窄，
    一眼就不是方格。现在只要不满一格就并，中间永远是正方格。

    合并的代价是最末一块要一次画 more（最多近两格），但从左到右扫过去
    读数习惯不变；比起"每块都不方"，这个代价小得多。
    """
    cell = max(64, int(cell or TILE_NATIVE))
    if n <= cell:
        return [0, n]
    pts = list(range(0, n, cell)) + [n]     # 0, cell, 2cell, …, n
    # 最后一段不满一格时：接近一格（≥0.75）就留着，它本身就是个方格；
    # 明显是窄条（<0.75）才并进前一格，避免切出 541 这种要放大 1.9 倍的块。
    tail = n - pts[-2]
    if len(pts) >= 3 and tail < max(int(cell * 0.75), 2 * MINTIP):
        del pts[-2]
    return pts

def quiet_cuts(im, cols: int, rows: int, cell: int = 0):
    """把固定步长的切点小幅挪到最近的空白行列上。

    齐分或硬步进都可能把标题、图表、按钮从中间劈开：块里只剩半个元素，
    模型就自己补另一半，拼起来不是重复就是错位（2× 时"以太网"这类标题被劈成半个字）。
    所以在计划切点 ±25% 格内找墨量最低的一行/列——只挪一点点，格子大小基本不变。
    """
    W, H = im.size
    # 只用一门切的时候（1xN / Nx1）也必须给出"两个端点"：split_region 是按
    # xs[c]/xs[c+1] 取的，只给 [0] 就是 list index out of range。
    # 658x2078 的长条图正是 1x3——线上已经因此 500 过两次（image360 / image37）。
    xs = [0, W]
    ys = [0, H]
    if cols > 1:
        base = plan_axis(W, cell) if cell else _even(W, cols)
        xs = _cut_positions(base, _ink_profile(im, 0), cell or W // cols)
    if rows > 1:
        base = plan_axis(H, cell) if cell else _even(H, rows)
        ys = _cut_positions(base, _ink_profile(im, 1), cell or H // rows)
    return xs, ys

def _even(n: int, k: int):
    """均分（旧接口 tiles=NxM 用）。块尺寸口径走 plan_axis，这条只为兼容保留。"""
    return [int(round(i * n / float(k))) for i in range(k)] + [n]

def _cut_positions(plan, prof, cell: int):
    """按计划切点切，内部切点只在 ±3% 的窗口里避让到空白行列。

    原来窗口是 ±25% 格、最小间距 0.75 格 —— 等于允许块宽在 75%~125% 之间
    乱跳，实测 9836 宽的图切出 768/1044/1127/910/1143 这种段宽，差 49%，
    拼出来格子一宽一窄（一眼就看出"不是方格"）。块宽不稳还有更实的代价：
    窄块要放大更多倍才填满视口，笔画粗细和邻块对不上。

    现在收成 ±3% 格、最小间距 0.94 格 —— 1024 的格子最多偏 31px，肉眼就是
    正方格。避让的用处只剩一个：切点正好压在一行字/一条线上时，往旁边
    30px 挪进空白，免得把标题劈成半个字（模型补另一半就是乱码）。
    而且不是"窗口内取最低就挪"——密集工程图上处处有墨，硬取局部最低
    会白白把每条缝都推满窗口。改成"挪过去墨量确实减半才挪"，
    密集区就老老实实严格步进。
    """
    n = plan[-1]
    if len(plan) <= 2:
        return plan
    c = max(64, int(cell or TILE_NATIVE))
    win = max(3, int(c * 0.03))       # 只挪 ±3%：格子的"方正"比避开一条线重要
    gap = max(8, int(c * 0.94))       # 相邻切点最小间距（相对格宽）
    out = [plan[0]]
    for t in plan[1:-1]:
        lo = max(out[-1] + gap, t - win)
        hi = min(t + win, n - gap)
        best = t
        if hi > lo:
            cand = min(range(lo, hi), key=lambda x: prof[x] if x < len(prof) else 0)
            here = prof[t] if t < len(prof) else 0
            # 挪过去确实明显更空（墨量减半）才动，否则保持严格步进
            if prof[cand] * 2.0 < here:
                best = cand
        out.append(best)
    out.append(n)
    return out

# ---------------- 接缝缝合（把断线接上） ----------------
# 切块是各画各的：一条穿过缝的线，左块画到缝、右块从缝开始，两半坐标各漂 1~5px，
# 拼起来就是"错台"或"死头"。合并后做一遍几何缝合：
#   ① 两侧都跨缝的线，按位置配对，在缝上补一小段把错台接平；
#   ② 只有一侧有端点（另一块压根没画）→ 顺端点方向、按原图墨迹往外接一小段。
# 只处理描边、非填充的开放路径——给色块补边会画出莫名其妙的轮廓。
_NUM = r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"

_DTOK = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|(" + _NUM + r")")

_PATH_EL = re.compile(r"<path\b[^>]*>", re.S)

def _d_subpaths(d: str):
    """d → [(锚点列, 是否闭合)]。曲线只取终点（缝合看端点位置，不需要曲率）。"""
    cmds, cur = [], None
    for c, n in _DTOK.findall(d):
        if c:
            cur = c
            cmds.append([c, []])
        elif cur is not None:
            cmds[-1][1].append(float(n))
    x = y = sx = sy = 0.0
    out, pts, closed = [], [], False
    for c, a in cmds:
        rel, C, i = c.islower(), c.upper(), 0
        if C == "Z":
            closed = True
            continue
        if C == "M":
            if len(pts) > 1:
                out.append((pts, closed))
            pts, closed = [], False
            if len(a) >= 2:
                x, y = a[0] + (x if rel else 0), a[1] + (y if rel else 0)
                sx, sy = x, y
                pts.append((x, y))
                i = 2
                while i + 1 < len(a):
                    x, y = a[i] + (x if rel else 0), a[i + 1] + (y if rel else 0)
                    pts.append((x, y))
                    i += 2
        elif C == "L":
            while i + 1 < len(a):
                x, y = a[i] + (x if rel else 0), a[i + 1] + (y if rel else 0)
                pts.append((x, y))
                i += 2
        elif C == "H":
            while i < len(a):
                x = a[i] + (x if rel else 0)
                pts.append((x, y))
                i += 1
        elif C == "V":
            while i < len(a):
                y = a[i] + (y if rel else 0)
                pts.append((x, y))
                i += 1
        elif C in "CSQTA":
            n = {"C": 6, "S": 4, "Q": 4, "T": 2, "A": 7}[C]
            while i + n <= len(a):
                x, y = a[i + n - 2] + (x if rel else 0), a[i + n - 1] + (y if rel else 0)
                pts.append((x, y))
                i += n
    if len(pts) > 1:
        out.append((pts, closed))
    return out

def _path_geo(inner: str, k: float, tx: float, ty: float, cell, seams_x, seams_y):
    """收集一块里描边路径的（开放端点，跨缝交点）。

    端点 = 路径真的画到头的位置；交点 = 路径穿过缝的坐标。
    后者才是主要来源：跨缝的线在两块里各画一截，靠 clip 切断，路径本身并没有端点。
    """
    ends, cross = [], []
    for m in _PATH_EL.finditer(inner):
        tag = m.group(0)
        md = re.search(r'\bd="([^"]*)"', tag)
        if not md:
            continue
        st = re.search(r'stroke="([^"]+)"', tag)
        if st and st.group(1).strip().lower() == "none":
            continue
        fill = re.search(r'fill="([^"]+)"', tag)
        if fill and fill.group(1).strip().lower() not in ("none", "transparent"):
            continue                       # 填充图形是闭合色块，不参与缝合
        sw = re.search(r'stroke-width="([\d.]+)"', tag)
        stroke = st.group(1) if st else "#000"
        w = (float(sw.group(1)) if sw else 1.5) * k
        for pts, closed in _d_subpaths(md.group(1)):
            cp = [(x * k + tx, y * k + ty) for x, y in pts]
            if not closed and len(cp) >= 2:
                (x0, y0), (x1, y1) = cp[-2], cp[-1]
                dx, dy = x1 - x0, y1 - y0
                n = math.hypot(dx, dy)
                if n >= 0.2:
                    ends.append({"X": x1, "Y": y1, "ux": dx / n, "uy": dy / n,
                                 "stroke": stroke, "w": w, "cell": cell})
            # 起笔点也常正好压在缝上（模型从自己的视口边缘开始画），
            # 这种点既不算"跨过去"也没有方向，必须单独记成"到缝上"
            for (tx_, ty_) in (cp[0], cp[-1]):
                for sxv in seams_x:
                    if abs(tx_ - sxv) <= 1.5:
                        # 侧别按"这块在缝的哪边"定，不能按点的坐标定：
                        # 点正好落在缝上时，左右两块都会被判成同一侧，就永远配不上。
                        cross.append(("x", sxv, ty_, -1 if cell[2] <= sxv else 1,
                                      stroke, w, cell))
                for syv in seams_y:
                    if abs(ty_ - syv) <= 1.5:
                        cross.append(("y", syv, tx_, -1 if cell[3] <= syv else 1,
                                      stroke, w, cell))
            for (ax, ay), (bx, by) in zip(cp, cp[1:]):
                if ax != bx:
                    for sxv in seams_x:
                        if (ax - sxv) * (bx - sxv) < 0:
                            cross.append(("x", sxv, ay + (by - ay) * (sxv - ax) / (bx - ax),
                                          -1 if cell[2] <= sxv else 1, stroke, w, cell))
                if ay != by:
                    for syv in seams_y:
                        if (ay - syv) * (by - syv) < 0:
                            cross.append(("y", syv, ax + (bx - ax) * (syv - ay) / (by - ay),
                                          -1 if cell[3] <= syv else 1, stroke, w, cell))
    return ends, cross

def _bridge_svg(items) -> str:
    if not items:
        return ""
    buf = ['<g id="seamsuture" fill="none" stroke-linecap="round">']
    for x1, y1, x2, y2, stroke, w in items:
        buf.append(f'<path d="M {x1:.2f} {y1:.2f} L {x2:.2f} {y2:.2f}" '
                   f'stroke="{stroke}" stroke-width="{max(0.6, min(w, 12.0)):.2f}"/>')
    buf.append("</g>")
    return "".join(buf)

def _suture(ends, cross, lum, W, H, seams_x, seams_y,
            link: float = 8.0, eps: float = 10.0, maxext: int = 22):
    """接缝缝合，返回 [(x1,y1,x2,y2,stroke,w)]。"""
    br, used, dbg = [], set(), []

    # 端点落在缝上（±1.5px）也算"到了缝上"：右块的线常常是从自己的视口边缘起笔，
    # 那不是"跨过去"，所以 len(cross) 会漏掉半边——必须把端点一起并进来配对。
    meet = list(cross)
    for e in ends:
        c = e["cell"]
        for v in seams_x:
            if abs(e["X"] - v) <= 1.5:
                meet.append(("x", v, e["Y"], -1 if c[2] <= v else 1,
                             e["stroke"], e["w"], c))
        for v in seams_y:
            if abs(e["Y"] - v) <= 1.5:
                meet.append(("y", v, e["X"], -1 if c[3] <= v else 1,
                             e["stroke"], e["w"], c))

    # ① 跨缝线配对：缝两侧各有一截，把错台用一小段接平
    by_seam = {}
    for it in meet:
        by_seam.setdefault((it[0], it[1]), []).append(it)
    for (axis, sv), items in by_seam.items():
        neg = [it for it in items if it[3] < 0]
        pos = [it for it in items if it[3] > 0]
        used_p = set()
        mind = min((abs(x[2] - y[2]) for x in neg for y in pos), default=-1)
        dbg.append("%s%.0f -%d +%d Δ%.1f" % (axis, sv, len(neg), len(pos), mind))
        for a in neg:
            best, bd = None, 1e9
            for n, b in enumerate(pos):
                if n in used_p or b[6] == a[6]:
                    continue
                d = abs(a[2] - b[2])
                if d < bd:
                    best, bd = n, d
            if best is not None and bd <= link and bd > 0.35:
                b = pos[best]
                used_p.add(best)
                if axis == "x":
                    br.append((sv, a[2], sv, b[2], a[4], max(a[5], b[5])))
                else:
                    br.append((a[2], sv, b[2], sv, a[4], max(a[5], b[5])))

    print("[web] 缝配对 " + " | ".join(dbg) + f" -> {len(br)} 段", flush=True)
    # ② 只有一侧的端点：顺着方向、按原图墨迹往外接一小段
    px = lum.load()
    for a in ends:
        if not (-2 <= a["X"] <= W + 2 and -2 <= a["Y"] <= H + 2):
            continue
        ds = [(abs(a["X"] - v), "x", v) for v in seams_x] + \
             [(abs(a["Y"] - v), "y", v) for v in seams_y]
        d, axis, sv = min(ds) if ds else (1e9, None, None)
        if sv is None or d > eps:
            continue
        if axis == "x" and a["ux"] * (sv - a["X"]) <= 0:
            continue
        if axis == "y" and a["uy"] * (sv - a["Y"]) <= 0:
            continue
        hit = 0
        for t in range(1, maxext + 1):
            xx, yy = int(a["X"] + a["ux"] * t), int(a["Y"] + a["uy"] * t)
            if not (0 <= xx < W and 0 <= yy < H):
                break
            if px[xx, yy] > 170:           # 白底 = 原图这里没线了
                break
            hit = t
        if hit >= 5:
            br.append((a["X"], a["Y"], a["X"] + a["ux"] * hit,
                       a["Y"] + a["uy"] * hit, a["stroke"], a["w"]))
    return br

def split_region(im, box, cols: int, rows: int, overlap: float = None,
                 xs=None, ys=None, ovp: int = None):
    """把 box 区域切成 cols×rows 个子块，每块四周带 overlap 比例的上下文。

    撞 token 上限时用它把那一块再对半切——块越小，块内要画的笔画越少，
    撞上限的概率就越低。均分保证不留窄条（窄条块会让模型在灰边里乱填）。
    xs/ys 给定时按显式切点切（静线切法），否则齐分。
    """
    if overlap is None:
        overlap = TILE_OV
    W, H = im.size
    rx0, ry0, rx1, ry1 = box
    cw, ch = (rx1 - rx0) / float(cols), (ry1 - ry0) / float(rows)
    if xs is None:
        xs = [rx0 + int(round(c * cw)) for c in range(cols)] + [rx1]
    if ys is None:
        ys = [ry0 + int(round(r * ch)) for r in range(rows)] + [ry1]
    # 重叠两种给法：比例（overlap）或绝对像素（ovp）。
    # 比例是"相对短边"，好处是缩放后模型看到的上下文占比恒定（d/st≈p/(1+2p)），
    # 代价是宽块的长边方向上下文看着很少；像素则反之——直观、但块小的时候会吃掉分辨率。
    #
    # 关键：tile 画布按【每块自己的实际尺寸】算，不能按均分的 cw/ch。
    # quiet_cuts 静线切法会把切点挪到空白沟，切出极不均匀的块
    # （实测 1773 宽切 2 列得到 x=[0,445,1773]，最大块 1328 宽、最小仅 445，而均分是 886）。
    # 旧代码按均分算 st=917 → 大块 paste 装不下被直接裁掉 → 结果"割裂/缺失"。
    # 也不能统一按最大块算：小块会泡在大片白边里、分辨率白白损失。
    # 每块独立 st：大块大画布、小块小画布，送模型时都缩放到 SIZE，各自都填满。
    mn = min(cw, ch)
    if ovp is not None:
        d = 0 if ovp <= 0 else max(2, min(int(ovp), int(mn * 0.25)))
    else:
        d = 0 if overlap <= 0 else max(2, int(mn * overlap))
    for r in range(rows):
        for c in range(cols):
            bx0, bx1 = xs[c], xs[c + 1]
            by0, by1 = ys[r], ys[r + 1]
            cl, ct = max(0, bx0 - d), max(0, by0 - d)
            cr, cb = min(W, bx1 + d), min(H, by1 + d)
            st = int(math.ceil(max(bx1 - bx0, by1 - by0))) + 2 * d + 2
            tile = Image.new("RGB", (st, st), (255, 255, 255))
            ox = max(0, (st - (cr - cl)) // 2)
            oy = max(0, (st - (cb - ct)) // 2)
            if cr > cl and cb > ct:
                tile.paste(im.crop((cl, ct, cr, cb)), (ox, oy))
            yield c, r, tile, bx0, by0, bx1, by1, cl, ct, st, ox, oy

def split_tiles(im, cols: int, rows: int, overlap: float = None, quiet: bool = True,
                ovp: int = None, cell: int = 0, xs=None, ys=None):
    """整图切块（split_region 的整图快捷方式）。quiet=True 时切点落到空白行列上。"""
    if quiet and (cols > 1 or rows > 1):
        try:
            xs, ys = quiet_cuts(im, cols, rows, cell)
            print(f"[web] 静线切点 x={xs} y={ys}", flush=True)
        except Exception as e:
            print(f"[web] 静线切点计算失败，退回齐分: {e}", flush=True)
    return split_region(im, (0, 0) + im.size, cols, rows, overlap, xs, ys, ovp)

def pick_grid(px: int = 0, w: int = 0, h: int = 0, cell: int = 0, up: int = 1):
    """块数由"每块吃多少原生像素"反推，不按面积拍档。

    块的原生尺寸越接近 1024，送进 1024 视口时的缩放就越接近 1:1，
    字才保得住。按面积拍档（2×2、3×3）会让每块变成 2045×1719 这种，
    缩到 1024 是 0.5 倍，1~2px 的线和小字当场消失。

    cell：**每块占多少个原图像素**，默认 TILE_NATIVE（1024）。用户在下拉里
    直接选 1024 / 512 / 256 —— 512 就是"每块 512 原生像素"（等于以前说的
    2× 放大），256 就是每块 256（≈4×）。这样块尺寸是个长度，不是"切几乘几"：
    同一张图选同一个值，块大小稳定，不会被宽高比带偏。
    up：在所选块尺寸之上再插值放大，等效于把每块的 native 再除以 up。
    """
    if not w or not h:
        return 1, 1
    up = max(1, min(8, int(up or 1)))
    c = eff_cell(cell, up)
    # 切不切只由"长边有没有超过一格"决定，不再有"≤2048 不切"的豁免：
    # 那条豁免会让 1040×900 这种图整张缩到 0.98 倍单块跑，而 1300×900 却要切，
    # 同一档位两套行为，谁都说不清。现在统一为 plan_axis 的规则。
    # 块数由"每块 cell 原生像素"从左（上）边步进铺出来，不按面积拍档、也不均分。
    return len(plan_axis(w, c)) - 1, len(plan_axis(h, c)) - 1

