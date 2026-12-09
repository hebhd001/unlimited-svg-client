"""对比「边缘保持类降噪」各方案对 SVG 重建的影响。

变体全部在服务器侧生成，再打 9040 接口（带 dn=0，关掉服务端自己的去噪），
保证唯一变量是这张预处理图。

用法（服务器 venv 里）：
    venv/bin/python /tmp/dn2_test.py /tmp/test2.jpg
"""
import base64
import json
import sys
import time
import urllib.request

import cv2
import numpy as np

SRC = sys.argv[1] if len(sys.argv) > 1 else "/tmp/test2.jpg"
API = "http://127.0.0.1:9040/api/svg?t=0&dn=0&tiles=1"


def anisodiff(img, niter=15, kappa=25.0, gamma=0.15, option=3):
    """Perona-Malik 各向异性扩散（4 邻域，对称）。

    option 1: exp(-(D/k)^2)            边缘保留，最常用
    option 2: 1/(1+(D/k)^2)            更硬，弱边也扩散
    option 3: 1/(1+(D/k)^(1+(D/k)^2))  STRONG_EDGE_ENHANCER：强边几乎不动
    """
    x = img.astype(np.float32)
    for _ in range(niter):
        dn = np.zeros_like(x)
        ds = np.zeros_like(x)
        de = np.zeros_like(x)
        dw = np.zeros_like(x)
        dn[1:, :, :] = x[:-1, :, :] - x[1:, :, :]
        ds[:-1, :, :] = x[1:, :, :] - x[:-1, :, :]
        de[:, 1:, :] = x[:, :-1, :] - x[:, 1:, :]
        dw[:, :-1, :] = x[:, 1:, :] - x[:, :-1, :]

        def g(d):
            r = (np.abs(d) / kappa) ** 2
            if option == 1:
                return np.exp(-r)
            if option == 2:
                return 1.0 / (1.0 + r)
            return 1.0 / (1.0 + r ** (1.0 + r))

        x = x + gamma * (g(dn) * dn + g(ds) * ds + g(de) * de + g(dw) * dw)
    return np.clip(x, 0, 255).astype(np.uint8)


def clahe(img, clip=2.0, tile=8):
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=clip, tileGridSize=(tile, tile)).apply(l)
    return cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2BGR)


def levels(img, lo=2.0, hi=98.0):
    """线性色阶拉伸：把 lo~hi 百分位拉到 0~255，线更黑、底更白。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    a, b = np.percentile(gray, lo), np.percentile(gray, hi)
    if b <= a + 1:
        return img
    k = 255.0 / (b - a)
    return np.clip((img.astype(np.float32) - a) * k, 0, 255).astype(np.uint8)


img = cv2.imdecode(np.fromfile(SRC, np.uint8), cv2.IMREAD_COLOR)
print(f"# 原图 {img.shape[1]}x{img.shape[0]}", flush=True)

VARIANTS = [
    ("base",        lambda: img),
    ("bilat_s1r10", lambda: cv2.bilateralFilter(img, 5, 10, 1)),      # 你建议的参数
    ("pm_strong",   lambda: anisodiff(img, 15, 25, 0.15, 3)),          # 各向异性扩散
    ("pm_exp",      lambda: anisodiff(img, 15, 25, 0.15, 1)),
    ("levels",      lambda: levels(img)),                              # 只提对比度
    ("pm_levels",   lambda: levels(anisodiff(img, 15, 25, 0.15, 3))),
    ("bilat_levels", lambda: levels(cv2.bilateralFilter(img, 5, 10, 1))),
    ("pm_clahe",    lambda: clahe(anisodiff(img, 15, 25, 0.15, 3))),
]

for name, fn in VARIANTS:
    t0 = time.time()
    out_img = fn()
    prep = time.time() - t0
    ok, buf = cv2.imencode(".png", out_img)
    png = buf.tobytes()
    t1 = time.time()
    try:
        req = urllib.request.Request(API, data=png, headers={"Content-Type": "image/png"})
        with urllib.request.urlopen(req, timeout=3600) as r:
            d = json.loads(r.read().decode())
        svg = d.get("svg", "")
        print(f"@@ {name} prep={prep:.2f}s infer={time.time()-t1:.1f}s "
              f"tok={d.get('tokens')} {len(svg)/1024:.1f}KB "
              f"{base64.b64encode(svg.encode()).decode()}", flush=True)
    except Exception as e:
        print(f"@@ {name} 失败 {type(e).__name__} {e}", flush=True)
