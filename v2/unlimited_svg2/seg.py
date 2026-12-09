# -*- coding: utf-8 -*-
"""内容感知切点（2.0.0 / L1）：给高对比工程图（电路、管路、机械制图）用。

1.0.0 的 `quiet_cuts` 只看**单行/单列的墨量投影**，在 ±3% 窗口里找最低点。
它看不见"墨是什么"：一条切线穿过阀门符号只碰到几十个像素，投影上看几乎免费，
可视觉上符号就是被劈成两半了——线上 28-22-00 那张供给源原理图，8×6 网格
被切断 22 个闭合符号，全是这么来的。

2.0.0 换成"先认墨迹、再算代价"：

  ① 墨迹掩膜   与背景色最大通道差 > tol
  ② 连通域     每块墨打一个价位
  ③ 列/行成本  该列上所有墨的价位之和，再加两个罚分
  ④ 找切点     在计划切点 ±win 内取成本最低的列，带位移惩罚和最小间距

价位表（按连通域性质给，不按像素深浅）：

  图框/分区线   bbox 覆盖 ≥85% 画幅      → 0   结构线，本来就要切
  闭合符号     连通域内部有洞            → 10  阀、线圈、箱体、接头、字母 0/8
  小图元       bbox ≤ 0.045×cell         → 6   字、点、箭头、刻度
  开放长线     其余                       → 1   管路、导线、尺寸线，两半共线，缝合能接

另加两个罚分：
  block  切线从某个闭合符号/小图元的 bbox 里穿过 → 每穿一个 +1e5
         像素成本对"圆被切两小段"几乎无感，但视觉效果是符号被劈了；
         符号只有几十像素宽，往旁边挪一挪总能绕开，绕不开时罚分相等，
         退化成纯成本最小。
  prior  离计划切点越远越贵，保证格子基本还是方的（1.0.0 用 ±3% 硬窗口，
         这里放宽到 ±18% + 位移惩罚，绕得开符号、又不会把块宽拉花）。

块数不变：切点仍然由 `plan_axis(n, cell)` 决定，只挪位置不增删，所以 2.0.0 与
1.0.0 的块数、块尺寸档位完全可比。
"""
import time

import numpy as np

try:
    import cv2
except Exception:                                  # 线上一定有，本地缺失时退化为无洞检测
    cv2 = None

# 分析用的最大边长。原图放大 2× 后可能 4000px 以上，全尺寸算连通域要几百毫秒；
# 缩到 1800 再算，切点按比例映射回去，误差 < 1px（1800 上差 1px ≈ 原图 2~3px）。
ANALYZE_MAX = 1800

# 价位
W_FRAME = 0.0
W_CLOSED = 10.0
W_SMALL = 6.0
W_LINE = 1.0

# 切点搜索参数
WIN_RATIO = 0.18        # 计划切点 ±18% 格内找
MIN_GAP_RATIO = 0.86    # 相邻切点最小间距（相对格宽），防止切出窄条
PRIOR = 0.0006          # 位移惩罚系数（乘全图平均成本）
BLOCK_PENALTY = 1e5     # 穿过一个符号 bbox 的罚分


def ink_mask(im, tol=45):
    """高对比图：与背景色的最大通道差。tol=45 让扫描件灰噪点落不进来，又不伤细线。"""
    a = np.asarray(im.convert("RGB")).astype(np.int16)
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = np.median(edge, axis=0)
    d = np.abs(a - bg).max(axis=2)
    return d > tol


