#!/usr/bin/env python3
"""从 ModelScope 多线程下载 Unlimited-SVG 权重（走 API 端点，比 /resolve/ 快约 4 倍）。

用法: python tools/dl_model.py <目标目录>
"""
import os
import sys
import threading
import time
import urllib.parse
import urllib.request

API = "https://modelscope.cn/api/v1/models/baidu/Unlimited-SVG/repo"
BIG = "model-00001-of-000001.safetensors"
BIG_SIZE = 6672547088
SMALL = [
    ".gitattributes", "LICENSE", "README.md", "config.json", "configuration.json",
    "configuration_deepseek_v2.py", "conversation.py", "deepencoder.py",
    "model.safetensors.index.json", "modeling_deepseekv2.py",
    "modeling_unlimitedsvg.py", "processor_config.json", "special_tokens_map.json",
    "tokenizer.json", "tokenizer_config.json",
]
THREADS = 8


def url_of(name):
    return f"{API}?Revision=master&FilePath={urllib.parse.quote(name)}"


def fetch(url, retries=4, timeout=60):
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
            return urllib.request.urlopen(req, timeout=timeout)
        except Exception as e:
            if i == retries - 1:
                raise
            time.sleep(2 * (i + 1))


def small_files(dest):
    for name in SMALL:
        path = os.path.join(dest, name)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            print(f"  跳过 {name}")
            continue
        with fetch(url_of(name)) as r, open(path, "wb") as f:
            f.write(r.read())
        print(f"  {name}  {os.path.getsize(path)} B")


def part_worker(url, idx, start, end, dest, progress, lock):
    part = os.path.join(dest, f".part{idx}")
    pos = os.path.getsize(part) if os.path.exists(part) else 0
    if pos >= end - start + 1:
        with lock:
            progress[idx] = end - start + 1
        return
    got = pos
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "curl/8",
                "Range": f"bytes={start + got}-{end}",
            })
            with urllib.request.urlopen(req, timeout=120) as r, open(part, "ab") as f:
                while True:
                    chunk = r.read(1024 * 512)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    with lock:
                        progress[idx] = got
            break
        except Exception as e:
            print(f"\n  [part{idx}] 重试 {attempt+1}: {e}")
            time.sleep(3)
    if got < end - start + 1:
        raise RuntimeError(f"part{idx} 只下到 {got}/{end - start + 1}")


def big_file(dest):
    final = os.path.join(dest, BIG)
    if os.path.exists(final) and os.path.getsize(final) == BIG_SIZE:
        print(f"  {BIG} 已完整，跳过")
        return
    step = BIG_SIZE // THREADS + 1
    ranges = [(i * step, min((i + 1) * step - 1, BIG_SIZE - 1)) for i in range(THREADS)]
    progress = [0] * THREADS
    lock = threading.Lock()
    ts = [threading.Thread(target=part_worker, args=(url_of(BIG), i, s, e, dest, progress, lock))
          for i, (s, e) in enumerate(ranges)]
    t0 = time.time()
    for t in ts:
        t.start()
    while any(t.is_alive() for t in ts):
        time.sleep(2)
        done = sum(progress)
        sp = done / max(time.time() - t0, 1e-6) / 1024 / 1024
        sys.stdout.write(f"\r  {BIG}: {done/1024**3:.2f}/{BIG_SIZE/1024**3:.2f} GB "
                         f"({done/BIG_SIZE*100:.1f}%) {sp:.1f} MB/s   ")
        sys.stdout.flush()
    for t in ts:
        t.join()
    print()
    with open(final, "wb") as out:
        for i in range(THREADS):
            with open(os.path.join(dest, f".part{i}"), "rb") as p:
                while True:
                    b = p.read(8 * 1024 * 1024)
                    if not b:
                        break
                    out.write(b)
    for i in range(THREADS):
        os.remove(os.path.join(dest, f".part{i}"))
    size = os.path.getsize(final)
    print(f"  合并完成 {size} B（期望 {BIG_SIZE}）{'  ✓' if size == BIG_SIZE else '  ✗ 体积不符'}")


def main():
    dest = sys.argv[1] if len(sys.argv) > 1 else "_stage/models/Unlimited-SVG"
    os.makedirs(dest, exist_ok=True)
    print(f"目标: {os.path.abspath(dest)}")
    print("[1/2] 小文件")
    small_files(dest)
    print("[2/2] 主权重 6.21GB（8 线程分块）")
    big_file(dest)
    print("完成")


if __name__ == "__main__":
    main()
