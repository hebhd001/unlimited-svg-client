# -*- coding: utf-8 -*-
"""推理编排：单块与切块两条主路径。

run_single  一张图一次推理（小图、或切块失败后的兜底）
run_tiled   切块并行 → 烘焙 → 拼接 → 缝合 → 修复
两条路径最终都返回合法的 SVG 字符串，上层不需要知道走了哪条。
"""
import os
import re
import threading
import time
from xml.etree import ElementTree

from PIL import Image

from .baking import _bake_groups
from .config import (CELL_TIERS, DUMP_RAW, RETRY_TEMP, SINGLE_CAP, SIZE, STITCH,
                     TILE_CAP, TILE_NATIVE, TILE_WORKERS, UPSCALE_MAX_PX)
from .imaging import (content_size, img_to_data_url, pad_box, size_for,
                      to_data_url)
from .jobs import set_prog
from .llm import call_vllm
from .state import (CANCEL, LIVE, LIVE_COMPOSE, LIVE_CUTS, LIVE_SVG, LIVE_TILES,
                    JobCanceled, TileTimeout, _TL, _dump)
from .svgutil import _rename_ids, close_svg, crop_svg_canvas, svg_canvas_side, svg_wh
from .tiling import (_bridge_svg, _path_geo, _suture, eff_cell, quiet_cuts,
                     split_region, split_tiles)
from .xmlfix import (_drop_placeholder_bg, _fix_xml, _inner_svg, _svg_or_repair)

def _tile_shell(bx0, by0, bx1, by1, cl, ct, stp, ox, oy):
    """一块在整张画布上的"外壳"：裁剪范围 + 位移缩放。

    只由切块几何决定，跟这一块画出了什么无关——所以能在推理开始前就算好，
    正好用来把"正在长的那半块"提前摆到正确位置上。
    """
    k = stp / 1024.0
    tx, ty = cl - ox, ct - oy
    cid = f"cell_{bx0}_{by0}_{bx1}_{by1}"
    defs = (f'<clipPath id="{cid}"><rect x="{bx0}" y="{by0}" '
            f'width="{bx1 - bx0}" height="{by1 - by0}"/></clipPath>')
    head = (f'<g clip-path="url(#{cid})"><g '
            f'transform="translate({tx},{ty}) scale({k:.6f})">')
    return {"defs": defs, "head": head, "tail": "</g></g>",
            "pfx": f"t{bx0}x{by0}_", "k": k, "tx": tx, "ty": ty}

def _cuts_of(tiles, W, H):
    """从块的几何反推切缝（画布坐标）：每块裁剪矩形的左/上/右/下边界就是缝。

    和最后从各块 <rect> 反推的那套是同一个口径，只是这里能提前算——
    切点在推理开始前就定了（静线切点），没必要等全部画完才告诉用户切在哪儿。
    """
    xs, ys = set(), set()
    for t in tiles:
        xs.add(t[3]); xs.add(t[5])          # bx0 / bx1
        ys.add(t[4]); ys.add(t[6])          # by0 / by1
    return (sorted(v for v in xs if 0 < v < W),
            sorted(v for v in ys if 0 < v < H))

def _compose_tiled(out, live_parts, W, H):
    """把"已完成的块"和"正在长的块"拼成一张当前状态图。"""
    order = sorted(out)
    defs = "".join(out[j][0] for j in order)
    body = "".join(out[j][1] for j in order)
    for jid in sorted(live_parts):
        if jid in out:                 # 这块已经完成，用完整版，别放半成品
            continue
        p = live_parts[jid]
        defs += p["defs"]
        body += p["head"] + p["inner"] + p["tail"]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
            f'viewBox="0 0 {W} {H}"><defs>{defs}</defs>{body}</svg>')

def _snap_tiled(tid, out, live_parts, W, H):
    """分块模式的中间稿：把"已经完成的块"和"正在长的块"拼一张临时图推给前端。

    以前只拼已完成的块——一块画完才"啪"地贴上去，一屏大图就是几大块依次跳出来。
    现在没画完的那几块也按它自己的裁剪+位移摆进去，看着才是笔在整张图上走。
    """
    if not tid:
        return
    try:
        s = _compose_tiled(out, live_parts, W, H)
        LIVE_SVG[tid] = {"svg": s,
                         "chars": sum(len(out[j][1]) for j in out)
                                  + sum(len(p["inner"]) for p in live_parts.values()),
                         "t": round(time.time(), 3)}
    except Exception:
        pass                     # 中间稿坏了不影响正事

