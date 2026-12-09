"""裁掉图片四周的纯白（或纯色）边框，让内容填满画布。

用途：扫描件、截图常带大片空白边（如 test3.jpg 右侧一半是白），
直接 pad 会把内容压到一角，模型既浪费分辨率，又容易在空白处乱画线条。
"""
import sys
from PIL import Image, ImageChops

Image.MAX_IMAGE_PIXELS = None


def trim(src, dst, thresh=248, margin=0.01, keep_ratio=False):
    im = Image.open(src)
    im = im.convert("RGB")
    # 用"亮度"而不是逐通道比较，避免彩色图上误判
    gray = im.convert("L")
    # 把暗于 thresh 的像素标出来，求外接框
    mask = gray.point(lambda v: 255 if v < thresh else 0)
    bbox = mask.getbbox()
    if not bbox:
        print("全是空白，原样输出")
        im.save(dst)
        return im.size, im.size
    x0, y0, x1, y1 = bbox
    w, h = x1 - x0, y1 - y0
    pad = int(max(w, h) * margin)
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1, y1 = min(im.width, x1 + pad), min(im.height, y1 + pad)
    out = im.crop((x0, y0, x1, y1))
    if keep_ratio:
        pass
    out.save(dst, quality=95)
    print(f"{src} {im.size} -> bbox({x0},{y0},{x1},{y1}) -> {out.size}  裁掉 "
          f"{100 * (1 - out.width * out.height / (im.width * im.height)):.0f}% 面积")
    return im.size, out.size


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("用法: python trim.py 输入 输出 [--thresh 248] [--margin 0.01]")
    t = 248.0
    m = 0.01
    a = sys.argv[3:]
    for i, v in enumerate(a):
        if v == "--thresh":
            t = float(a[i + 1])
        elif v == "--margin":
            m = float(a[i + 1])
    trim(sys.argv[1], sys.argv[2], t, m)
