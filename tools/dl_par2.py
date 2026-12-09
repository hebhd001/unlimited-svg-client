#!/usr/bin/env python3
"""多线程分块下载（随机写入版，不产生 .part 临时文件）。

用法: python tools/dl_par2.py <url> <本地路径> [线程数]
"""
import os
import sys
import threading
import time
import urllib.request

UA = {"User-Agent": "Mozilla/5.0"}


def head_size(url):
    req = urllib.request.Request(url, headers=UA, method="HEAD")
    with urllib.request.urlopen(req, timeout=30) as r:
        return int(r.headers["Content-Length"])


def worker(url, idx, start, end, dest, progress, err):
    got = 0
    for attempt in range(8):
        try:
            req = urllib.request.Request(url, headers={**UA, "Range": f"bytes={start + got}-{end}"})
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "r+b") as f:
                while True:
                    b = r.read(512 * 1024)
                    if not b:
                        break
                    f.seek(start + got)
                    f.write(b)
                    got += len(b)
                    progress[idx] = got
            if got >= end - start + 1:
                return
        except Exception as e:
            err.append(f"part{idx}: {e}")
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"part{idx} 失败 {got}/{end - start + 1}")


def main():
    url, dest = sys.argv[1], sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    size = head_size(url)
    name = os.path.basename(dest)
    if os.path.exists(dest) and os.path.getsize(dest) == size:
        print(f"  已完整: {name}")
        return 0
    print(f"  {name}: {size/1024**2:.1f} MB，{n} 线程")
    with open(dest, "wb") as f:
        f.truncate(size)
    step = size // n + 1
    spans = [(i * step, min((i + 1) * step - 1, size - 1)) for i in range(n)]
    progress = [0] * n
    err = []
    ts = [threading.Thread(target=worker, args=(url, i, s, e, dest, progress, err), daemon=True)
          for i, (s, e) in enumerate(spans)]
    t0 = time.time()
    for t in ts:
        t.start()
    while any(t.is_alive() for t in ts):
        time.sleep(1.5)
        done = sum(progress)
        sys.stdout.write(f"\r    {done/1024**2:.0f}/{size/1024**2:.0f} MB "
                         f"({done/size*100:.1f}%) {done/max(time.time()-t0,1e-6)/1024**2:.1f} MB/s   ")
        sys.stdout.flush()
    for t in ts:
        t.join()
    print()
    ok = os.path.getsize(dest) == size
    print(f"  {'完成 ✓' if ok else '体积不符 ✗'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
