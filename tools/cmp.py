"""对比同一张图不同切块数：耗时、token、文本/路径数量。"""
import json, re, sys, time, urllib.request
path, grids = sys.argv[1], sys.argv[2].split(",")
raw = open(path, "rb").read()
for g in grids:
    url = "http://192.168.1.99:9040/api/svg?t=0" + ("" if g == "auto" else f"&tiles={g}")
    t0 = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(
                url, data=raw, headers={"Content-Type": "image/png"}), timeout=7200) as r:
            d = json.loads(r.read().decode())
        svg = d.get("svg", "")
        print(f"{path.split('/')[-1]} tiles={g:4s} {time.time()-t0:7.1f}s grid={d.get('grid')} "
              f"失败={d.get('failed')} tok={d.get('tokens')} {len(svg)/1024:6.1f}KB "
              f"path={len(re.findall('<path', svg)):4d} text={len(re.findall('<text', svg)):3d}",
              flush=True)
        open(f"_stage/cmp_{g}_{path.split('/')[-1]}.svg", "w", encoding="utf-8").write(svg)
    except Exception as e:
        body = ""
        try: body = e.read().decode()[:160]
        except Exception: pass
        print(f"{path.split('/')[-1]} tiles={g}: 失败 {type(e).__name__} {body}", flush=True)
