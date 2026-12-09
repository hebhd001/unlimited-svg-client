# -*- coding: utf-8 -*-
"""进程内共享状态。

这里的 dict / set 是跨线程共享的活对象：**只能原地修改，永远不要整体重新赋值**，
否则其它模块持有的旧引用会指向一个死对象，出现"状态明明写了却读不到"的问题。
"""
import os
import threading
import time

from .config import BASE

_lock = threading.Lock()

PROGRESS = {}

_prog_lock = threading.Lock()

# ---------------- 任务取消 / 单块超时 ----------------
# 关页面、点"停"、或者同一张图重跑时，浏览器那条 fetch 断了，但服务端的
# 推理线程还在跑——它会一直把这块的 30700 token 吐完（模型偶尔退化进死循环，
# 100 token/s 就是五分钟满血 GPU），从外部看就是"没在跑，GPU 却 99%"。
# 这里给每个任务留一个取消标记 + 正在读的 vLLM 连接，取消时直接把连接掐掉，
# vLLM 发现客户端断开就会立刻 abort，显存和算力马上回来。
CANCEL = set()                     # 已取消的 tid

BUSY = {}                          # tid -> 开始时间（正在跑的任务，含排队）

_inflight = {}                     # 线程 id -> {"r": 响应对象, "t0": 起, "tid", "killed", ...}

_inf_lock = threading.Lock()

LIVE = {}                          # tid -> 在途各块已收到字符数之和（给前端显示"还在长"）

LIVE_SVG = {}                      # tid -> {"svg", "chars", "t"} 生成过程中的中间快照

# 分块模式下，同一个 tid 下有好几块在同时长。LIVE_SVG 只能存一份"整图"，
# 所以这里按块留各自的"外壳"（clip + transform）和拼装函数：
#   LIVE_TILES[tid][jid] = {"defs","head","tail","inner"}   inner 是这块还没写完的内容
#   LIVE_COMPOSE[tid]     = fn(jid, 整稿文本) -> 拼好的整图 svg
# 拼装逻辑属于管道（只有它知道每块落在画布哪儿），所以由 pipeline 注册进来，
# 快照循环只管"有新版了就喊一声"。
LIVE_TILES = {}

LIVE_COMPOSE = {}

# tid -> {"x","y","w","h","up","n"} 生成过程中就已确定的切缝（画布坐标）。
# 切点在推理开始前就算好了（静线切点），所以不用等最后一个字节才告诉前端；
# 细分重切会往里追加新缝（原地 update，不要整体重新赋值）。
LIVE_CUTS = {}

_TL = threading.local()

class TileTimeout(Exception):
    """单块生成超时（多半是模型退化进坐标死循环）"""

class JobCanceled(Exception):
    """任务被取消（关页 / 重跑 / 点停），连接已被掐断"""

def _dump(prefix: str, data, ext: str) -> str:
    try:
        d = os.path.join(BASE, "logs", prefix)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, time.strftime("%Y%m%d-%H%M%S-") + f"{int(time.time()*1000)%1000}.{ext}")
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(p, mode, **({} if mode == "wb" else {"encoding": "utf-8"})) as f:
            f.write(data)
        return p
    except Exception:
        return ""

RESULTS = {}          # tid -> {"res": 结果, "ts": 时间}  大图异步任务的结果放这里

META = {}             # tid -> 原图名/尺寸/参数，保存历史时补进去