def _holes_of(mask, lab, n):
    """每个墨迹连通域内部有几个洞（闭合轮廓的特征）。

    朴素做法是对每个洞在全图上 dilate，54 个洞 × 全图 = 2.4 秒。
    这里只在洞的 bbox 内 dilate（洞本来就在某个墨迹的 bbox 里），
    复杂度从 O(洞数×画幅) 降到 O(洞数×洞面积)。
    """
    holes = np.zeros(n, np.int32)
    if cv2 is None:
        return holes
    inv = (~mask).astype(np.uint8)
    nh, hlab, hst, _ = cv2.connectedComponentsWithStats(inv, 4)
    if nh <= 2:
        return holes
    H, W = mask.shape
    border = set(np.unique(np.concatenate(
        [hlab[0], hlab[-1], hlab[:, 0], hlab[:, -1]])))
    kern = np.ones((3, 3), np.uint8)
    for i in range(1, nh):
        if i in border:
            continue
        x, y, bw, bh, area = hst[i]
        if area <= 1:
            continue
        x0, y0 = max(0, x - 1), max(0, y - 1)
        x1, y1 = min(W, x + bw + 1), min(H, y + bh + 1)
        sub = (hlab[y0:y1, x0:x1] == i).astype(np.uint8)
        ring = cv2.dilate(sub, kern) & mask[y0:y1, x0:x1].astype(np.uint8)
        if not ring.any():
            continue
        for v in np.unique(lab[y0:y1, x0:x1][ring > 0]):
            if v > 0:
                holes[v] += 1
    return holes


def classify(mask, cell):
    """给每个墨迹打价位。返回 (weight_img, info)。

    info 里带 lab/st/holes/kinds，后面的符号检测与统计都要用，避免重复算连通域。
    """
    if cv2 is None:
        w = np.full(mask.shape, W_LINE, np.float32)
        return w * mask, dict(n=0, lab=None, st=None, holes=None, kinds=[], cell=cell)

    n, lab, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    H, W = mask.shape
    holes = _holes_of(mask, lab, n)

    w = np.zeros(n, np.float32)
    kinds = []                       # [(kind, x0, y0, x1, y1)]
    small_max = max(6, cell * 0.045)
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        if x <= 2 and y <= 2 and bw >= W * 0.85 and bh >= H * 0.85:
            k, v = "frame", W_FRAME
        elif holes[i] > 0:
            k, v = "closed", W_CLOSED
        elif max(bw, bh) <= small_max:
            k, v = "small", W_SMALL
        else:
            k, v = "line", W_LINE
        w[i] = v
        if area > 2:
            kinds.append((k, x, y, x + bw, y + bh))
    return w[lab], dict(n=n - 1, lab=lab, st=st, holes=holes, kinds=kinds, cell=cell)


def cost_axes(mask, wimg):
    """列/行成本 + 符号遮挡罚分图。"""
    ink = wimg * mask
    cost_x = ink.sum(axis=0)
    cost_y = ink.T.sum(axis=0)
    W, H = mask.shape[0], mask.shape[1]
    bx = np.zeros(mask.shape[1], np.float32)
    by = np.zeros(mask.shape[0], np.float32)
    return cost_x, cost_y, bx, by


def block_profiles(info, W, H):
    """符号遮挡：闭合符号与小图元的 bbox 内部（去掉 1px 边）不许切。

    只累加 bbox 的"内部"，避免把符号的外接框边也算成禁区——
    符号密集的图上，禁区连成一片就无处可切了。
    """
    bx = np.zeros(W, np.float32)
    by = np.zeros(H, np.float32)
    for k, x0, y0, x1, y1 in info.get("kinds") or []:
        if k in ("closed", "small"):
            if x1 - x0 > 3:
                bx[max(0, x0 + 1):max(0, x1 - 1)] += 1.0
            if y1 - y0 > 3:
                by[max(0, y0 + 1):max(0, y1 - 1)] += 1.0
    return bx, by


def _plan_axis(n, cell):
    """与 1.0.0 的 plan_axis 同规则：按格宽从左步进，末块吃掉余数。

    直接复用 v1 的实现，保证两代的块数、块边界口径完全一致。
    """
    from unlimited_svg.tiling import plan_axis
    return plan_axis(n, cell)


