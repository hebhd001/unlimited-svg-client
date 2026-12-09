"""在最佳档（NLM h=8）上叠加对比度增强，验证「降噪后提对比度」这条建议。"""
import base64, json, sys, time, urllib.request
import cv2, numpy as np

SRC = sys.argv[1]
API = "http://127.0.0.1:9040/api/svg?t=0&dn=0&tiles=1"
img = cv2.imdecode(np.fromfile(SRC, np.uint8), cv2.IMREAD_COLOR)


def nlm(im, h=8, hc=10):
    return cv2.fastNlMeansDenoisingColored(im, None, h, hc, 7, 21)


def clahe(im, clip=2.0, tile=8):
    lab = cv2.cvtColor(im, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=clip, tileGridSize=(tile, tile)).apply(l)
    return cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2BGR)


def levels(im, lo=2.0, hi=98.0):
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    a, b = np.percentile(g, lo), np.percentile(g, hi)
    k = 255.0 / max(b - a, 1)
    return np.clip((im.astype(np.float32) - a) * k, 0, 255).astype(np.uint8)


V = [("nlm8", lambda: nlm(img)),
     ("nlm8_levels", lambda: levels(nlm(img))),
     ("nlm8_clahe", lambda: clahe(nlm(img)))]

for name, fn in V:
    o = fn()
    ok, buf = cv2.imencode(".png", o)
    t = time.time()
    req = urllib.request.Request(API, data=buf.tobytes(), headers={"Content-Type": "image/png"})
    with urllib.request.urlopen(req, timeout=3600) as r:
        d = json.loads(r.read().decode())
    svg = d.get("svg", "")
    print(f"@@ {name} infer={time.time()-t:.1f}s tok={d.get('tokens')} {len(svg)/1024:.1f}KB "
          f"{base64.b64encode(svg.encode()).decode()}", flush=True)
