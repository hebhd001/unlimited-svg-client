"""把图直接 resize 到指定正方形（不保比例、不补边）。

用途：模型 encoder 只认 1024×1024（candidate_resolutions），
先按它的尺寸拉好，processor 就不用再缩放；代价是内容被拉伸，
输出侧用 preserveAspectRatio="none" 压回原比例即可抵消。

用法：python tools/fit.py input/test2.jpg _stage/test2_fit1024.png [1024]
"""
import sys

from PIL import Image

src, dst = sys.argv[1], sys.argv[2]
size = int(sys.argv[3]) if len(sys.argv) > 3 else 1024

im = Image.open(src)
if im.mode == "RGBA":
    w = Image.new("RGB", im.size, (255, 255, 255))
    w.paste(im, mask=im.getchannel("A"))
    im = w
else:
    im = im.convert("RGB")

im.resize((size, size), Image.Resampling.LANCZOS).save(dst)
print(f"{src} {im.size} -> {size}x{size} -> {dst}")
