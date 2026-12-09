#!/usr/bin/env python3
"""多线程分块下载（用于镜像单连接限速的大文件）。

用法: python tools/dl_par.py <url> <本地路径> [线程数]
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
        return int(r.headers["Content-Length"]), r.headers.get("Accept-Ranges", "")


def worker(url, idx, start, end, dest, progress, lock, err):
    part = f"{dest}.part{idx}"
    got = os.path.getsize(part) if os.path.exists(part) else 0
    if got >= end - start + 1:
        with lock:
            progress[idx] = end - start + 1
        return
    for attempt in range(8):
        try:
            req = urllib.request.Request(url, headers={**UA, "Range": f"bytes={start + got}-{end}"})
            with urllib.request.urlopen(req, timeout=120) as r, open(part, "ab") as f:
                while True:
                    b = r.read(1024 * 512)
                    if not b:
                        break
                    f.write(b)
                    got += len(b)
                    with lock:
                        progress[idx] = got
            if got >= end - start + 1:
                return
        except Exception as e:
            err.append(str(e))
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"part{idx} 失败: {got}/{end - start + 1}")


def main():
    url, dest = sys.argv[1], sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    size, ranges = head_size(url)
    name = os.path.basename(dest)
    if os.path.exists(dest) and os.path.getsize(dest) == size:
        print(f"  已存在且完整: {name}")
        return 0
    print(f"  {name}: {size/1024**2:.1f} MB，{n} 线程")
    step = size // n + 1
    spans = [(i * step, min((i + 1) * step - 1, size - 1)) for i in range(n)]
    progress = [0] * n
    lock = threading.Lock()
    err = []
    ts = [threading.Thread(target=worker, args=(url, i, s, e, dest, progress, lock, err), daemon=True)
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
    with open(dest, "wb") as out:
        for i in range(n):
            with open(f"{dest}.part{i}", "rb") as p:
                while True:
                    b = p.read(8 * 1024 * 1024)
                    if not b:
                        break
                    out.write(b)
            os.remove(f"{dest}.part{i}")
    ok = os.path.getsize(dest) == size
    print(f"  {'完成 ✓' if ok else '体积不符 ✗'} {dest}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