def _infer(data_url: str, temp: float, live: bool = False, cap: int = 0, key=None,
           box=None, vis=None):
    """一次推理 + 取 SVG。返回 (文本, finish, usage, svg 或 None, 是否截断)

    box 只在 1x1 时有意义：内容在 1024 方画布里的位置。中间稿据此裁掉留白，
    否则实时预览是方画布、原图是横图，两块显示大小对不上，没法并排比。

    vis 只在分块时有意义：(k, tx, ty, x0, y0, x1, y1)，这块的位移缩放与裁剪矩形。
    流式判据用它算"落在这一格里"的图元数——内容画到隔壁格时坐标全合法，
    按画布判是看不出来的。
    """
    out, finish, usage = call_vllm(data_url, temp, live=live, cap=cap, key=key,
                                  box=box, vis=vis)
    if DUMP_RAW:
        # 排查"是模型画歪了还是我们修坏了"：把未经任何修复的原始输出留一份
        print(f"[web] 原始输出 {_dump('raw', out, 'txt')}", flush=True)
    svg, trunc = _svg_or_repair(out)
    return out, finish, usage, svg, trunc

def _infer_retry(data_url: str, temp: float, live: bool = False, key=None, cap: int = 0,
                 vis=None, box=None, tag: str = ""):
    """一次推理；判定"乱喷/撞上限"时先把温度压到 RETRY_TEMP 重跑同一张。

    返回 (文本, finish, usage, svg, 是否截断, tokens)。

    顺序是用户定的：**先降温度，再降块档**。所以这一层只负责"换一个采样再试一次"，
    降档交给调用方（run_single → 2x2，run_tiled → add_split 下一档）。
    单块超时/被掐断（TileTimeout）也在这里吞掉，用 finish="timeout" 表示，
    否则调用方拿不到"这次失败了"以外的信息，只能靠异常区分，两处判断会走岔。
    """
    toks = [0]

    def once(t):
        try:
            o, f, u, s, tr = _infer(data_url, t, live, key=key, cap=cap, vis=vis, box=box)
        except JobCanceled:
            raise
        except TileTimeout as e:
            print(f"[web] {tag}{e}", flush=True)
            return "", "timeout", {}, None, True
        toks[0] += u.get("completion_tokens") or 0
        return o, f, u, s, tr

    out, finish, usage, svg, trunc = once(temp)
    # 乱喷（复读/画飞/空转/卡死）或被预算掐断、又没出完整 SVG —— 都属于"换采样可能救回"
    bad = finish == "timeout" or (finish == "length" and svg is None)
    if bad and abs(temp - RETRY_TEMP) > 1e-6:
        print(f"[web] {tag}乱喷/撞上限（{finish}），温度 {temp}→{RETRY_TEMP} 重试", flush=True)
        out2, f2, u2, s2, tr2 = once(RETRY_TEMP)
        # 重试这一遍的结果才是"要不要降档"的依据：它要是还超时/还撞上限，就降档
        return out2, f2, u2, s2, tr2, toks[0]
    return out, finish, usage, svg, trunc, toks[0]

