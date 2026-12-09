# -*- coding: utf-8 -*-
"""HTTP 层：路由与请求处理，以及进程入口。

只做三件事：解析请求、调 pipeline、写响应。任何图像或 SVG 处理逻辑都不应
写在这个文件里——需要新能力就往下面的层加。
"""
import io
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageOps

from . import __version__
from .config import DEFAULT_UP, MAX_TILES, MAX_UPLOAD, PORT, VLLM
from .frontend import HTML
from .history import (HIST_DIR, _safe_id, hist_delete, hist_dl_name, hist_list,
                      hist_meta, hist_save, hist_zip)
from .imaging import _parse_denoise, _parse_rot, flatten_alpha, preview_grid, rot_raw
from .jobs import cancel_job, job_begin, job_end
from .pipeline import run_single, run_tiled
from .state import (BUSY, CANCEL, LIVE, LIVE_CUTS, LIVE_SVG, PROGRESS, RESULTS,
                    _dump,
                    _inflight, _lock)
from .tiling import pick_grid

class Handler(BaseHTTPRequestHandler):
    server_version = f"UnlimitedSVGWeb/{__version__}"

    def log_message(self, fmt, *args):
        print(f"[web] {self.address_string()} {fmt % args}", flush=True)

    def _send(self, body: bytes, ctype: str, code: int = 200, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")   # 供三方网页调用
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", code)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path in ("/api", "/api/docs"):
            doc = (
                "图片 → SVG 开放接口（网页版文档：http://<HOST>:9040/#api）\n"
                "\n"
                "POST /api/auto      全自动：按 1024 切块 + 自动判断要不要降噪\n"
                "POST /api/gen       指定参数：tiles=auto|1|2x2|4x4 / t=0~0.8 / dn=auto|0~7\n"
                "                    / bil=5,25,25 / nlm=8,10,7,21 / order=bn|nb\n"
                "                    / crop=0|1 / ov=0.02|ovp=32 / name=xxx\n"
                "\n"
                "两个接口都是：请求体直接放图片二进制（image/png、image/jpeg…），返回 image/svg+xml 本体。\n"
                "可选 query：t（温度，默认 0）、crop=0（不裁白边）、ov（块间重叠比例，默认 0.02）、\n"
                "          ovp（块间重叠像素，优先于 ov）、name（历史里显示的名字）、\n"
                "响应头带 X-Svg-Grid / X-Svg-Tokens / X-Svg-Sec / X-Svg-Id。\n"
                "\n"
                "GET  /health        vLLM 是否在线 + busy/inflight（两个都空才是真空闲）\n"
                "POST /cancel?id=…   掐断该任务的在途请求（不带 id = 全部），GPU 立刻回落\n"
                "\n"
                "失败时返回 JSON：{\"ok\":false,\"error\":\"...\"}，状态码 4xx/5xx。\n"
                "\n"
                "例：\n"
                "  curl -X POST --data-binary @a.jpg 'http://HOST:9040/api/auto' -o a.svg\n"
                "  curl -X POST --data-binary @a.jpg 'http://HOST:9040/api/gen?tiles=2x2&t=0&dn=6' -o a.svg\n"
                "  curl -X POST --data-binary @a.jpg 'http://HOST:9040/api/gen?bil=5,25,25&nlm=8,10,7,21&order=bn' -o a.svg\n"
            )
            self._send(doc.encode("utf-8"), "text/plain; charset=utf-8")
        elif self.path == "/health":
            try:
                with urllib.request.urlopen(f"{VLLM}/v1/models", timeout=8) as r:
                    models = json.loads(r.read().decode("utf-8"))
                # busy/inflight 用来回答"我明明没在跑，为什么 GPU 是满的"：
                # 这里不为 0 就说明服务端还有任务或 vLLM 请求没退干净。
                busy = {k: round(time.time() - v, 1) for k, v in BUSY.items()}
                self._json({"ok": True, "vllm": "up", "version": __version__,
                            "models": models.get("data", []),
                            "busy": busy, "inflight": len(_inflight)})
            except Exception as e:
                self._json({"ok": False, "vllm": "down", "version": __version__,
                            "error": str(e),
                            "busy": sorted(BUSY), "inflight": len(_inflight)}, 503)
        elif self.path.startswith("/debug"):
            # 线程栈转储：卡住的时候不用装 py-spy，直接看每个线程停在哪儿
            import traceback
            import sys
            out = [f"# threads={threading.active_count()} "
                   f"inflight={len(_inflight)} busy={list(BUSY)} "
                   f"cancel={sorted(CANCEL)}"]
            for k, v in _inflight.items():
                out.append(f"  inflight[{k}] tid={v['tid']} "
                           f"age={time.time() - v['t0']:.1f}s killed={v['killed']}")
            for tid_, fr in sys._current_frames().items():
                st = traceback.extract_stack(fr)
                out.append(f"--- thread {tid_} n={len(st)}")
                for f in st[-6:]:
                    out.append(f"    {f.filename.split('/')[-1]}:{f.lineno} {f.name}() "
                               f"| {f.line}")
            self._send("\n".join(out).encode("utf-8"), "text/plain; charset=utf-8")
        elif self.path.startswith("/cancel"):
            # 关页 / 重跑 / 点"停"时前端喊一声，立刻断掉在途的 vLLM 请求
            m = re.search(r"id=([\w.-]+)", self.path)
            tid = m.group(1) if m else None
            n = cancel_job(tid)
            self._json({"ok": True, "canceled": tid or "all", "killed": n})
        elif self.path.startswith("/history"):
            self._history_get()
        elif self.path.startswith("/progress"):
            m = re.search(r"id=([\w.-]+)", self.path)
            tid = m.group(1) if m else None
            out = {"ok": True, "progress": PROGRESS.get(tid) if tid else None}
            if tid and tid in LIVE:
                # 还在长多少字：前端拿它显示"已生成 3.2k 字符"，不再只有秒数在跳
                out["progress"] = dict(out["progress"] or {})
                out["progress"]["live_chars"] = LIVE[tid]
            lv = LIVE_SVG.get(tid) if tid else None
            if lv:
                out["live"] = lv                 # {svg, chars, t}：生成中的中间稿
            cq = LIVE_CUTS.get(tid) if tid else None
            if cq:
                # 生成中就已确定的切缝：前端拿到就画，不必等最终结果
                out["cuts"] = cq
            r = RESULTS.get(tid) if tid else None
            if r:
                out["result"] = r["res"]          # 保留不删，便于刷新后重取
            # 服务重启后任务线程就没了，PROGRESS/RESULTS 都是空的。
            # 明确告诉前端"没见过这个 id"，前端才能立刻收手，而不是傻等。
            # BUSY 也算"认识"：排队等 _lock 的那几分钟里 PROGRESS 可能还没
            # 铺开，把它判成"不存在"会让批量把整队图当成失败、继续猛发下一张。
            out["known"] = bool(tid and (tid in PROGRESS or tid in RESULTS or tid in BUSY))
            self._json(out)
        else:
            self._send(b"not found", "text/plain", 404)

    def _history_get(self):
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/history", "/history/"):
            self._json({"ok": True, "items": hist_list()})
        elif u.path == "/history/zip":
            q = urllib.parse.parse_qs(u.query)
            ids = [x for x in (q.get("ids", [""])[0] or "").split(",") if x]
            data = hist_zip(ids or None)
            self._send(data, "application/zip", 200,
                       {"Content-Disposition": 'attachment; filename="svg-history.zip"'})
        elif u.path.startswith("/history/") and u.path.endswith(".src.png"):
            tid = _safe_id(u.path[len("/history/"):-len(".src.png")])
            p = os.path.join(HIST_DIR, tid + ".src.png")
            if not os.path.exists(p):
                self._send(b"not found", "text/plain", 404)
                return
            with open(p, "rb") as f:
                self._send(f.read(), "image/png", 200)
        elif u.path.startswith("/history/") and u.path.endswith(".svg"):
            tid = _safe_id(u.path[len("/history/"):-4])
            p = os.path.join(HIST_DIR, tid + ".svg")
            if not os.path.exists(p):
                self._send(b"not found", "text/plain", 404)
                return
            with open(p, "rb") as f:
                body = f.read()
            hdr = {}
            if "dl=1" in u.query:
                # 用原图名 + 短 uuid，别只给一串 tid —— 批量导出后认不出是哪张
                nm = tid
                try:
                    with open(os.path.join(HIST_DIR, tid + ".json"), encoding="utf-8") as f:
                        nm = json.load(f).get("name") or tid
                except Exception:
                    pass
                hdr["Content-Disposition"] = (
                    'attachment; filename="%s"' % hist_dl_name(nm, tid))
            self._send(body, "image/svg+xml; charset=utf-8", 200, hdr)
        else:
            self._send(b"not found", "text/plain", 404)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()

    def do_POST(self):
        if self.path.startswith("/cancel"):
            m = re.search(r"id=([\w.-]+)", self.path)
            tid = m.group(1) if m else None
            self._json({"ok": True, "canceled": tid or "all", "killed": cancel_job(tid)})
            return
        if self.path.startswith("/preview"):
            try:
                q = self.path.split("?", 1)[1] if "?" in self.path else ""
                m = re.search(r"crop=(\d)", q)
                crop = (m.group(1) != "0") if m else True
                # 预览图按前端窗口宽度出图，宽屏下放大看网格不糊
                mw = re.search(r"w=(\d+)", q)
                maxw = max(600, min(2400, int(mw.group(1)))) if mw else 1360
                mu = re.search(r"(?:^|&)up=(\d+)", q)
                up = max(1, min(8, int(mu.group(1)))) if mu else DEFAULT_UP
                mv = re.search(r"(?:^|&)ov=([\d.]+)", q)
                ovr = float(mv.group(1)) if mv else None
                mp = re.search(r"(?:^|&)ovp=(\d+)", q)
                ovpx = int(mp.group(1)) if mp else None
                # 切法要跟下拉框一致，不然选了 3x3 预览还画 1x1 的框。
                # 注：前端发的是 tiles=3（方阵简写），只认 tiles=3x3 的话这条正则
                # 会漏掉，预览就一直按 auto 算成 1 块 —— 图上写着"整图 1 块·不切"，
                # 实际却按 3x3 跑，两者对不上。
                mt = re.search(r"tiles=(\d+)(?:x(\d+))?", q)
                if mt:
                    a = max(1, min(64, int(mt.group(1))))
                    b = max(1, min(64, int(mt.group(2)))) if mt.group(2) else a
                    fgrid = (a, b)
                else:
                    fgrid = None
                # cell=1024|512|256：每块吃多少原生像素（新口径，块尺寸是长度不是"几乘几"）
                mc = re.search(r"(?:^|&)cell=(\d+)", q)
                fcell = max(256, min(4096, int(mc.group(1)))) if mc else None
                md = re.search(r"(?:^|&)dn=([^&]+)", q)
                dnspec = None
                if md:
                    v = urllib.parse.unquote(md.group(1))
                    if v in ("0", "off", ""):
                        dnspec = None                  # 明确关掉，不给对比层
                    elif v == "auto":
                        dnspec = "auto"                # 用体检结论
                    elif re.search(r"(?:^|&)(bil|nlm)=", q):
                        dnspec = _parse_denoise(q, "auto")   # 自定义参数
                    else:
                        try:
                            dnspec = int(v) if int(v) > 0 else "auto"
                        except Exception:
                            dnspec = "auto"
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0:
                    self._json({"ok": False, "error": "没有收到图片"}, 400)
                    return
                raw = rot_raw(self.rfile.read(n), _parse_rot(q))
                self._json(preview_grid(raw, crop, maxw, up, ovr, ovpx, fgrid, dnspec,
                                        cell=fcell))
            except Exception as e:
                import traceback
                traceback.print_exc()
                self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return
        if self.path.startswith("/history/del"):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                ids = body.get("ids") or ([body["id"]] if body.get("id") else [])
                cnt = hist_delete(ids)
                self._json({"ok": True, "removed": cnt, "items": hist_list()})
            except Exception as e:
                self._json({"ok": False, "error": str(e)}, 500)
            return
        # ---------- 开放接口：直接回 SVG 本体，给三方调用 ----------
        #   POST /api/auto        全自动：按 1024 切块 + 自己判断要不要降噪
        #   POST /api/gen?…       指定参数：tiles=4x4&t=0&dn=auto|6|bil=5,25,25&order=bn
        if self.path.startswith("/api/auto") or self.path.startswith("/api/gen"):
            try:
                q = self.path.split("?", 1)[1] if "?" in self.path else ""
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0:
                    self._json({"ok": False,
                                "error": "请求体为空：把图片二进制直接 POST 上来"}, 400)
                    return
                raw = rot_raw(self.rfile.read(n), _parse_rot(q))
                auto = self.path.startswith("/api/auto")

                m = re.search(r"(?:^|&)t=([\d.]+)", q)
                temp = float(m.group(1)) if m else 0.0
                crop = not re.search(r"(?:^|&)crop=0", q)
                m = re.search(r"(?:^|&)ov=([\d.]+)", q)
                ov = float(m.group(1)) if m else None
                m = re.search(r"(?:^|&)ovp=(\d+)", q)
                ovp = int(m.group(1)) if m else None     # 绝对像素重叠，优先于 ov
                m = re.search(r"(?:^|&)name=([^&]*)", q)
                name = urllib.parse.unquote(m.group(1)) if m else ""
                dn = "auto" if auto else _parse_denoise(q, "auto")

                mu = re.search(r"(?:^|&)up=(\d+)", q)
                up = max(1, min(8, int(mu.group(1)))) if mu else DEFAULT_UP
                mk = re.search(r"(?:^|&)upk=(nn|lz)", q)
                upk = mk.group(1) if mk else "lz"     # 放大核：lz=Lanczos，nn=最近邻（像素级无损）

                # cell=每块原生像素（1024/768/512/256），块数由它从左上角步进铺出来
                mc = re.search(r"(?:^|&)cell=(\d+)", q)
                fcell = max(256, min(4096, int(mc.group(1)))) if mc else 0
                grid = None
                if not auto:
                    m = re.search(r"(?:^|&)tiles=(\d+)(?:x(\d+))?", q)
                    if m:
                        c = max(1, min(64, int(m.group(1))))
                        r = max(1, min(64, int(m.group(2) or c)))
                        grid = (c, r)
                W, H = Image.open(io.BytesIO(raw)).size
                if grid is None:
                    grid = pick_grid(W * H, W, H, fcell, up=up)

                if grid[0] * grid[1] > MAX_TILES:
                    self._json({"ok": False, "error": "要切 %d 块，超过上限 %d 块"
                                                     % (grid[0] * grid[1], MAX_TILES)}, 400)
                    return
                tid = "api" + str(int(time.time() * 1000))[-10:]
                hist_meta(tid, name or "api", W, H, temp, dn, "%dx%d" % grid)
                t0 = time.time()
                res = infer_job(raw, temp, tid, dn, crop, grid, ov, up, upk, ovp, cell=fcell)
                if not res.get("ok"):
                    self._json({"ok": False,
                                "error": res.get("error") or "生成失败"}, 502)
                    return
                res["sec"] = round(time.time() - t0, 1)
                res["src"] = "%dx%d" % (W, H)
                hist_save(tid, res, raw)
                print(f"[api] {W}x{H} {grid[0]}x{grid[1]} {res['sec']}s "
                      f"{len(res['svg'])}B id={tid}", flush=True)
                self._send(res["svg"].encode("utf-8"),
                           "image/svg+xml; charset=utf-8", 200,
                           {"X-Svg-Grid": "%dx%d" % grid,
                            "X-Svg-Tokens": str(res.get("tokens") or 0),
                            "X-Svg-Sec": str(res["sec"]),
                            "X-Svg-Stitch": str(res.get("stitch") or 0),
                            "X-Svg-Id": tid})
            except Exception as e:
                import traceback
                traceback.print_exc()
                self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            return

        if not self.path.startswith("/api/svg"):
            self._send(b"not found", "text/plain", 404)
            return
        try:
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            m = re.search(r"t=([0-9.]+)", q)
            temp = float(m.group(1)) if m else 0.0
            m = re.search(r"id=([\w.-]+)", q)
            tid = m.group(1) if m else ""
            m = re.search(r"grid=(\d+)x(\d+)", q)
            grid = (int(m.group(1)), int(m.group(2))) if m else None
            m = re.search(r"ov=([0-9.]+)", q)
            ov = float(m.group(1)) if m else None
            m = re.search(r"ovp=(\d+)", q)
            ovp = int(m.group(1)) if m else None         # 绝对像素重叠，优先于 ov
            m = re.search(r"dn=(\d|auto)", q)
            if m and m.group(1) == "auto":
                dn = "auto"                       # 交给每张图自己判断（批量也能各自适配）
            elif m:
                dn = int(m.group(1))
            else:
                dn = "auto"                       # 不指定就按图判断：干净的原图别乱滤
            dn = _parse_denoise(q, dn)            # 有 bil= / nlm= 就走自定义组合
            m = re.search(r"crop=(\d)", q)
            crop = (m.group(1) != "0") if m else True   # 默认裁白边，crop=0 关闭
            mu = re.search(r"(?:^|&)up=(\d+)", q)
            up = max(1, min(8, int(mu.group(1)))) if mu else DEFAULT_UP
            mk = re.search(r"(?:^|&)upk=(nn|lz)", q)
            upk = mk.group(1) if mk else "lz"
            m = re.search(r"rp=([\d.]+)", q)
            if m:
                globals()["RP"] = max(1.0, min(2.0, float(m.group(1))))
            if grid is None:
                m = re.search(r"tiles=(\d+)(?:x(\d+))?", q)
                if m:
                    a = max(1, min(64, int(m.group(1))))
                    b = max(1, min(64, int(m.group(2)))) if m.group(2) else a
                    grid = (a, b)     # tiles=4 → 4x4；tiles=5x4 → 5 列 4 行（旧接口）
            # cell=1024|512|256：每块吃多少原生像素。块尺寸是长度不是"几乘几"，
            # 同一张图选同一个值块大小才稳定；下限 256，再小模型没有增益。
            mc = re.search(r"(?:^|&)cell=(\d+)", q)
            fcell = max(256, min(4096, int(mc.group(1)))) if mc else 0

            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                self._json({"ok": False, "error": "没有收到图片数据"}, 400)
                return
            if n > MAX_UPLOAD:
                self._json({"ok": False,
                            "error": f"文件 {n/1024/1024:.0f}MB 超过上限 "
                                     f"{MAX_UPLOAD/1024/1024:.0f}MB，请先转成 JPEG"}, 413)
                return
            raw = rot_raw(self.rfile.read(n), _parse_rot(q))
            _dump("uploads", raw, "png")          # 留一份，方便复现问题
            t0 = time.time()

            W, H = Image.open(io.BytesIO(raw)).size      # 只读文件头，不解码
            if grid is None:
                grid = pick_grid(W * H, W, H, fcell, up=up)
            cols, rows = grid
            if cols * rows > MAX_TILES:
                self._json({"ok": False, "error": "要切 %d 块，超过上限 %d 块，请降低放大倍率或切块数"
                                                 % (cols * rows, MAX_TILES)}, 400)
                return
            m = re.search(r"name=([^&]*)", q)
            fname = urllib.parse.unquote(m.group(1)) if m else ""
            hist_meta(tid, fname, W, H, temp, dn, f"{cols}x{rows}")
            print(f"[web] {W}x{H} ({W*H/1e6:.1f}MP) 切 {cols}x{rows}，temp={temp}", flush=True)

            # 块数 >=6 就走后台任务：同步等 80 分钟，浏览器一断全废。
            if cols * rows >= 6:
                RESULTS.pop(tid, None)
                threading.Thread(
                    target=job_runner,
                    args=(raw, temp, tid, dn, crop, (cols, rows), ov, W, H, up, upk,
                          ovp, fcell),
                    daemon=True).start()
                print(f"[web] 已转后台任务 {tid}  {cols}x{rows}={cols*rows} 块", flush=True)
                self._json({"ok": True, "async": True, "id": tid,
                            "grid": f"{cols}x{rows}", "total": cols * rows}, 200)
                return
            res = infer_job(raw, temp, tid, dn, crop, (cols, rows), ov, up, upk, ovp,
                            cell=fcell)
            if res.get("canceled"):
                print(f"[web] {tid} 已取消，不存历史", flush=True)
                self._json(res, 499)
                return
            if res.get("ok"):
                res["sec"] = round(time.time() - t0, 1)
                res["src"] = f"{W}x{H}"
                res["hist"] = hist_save(tid, res, raw)
                print(f"[web] 完成 {res['sec']}s  {len(res['svg'])} bytes  "
                      f"grid={res.get('grid')}", flush=True)
            self._json(res, 200 if res.get("ok") else 500)
        except urllib.error.URLError as e:
            self._json({"ok": False, "error": f"vLLM 连不上: {e}"}, 503)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

def infer_job(raw, temp, tid, dn, crop, grid, ov, up: int = DEFAULT_UP, upk: str = "lz",
              ovp: int = None, cell: int = 0):
    """单次推理（含切块）。抽出来是为了能被后台线程调用。"""
    cols, rows = grid
    job_begin(tid, cols * rows)
    try:
        with _lock:
            # 排队期间就被取消的，必须在这里拦住。
            # 这个锁是全局的（同一时刻只跑一张，免得两块图抢 GPU 谁也跑不快），
            # 所以"点了停止"的那张很可能还没轮到、正卡在这行等锁：
            # 此时它的在途请求一个都没有（/cancel 返回 killed=0），掐断无从谈起，
            # 只能靠这个标记。以前这里不判，任务照样把整张图跑完、还存进历史，
            # 用户看到的就是"点了停止，结果照出来"。
            if tid and tid in CANCEL:
                print(f"[web] {tid} 排队期间已取消，直接收工", flush=True)
                return {"ok": False, "error": "已取消", "canceled": True}
            if cols * rows == 1:
                r = run_single(raw, temp, tid, dn, crop)
                if not r.get("retry_grid"):
                    return r
                # 整图不切收敛不住（超时 / 撞上限）→ 按 2x2 重跑，
                # 每块只有一半边长、token 少一个量级，成功率完全不同。
                # 这一条走的是老的均分口径（cell=0）：它是兜底，图的是"一定切成 4 块"，
                # 用块尺寸口径算出来的块数可能还是 1 块，等于没降级。
                cols, rows = r["retry_grid"]
                cell = 0
                print(f"[web] 1x1 降级为 {cols}x{rows} 重跑", flush=True)
            im = Image.open(io.BytesIO(raw))
            im.load()                            # 切块必须全解码，保细节
            # 巨图（50000×30000 ≈ 4.5GB）经不起多余拷贝：
            # 方向正常且已是 RGB 时就地复用，不 convert 也不 transpose。
            if im.getexif().get(0x0112, 1) not in (1, None):
                im = ImageOps.exif_transpose(im)
            if im.mode != "RGB":
                im = flatten_alpha(im)
            try:
                return run_tiled(im, cols, rows, temp, tid, dn, ov, up=up, upk=upk, ovp=ovp,
                             cell=cell)
            finally:
                del im
    except Exception:
        # 取消时掐断 socket，抛上来的是 URLError/BrokenPipe 之类，
        # 不该记成"推理失败"500：统一归成 canceled，前端才好说"已停止"。
        if tid and tid in CANCEL:
            return {"ok": False, "error": "已取消", "canceled": True}
        raise
    finally:
        job_end(tid)

def job_runner(raw, temp, tid, dn, crop, grid, ov, W, H, up: int = DEFAULT_UP, upk: str = "lz",
               ovp: int = None, cell: int = 0):
    """后台线程：跑完把结果塞进 RESULTS，前端靠轮询取走。

    大图要跑几十块（5 万像素约 1581 块 ≈ 80 分钟），同步请求一旦断开
    全部作废；放后台线程后，关掉网页再打开也能凭 id 取回结果。
    """
    t0 = time.time()
    try:
        res = infer_job(raw, temp, tid, dn, crop, grid, ov, up, upk, cell=cell)
    except Exception as e:
        import traceback
        traceback.print_exc()
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if res.get("ok"):
        res["sec"] = round(time.time() - t0, 1)
        res["src"] = f"{W}x{H}"
        res["hist"] = hist_save(tid, res, raw)
        print(f"[web] 完成(async) {res['sec']}s  {len(res['svg'])} bytes  "
              f"grid={res.get('grid')}", flush=True)
    RESULTS[tid] = {"res": res, "ts": time.time()}
    # 顺手清理 2 小时前的结果，避免内存一直涨
    now = time.time()
    for k in [k for k, v in RESULTS.items() if now - v["ts"] > 7200]:
        RESULTS.pop(k, None)

def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[web] http://0.0.0.0:{PORT}  →  {VLLM}", flush=True)
    srv.serve_forever()

