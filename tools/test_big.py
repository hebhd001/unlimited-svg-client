"""真实大图 + 自动切块测试。"""
import json, sys, time, urllib.request
for path in sys.argv[1:]:
    raw = open(path, "rb").read()
    t0 = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(
                "http://192.168.1.99:9040/api/svg?t=0", data=raw,
                headers={"Content-Type": "image/png"}), timeout=5400) as r:
            d = json.loads(r.read().decode())
        print(f"{path.split('/')[-1]:22s} src={d.get('src'):10s} grid={str(d.get('grid')):5s} "
              f"{time.time()-t0:7.1f}s 失败={d.get('failed')} tok={d.get('tokens')} "
              f"{len(d.get('svg',''))/1024:7.1f}KB", flush=True)
        open(f"_stage/big_{path.split('/')[-1]}.svg", "w", encoding="utf-8").write(d.get("svg",""))
    except Exception as e:
        body = ""
        try: body = e.read().decode()[:200]
        except Exception: pass
        print(f"{path.split('/')[-1]:22s} 失败 {type(e).__name__} {body}", flush=True)