def run_single(raw: bytes, temp: float, tid: str = "", dn: int = 1, crop: bool = True):
    _TL.tid = tid
    # 1x1 没有后续的块循环去复查 CANCEL（run_tiled 的 worker 顶部有），
    # 所以进来先看一眼：排队期间被取消的，别白跑一张整图。
    if tid and tid in CANCEL:
        return {"ok": False, "error": "已取消", "canceled": True}
    set_prog(tid, 0, 1, "推理中")
    try:
        # 整图一次跑最装不下：撞上限/乱喷时先按 RETRY_TEMP(0.1) 重跑一遍，
        # 还不行才降档改切 2x2——这两步都在 _infer_retry 与下面的分支里，
        # 顺序不能反：先降档等于把"换采样就能画对"的图直接切成四块，白丢精度。
        try:
            _cw, _ch = content_size(raw, crop)
            _box = pad_box(_cw, _ch, size_for(_cw, _ch))
        except Exception:
            _box = None
        out, finish, usage, svg, trunc, _tk = _infer_retry(
            to_data_url(raw, SIZE, dn, crop), temp, live=True, cap=SINGLE_CAP,
            box=_box, tag="1x1 ")
    except JobCanceled:
        return {"ok": False, "error": "已取消", "canceled": True}
    except TileTimeout as e:
        if tid and tid in CANCEL:
            return {"ok": False, "error": "已取消", "canceled": True}
        # 整图不切是最容易退化的：一张图要吐上万 token。判定卡死/退化才降级，
        # 单纯"慢"已经不掐了（见 _watchdog），所以这里出现就是真出事了。
        print(f"[web] 1x1 {e}，改按 2x2 重跑", flush=True)
        set_prog(tid, 0, 4, "改切 2x2")
        # 1x1 的中间稿到此为止：后面是分块重跑，留着会让前端一直停在那张残图上
        LIVE.pop(tid, None)
        LIVE_SVG.pop(tid, None)
        return {"ok": False, "retry_grid": (2, 2), "timeout": True, "error": str(e)}
    set_prog(tid, 1, 1, "完成")
    if not svg:
        p = _dump("trunc", out, "txt")
        if finish in ("length", "timeout"):
            # 0.1 也救不回来：这一步才是"降档"——1x1 的下一档就是 2x2
            print(f"[web] 1x1 {finish} 且没出完整 SVG，改按 2x2 重跑；原始输出 {p}", flush=True)
            set_prog(tid, 0, 4, "改切 2x2")
            return {"ok": False, "retry_grid": (2, 2), "error": f"finish={finish}"}
        return {"ok": False,
                "error": f"没生成完整 SVG（finish={finish}，"
                         f"输出 {usage.get('completion_tokens', '?')} token），原始输出 {p}"}
    # 模型常在整幅上铺一块白色/浅灰底板。必须先删再裁画布：白底的四角会被算进
    # 内容包围盒，导致"裁白边"裁了个寂寞；而且输出贴到深色文档上就是一块白板。
    svg = _drop_placeholder_bg(svg)
    try:
        cw_, ch_ = content_size(raw, crop)
        bw_, bh_ = svg_wh(svg)
        if bw_ and bh_ and abs(bw_ - bh_) > 2:
            # 模型自己写了非方的画布（如 721×1024），说明它没铺 1024 方画布的灰边、
            # 内容是从 0 铺满的。这时再按 pad_box 居中框去裁就会裁歪：
            # 左边被切掉一截、右边留一片空 —— 看着就是"整张图错位"。
            print(f"[web] 模型画布 {bw_:.0f}×{bh_:.0f} 非方，跳过居中裁剪", flush=True)
        else:
            # 方画布才需要裁灰边。裁剪框按"模型实际用的画布"算，而不是我们送进去的 SIZE：
            # 模型常把 2048 的画布按 1024 坐标画，差 2 倍就只剩左上角一小块。
            # 注意不要再按"墨迹"去改这个框：模型常在框外甩几个散点（#junction 那类
            # 未归零的符号），按墨迹裁会把它们收进来、或者反过来裁掉真内容。
            side = svg_canvas_side(svg, size_for(cw_, ch_))
            svg = crop_svg_canvas(svg, pad_box(cw_, ch_, side))
    except Exception as e:
        print(f"[web] 裁画布失败（保留原样）: {e}", flush=True)
    return {"ok": True, "svg": svg, "truncated": trunc, "finish": finish,
            "grid": "1x1", "chars": len(out),
            "tokens": usage.get("completion_tokens")}

