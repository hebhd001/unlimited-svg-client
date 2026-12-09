# -*- coding: utf-8 -*-
"""vLLM 调用：流式接收、退化复读截断、超时与取消。

流式不是为了"边出边看"，而是为了拿到 token 级活动信号——非流式时看门狗
只能按总时长盲掐，正常任务也会被误杀。
"""
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.request

from .config import (DUP_EVERY, DUP_MAX_REPEAT, DUP_RUN, DUP_TOTAL_MIN,
                     DUP_UNIQ_MAX, DUP_WINDOW, LOOP_CHECK_EVERY, LOOP_CHECK_FROM,
                     LOOP_WINDOW, MAXTOK, MODEL, RP, STREAM, TILE_HARD, TILE_PRE,
                     TILE_STALL, VIS_EVERY, VIS_FROM, VIS_RUN, VLLM, WILD_K,
                     WILD_WINDOW)
from .jobs import _kill_rec
from .state import (CANCEL, JobCanceled, TileTimeout, _TL, _inf_lock,
                    _inflight)
from .svgutil import vis_count

def _why_msg(rec):
    what = {"pre": f"{rec['pre']:.0f}s 没有首字",
            "stall": f"出字后 {rec['stall']:.0f}s 无新增",
            "hard": f"超过硬上限 {rec['hard']:.0f}s",
            "loop": "退化复读",
            "dup": "在空转（翻来覆去画同一批元素）",
            "wild": "坐标画飞了",
            "blank": "画在画布外（屏上没有新增内容）",
            "cap": "输出到预算上限"}.get(rec.get("why"), "被掐断")
    return f"单块{what}（已出 {rec['chars']} 字符）"

_CTX = {"len": 0}


def _ctx_len() -> int:
    """问 vLLM 真实的 --max-model-len（缓存一次）。

    为什么要问：`max_tokens` 一旦大于 `max_model_len`，vLLM 直接 400
    `max_tokens cannot be greater than max_model_len`，**每一块**都失败、整张图报废。
    以前 MAXTOK 写死 30700（=32768−2068），把 --max-model-len 降到 16384 就全炸了。
    现在 config 用 CTX_LEN 推导，这里再从服务端兜一层：两边任一处改错都不会 400。
    """
    if _CTX["len"]:
        return _CTX["len"]
    try:
        u = urllib.parse.urlparse(VLLM)
        c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=10)
        c.request("GET", (u.path.rstrip("/") or "") + "/v1/models")
        d = json.loads(c.getresponse().read().decode("utf-8", "ignore"))
        c.close()
        _CTX["len"] = int(((d.get("data") or [{}])[0]).get("max_model_len") or 0)
    except Exception:
        _CTX["len"] = 0
    return _CTX["len"]

