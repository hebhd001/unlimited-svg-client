# -*- coding: utf-8 -*-
"""任务生命周期：登记、取消、看门狗。

设计要点：判活不看"跑了多久"，只看"还在不在吐字"。密集图纸正常也要 100~260 秒，
按总时长掐会稳定误杀，退化成小块之后模型只能靠臆造补细节，越修越差。
"""
import socket
import threading
import time

from .config import LIVE_SNAP_EVERY, LIVE_SNAP_MIN
from .state import (BUSY, CANCEL, LIVE, LIVE_COMPOSE, LIVE_CUTS, LIVE_SVG,
                    LIVE_TILES, PROGRESS, _inf_lock, _inflight, _prog_lock)
from .xmlfix import _partial_svg

def _kill_rec(rec):
    """从别的线程把一条在途请求掐死。

    关键是 shutdown：只是 close 的话，阻塞在 recv 的线程在 Linux 上不会醒
    （fd 被释放，但内核里那个 recv 还在等），必须 SHUT_RDWR 让它立刻拿到 EOF。
    """
    if not rec["killed"]:
        rec["killed"] = True
    conn = rec.get("conn")
    if conn is None:
        return False
    try:
        s = conn.sock
        if s is not None:
            s.shutdown(socket.SHUT_RDWR)
    except Exception:
        pass
    try:
        if rec.get("r") is not None:
            rec["r"].close()
    except Exception:
        pass
    try:
        conn.close()
    except Exception:
        pass
    return True

def job_begin(tid, total=0):
    """登记任务。total>0 时顺手写一条"排队中"的进度占位。

    占位不是为了好看：全局 _lock 一次只跑一张图，批量提交时后面几十张
    要排队好几分钟。这段时间 PROGRESS 里什么都没有，而 /progress 的
    known 判据是"PROGRESS 或 RESULTS 里有这个 id"——于是排队中的任务
    被前端当成"服务重启过了"直接报错，批量接着发下一张，越堆越多。
    """
    if tid:
        BUSY[tid] = time.time()
        if total:
            with _prog_lock:
                PROGRESS.setdefault(tid, {"done": 0, "total": total, "stage": "排队中"})

def job_end(tid):
    if not tid:
        return
    BUSY.pop(tid, None)
    CANCEL.discard(tid)
    LIVE.pop(tid, None)
    LIVE_SVG.pop(tid, None)          # 中间快照只在跑的时候有用，别留成脏数据
    LIVE_TILES.pop(tid, None)
    LIVE_COMPOSE.pop(tid, None)
    LIVE_CUTS.pop(tid, None)

def cancel_job(tid=None):
    """取消任务（tid=None 表示全部）：标记 + 掐断在途连接。返回掐断数。"""
    n = 0
    with _inf_lock:
        if tid:
            CANCEL.add(tid)
        else:
            CANCEL.update(BUSY)
        todo = [v for v in _inflight.values() if tid is None or v["tid"] == tid]
        for v in todo:                 # 先标记，再出锁去掐，避免握锁做 IO
            v["killed"] = True
    for v in todo:
        if _kill_rec(v):
            n += 1
    if tid:
        print(f"[web] 取消任务 {tid}（掐断 {n} 条在途请求）", flush=True)
    return n

def _watchdog():
    """盯每一块：判据是"还有没有在吐字"，不是"已经跑了多久"。

    三种情况分开判：
      · 还在长     —— 持续有新 token，一直放行（记住最近一次收字的时间）
      · 真卡死     —— 首字前超过 TILE_PRE、或出字后 TILE_STALL 秒没有新增，掐断
      · 退化复读   —— call_vllm 自己在流里查出来就掐了，这里只用 TILE_HARD 兜底

    只负责"掐"，不管"推中间稿"：判活 1 秒一次足够，但推稿要按笔的速度来，
    两件事混在一个循环里，就只能是 1 秒一版——那就是"一坨一坨蹦"的来源。
    """
    while True:
        time.sleep(1.0)
        now = time.time()
        hot = []
        with _inf_lock:
            for v in _inflight.values():
                if v["killed"]:
                    continue
                gap = now - v["last"]
                if not v["seen"]:
                    if v["pre"] and gap > v["pre"]:
                        v["why"] = "pre"; v["killed"] = True; hot.append(v)
                elif v["stall"] and gap > v["stall"]:
                    v["why"] = "stall"; v["killed"] = True; hot.append(v)
                elif v["hard"] and now - v["t0"] > v["hard"]:
                    v["why"] = "hard"; v["killed"] = True; hot.append(v)
        for v in hot:
            _kill_rec(v)
            what = {"pre": f"{v['pre']:.0f}s 没有首字",
                    "stall": f"出字后 {v['stall']:.0f}s 无新增",
                    "hard": f"超过硬上限 {v['hard']:.0f}s"}.get(v.get("why"), "被掐断")
            print(f"[web] 掐断：{what}（已出 {v['chars']} 字符，{v['tid']}）", flush=True)

def _snapshot_loop():
    """"边画边看"的推送：每 LIVE_SNAP_EVERY 秒，按"多了 LIVE_SNAP_MIN 个字符"取一版。

    前端按同一个节奏来取，所以这里定多快就等于用户看到多快。
    _partial_svg 要把整稿重新解析一遍（40KB 约 6ms），所以不能见字就推——
    四块并行时每秒几十次解析会把 CPU 全吃在这上面，画质却一点没提升。
    """
    while True:
        time.sleep(LIVE_SNAP_EVERY)
        now = time.time()
        snaps = []
        with _inf_lock:
            for v in _inflight.values():
                if v["killed"] or not v.get("live"):
                    continue
                if v["chars"] - v.get("snap_at", 0) >= LIVE_SNAP_MIN:
                    v["snap_at"] = v["chars"]
                    snaps.append(v)
            for tid2 in {v["tid"] for v in _inflight.values() if v["tid"]}:
                LIVE[tid2] = sum(v["chars"] for v in _inflight.values() if v["tid"] == tid2)
        for v in snaps:                       # 不握锁做正则：那是纯 CPU 活
            s = _partial_svg("".join(v["buf"]))
            if not s:
                continue
            tid = v["tid"]
            key = v.get("key")
            if key is None:
                # box：1x1 的内容框。前端按它裁掉方画布的留白，
                # 实时稿才会和左边原图一样大（否则方画布缩在框里小一圈）
                LIVE_SVG[tid] = {"svg": s, "chars": v["chars"], "t": round(now, 3),
                                 "box": v.get("box")}
                continue
            # 分块：这一版只是某一块还没写完的样子，得先摆到整图的正确位置上
            fn = LIVE_COMPOSE.get(tid)
            if fn is None:
                continue
            try:
                full = fn(key, s)
            except Exception:
                continue                  # 中间稿坏了不影响正事
            if full:
                LIVE_SVG[tid] = {"svg": full, "chars": LIVE.get(tid, v["chars"]),
                                 "t": round(now, 3)}

threading.Thread(target=_watchdog, daemon=True).start()
threading.Thread(target=_snapshot_loop, daemon=True).start()

def set_prog(tid, done, total, stage=""):
    if not tid:
        return
    with _prog_lock:
        PROGRESS[tid] = {"done": done, "total": total, "stage": stage}

