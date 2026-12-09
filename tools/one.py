"""跑一张图，存 SVG 并渲染成 PNG：python tools/one.py input/test2.jpg [tag] [query]"""
import json, os, sys, time, urllib.request
path = sys.argv[1]
tag = sys.argv[2] if len(sys.argv) > 2 else "cur"
query = sys.argv[3] if len(sys.argv) > 3 else "t=0"
raw = open(path, "rb").read()
url = f"http://192.168.1.99:9040/api/svg?{query}"
t0 = time.time()
try:
    with urllib.request.urlopen(urllib.request.Request(
            url, data=raw, headers={"Content-Type": "image/png"}), timeout=7200) as r:
        d = json.loads(r.read().decode())
    svg = d.get("svg", "")
    base = os.path.basename(path).split(".")[0]
    out = f"_stage/{base}_{tag}.svg"
    open(out, "w", encoding="utf-8").write(svg)
    print(f"{path} {time.time()-t0:.1f}s grid={d.get('grid')} 截断={d.get('truncated')} "
          f"tok={d.get('tokens')} {len(svg)/1024:.1f}KB -> {out}", flush=True)
    import subprocess
    subprocess.run([sys.executable, "tools/render.py", out, f"_stage/{base}_{tag}.png", "1080", "900"])
except Exception as e:
    print("失败", type(e).__name__, end=" ")
    try: print(e.read().decode()[:300])
    except Exception: print()