def run_tiled(im, cols: int, rows: int, temp: float, tid: str = "", dn: int = 1,
              ov=None, workers: int = None, up: int = 1, upk: str = "lz",
              ovp: int = None, cell: int = 0):
    """分块并行推理再合并；撞 token 上限的块自动对半细分重跑。

    并行：vLLM 侧 --max-num-seqs 与这里发出去的块数必须对得上。默认都是 1
    （小显存卡 4 路会 OOM）；24G 以上的卡可以两边一起抬到 4——decode 阶段吃不满
    算力，4 条并发通常比串行快 2~2.5 倍（实测 6 块 14.8s → 5.4s）。
    合并时每块按自己的矩形摆放：
        原生 = (裁剪左上角 - 内容在画布内的偏移) + 视口坐标 * st/1024
    外层用 clipPath 裁回自己的格子，跨块的重复笔画被切掉。
    """
    # 「先放大，再切块」：整图按 up 倍插值放大，切块和合并全在大图坐标里做。
    # 这样每个 1024 的块正好覆盖 1024/up 个原生像素，模型看到的是放大后的清晰内容，
    # 输出画布也直接是 up 倍尺寸（SVG 是矢量，坐标精度跟着涨）。
    up = max(1, min(8, int(up or 1)))
    W0, H0 = im.size
    if up > 1:
        bw, bh = W0 * up, H0 * up
        if bw * bh <= UPSCALE_MAX_PX:
            kk = Image.Resampling.NEAREST if upk == "nn" else Image.Resampling.LANCZOS
            im = im.resize((bw, bh), kk)
            print(f"[web] 先放大 {up}× → {bw}x{bh}（{upk}），再切 {cols}x{rows}", flush=True)
        else:
            print(f"[web] {bw}x{bh} 太大（>{(UPSCALE_MAX_PX/1e6):.0f}MP），"
                  f"改回逐块放大", flush=True)
    W, H = im.size
    LIVE_SVG.pop(tid, None)          # 1x1 的残稿到此为止；分块每完成一块自己推新的
    # 切点按"每块 cell 原生像素"从左（上）边步进铺——不是均分。
    # 这里的 W/H 可能是放大后的画布，所以格宽也要跟着乘 up。
    cell_up = eff_cell(cell, up)
    if up > 1 and W == W0 * up:
        cell_up *= up
    # 切点先算在这里，块数由切点反推：按 cell 步进时"块数"不是 ceil(W/cell)，
    # 而是尾部并进前一块之后的实际段数（1179 宽 cell=768 就是 1 段，不是 2 段）。
    # 差一位就会 split_region 越界，所以 cols/rows 一律以 xs/ys 为准。
    xs, ys = quiet_cuts(im, cols, rows, cell_up)
    cols, rows = len(xs) - 1, len(ys) - 1
    print(f"[web] 切点 x={xs} y={ys}（每块 ≈{cell_up}px）", flush=True)
    tiles = list(split_tiles(im, cols, rows, ov, ovp=ovp, quiet=False, xs=xs, ys=ys))
    # 切缝先推给前端：只要切成多块，用户从第一笔就该看得见"切在哪儿"。
    # 以前只在跑完后的结果 JSON 里带 cuts，于是流式全程没有线，等最后一个
    # 字节才"啪"地冒出几条红线——可切点明明是一开始就算好的。
    if tid and len(tiles) > 1:
        cx0, cy0 = _cuts_of(tiles, W, H)
        LIVE_CUTS[tid] = {"x": cx0, "y": cy0, "w": W, "h": H,
                          "up": up, "n": len(tiles), "planned": True}
    limit = int(os.environ.get("MAX_TILES", "600"))
    workers = max(1, min(int(workers or TILE_WORKERS), len(tiles)))

    # ---- 坏块的降档阶梯：1024 → 768 → 512 → 256 ----
    # 撞 token 上限 / 坐标死循环，说明这块对模型来说太大。处置不是"随便对半劈"，
    # 而是按用户选块时那套档位一档一档往下走，直到 256（再小没有增益）。
    base_idx = 0
    for i, t in enumerate(CELL_TIERS):
        if t <= int(cell or TILE_NATIVE):
            base_idx = i
            break
    else:
        base_idx = len(CELL_TIERS) - 1

    def tier_at(depth):
        return CELL_TIERS[min(base_idx + depth, len(CELL_TIERS) - 1)]

    jobs = [(t, 0, n) for n, t in enumerate(tiles)]     # (切块元组, 细分深度, jid)
    lock = threading.Condition()
    st = {"idx": 0, "live": 0, "done": 0, "fails": 0, "splits": 0,
          "toks": 0, "chars": 0}
    out = {}                                            # jid -> (defs, part)
    live_parts = {}                                     # jid -> {"defs","head","tail","inner"}
    shells = {}                                         # jid -> 该块的裁剪/位移外壳
    snap_gate = [0.0]                                   # 上次重拼整图的时刻（节流用）
    ends_all = []                                       # 所有块的开放端点，合并后做缝合
    cross_all = []                                      # 所有块跨缝的交点
    nid = [len(tiles)]

    def compose_live(jid, raw):
        """某一块"还没写完"的整稿到了：套上它自己的壳，再把整图重拼一版。

        由 jobs 的快照循环调用（它只负责发现"有新字了"），拼装归管道管，
        因为只有这里知道每块落在画布哪儿。
        """
        sh = shells.get(jid)
        if sh is None:
            return None
        try:
            inner = _rename_ids(_drop_placeholder_bg(_inner_svg(raw)), sh["pfx"])
        except Exception:
            return None
        if not inner:
            return None
        live_parts[jid] = {"defs": sh["defs"], "head": sh["head"],
                           "tail": sh["tail"], "inner": inner}
        now = time.time()
        if now - snap_gate[0] < 0.12:   # 四块并行时，别每块每版都重拼整图
            return None
        snap_gate[0] = now
        try:
            return _compose_tiled(dict(out), dict(live_parts), W, H)
        except Exception:
            return None

    if tid:
        LIVE_TILES[tid] = live_parts      # 让 job_end 能一起清掉，也让排查时看得见
        LIVE_COMPOSE[tid] = compose_live

    def add_split(bx0, by0, bx1, by1, depth):
        """坏块降一档重切：按下一档格宽把这块重新铺成小块（1024→768→512→256）。

        不按 2×2 硬劈：宽度 1024 的块"降到 768"意味着 768+256 两段，
        256 的窄条正是模型会填灰矩形的那种，所以这里按"下一档格宽"算块数——
        方形块实际落到的一半（512）也是 256 的整数倍，阶梯本身是对的。
        """
        nxt, cur = tier_at(depth), tier_at(depth - 1)
        if nxt >= cur:                       # 已经到 256，降不动了
            return False
        step = max(64, eff_cell(nxt, up) * (up if W == W0 * up else 1))
        kx = max(2, int(-(-(bx1 - bx0) // step)))
        ky = max(2, int(-(-(by1 - by0) // step)))
        if len(jobs) + kx * ky > limit:
            return False
        for t in split_region(im, (bx0, by0, bx1, by1), kx, ky, ov, ovp=ovp):
            jobs.append((t, depth, nid[0]))
            nid[0] += 1
        print(f"[web] 块 x{bx0}..{bx1}/y{by0}..{by1} 降档 {cur}→{nxt}"
              f" 重切 {kx}x{ky}（每块≈{max(1, (bx1 - bx0) // kx)}×"
              f"{max(1, (by1 - by0) // ky)}px）", flush=True)
        # 对半重切会多出两条缝（其中一条正是原来那条），立刻补进生成中的切缝里，
        # 别让用户看着屏幕上多出来的分界线却查不到它是哪来的。
        if tid and tid in LIVE_CUTS:
            cx2, cy2 = _cuts_of([j[0] for j in jobs], W, H)
            LIVE_CUTS[tid].update({"x": cx2, "y": cy2, "n": len(jobs)})
        return True

    def work():
        _TL.tid = tid                      # 让 call_vllm 认得自己属于哪个任务
        while True:
            if tid and tid in CANCEL:      # 已取消：剩下的块不再提交
                with lock:
                    lock.notify_all()
                return
            with lock:
                while st["idx"] >= len(jobs) and st["live"] > 0:
                    lock.wait()
                if st["idx"] >= len(jobs):
                    lock.notify_all()
                    return
                job = jobs[st["idx"]]
                st["idx"] += 1
                st["live"] += 1
                done_now, total_now = st["done"], len(jobs)
            (c, r, tile, bx0, by0, bx1, by1, cl, ct, stp, ox, oy), depth, jid = job
            set_prog(tid, done_now, total_now,
                     "逐块推理" if workers == 1 else f"并行 {workers} 路")
            sh = _tile_shell(bx0, by0, bx1, by1, cl, ct, stp, ox, oy)
            shells[jid] = sh               # 先登记：这块还没出字时就要能定位
            part = defs = None
            fail = False
            do_split = False
            toks = chars = 0
            try:
                data = img_to_data_url(tile, SIZE, dn)
                # vis：这块的"模型坐标 → 整图坐标"变换 + 裁剪矩形。流式判据靠它
                # 判断"画的东西到底落没落进这一格"——只按画布判，画到隔壁格查不出来。
                vbox = (sh["k"], sh["tx"], sh["ty"], bx0, by0, bx1, by1)
                # 乱喷（复读/画飞/空转/卡死/撞预算）先按 RETRY_TEMP 重跑这一块，
                # 只有 0.1 也救不回时才走下面的降档——顺序不能反。旧代码是
                # "撞上限就升温 0.3 重试"，实测白烧 30~60 秒且几何更飘。
                outtxt, finish, usage, svg, trunc, _tk = _infer_retry(
                    data, temp, live=True, key=jid, cap=TILE_CAP, vis=vbox,
                    tag=f"块 {c},{r} ")
                toks += _tk
                chars += len(outtxt)
                # 温度重试仍然撞上限/超时 → 这才是"降档"，按下一档格宽重切
                if (finish in ("length", "timeout")
                        and depth < len(CELL_TIERS) - base_idx
                        and (bx1 - bx0) > CELL_TIERS[-1]
                        and (by1 - by0) > CELL_TIERS[-1]):
                    do_split = True
                else:
                    if svg:
                        defs = sh["defs"]
                        inner = _rename_ids(
                            _drop_placeholder_bg(_inner_svg(svg)), sh["pfx"])
                        try:
                            e2, c2 = _path_geo(inner, sh["k"], sh["tx"], sh["ty"],
                                               (bx0, by0, bx1, by1),
                                               (bx0, bx1), (by0, by1))
                            ends_all.extend(e2)
                            cross_all.extend(c2)
                        except Exception as e:
                            print(f"[web] 端点收集失败: {e}", flush=True)
                        part = sh["head"] + inner + sh["tail"]
                    else:
                        fail = True
                        print(f"[web] 块 {c},{r} 仍失败 finish={finish}", flush=True)
            except JobCanceled:
                pass                       # 取消：循环顶部会直接收工，不必报错
            except Exception as e:
                print(f"[web] 块 {c},{r} 异常: {type(e).__name__}: {e}", flush=True)
                fail = True
            snap = False
            with lock:
                st["live"] -= 1
                st["toks"] += toks
                st["chars"] += chars
                if do_split and add_split(bx0, by0, bx1, by1, depth + 1):
                    st["splits"] += 1
                else:
                    st["done"] += 1
                    live_parts.pop(jid, None)      # 这块出完整版了，半成品可以撤
                    if part:
                        out[jid] = (defs, part)
                        snap = True
                    elif fail:
                        st["fails"] += 1
                lock.notify_all()
            if snap:                   # 出了锁再拼字符串，别占着锁阻塞其他块
                _snap_tiled(tid, dict(out), dict(live_parts), W, H)

    ths = [threading.Thread(target=work, daemon=True) for _ in range(workers)]
    t0 = time.time()
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    sec = time.time() - t0

    if tid and tid in CANCEL:
        print(f"[web] 任务 {tid} 已取消，丢弃 {len(out)} 块中间结果（{sec:.1f}s）", flush=True)
        return {"ok": False, "error": "已取消", "canceled": True}

    set_prog(tid, st["done"], max(1, st["done"]), "合并")
    if not out:
        return {"ok": False, "error": f"{len(jobs)} 块全部失败"}
    order = sorted(out)
    merged = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
              f'viewBox="0 0 {W} {H}"><defs>{"".join(out[j][0] for j in order)}</defs>'
              + "".join(out[j][1] for j in order) + "</svg>")
    # ---- 实际切缝：从各块的 clipPath 反推 ----
    # 每块的裁剪矩形就是它"真正占的那一格"，相邻两格的分界就是缝。
    # 这里算出来既给缝合用，也随结果返回（前端把辅助线画在原图和结果上）——
    # 以前只有一行日志，用户看不到"到底切在哪儿"，而跨缝丢件恰恰是切点造成的。
    rects = re.findall(r'<rect x="(\d+)" y="(\d+)" width="(\d+)" height="(\d+)"',
                       "".join(out[j][0] for j in order))
    cut_x = {int(x) for x, y, w, h in rects} | {int(x) + int(w) for x, y, w, h in rects}
    cut_y = {int(y) for x, y, w, h in rects} | {int(y) + int(h) for x, y, w, h in rects}
    cut_x = sorted(v for v in cut_x if 0 < v < W)
    cut_y = sorted(v for v in cut_y if 0 < v < H)
    # ---- 接缝缝合：把缝两侧断开的线接上 ----
    nst, nlink, next_ = 0, 0, 0
    if STITCH and ends_all:
        try:
            sx, sy = cut_x, cut_y
            if sx or sy:
                lum = im.convert("L")
                print(f"[web] 缝合素材: 端点 {len(ends_all)} 交点 {len(cross_all)} "
                      f"缝 x={sx} y={sy}", flush=True)
                br = _suture(ends_all, cross_all, lum, W, H, sx, sy)
                if br:
                    merged = merged.replace("</svg>", _bridge_svg(br) + "</svg>")
                    nst = len(br)
                    print(f"[web] 接缝缝合 {nst} 段（端点 {len(ends_all)}）", flush=True)
        except Exception as e:
            print(f"[web] 接缝缝合失败（忽略）: {type(e).__name__}: {e}", flush=True)
    merged = _fix_xml(merged)         # 各块拼接后可能还藏着重复属性 / 没自闭合的空元素
    # 去掉切块拼接的 <g clip-path><g transform> 壳：把位移/缩放烘焙进坐标，
    # clip 下放到元素本身。这样源码里看不出"这是几块拼的"。BAKE_GROUPS=0 可回滚。
    if os.environ.get("BAKE_GROUPS", "1") != "0" and len(out) > 1:
        try:
            baked = _bake_groups(merged)
            if baked and baked.count("<g clip-path") == 0:
                merged = baked
                print(f"[web] 群组壳已烘焙（{len(out)} 块）", flush=True)
        except Exception as e:
            print(f"[web] 群组烘焙失败（保留原样）: {e}", flush=True)
    try:
        ElementTree.fromstring(merged)
    except Exception as e:
        fixed = _fix_xml(close_svg(merged))
        try:
            ElementTree.fromstring(fixed)
            print(f"[web] 合并后 XML 不合法（{e}），修复后已可用", flush=True)
            merged = fixed
        except Exception as e2:
            print(f"[web] 合并后 XML 仍不合法（{e2}），原样返回", flush=True)
    # 最终网格按"真实切点"报（含降档细分），而不是最初计划的 cols×rows——
    # 1x1 起步的图降档后其实是 4×4，写成 1x1 只会让人以为没切。
    grid = (f"{len(cut_x) + 1}x{len(cut_y) + 1}"
            + (f"+{st['splits']}劈" if st["splits"] else ""))
    print(f"[web] 合并完成 {len(out)} 块 / 并行 {workers} 路 / {sec:.1f}s", flush=True)
    return {"ok": True, "svg": merged, "truncated": False, "finish": "merged",
            "grid": grid, "failed": st["fails"], "chars": st["chars"],
            "tokens": st["toks"], "tiles": len(out) + st["fails"],
            "splits": st["splits"], "workers": workers,
            "stitch": nst, "tile_sec": round(sec, 1),
            # 每块吃多少原生像素：报"用户选的档位"，不报平均格宽
            # （尾部并入前一块后各段不等，平均出来的 590 看着像另一个档）
            "cell": int(cell or round(W / float(cols * up))),
            # 实际切缝（画布坐标，含细分块）：前端拿它原图和结果上画辅助线
            "cuts": {"x": cut_x, "y": cut_y, "w": W, "h": H, "n": len(out),
                     "up": up}}

