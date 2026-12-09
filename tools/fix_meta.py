#!/usr/bin/env python3
"""给 safetensors 补 __metadata__（原地、零数据搬移）

背景：baidu/Unlimited-SVG 的权重是单分片且没写 __metadata__，
transformers 4.46 在 load_state_dict 里执行 metadata.get("format") 会直接
抛 AttributeError。官方靠「整表 load_file 进内存」绕开，15GB 内存机器必然
swap 抖动卡死。

原理：safetensors 文件布局 = [8 字节 header 长度][header JSON][数据区]。
数据区起始位置 = 8 + header 长度。所以只要改写后的 header 长度**恰好等于**
原长度（不够就用空格补齐，JSON 允许尾部空白），数据区偏移完全不变，
只需重写开头 334KB，6.2GB 权重一个字节都不碰。

用法: python3 fix_meta.py /path/to/model-00001-of-000001.safetensors
"""

import json
import struct
import sys


def main():
    if len(sys.argv) < 2:
        sys.exit("用法: python3 fix_meta.py <xxx.safetensors>")
    path = sys.argv[1]

    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        hdr_bytes = f.read(n)

    hdr = json.loads(hdr_bytes)
    if "__metadata__" in hdr:
        print(f"[skip] 已有 __metadata__: {hdr['__metadata__']}")
        return 0

    hdr["__metadata__"] = {"format": "pt"}
    new = json.dumps(hdr, separators=(",", ":")).encode("utf-8")
    print(f"[info] 原 header {n} 字节，紧凑化后 {len(new)} 字节（净变化 {len(new)-n:+d}）")

    if len(new) > n:
        print("[FAIL] 紧凑化后仍超长，需换方案（放弃原地修改）")
        return 1

    padded = new + b" " * (n - len(new))

    with open(path, "r+b") as f:
        f.seek(8)
        f.write(padded)
        f.flush()

    print(f"[ok] header 已原地改写，长度保持 {n}，数据区未移动")
    return 0


if __name__ == "__main__":
    sys.exit(main())
