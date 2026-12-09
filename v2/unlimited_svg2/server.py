# -*- coding: utf-8 -*-
"""9030 的 HTTP 层：复用 1.0.0 的全部路由，只覆盖三处。

  /            注入 2.0.0 浮层的整页（其余交互与 1.0.0 完全一致）
  /health      版本改报 2.0.0-dev，并带切分开关状态
  /api/seg     新增：最近一次切点的统计（切断几个符号、多少同款）

POST 路由（/api/gen、/api/auto、/api/preview…）一个字不改，直接继承——
它们里面调的是 pipeline 的 run_tiled/run_single，而 bridge 已经把 pipeline 的
quiet_cuts 换成了 2.0.0 的实现，所以出图链路自动走新切点。
"""
import io
import json
import re
import time
import urllib.request
from http.server import ThreadingHTTPServer

from PIL import Image

from unlimited_svg import __version__ as V1_VERSION
from unlimited_svg.config import VLLM
from unlimited_svg.server import Handler as V1Handler
from unlimited_svg.state import BUSY, _inflight

from . import __version__, bridge, preview as pv
from .config import PORT, SEG_ON
from .frontend import HTML
from .seg import CFG, stats_json


class Handler(V1Handler):
    server_version = f"UnlimitedSVGWeb/{__version__}"

    def _health(self):
        try:
            with urllib.request.urlopen(f"{VLLM}/v1/models", timeout=8) as r:
                models = json.loads(r.read().decode("utf-8"))
            busy = {k: round(time.time() - v, 1) for k, v in BUSY.items()}
            self._json({"ok": True, "vllm": "up",
                        "version": __version__, "v1": V1_VERSION,
                        "seg": bridge.status(), "seg_on": SEG_ON,
                        "seg_cfg": self._cfg_json(), "models": models.get("data", []),
                        "busy": busy, "inflight": len(_inflight)})
        except Exception as e:
            busy = {k: round(time.time() - v, 1) for k, v in BUSY.items()}
            self._json({"ok": False, "vllm": "down",
                        "version": __version__, "v1": V1_VERSION,
                        "seg": bridge.status(), "seg_on": SEG_ON,
                        "seg_cfg": self._cfg_json(), "error": str(e), "busy": busy,
                        "inflight": len(_inflight)}, 503)

    def _cfg_json(self):
        return dict(mode=CFG["mode"], win=round(CFG["win"] * 100),
                    block=bool(CFG["block"]))

    def _segcfg(self):
        """调切分参数。GET 读、POST(带 query) 写。

        没有鉴权、也不做多用户隔离——这台服务是单人使用的，BUSY 已经把推理
        串成一次一个，模块级参数不会串到别人的任务上。
        """
        q = self.path.split("?", 1)[1] if "?" in self.path else ""
        m = re.search(r"(?:^|&)mode=(\d)", q)
        if m:
            CFG["mode"] = 2 if int(m.group(1)) == 2 else 1
        m = re.search(r"(?:^|&)win=(\d+)", q)
        if m:
            CFG["win"] = max(0.04, min(0.40, int(m.group(1)) / 100.0))
        m = re.search(r"(?:^|&)blk=([01])", q)
        if m:
            CFG["block"] = m.group(1) == "1"
        print(f"[v2] 切分参数 mode={CFG['mode']} win=±{CFG['win']:.0%} "
              f"block={CFG['block']}", flush=True)
        self._json({"ok": True, "cfg": self._cfg_json(), "seg_on": SEG_ON})

    def _cuts(self):
        """POST 一张图 → 两套切点 + 并排对比图。不跑模型，秒回。"""
        try:
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                self._json({"ok": False, "error": "没有收到图片"}, 400)
                return
            raw = self.rfile.read(n)
            im = Image.open(io.BytesIO(raw))
            im = im.convert("RGB")
            # 大图先缩到长边 3000 再算：预览只用来"看线在哪儿"，
            # 原图坐标没有意义，缩完还能把一次请求压到 1~2 秒。
            if max(im.size) > 3000:
                im.thumbnail((3000, 3000), Image.LANCZOS)
            mc = re.search(r"(?:^|&)cell=(\d+)", q)
            cell = max(256, min(4096, int(mc.group(1)))) if mc else 1024
            mw = re.search(r"(?:^|&)win=(\d+)", q)
            win = max(0.04, min(0.40, int(mw.group(1)) / 100.0)) if mw else None
            mb = re.search(r"(?:^|&)blk=([01])", q)
            blk = (mb.group(1) != "0") if mb else True
            j = pv.compare(im, cell, win, blk)
            self._json({"ok": True, "version": __version__,
                        "cfg": self._cfg_json(), **j})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        if self.path.startswith("/api/cuts"):
            self._cuts()
            return
        if self.path.startswith("/api/segcfg"):
            self._segcfg()
            return
        super().do_POST()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/health":
            self._health()
        elif path == "/api/segcfg":
            self._json({"ok": True, "cfg": self._cfg_json(), "seg_on": SEG_ON})
        elif path == "/api/seg":
            self._json({"ok": True, "version": __version__,
                        "bridge": bridge.status(), "cfg": self._cfg_json(),
                        "data": stats_json()})
        elif path in ("/api", "/api/docs"):
            doc = (
                f"Unlimited-SVG 2.0.0（内容感知切分）开放接口\n"
                f"\n"
                f"与 1.0.0 的接口完全一致，唯一区别是切点由内容决定：\n"
                f"  先按连通域给墨迹定价（图框 0 / 闭合符号 10 / 小图元 6 / 长线 1），\n"
                f"  再在计划切点 ±{bridge.status()['seg_win']:.0%} 内找穿墨最少、\n"
                f"  且不从符号外接框里穿过的位置。\n"
                f"\n"
                f"GET  /health     vLLM 是否在线 + 切分开关 + busy/inflight\n"
                f"GET  /api/seg    最近一次切点统计（前端浮层用它）\n"
                f"GET  /api/segcfg 读切分参数（mode/win/block）\n"
                f"POST /api/segcfg?mode=2&win=18&blk=1   写切分参数（下次生成生效）\n"
                f"POST /api/cuts   只算切点，不跑模型：回两套切点 + 并排对比图\n"
                f"POST /api/auto   整图转 SVG（自动选块）\n"
                f"POST /api/gen    按参数转 SVG（tiles / cell / t / dn / crop…）\n"
                f"POST /cancel     掐断在途请求\n"
                f"\n"
                f"例：\n"
                f"  curl -X POST --data-binary @a.jpg 'http://HOST:{PORT}/api/auto' -o a.svg\n"
                f"  curl -X POST --data-binary @a.jpg 'http://HOST:{PORT}/api/gen?cell=512&t=0' -o a.svg\n"
            )
            self._send(doc.encode("utf-8"), "text/plain; charset=utf-8")
        else:
            super().do_GET()


def main():
    bridge.install()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[v2] http://0.0.0.0:{PORT}  →  {VLLM}  (2.0.0-dev, 底层 1.0.0)", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
