"""把 input/ 下所有图片打到 9040 接口，记录耗时/token/是否截断。"""
import glob, json, os, time, urllib.request
from PIL import Image

API = "http://192.168.1.99:9040/api/svg"
for path in sorted(glob.glob("input/*")):
    if os.path.getsize(path) > 3_000_000:
        continue
    try:
        w, h = Image.open(path).size
    except Exception:
        continue
    raw = open(path, "rb").read()
    req = urllib.request.Request(API, data=raw, headers={"Content-Type": "image/png"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=1200) as r:
            d = json.loads(r.read().decode())
        print(f"{os.path.basename(path):36s} {w}x{h:<5d} {time.time()-t0:6.1f}s "
              f"tok={str(d.get('tokens')):>6s} fin={str(d.get('finish')):8s} "
              f"trunc={str(d.get('truncated')):5s} {len(d.get('svg',''))/1024:7.1f}KB",
              flush=True)
    except Exception as e:
        body = ""
        try: body = e.read().decode()[:120]
        except Exception: pass
        print(f"{os.path.basename(path):36s} {w}x{h:<5d} {time.time()-t0:6.1f}s 失败 {body}", flush=True)