def plan_cuts(cost, n, cell, base, win_ratio=WIN_RATIO,
              min_gap_ratio=MIN_GAP_RATIO, prior=PRIOR, block=None):
    """在计划切点附近挑成本最低的位置。返回切点列表（含 0 与 n）。"""
    if len(base) <= 2:
        return list(base)
    c = max(64, int(cell))
    win = max(3, int(c * win_ratio))
    gap = max(8, int(c * min_gap_ratio))
    mean = float(cost.mean()) or 1.0
    out = [base[0]]
    for t in base[1:-1]:
        lo = max(out[-1] + gap, t - win)
        hi = min(t + win, n - 1)
        if hi <= max(lo, 0):
            out.append(t)
            continue
        xs = np.arange(lo, hi + 1)
        s = cost[lo:hi + 1].astype(np.float64) + prior * np.abs(xs - t) * mean
        if block is not None:
            s = s + BLOCK_PENALTY * block[lo:hi + 1]
        out.append(int(xs[int(np.argmin(s))]))
    out.append(base[-1])
    return out


def _cut_stats(kinds, xs, ys, mask, wimg):
    """这次切法切断了多少对象。验收指标就靠它（1.0.0 是 22 个闭合符号）。"""
    cnt = {"closed": 0, "small": 0, "line": 0, "frame": 0}
    for k, x0, y0, x1, y1 in kinds:
        if any(x0 < v < x1 for v in xs[1:-1]) or any(y0 < v < y1 for v in ys[1:-1]):
            cnt[k] += 1
    px = int(sum(np.count_nonzero(mask[:, v]) for v in xs[1:-1]))
    px += int(sum(np.count_nonzero(mask[v, :]) for v in ys[1:-1]))
    cost = 0.0
    if wimg is not None:
        ink = wimg * mask
        cost = float(ink.sum(axis=0)[xs[1:-1]].sum() + ink.T.sum(axis=0)[ys[1:-1]].sum())
    return cnt, px, cost


def analyze(im, cell, win_ratio=WIN_RATIO, block=True):
    """对整图算一遍切点与统计。

    返回 dict：
      xs, ys        分析图坐标下的切点
      k             ～ 原图 → 分析图的缩放（用于映射回原尺寸）
      stats         {closed, small, line, frame, ink_px, cost}
      sec           耗时
      n, kinds_num  连通域数量与分类分布

    block=False 关掉"符号禁区"罚分——2.0 的对照实验就靠它：
    只留列成本时等价于"看得见墨量、看不见符号"，正好是 1.0 与 2.0 之间的中间态。

    为什么先缩放再分析：连通域与洞检测的代价随像素数平方增长，
    4000px 的全尺寸要 1 秒以上，而切点在 1800px 上定完再按比例放大，
    误差不到原图的 2~3px——远小于格子尺寸，不影响块划分。
    """
    t0 = time.time()
    W, H = im.size
    k = min(1.0, ANALYZE_MAX / float(max(W, H)))
    if k < 1.0:
        im_s = im.resize((max(1, int(W * k)), max(1, int(H * k))), 1)   # 1 = LANCZOS
    else:
        im_s = im
    sw, sh = im_s.size
    cell_s = max(24, int(cell * k))

    mask = ink_mask(im_s)
    wimg, info = classify(mask, cell_s)
    cost_x, cost_y, _, _ = cost_axes(mask, wimg)
    if block:
        bx, by = block_profiles(info, sw, sh)
    else:
        bx = by = None

    xs_base = _plan_axis(sw, cell_s)
    ys_base = _plan_axis(sh, cell_s)
    xs = plan_cuts(cost_x, sw, cell_s, xs_base, win_ratio, block=bx)
    ys = plan_cuts(cost_y, sh, cell_s, ys_base, win_ratio, block=by)

    cnt, px, cost = _cut_stats(info["kinds"], xs, ys, mask, wimg)
    return dict(xs=xs, ys=ys, k=k, sw=sw, sh=sh, cell_s=cell_s,
                n=info["n"], kinds=info["kinds"], mask=mask, wimg=wimg, info=info,
                stats=dict(cnt=cnt, ink_px=px, cost=cost),
                sec=round(time.time() - t0, 3))


def to_orig(vals, k, n):
    """分析图切点 → 原图坐标。端点钉死为 0/n，中间按比例四舍五入。"""
    if k >= 1.0:
        return [min(n, max(0, int(v))) for v in vals]
    out = [0]
    for v in vals[1:-1]:
        out.append(min(n - 1, max(1, int(round(v / k)))))
    out.append(n)
    return out


