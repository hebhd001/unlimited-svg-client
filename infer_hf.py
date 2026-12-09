#!/usr/bin/env python3
"""Unlimited-SVG 推理（Transformers 路线）

基于官方 infer_hf.py，改动：
  1. 支持本地权重目录（MODEL_PATH 环境变量或 --model），避免每次联网
  2. 支持 --temperature（默认贪心，官方推荐图表/CAD 用 0~0.3，照片用 0.5~0.8）
  3. 打印耗时和 token 规模，便于在 5090 Laptop 上评估性能

用法:
  MODEL_PATH=./models/Unlimited-SVG .venv-svg-hf/bin/python infer_hf.py test.png
  .venv-svg-hf/bin/python infer_hf.py photo.jpg --temperature 0.6 --out photo
"""

import argparse
import os
import re
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import torch
from PIL import Image, ImageOps
from huggingface_hub import snapshot_download
from transformers import AutoModel, AutoTokenizer

MODEL_NAME = "baidu/Unlimited-SVG"


def flatten_alpha(image):
    """把透明像素合成到白底，否则会变黑。"""
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    white = Image.new("RGB", rgba.size, (255, 255, 255))
    white.paste(rgba, mask=rgba.getchannel("A"))
    return white


def resolve_model_path(arg):
    """本地目录优先，否则走 snapshot_download。"""
    if arg:
        p = Path(arg).expanduser()
        if p.is_dir():
            print(f"[model] 使用本地权重: {p.resolve()}")
            return str(p.resolve())
        if arg != MODEL_NAME:
            sys.exit(f"指定的模型目录不存在: {arg}")
    print(f"[model] 通过 hub 拉取 {MODEL_NAME}（首次会下载约 6.2GB）...")
    path = snapshot_download(MODEL_NAME)
    print(f"[model] 缓存位置: {path}")
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", help="输入图片")
    ap.add_argument("--model", default=os.environ.get("MODEL_PATH") or MODEL_NAME,
                    help="本地权重目录，或留空走 HuggingFace")
    ap.add_argument("--out", default="output", help="输出前缀，生成 <out>.svg / <out>.txt")
    ap.add_argument("--size", type=int, default=2048, help="推理分辨率（官方 2048，无切图）")
    ap.add_argument("--temperature", type=float, default=0.0,
                    help="0=贪心(默认，图表/CAD)；0.5~0.8=照片；0.2 左右=折中")
    args = ap.parse_args()

    if not torch.cuda.is_available():
        sys.exit("CUDA 不可用：检查驱动和 torch 是否是 cu128 轮子")

    t0 = time.time()
    model_path = resolve_model_path(None if args.model == MODEL_NAME else args.model)
    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)

    # 说明：官方权重没有写 __metadata__，官方脚本因此退回「整表 load_file 进 CPU 内存」，
    # 等于 6.2GB 权重先全量进内存、再由 from_pretrained 复制一份，15GB 内存的机器必然
    # swap 抖动卡死（实测卡 20 分钟、GPU 占用为 0）。
    # safetensors 的加载只依赖 header（tensor 名 + offset），metadata 缺失完全不影响，
    # 所以这里固定走 low_cpu_mem_usage 的逐 tensor 加载，CPU 峰值只有 1~2GB。
    options = {"low_cpu_mem_usage": True}

    # 可选：用 device_map 让权重从磁盘流式直达显存，进一步压 CPU 峰值
    if os.environ.get("SVG_DEVICE_MAP") == "1":
        options["device_map"] = "cuda:0"

    model = AutoModel.from_pretrained(
        model_path, trust_remote_code=True, use_safetensors=True,
        torch_dtype=torch.bfloat16, attn_implementation="eager", **options,
    ).eval()
    if "device_map" not in options:
        model = model.cuda()
    print(f"[model] 加载完成，用时 {time.time() - t0:.1f}s，"
          f"显存占用 {torch.cuda.memory_allocated() / 1024**3:.2f} GB")

    # 统一 generation 参数：长序列 + 不重复惩罚（SVG 大量相似 token，惩罚会画崩）
    original_generate = model.generate
    greedy = args.temperature <= 0

    def generate(*a, **kw):
        kw.pop("temperature", None)
        kw.update(max_new_tokens=30000, no_repeat_ngram_size=0,
                  do_sample=not greedy, repetition_penalty=1)
        if not greedy:
            kw["temperature"] = args.temperature
            kw["top_p"] = 0.95
        return original_generate(*a, **kw)

    model.generate = generate

    with TemporaryDirectory() as directory:
        prepared = Path(directory) / "input.png"
        with Image.open(args.image) as image:
            src_size = image.size
            ImageOps.pad(
                flatten_alpha(ImageOps.exif_transpose(image)), (args.size, args.size),
                method=Image.Resampling.BICUBIC, color=(127, 127, 127),
            ).save(prepared)

        print(f"[infer] 输入 {args.image} {src_size} -> {args.size}x{args.size} pad，开始生成...")
        t1 = time.time()
        with torch.inference_mode():
            raw = model.infer(
                tokenizer, prompt="<image> SVG:", image_file=str(prepared),
                output_path=directory, base_size=args.size, image_size=args.size,
                crop_mode=False, eval_mode=True,
            )
        torch.cuda.synchronize()
        elapsed = time.time() - t1

    txt_path = Path(f"{args.out}.txt")
    txt_path.write_text(raw, encoding="utf-8")
    print(f"[infer] 生成完成 {elapsed:.1f}s，输出约 {len(raw)} 字符 -> {txt_path}")

    match = re.search(r"<svg\b.*?</svg>", raw, re.DOTALL)
    if match is None:
        sys.exit(f"未得到完整 SVG（多半撞到 30000 token 上限），原始输出见 {txt_path}")
    svg = match.group()
    ElementTree.fromstring(svg)  # 校验 XML 合法性
    svg_path = Path(f"{args.out}.svg")
    svg_path.write_text(svg, encoding="utf-8")
    print(f"[done] {svg_path}  ({len(svg) / 1024:.1f} KB，"
          f"{torch.cuda.max_memory_allocated() / 1024**3:.2f} GB 峰值显存)")


if __name__ == "__main__":
    main()
