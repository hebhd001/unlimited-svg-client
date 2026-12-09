"""测切块：同一张图分别用 1x1 和 NxN，比较耗时/输出。"""
import json, sys, time, urllib.request
path = sys.argv[1] if len(sys.argv) > 1 else "input/0.png"
grids = sys.argv[2].split(",") if len(sys.argv) > 2 else ["1", "2"]
raw = open(path, "rb").read()
for g in grids:
    url = f"http://192.168.1.99:9040/api/svg?t=0&tiles={g}"
    t0 = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(
                url, data=raw, headers={"Content-Type": "image/png"}), timeout=3600) as r:
            d = json.loads(r.read().decode())
        print(f"{path} tiles={g}: {time.time()-t0:6.1f}s grid={d.get('grid')} "
              f"失败块={d.get('failed')} tok={d.get('tokens')} {len(d.get('svg',''))/1024:.1f}KB",
              flush=True)
        open(f"_stage/tile{g}_{path.split('/')[-1]}.svg", "w", encoding="utf-8").write(d.get("svg", ""))
    except Exception as e:
        body = ""
        try: body = e.read().decode()[:200]
        except Exception: pass
        print(f"{path} tiles={g}: 失败 {type(e).__name__} {body}", flush=True)
