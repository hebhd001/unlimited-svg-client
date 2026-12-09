#!/usr/bin/env python3
"""一张图 → SVG。上传到服务器推理，结果放回图片同目录，自动打开。

用法:
    python make_svg.py 图片.png
    python make_svg.py a.jpg b.png c.webp        # 批量
    python make_svg.py 照片.jpg --temperature 0.6 # 照片类调高温度更自然

也可以直接把图片拖到同目录的「转SVG.bat」上。
"""

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import rssh  # noqa: E402

REMOTE_DIR = "/opt/unlimited-svg/inbox"
MODEL = "/opt/unlimited-svg/models/Unlimited-SVG"


def convert(client, img: Path, temperature: float, first: bool) -> Path | None:
    if not img.is_file():
        print(f"[跳过] 文件不存在: {img}")
        return None

    ext = img.suffix.lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
        print(f"[跳过] 不支持的格式: {img.name}")
        return None

    # 远程用纯 ASCII 文件名，避开中文/空格在 shell 里的转义风险
    tag = f"{int(time.time() * 1000)}_{os.getpid()}"
    remote_img = f"{REMOTE_DIR}/{tag}{ext}"
    remote_out = f"{REMOTE_DIR}/{tag}"

    print(f"\n{'=' * 56}\n{img.name}  ({img.stat().st_size / 1024:.0f} KB)")
    print(f"{'=' * 56}")
    print("[1/3] 上传中...")
    rssh.put(client, str(img), remote_img, mkdir=False)

    if first:
        print("[2/3] 加载模型并推理（首次约 60 秒，要读 6.2GB 权重）")
    else:
        print("[2/3] 推理中（约 20 秒）")

    cmd = (
        f"rm -f {remote_out}.svg {remote_out}.txt; "
        f"cd /opt/unlimited-svg && MODEL_PATH={MODEL} CUDA_VISIBLE_DEVICES=0 "
        f"venv/bin/python -u infer_hf.py {rssh.shq(remote_img)} "
        f"--out {rssh.shq(remote_out)} --temperature {temperature}"
    )
    t0 = time.time()
    code, out, err = rssh.run(client, cmd, quiet=False)
    cost = time.time() - t0

    if code != 0:
        print(f"\n[失败] 退出码 {code}，耗时 {cost:.0f}s")
        if err.strip():
            print(err.strip()[-800:])
        return None

    print(f"\n[3/3] 取回结果...")
    local_svg = img.with_suffix(".svg")
    sftp = client.open_sftp()
    try:
        sftp.get(remote_out + ".svg", str(local_svg))
    finally:
        sftp.close()

    print(f"[完成] {local_svg}  ({local_svg.stat().st_size / 1024:.1f} KB，{cost:.0f}s)")
    return local_svg


def main():
    ap = argparse.ArgumentParser(description="图片转 SVG（远程 5090）")
    ap.add_argument("images", nargs="+", help="一张或多张图片")
    ap.add_argument("--temperature", type=float, default=0.0,
                    help="0=精确(图标/图表/CAD，默认)  0.5~0.8=照片")
    ap.add_argument("--no-open", action="store_true", help="完成后不自动打开")
    args = ap.parse_args()

    print("连接 192.168.1.99:33009 ...")
    try:
        client = rssh.connect()
    except Exception as e:
        print(f"[连接失败] {e}")
        print("检查服务器是否开机、SSH 端口是否可达。")
        return 1

    done = []
    try:
        rssh.run(client, f"mkdir -p {REMOTE_DIR}", quiet=True)
        for i, p in enumerate(args.images):
            r = convert(client, Path(p).expanduser().resolve(), args.temperature, first=(i == 0))
            if r:
                done.append(r)
    finally:
        client.close()

    print(f"\n{'=' * 56}")
    if done:
        print(f"共完成 {len(done)} 张:")
        for d in done:
            print(f"  {d}")
        if not args.no_open:
            try:
                os.startfile(str(done[0]))  # Windows 默认程序打开
            except Exception:
                pass
        return 0
    print("没有成功转换的图片。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
