#!/usr/bin/env python3
"""Unlimited-SVG 推理（vLLM 路线，OpenAI 兼容接口）

基于官方 infer_vllm.py，改动：
  1. base_url 可用 VLLM_BASE_URL 覆盖
  2. 支持 --temperature / --max-tokens
  3. 打印流式进度（长序列生成时能看出是不是卡住了）

前置：先起服务（见 setup_vllm.sh 末尾打印的命令），再跑本脚本。

用法:
  .venv-svg-vllm/bin/python infer_vllm.py test.png
  .venv-svg-vllm/bin/python infer_vllm.py photo.jpg --temperature 0.6
"""

import argparse
import base64
import io
import os
import re
import sys
import time
from pathlib import Path
from xml.etree import ElementTree

from openai import OpenAI
from PIL import Image, ImageOps


def flatten_alpha(image):
    """把透明像素合成到白底，否则会变黑。"""
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    white = Image.new("RGB", rgba.size, (255, 255, 255))
    white.paste(rgba, mask=rgba.getchannel("A"))
    return white


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--out", default="output-vllm")
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-tokens", type=int, default=30000)
    ap.add_argument("--base-url", default=os.environ.get("VLLM_BASE_URL", "http://127.0.0.1:10000/v1"))
    args = ap.parse_args()

    buffer = io.BytesIO()
    with Image.open(args.image) as image:
        src = image.size
        ImageOps.pad(
            flatten_alpha(ImageOps.exif_transpose(image)), (args.size, args.size),
            method=Image.Resampling.BICUBIC, color=(127, 127, 127),
        ).save(buffer, format="PNG")
    url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")

    client = OpenAI(base_url=args.base_url, api_key="EMPTY", timeout=6000)
    raw_path = Path(f"{args.out}.txt")

    print(f"[infer] 输入 {args.image} {src} -> {args.size} pad | server {args.base_url}")
    t0 = time.time()
    chars = 0
    with client.chat.completions.create(
        model="Unlimited-SVG",
        messages=[{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": url}},
            {"type": "text", "text": "<image> SVG:"},
        ]}],
        temperature=args.temperature, top_p=1, max_tokens=args.max_tokens, stream=True,
        extra_body={"top_k": 0, "repetition_penalty": 1},
    ) as stream, raw_path.open("w", encoding="utf-8") as output:
        for chunk in stream:
            if chunk.choices:
                piece = chunk.choices[0].delta.content or ""
                output.write(piece)
                chars += len(piece)
                if chars and chars % 2000 < len(piece):
                    print(f"\r[infer] {chars} 字符 / {time.time() - t0:.0f}s", end="", flush=True)
    print()

    raw = raw_path.read_text(encoding="utf-8")
    match = re.search(r"<svg\b.*?</svg>", raw, re.DOTALL)
    if match is None:
        sys.exit(f"未得到完整 SVG，原始输出见 {raw_path}")
    svg = match.group()
    ElementTree.fromstring(svg)
    svg_path = Path(f"{args.out}.svg")
    svg_path.write_text(svg, encoding="utf-8")
    print(f"[done] {svg_path} ({len(svg) / 1024:.1f} KB, {len(raw)} 字符, {time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()
