# -*- coding: utf-8 -*-
"""9030 的 HTTP 层：复用 1.0.0 的全部路由，只覆盖三处。

  /            注入 2.0.0 浮层的整页（其余交互与 1.0.0 完全一致）
  /health      版本改报 2.0.0-dev，并带切分开关状态
  /api/seg     新增：最近一次切点的统计（切断几个符号、多少同款）

POST 路由（/api/gen、/api/auto、/api/preview…）一个字不改，直接继承——
它们里面调的是 pipeline 的 run_tiled/run_single，而 bridge 已经把 pipeline 的
quiet_cuts 换成了 2.0.0 的实现，所以出图链路自动走新切点。
"""
import json
import time
import urllib.request
from http.server import ThreadingHTTPServer

from unlimited_svg import __version__ as V1_VERSION
from unlimited_svg.config import VLLM
from unlimited_svg.server import Handler as V1Handler
from unlimited_svg.state import BUSY, _inflight

from . import __version__, bridge
from .config import PORT, SEG_ON
from .frontend import HTML
from .seg import stats_json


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
                        "models": models.get("data", []),
                        "busy": busy, "inflight": len(_inflight)})
        except Exception as e:
            busy = {k: round(time.time() - v, 1) for k, v in BUSY.items()}
            self._json({"ok": False, "vllm": "down",
                        "version": __version__, "v1": V1_VERSION,
                        "seg": bridge.status(), "seg_on": SEG_ON,
                        "error": str(e), "busy": busy,
                        "inflight": len(_inflight)}, 503)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/health":
            self._health()
        elif path == "/api/seg":
            self._json({"ok": True, "version": __version__,
                        "bridge": bridge.status(), "data": stats_json()})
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