def call_vllm(data_url: str, temperature: float = 0.0, tid: str = "", live: bool = False,
              cap: int = 0, key=None, box=None, vis=None):
    """流式接收，返回 (文本, finish_reason, usage)。

    改 stream=True 的两个理由：
      1) 非流式时响应头要等整段生成完才发，服务端只看得见"连接还开着"，
         只好按总时长盲掐；流式之后每个 token 都过一遍，`last` 就是最后活动
         时间，看门狗才分得清"写得慢"和"真卡住"。
      2) 退化复读（' 0 0 0 0...'）能在第一秒就掐断，不用等它喷满 30700 token。
    live=True 时 _watchdog 会顺手把中间结果补成合法 SVG 推给前端，边画边看。
    """
    payload = {
        "model": MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": data_url}},
                {"type": "text", "text": "<image> SVG:"},
            ],
        }],
        "temperature": temperature,
        "top_p": 1,
        # 取「配置值」和「服务端上下文 − 输入预留」的较小者：本模型图像约 2048 token，
        # 预留 2068 与 config 里 CTX_LEN−2068 的算法一致。问不到就退回 MAXTOK。
        "max_tokens": (max(512, min(MAXTOK, _ctx_len() - 2068)) if _ctx_len() > 0 else MAXTOK),
        "top_k": 0,
        "repetition_penalty": RP,
        "stop": ["</svg>"],
    }
    if STREAM:
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}   # 否则 usage 永远是空的
    # 用 http.client 而不是 urlopen：连接要先登记再发请求，"取消"才掐得到东西
    u = urllib.parse.urlparse(VLLM)
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=1800)
    conn.connect()
    me = threading.get_ident()
    now = time.time()
    # 非流式看不到 token 级活动，stall/pre 判据对它没意义，只能靠 TILE_HARD 兜底
    rec = {"conn": conn, "r": None, "t0": now, "last": now,
           "tid": tid or getattr(_TL, "tid", ""), "key": key,
           "killed": False, "why": "",
           "seen": False, "chars": 0, "buf": [], "live": live,
           "snap_at": 0, "chk_at": 0, "wild_at": 0, "canvas": 0,
           "dup_at": 0, "dup_run": 0, "box": box,
           "vis_at": 0, "vis_n": -1, "vis_run": 0, "vis_box": vis,
           "pre": TILE_PRE if STREAM else 0,
           "stall": TILE_STALL if STREAM else 0,
           "hard": TILE_HARD, "cap": cap}
    with _inf_lock:
        _inflight[me] = rec
    finish, usage = None, {}
    try:
        conn.request("POST", u.path.rstrip("/") + "/v1/chat/completions",
                     body=json.dumps(payload).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        rec["r"] = resp
        if resp.status != 200:
            detail = resp.read().decode("utf-8", "ignore")[:400]
            raise RuntimeError(f"vLLM 返回 HTTP {resp.status}：{detail}")
        if not STREAM:
            # 非流式：一次读完整个响应。拿不到 token 级活动，也没有中途快照，
            # 只为对比实验 / 回滚保留这条路。
            body = json.loads(resp.read().decode("utf-8"))
            ch0 = (body.get("choices") or [{}])[0]
            dl = (ch0.get("message") or {}).get("content") or ""
            rec["buf"].append(dl)
            rec["chars"] = len(dl)
            rec["last"] = rec["t0"] = time.time()
            rec["seen"] = True
            finish = ch0.get("finish_reason")
            usage = body.get("usage") or {}
        else:
            for raw in resp:                   # 逐行读 SSE，被掐断时这里会抛
                if rec["killed"]:
                    break
                line = raw.decode("utf-8", "ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    j = json.loads(data)
                except ValueError:
                    continue
                if j.get("usage"):
                    usage = j["usage"]
                for ch in (j.get("choices") or []):
                    dl = (ch.get("delta") or {}).get("content") or ""
                    if dl:
                        rec["buf"].append(dl)
                        rec["chars"] += len(dl)
                        rec["last"] = time.time()
                        rec["seen"] = True
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
                # 流里能"立刻看出有病"的信号，都放在这里——等它吐完再判断，
                # 一张图就是几分钟的纯白烧（历史上 1x1 跑到 45000 字符才认输 20 次）。
                if (rec["chars"] >= 300
                        and rec["chars"] - rec["chk_at"] >= LOOP_CHECK_EVERY):
                    rec["chk_at"] = rec["chars"]
                    txt = "".join(rec["buf"])
                    bad = ""
                    # 退化复读：只查末尾窗口——"正在复读的"必然出现在最新输出里
                    if (LOOP_CHECK_FROM > 0 and rec["chars"] >= LOOP_CHECK_FROM
                            and _loop_at_tail(txt) is not None):
                        bad = "loop"
                    else:
                        # 坐标飞到画布外：这不是"画得慢"，是它已经不知道自己在画哪儿了，
                        # 再给它多少 token 都收不回来。
                        wv = _wild_at_tail(txt, rec)
                        if wv:
                            bad = "wild"
                            print(f"[web] 坐标越界 {wv:.0f}（画布 {rec['canvas']:.0f}，"
                                  f"第 {rec['chars']} 字符），掐断", flush=True)
                        elif (rec["chars"] >= DUP_WINDOW
                              and rec["chars"] - rec["dup_at"] >= DUP_EVERY):
                            # 空转：这段里翻来覆去就那几个元素，画了等于没画。
                            # 判据直接看流里的元素本身，不靠字符数/时长这类旁证。
                            rec["dup_at"] = rec["chars"]
                            tot, uniq, rep = _novelty_at_tail(txt)
                            if DUP_MAX_REPEAT and rep >= DUP_MAX_REPEAT:
                                # 同一个元素画到这个次数，已经不用再观察了
                                bad = "dup"
                                print(f"[web] 同一元素重复 {rep} 次（末尾 {DUP_WINDOW} "
                                      f"字符共 {tot} 个元素，第 {rec['chars']} 字符），"
                                      f"掐断", flush=True)
                            elif tot >= DUP_TOTAL_MIN and uniq <= DUP_UNIQ_MAX:
                                # 种类少但单种没到次数上限：可能是稀疏的空转，多观察几窗
                                rec["dup_run"] += 1
                                if rec["dup_run"] >= DUP_RUN:
                                    bad = "dup"
                                    print(f"[web] 空转：末尾 {DUP_WINDOW} 字符里 "
                                          f"{tot} 个元素只有 {uniq} 个不同（第 "
                                          f"{rec['chars']} 字符，连续 {rec['dup_run']} 次），"
                                          f"掐断", flush=True)
                            else:
                                rec["dup_run"] = 0
                    # 前几条都没响，才轮到"屏上没东西"。它比 wild 宽得多（看落在
                    # 画布内的图元增量，不看坐标数值），代价是要把当前稿解析一遍，
                    # 所以放在最后——正常图根本走不到这里。
                    if not bad and _vis_stall(txt, rec):
                        bad = "blank"
                    if bad:
                        with _inf_lock:
                            rec["killed"] = True
                            rec["why"] = bad
                        if bad == "loop":
                            print(f"[web] 退化复读（第 {rec['chars']} 字符），立即掐断", flush=True)
                        _kill_rec(rec)
                        break
                # 单块输出预算：喷到 cap 还没收尾，说明这张图的细节量已经超过
                # 一块能表达的上限，再等只会白烧时间——横竖要改切块。
                # 收尾判据要看足够长的尾巴：一个 delta 常常只有 1 个字符，
                # 只看最后 4 个 delta 连 "</svg>" 都放不下，会在快收尾时误杀。
                if (rec["cap"] and rec["chars"] >= rec["cap"]
                        and "</svg>" not in "".join(rec["buf"][-60:])):
                    with _inf_lock:
                        rec["killed"] = True
                        rec["why"] = "cap"
                    print(f"[web] 单块输出到 {rec['chars']} 字符预算上限，掐断改切块", flush=True)
                    _kill_rec(rec)
                    break
    except Exception:
        if rec["killed"]:
            if rec["tid"] and rec["tid"] in CANCEL:
                raise JobCanceled()
            raise TileTimeout(_why_msg(rec))
        raise
    finally:
        with _inf_lock:
            _inflight.pop(me, None)
        try:
            if rec["r"] is not None:
                rec["r"].close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass
    if rec["killed"]:
        if rec["tid"] and rec["tid"] in CANCEL:
            raise JobCanceled()
        raise TileTimeout(_why_msg(rec))
    text = "".join(rec["buf"])
    if finish is None and text:
        finish = "length"          # 连接正常收尾却没给 finish_reason，按截断处理
    if finish == "stop" and not text.rstrip().endswith("</svg>"):
        text = text.rstrip() + "\n</svg>"      # stop 序列本身不在返回文本里
    return text, finish, usage

# 退化复读的形状：同一个短 token 连续 80 次以上（' 0 0 0 0...' / ' 6 6 6...'）
_LOOP_RE = re.compile(r"\b(\S{1,6})\b(?:[ \t,]*\1\b){79,}")

def _loop_at_tail(text: str):
    """看起来正在退化复读 → 返回重复起点的绝对下标，否则 None。

    只扫末尾 LOOP_WINDOW 个字符：还在长的文本里，"正在退化的"必然在最新输出上，
    从头扫是白费 CPU（strip_loop 才是全文扫，那是事后用）。
    """
    tail = text[-LOOP_WINDOW:]
    m = _LOOP_RE.search(tail)
    if m is None:
        return None
    return len(text) - len(tail) + m.start()

# 只扫"本该是坐标/长度"的属性值：正文里的图号、尺寸标注（"12000"）不算数，
# 否则每一张带尺寸标注的图都会被误判成画飞了。
_COORD_ATTR = re.compile(r'\b(d|x|y|x1|y1|x2|y2|cx|cy|r|rx|ry|dx|dy|points'
                         r'|transform|translate|scale)\s*=\s*"([^"]{0,6000})"')
_NUM4 = re.compile(r"-?\d{4,}(?:\.\d+)?")

def _canvas_of(text: str, rec) -> float:
    """模型自己声明的画布边长：正常 1024，偶尔写 2048/4096。算过一次就记住。"""
    if rec.get("canvas"):
        return rec["canvas"]
    c = 1024.0
    try:
        head = text[:400]
        m = re.search(r'viewBox\s*=\s*"\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)', head)
        if m is None:
            m = re.search(r'\bwidth\s*=\s*"(\d+)', head)
        if m:
            c = float(m.group(1))
    except (ValueError, TypeError):
        c = 1024.0
    c = max(256.0, min(8192.0, c))
    rec["canvas"] = c
    return c

def _wild_at_tail(text: str, rec):
    """末尾这段里的最大坐标是否已经远超画布 → 返回那个值，否则 0。

    这是"它已经不知道自己在画哪儿"的硬信号（image210 那类把零件翻译到画布外的
    毛病就是它），和"画得慢"完全不同：再给它一万个 token 也收不回来。
    """
    tail = text[-WILD_WINDOW:]
    lim = _canvas_of(text, rec) * WILD_K
    worst = 0.0
    for _attr, val in _COORD_ATTR.findall(tail):
        for s in _NUM4.findall(val):
            try:
                v = abs(float(s))
            except ValueError:
                continue
            if v > worst:
                worst = v
    return worst if worst > lim else 0.0

# ---------------- 屏上有没有东西 ----------------
# 用户报的现象：状态栏字符数一直跳，屏幕上那一格始终空白。
# 这不是"画得慢"，是内容根本没落在可视区里。下面两条配合做判断。

def _busy_writing(text: str) -> bool:
    """末尾是不是正卡在一个"还没写完"的结构里。

    一条 path 的 d 可以写到几千字符，中途这段文本解析不出顶点；<defs>/<style>
    里本来就没有图元。这两种"看不到新增可见图元"是**解析看不见**，不是模型没画——
    不豁免就会把正在正常干活的块误杀（实测 test2_tracec 在 4000 字符处就是这种）。

    引号必须数全文，不能只数末尾窗口：窗口起点落在某个属性中间时，奇偶会
    稳定地偏成"正在写"，于是每窗都豁免、判据永不生效（实测 19 窗里 18 窗误豁免）。
    """
    if text.count('"') % 2:                      # 有属性值写到一半（最后的引号没闭合）
        return True
    low = text.lower()
    for tag in ("defs", "style", "clippath", "mask", "pattern", "marker", "symbol"):
        if low.rfind("<" + tag) > low.rfind("</" + tag):
            return True
    return False

def _vis_stall(text: str, rec) -> bool:
    """字符在涨，可落在画布里的图元一个不增 → 它是在画布外面画。

    判据只看"可见图元的增量"，不看坐标数值——这样 transform 推出画布、
    分块画到隔壁格、相对坐标累加漂移这三种都能抓到，而这些正是 _wild_at_tail
    的盲区（它只看字面数值是否超过画布 3 倍）。

    连续 VIS_RUN 窗才判：模型有时先摆一堆辅助线再画主体，一窗定生死会误杀。
    """
    if VIS_FROM <= 0 or rec["chars"] < VIS_FROM:
        return False
    if rec["chars"] - rec["vis_at"] < VIS_EVERY:
        return False
    rec["vis_at"] = rec["chars"]              # 无论这版能不能判，都推进检查点
    if _busy_writing(text):
        return False
    # 不做 _partial_svg 那套修复+XML 校验：vis_count 只是按标签扫属性，不要求结构
    # 合法，截断处的半个标签本来就会被跳过。实测结果两者完全一致（2707/1920/30000），
    # 而耗时只有 1/3~1/5 —— 这条判据每两三千字符就要跑一次，省的是 GIL。
    i = text.rfind("<svg")
    if i < 0:
        return False
    n = vis_count(text[i:], rec.get("vis_box"))
    prev = rec.get("vis_n", -1)
    rec["vis_n"] = n
    if prev < 0:                              # 第一版只建立基线
        return False
    if n > prev:
        rec["vis_run"] = 0
        return False
    rec["vis_run"] = rec.get("vis_run", 0) + 1
    if rec["vis_run"] < VIS_RUN:
        return False
    print(f"[web] 屏上无新增：第 {rec['chars']} 字符，落在画布内的图元停在 {n} 个"
          f"（连续 {rec['vis_run']} 次不增），掐断", flush=True)
    return True

# 一个"元素"= 一个完整的开始标签（属性一并算进去，作为它的身份）。
_TAG_RE = re.compile(r'<(?![/!])[a-zA-Z]+(?:"[^"]*"|\'[^\']*\'|[^>"\'])*>')

_WS_RE = re.compile(r"\s+")

def _novelty_at_tail(text: str):
    """末尾 DUP_WINDOW 字符的样式统计 → (元素总数, 唯一数, 单一元素最多重复几次)。

    这是"它还在往外画新东西吗"的直接度量。退化的时候人眼看到的就是这个：
    同一根线、同一个零件被反复描，坐标都不带变的。之所以不用"某元素出现 N 次"，
    是因为正常图纸里也确实有重复（齿轮齿、螺栓阵列），但那些重复元素之间
    至少有 translate 差异，算不同的元素；真正发病的是**一模一样**地重画。
    """
    cnt, tot = {}, 0
    for m in _TAG_RE.finditer(text[-DUP_WINDOW:]):
        k = _WS_RE.sub(" ", m.group(0))
        cnt[k] = cnt.get(k, 0) + 1
        tot += 1
    return tot, len(cnt), (max(cnt.values()) if cnt else 0)

