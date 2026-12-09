# -*- coding: utf-8 -*-
"""切分预览：同一张图，1.0 的方格切点与 2.0 的内容感知切点，并排画出来。

为什么单独做一条通路，而不是复用 /preview：
`/preview` 回的是"带青色计划网格的缩略图"，它是给 1.0.0 的原页画辅助线用的，
把两套切点塞进去会破坏原页面。这里走 `/api/cuts`，只回答一个问题：

    这张图，1.0 会切在哪儿、劈开几个符号；2.0 呢？

关键在于**不跑模型**：切点计算是纯 CPU 的 numpy/OpenCV，0.03~0.3 秒。
一张 9352×3308 的图要跑 108 块、几十分钟，而"切在哪"两秒就能看见——
用户不必等出图才知道切得好不好。

统计口径：两套切点都映射到同一张分析图（长边 1800）上再数被切断的连通域，
保证"1.0 = 21 个 / 2.0 = 8 个"这种对比成立，不是两套口径各说各话。
"""
import base64
import io

from PIL import Image, ImageDraw

from . import seg


def _count(kinds, xs, ys, mask, wimg):
    cnt, px, _ = seg._cut_stats(kinds, xs, ys, mask, wimg)
    return dict(closed=cnt["closed"], small=cnt["small"],
                line=cnt["line"], ink=int(px))


def _panel(im, xs, ys, w, h, color):
    """把一张图缩到 w×h 并画上切点线。"""
    sub = im.resize((w, h), Image.LANCZOS).convert("RGB")
    d = ImageDraw.Draw(sub)
    sx, sy = w / float(im.width), h / float(im.height)
    for x in xs[1:-1]:
        px = min(w - 1, max(0, x * sx))
        d.line([(px, 0), (px, h)], fill=color, width=2)
    for y in ys[1:-1]:
        py = min(h - 1, max(0, y * sy))
        d.line([(0, py), (w, py)], fill=color, width=2)
    return sub


def compare(im, cell=1024, win_ratio=None, block=True, max_w=760, gap=14):
    """算两套切点并出并排对比图。

    cell：每块吃多少原生像素（与界面上那个下拉同一口径），只影响"该切几刀"，
          不影响两套切法的对比——所以两代用的是同一组计划切点。
    """
    from unlimited_svg.tiling import pick_grid, quiet_cuts as v1_cuts

    W, H = im.size
    cell = max(64, int(cell or 1024))
    cols, rows = pick_grid(w=W, h=H, cell=cell, up=1)

    # ---- 1.0.0：方格步进 + ±3% 墨量避让 ----
    if cols > 1 or rows > 1:
        xs1, ys1 = v1_cuts(im, cols, rows, cell)
    else:
        xs1, ys1 = [0, W], [0, H]

    # ---- 2.0.0：内容感知 ----
    r = seg.analyze(im, cell, win_ratio=win_ratio or seg.WIN_RATIO, block=block)
    k = r["k"]
    xs2 = seg.to_orig(r["xs"], k, W)
    ys2 = seg.to_orig(r["ys"], k, H)

    kinds = r["info"]["kinds"]
    # 统一到分析图坐标再数，两套数字才可比
    s1 = _count(kinds, [int(round(v * k)) for v in xs1],
                [int(round(v * k)) for v in ys1], r["mask"], r["wimg"])
    c2 = r["stats"]["cnt"]
    s2 = dict(closed=c2["closed"], small=c2["small"],
              line=c2["line"], ink=int(r["stats"]["ink_px"]))

    # ---- 并排图 ----
    w = max(240, min(int(max_w), W))
    h = max(1, int(round(H * w / float(W))))
    if w * h > 520000:                       # 太长的图按总像素再收一道，免得回包几 MB
        s = (520000.0 / (w * h)) ** 0.5
        w, h = max(200, int(w * s)), max(1, int(h * s))
    canvas = Image.new("RGB", (w * 2 + gap, h), (255, 255, 255))
    canvas.paste(_panel(im, xs1, ys1, w, h, (220, 40, 40)), (0, 0))
    canvas.paste(_panel(im, xs2, ys2, w, h, (0, 150, 80)), (w + gap, 0))
    buf = io.BytesIO()
    # JPEG 而不是 PNG：这张图只用来"看线落在哪儿"，760×1100 的 PNG 要 700KB，
    # JPEG 88 只要 60KB，切点本身是纯色直线，压缩看不出来。
    canvas.save(buf, "JPEG", quality=88, optimize=True, progressive=True)
    data = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()

    return dict(w=W, h=H, grid=[len(xs1) - 1, len(ys1) - 1],
                cell=cell, cols=cols, rows=rows,
                v1=dict(x=xs1, y=ys1, **s1),
                v2=dict(x=xs2, y=ys2, **s2),
                sec1=None, sec2=r["sec"], n=r["n"],
                win=round((win_ratio or seg.WIN_RATIO) * 100), block=bool(block),
                img=data)