# 运行时可调参数：前端面板 → POST /api/segcfg → 这里 → quiet_cuts_v2 读。
# 单进程单任务（server 里 BUSY 串行），所以用模块级就够了，不必进请求上下文。
#   mode  2=内容感知（2.0）  1=方格步进（1.0 行为，用于 A/B 对比）
#   win   避让窗口（相对格宽的比例）
#   block 符号禁区罚分（关掉后只剩"看得见墨量"，是两代之间的中间态）
CFG = {"mode": 2, "win": WIN_RATIO, "block": True}


# 最近一次分析的结果，供 /api/seg 查询（进程内、单图任务，够用）
LAST = {}


def quiet_cuts_v2(im, cols: int, rows: int, cell: int = 0):
    """2.0.0 的切点入口，签名与 1.0.0 的 quiet_cuts 完全一致。

    bridge.install() 会把它替换进 unlimited_svg.pipeline.quiet_cuts，
    这样 1.0.0 的整条推理/合并链路都不用改，只换"切在哪"。
    """
    W, H = im.size
    xs, ys = [0, W], [0, H]
    if cols <= 1 and rows <= 1:
        LAST.clear()
        return xs, ys

    c = max(64, int(cell or min(W // max(1, cols), H // max(1, rows))))
    if CFG["mode"] == 1:                       # 面板选了「1.0 方格」→ 原样走旧切点
        from unlimited_svg.tiling import quiet_cuts
        LAST.clear()
        return quiet_cuts(im, cols, rows, cell)
    try:
        r = analyze(im, c, win_ratio=CFG["win"], block=CFG["block"])
        if cols > 1:
            xs = to_orig(r["xs"], r["k"], W)
        if rows > 1:
            ys = to_orig(r["ys"], r["k"], H)
        r["xs_o"], r["ys_o"] = xs, ys
        # 符号实例检测（L2）：与切点共用同一份掩膜与连通域，几乎不额外花钱。
        # 只记日志、不改输出——它回答的是"这张图到底有多少同款"，用于决定值不值得建库。
        try:
            from . import config as _cfg
            if _cfg.SYM_ON:
                from . import symbols
                r["sym"] = symbols.run_summary(
                    r["mask"], r["info"], _cfg.SYM_HI, _cfg.SYM_LO, _cfg.SYM_MAX_SAMPLES)
        except Exception as e:
            print(f"[v2] 符号检测跳过：{type(e).__name__}: {e}", flush=True)
        LAST.clear()
        LAST.update(r)
        s = r["stats"]
        print(f"[v2] 内容感知切点 {len(xs)-1}x{len(ys)-1}  "
              f"切断 闭合{s['cnt']['closed']} 小图元{s['cnt']['small']} "
              f"长线{s['cnt']['line']} | 压墨 {s['ink_px']}px | "
              f"连通域 {r['n']} | {r['sec']}s", flush=True)
    except Exception as e:
        from unlimited_svg.tiling import quiet_cuts
        print(f"[v2] 内容感知切点失败，退回 1.0.0 quiet_cuts: {e}", flush=True)
        return quiet_cuts(im, cols, rows, cell)
    return xs, ys


def stats_json():
    """把 LAST 变成可 JSON 的东西（前端 /api/seg 用）。"""
    if not LAST:
        return None
    s = LAST["stats"]
    sym = LAST.get("sym") or {}
    return dict(
        grid=[len(LAST["xs_o"]) - 1, len(LAST["ys_o"]) - 1],
        xs=LAST["xs_o"], ys=LAST["ys_o"],
        cut_closed=s["cnt"]["closed"], cut_small=s["cnt"]["small"],
        cut_line=s["cnt"]["line"], ink_px=s["ink_px"], cost=round(s["cost"], 1),
        components=LAST["n"], sec=LAST["sec"],
        symbols=dict(classes=sym.get("classes") or [],
                     instances=sym.get("instances", 0),
                     reused_pct=sym.get("reused_pct", 0.0)),
    )
