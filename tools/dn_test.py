"""在服务器侧做多种去噪预处理，再打本机 9040 接口，比较标签识别准确率。

用法（在服务器 venv 里跑）：
    venv/bin/python tools/dn_test.py /tmp/test2.jpg baseline,median,bilateral,nlmeans
把每种的 SVG 以 base64 打印出来，本地解码后渲染对比。
"""
import base64
import io
import json
import sys
import time
import urllib.request

import cv2
import numpy as np

SRC = sys.argv[1] if len(sys.argv) > 1 else "/tmp/test2.jpg"
VARIANTS = (sys.argv[2] if len(sys.argv) > 2 else "baseline,median,bilateral,nlmeans").split(",")
API = "http://127.0.0.1:9040/api/svg?t=0"


def pre(img, name):
    if name == "baseline":
        return img
    if name == "median":                       # 3x3 中值，去掉椒盐/JPEG 斑点
        return cv2.medianBlur(img, 3)
    if name == "bilateral":                    # 保边去噪，最温和
        return cv2.bilateralFilter(img, 5, 25, 25)
    if name == "nlmeans":                      # 非局部均值，最强但也最慢
        return cv2.fastNlMeansDenoisingColored(img, None, 5, 5, 7, 21)
    if name == "nlmeans_light":
        return cv2.fastNlMeansDenoisingColored(img, None, 3, 3, 5, 15)
    raise SystemExit("未知变体 " + name)


raw = cv2.imdecode(np.fromfile(SRC, dtype=np.uint8), cv2.IMREAD_COLOR)
print(f"# 原图 {raw.shape[1]}x{raw.shape[0]}", flush=True)
for v in VARIANTS:
    out = pre(raw, v)
    ok, buf = cv2.imencode(".png", out)
    png = buf.tobytes()
    t0 = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(
                API, data=png, headers={"Content-Type": "image/png"}), timeout=3600) as r:
            d = json.loads(r.read().decode())
        svg = d.get("svg", "")
        print(f"@@ {v} {time.time()-t0:.1f}s tok={d.get('tokens')} {len(svg)/1024:.1f}KB "
              f"{base64.b64encode(svg.encode()).decode()}", flush=True)
    except Exception as e:
        print(f"@@ {v} 失败 {type(e).__name__} {e}", flush=True)
