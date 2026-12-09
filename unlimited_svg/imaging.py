# -*- coding: utf-8 -*-
"""图像预处理：降噪、裁白、缩放、旋转、预览网格、对比图。

所有"送模型之前"对像素做的事都在这里。对外基本只暴露两个函数：
to_data_url（整图）与 img_to_data_url（已解码的 PIL 图），其余是内部步骤。
"""
import base64
import io
import re

from PIL import Image, ImageDraw, ImageOps

from .config import (DN_MAX_PX, DN_NLM_MAX_PX, MAX_TILES, SIZE,
                     TILE_NATIVE, TILE_OV, _HAS_CV)
from .tiling import eff_cell, pick_grid, plan_axis

try:                                  # 与 config 中的探测保持一致，重复 import 是幂等的
    import cv2
    import numpy as np
except Exception:
    cv2 = np = None

def _odd(v, lo, hi):
    """夹到 [lo,hi] 并保持奇数——bilateral d 和 NLM 的窗口边必须奇数。"""
    v = max(lo, min(hi, int(v)))
    return v + 1 if v % 2 == 0 else v

def _denoise_custom(im, cfg: dict):
    """按"算法各自独立开关 + 组合顺序"执行。

    cfg = {"bil": [d, sigmaColor, sigmaSpace] | None,
           "nlm": [h, hColor, templateWindow, searchWindow] | None,
           "order": "bn"（双边先）| "nb"（NL-Means 先）}
    两个都为 None 就等于关；组合顺序对结果有影响：
    双边先会把块噪打散，NLM 再抹平，适合 JPEG 压缩图；
    NLM 先保留边缘，双边后只做轻微平滑，适合本身较干净的图。
    """
    if not _HAS_CV:
        return im, False
    px = im.size[0] * im.size[1]
    if px > DN_MAX_PX:
        return im, False
    bil = cfg.get("bil")
    nlm = cfg.get("nlm")
    if bil:
        d = _odd(bil[0], 1, 15)
        sc = max(1, min(200, int(bil[1])))
        ss = max(1, min(200, int(bil[2])))
        bil = (d, sc, ss)
    if nlm:
        if px > DN_NLM_MAX_PX:
            nlm = None          # 太大只跑双边，NLM 会慢到没法用
        else:
            h = max(1, min(60, int(nlm[0])))
            hc = max(1, min(80, int(nlm[1])))
            t = _odd(nlm[2], 3, 9)
            s = _odd(nlm[3], 5, 31)
            nlm = (h, hc, t, s)
    if not bil and not nlm:
        return im, False

    a = np.asarray(im.convert("RGB"))
    steps = [("bil", bil), ("nlm", nlm)]
    if cfg.get("order") == "nb":
        steps.reverse()
    for kind, p in steps:
        if not p:
            continue
        if kind == "bil":
            a = cv2.bilateralFilter(a, p[0], p[1], p[2])
        else:
            a = cv2.fastNlMeansDenoisingColored(a, None, p[0], p[1], p[2], p[3])
    return Image.fromarray(a), True

def _parse_denoise(q: str, default: int = 6):
    """把 URL 上的 bil= / nlm= / order= 解析成 denoise() 能吃的配置。

    bil=5,25,25            双边 d,sigmaColor,sigmaSpace
    nlm=8,10,7,21          NL-Means h,hColor,模板窗,搜索窗
    两个都不给 → 退回预设 dn=（老链接继续能用）
    """
    def nums(key, need):
        m = re.search(key + r"=([\d,]+)", q)
        if not m:
            return None
        v = [int(x) for x in m.group(1).split(",") if x != ""]
        return v if len(v) >= need else None

    bil, nlm = nums("bil", 3), nums("nlm", 4)
    if not bil and not nlm:
        return default
    m = re.search(r"order=(bn|nb)", q)
    return {"bil": bil[:3] if bil else None,
            "nlm": nlm[:4] if nlm else None,
            "order": m.group(1) if m else "bn"}

def _dn_label(spec):
    """把降噪配置翻成人话。对比层上要写清"动了哪几个参数"，
    否则只看到"有差别"，不知道差在哪、也没法判断是好是坏。"""
    if spec == "auto":
        return "自动降噪"
    if isinstance(spec, dict):
        p = []
        b, n = spec.get("bil"), spec.get("nlm")
        if b:
            p.append("双边 d=%d 色域σ=%d 空间σ=%d" % (b[0], b[1], b[2]))
        if n:
            p.append("NLM h=%d h色=%d 模板=%d 搜索=%d" % (n[0], n[1], n[2], n[3]))
        if b and n:
            p.append("双边→NLM" if spec.get("order", "bn") == "bn" else "NLM→双边")
        return " · ".join(p) if p else "未配置参数"
    n = {0: "关", 1: "双边温和", 2: "双边强", 3: "NLM h=3", 4: "NLM h=5",
         5: "NLM h=8", 6: "双边→NLM h=8", 7: "双边15+NLM h=4"}
    return n.get(spec, str(spec)) if isinstance(spec, int) else str(spec)

def denoise(im, level: int = 1):
    """返回 (图, 是否真的做了)。

    level: 0 关闭
           1 bilateral 温和 (5,25,25)      2 bilateral 强 (7,45,45)
           3 NL-Means 轻 (h=3)             4 NL-Means 中 (h=5)
           5 NL-Means 强 (h=8)             6 bilateral(5,25,25) → NL-Means h=8 串联
           7 bilateral(5,15,15) → NL-Means h=4 轻量（干净图/大图）
    也可直接传 dict（前端"组合参数"面板），见 _denoise_custom。
    """
    if level == "auto":
        rec = recommend_dn(im)
        level = rec["cfg"] or 0
        print(f"[web] 自动降噪：{rec['text']} → {rec['why']}", flush=True)
    if isinstance(level, dict):
        return _denoise_custom(im, level)
    if not _HAS_CV or level <= 0:
        return im, False
    px = im.size[0] * im.size[1]
    if px > DN_MAX_PX:
        return im, False
    a = np.asarray(im.convert("RGB"))
    if level in (3, 4, 5, 6, 7) and px > DN_NLM_MAX_PX:
        # 太大：直接原样送。退回 bilateral 反而危险——实测 bilateral 会让
        # 模型在某些图上陷入坐标死循环（0.png 直接烧满 30k token 还一个字没写）。
        return im, False
    if level == 1:
        a = cv2.bilateralFilter(a, 5, 25, 25)
    elif level == 2:
        a = cv2.bilateralFilter(a, 7, 45, 45)
    elif level == 3:                       # h/hColor 小，只压 JPEG 块噪
        a = cv2.fastNlMeansDenoisingColored(a, None, 3, 4, 5, 15)
    elif level == 4:
        a = cv2.fastNlMeansDenoisingColored(a, None, 5, 6, 7, 21)
    elif level == 5:
        a = cv2.fastNlMeansDenoisingColored(a, None, 8, 10, 7, 21)
    elif level == 6:                       # 先保边再非局部均值：先打散块噪，再抹平
        a = cv2.bilateralFilter(a, 5, 25, 25)
        a = cv2.fastNlMeansDenoisingColored(a, None, 8, 10, 7, 21)
    elif level == 7:                       # 轻量：只压最刺眼的块噪，笔画边界基本不动
        a = cv2.bilateralFilter(a, 5, 15, 15)
        a = cv2.fastNlMeansDenoisingColored(a, None, 4, 3, 7, 21)
    else:
        return im, False
    return Image.fromarray(a), True

def _block_std(g, bs: int = 8):
    """把图切成不重叠的 bs×bs 小块，返回 (块均值, 块标准差) 两组一维数组。"""
    h, w = (g.shape[0] // bs) * bs, (g.shape[1] // bs) * bs
    if h < bs or w < bs:
        return np.array([]), np.array([])
    b = g[:h, :w].reshape(h // bs, bs, w // bs, bs).transpose(0, 2, 1, 3)
    b = b.reshape(-1, bs * bs)
    return b.mean(axis=1), b.std(axis=1)

def analyze_image(im, side: int = 760, n: int = 4):
    """降噪决策用的图像体检，几十毫秒。

    噪声在**原生分辨率**上量：缩图会把噪点平均掉，缩得越狠测得越"干净"，
    结论就会错成"不用降噪"（照片尤其明显）。

    主指标是"背景颗粒"：白底/纯色块的 8×8 块标准差中位数。
    线条、文字、边框都在块的边缘，不会把块内 std 抬起来；而 JPEG 噪点、
    扫描纸纹、相机噪点会让整块起伏——正好是我们想滤的东西。
    没有大片白底时（照片）退回 |拉普拉斯| 的 75 分位。
    """
    im = im.convert("RGB")
    W, H = im.size
    ps = int(min(side, W, H))
    if W < 24 or H < 24:
        return None
    if W <= ps and H <= ps:
        spots = [(0, 0)]
    else:
        xs = [0, (W - ps) // 2, W - ps]
        ys = [0, (H - ps) // 2, H - ps]
        spots = [(xs[1], ys[1]), (xs[0], ys[0]), (xs[2], ys[2]),
                 (xs[0], ys[2]), (xs[2], ys[0])][:n]

    bg_sd, p75s, grads = [], [], []
    for (x, y) in spots:
        p = im.crop((x, y, x + ps, y + ps))
        g = np.asarray(p.convert("L"), dtype=np.float32)
        m, sd = _block_std(g)
        if m.size:
            keep = m > 200                      # 只取"白块"
            if keep.sum() >= 20:
                bg_sd.append(float(np.median(sd[keep])))
        lap = np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1]
                     - g[1:-1, :-2] - g[1:-1, 2:])
        p75s.append(float(np.percentile(lap, 75)) / 3.017)
        grads.append((np.abs(g[1:-1, 2:] - g[1:-1, :-2])
                      + np.abs(g[2:, 1:-1] - g[:-2, 1:-1])).ravel())

    grain_bg = float(np.median(bg_sd)) if bg_sd else None
    grain_lap = float(np.median(p75s))
    sigma = grain_bg if grain_bg is not None else grain_lap
    edge = float((np.concatenate(grads) > 60).mean())

    t = im.copy()
    t.thumbnail((320, 320), Image.Resampling.BILINEAR)
    a = np.asarray(t, dtype=np.float32)
    g2 = np.asarray(t.convert("L"), dtype=np.float32)
    white = float((g2 > 235).mean())
    dark = float((g2 < 70).mean())
    sat = float((a.max(axis=2) - a.min(axis=2)).mean())

    if white > 0.55 and sat < 12:
        kind = "lineart"          # 白底线稿 / CAD / 黑白图表
    elif sat >= 18:
        kind = "photo"            # 照片（纹理会被当成噪声，阈值放宽）
    elif white > 0.08 and (white + dark) > 0.55 and sat < 14:
        kind = "scan"             # 扫描件：白底 + 黑字
    else:
        kind = "diagram"          # 彩色图表、UI 截图
    return {"sigma": round(sigma, 2), "sigma_lap": round(grain_lap, 2),
            "bg": None if grain_bg is None else round(grain_bg, 2),
            "edge": round(edge, 3), "white": round(white, 3),
            "dark": round(dark, 3), "sat": round(sat, 1),
            "w": W, "h": H, "px": W * H, "kind": kind}

def recommend_dn(im):
    """按体检结果给一套降噪参数；返回 {cfg, preset, why, text, stat}。

    核心原则：**干净的原图不要动**。PNG 截图、矢量导出的图上本来就没有
    压缩噪声，套模板 6（双边 + NLM h=8）只会把 1px 细线和小字糊掉。
    阈值按实测标定：干净渲染图 σ≈0～0.5，轻噪 1～2.5，明显 3～6，很脏 >6。
    """
    st = analyze_image(im)
    if not st:
        return {"cfg": None, "preset": "0", "stat": None,
                "text": "尺寸太小", "why": "没什么可降的，直接送"}
    s, kind = st["sigma"], st["kind"]
    KN = {"lineart": "白底线稿", "photo": "照片", "scan": "扫描件",
          "diagram": "彩色图表/截图"}

    LIGHT = {"bil": [5, 15, 15], "nlm": [4, 4, 7, 21], "order": "bn"}
    MID = {"bil": [5, 20, 20], "nlm": [6, 8, 7, 21], "order": "bn"}
    STD = {"bil": [5, 25, 25], "nlm": [8, 10, 7, 21], "order": "bn"}
    NLM1 = {"bil": None, "nlm": [6, 8, 7, 21], "order": "bn"}
    BIL1 = {"bil": [5, 22, 22], "nlm": None, "order": "bn"}

    if s < 0.8:
        cfg, note = None, "几乎测不到颗粒（背景块波动 <0.8），原图已经很干净，不做滤波"
        # 白底是纯色、但边缘很密 → 用户看到的"脏"其实是细线/小字的锯齿和压缩振铃，
        # 不是颗粒。这个必须说清楚，否则只会觉得"明明很脏你还说干净"。
        if st.get("bg") is not None and st["edge"] > 0.15:
            note = ("白底块波动只有 %.1f，是纯色底、没有颗粒可降；边缘占 %.0f%%，"
                    "看到的多是细线和小字的锯齿/压缩振铃，滤波只会把它们磨钝"
                    % (st["bg"], st["edge"] * 100))
        if max(st["w"], st["h"]) < 900:
            note += ("；原图只有 %d×%d，分辨率偏小，"
                     "把「放大倍率」调到 2× 再生成比降噪有用"
                     % (st["w"], st["h"]))
    elif kind == "lineart":
        if s < 2.5:
            cfg, note = LIGHT, "线稿有轻微噪点，用最轻一档，1px 笔画尽量不动"
        elif s < 5:
            cfg, note = MID, "线稿噪点偏大，轻双边 + 小 h NLM，保边优先"
        else:
            cfg, note = STD, "线稿噪点明显，标准组合，仍以保边为先"
    elif kind == "scan":
        if s < 2.5:
            cfg, note = LIGHT, "扫描件轻微纸纹，轻量即可"
        elif s < 5:
            cfg, note = BIL1, "扫描件有纸纹，只做保边平滑，别把字口磨圆"
        else:
            cfg, note = STD, "扫描件噪点重，双边先压一遍再 NLM"
    elif kind == "photo":
        # 照片纹理本身会抬高指标，阈值整体放宽，宁可不降也别把细节抹平
        if s < 3.0:
            cfg, note = None, "照片看不出压缩噪点，直接送"
        elif s < 7:
            cfg, note = NLM1, "照片有中等噪点，单用 NLM，尽量保住细节"
        else:
            cfg, note = STD, "照片噪点重，双边 + NLM 标准组合"
    else:
        if s < 1.2:
            cfg, note = None, "图表/截图很干净，直接送（套模板反而糊字）"
        elif s < 4:
            cfg, note = LIGHT, "图表有轻度噪声，轻量组合"
        else:
            cfg, note = MID, "图表噪声明显，轻双边 + NLM"

    if st["px"] > DN_NLM_MAX_PX and cfg and cfg.get("nlm"):
        cfg = {"bil": cfg["bil"], "nlm": None, "order": "bn"}
        note += "（图太大，NLM 太慢，只留双边）"

    preset = "0"
    if cfg:
        for k, v in PRESET_TABLE.items():
            if v == cfg:
                preset = k
                break
        else:
            preset = "custom"
    grain = "背景颗粒" if st.get("bg") is not None else "高频抖动"
    text = f"{KN[kind]} · {grain}≈{s:.1f} · 边缘占{st['edge'] * 100:.0f}%"
    return {"cfg": cfg, "preset": preset, "why": note, "stat": st, "text": text}

PRESET_TABLE = {
    "6": {"bil": [5, 25, 25], "nlm": [8, 10, 7, 21], "order": "bn"},
    "5": {"bil": None, "nlm": [8, 10, 7, 21], "order": "bn"},
    "4": {"bil": None, "nlm": [5, 6, 7, 21], "order": "bn"},
    "3": {"bil": None, "nlm": [3, 4, 5, 15], "order": "bn"},
}

def flatten_alpha(im):
    if im.mode not in ("RGBA", "LA", "PA") and "transparency" not in im.info:
        return im.convert("RGB")
    rgba = im.convert("RGBA")
    white = Image.new("RGB", rgba.size, (255, 255, 255))
    white.paste(rgba, mask=rgba.getchannel("A"))
    return white

def trim_box(im, thresh: int = 245, margin: float = 0.01):
    """返回"内容外接框"（原图像素坐标），None 表示无需裁。"""
    try:
        g = im.convert("L")
        mask = g.point(lambda v: 255 if v < thresh else 0)
        box = mask.getbbox()
        if not box:
            return None
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        if w < 8 or h < 8:
            return None
        # 已经是满幅（裁掉不到 2% 面积）就不折腾
        if w * h > 0.98 * im.width * im.height:
            return None
        pad = int(max(w, h) * margin)
        return (max(0, x0 - pad), max(0, y0 - pad),
                min(im.width, x1 + pad), min(im.height, y1 + pad))
    except Exception:
        return None

def trim_white(im, thresh: int = 245, margin: float = 0.01):
    """裁掉四周的纯白边。

    截图和扫描件常带大片空白（test3.jpg 右侧一半是白）。直接 pad 会把内容
    压到一角：既浪费分辨率，又会诱导模型在空白处乱画线条——实测原样跑出
   一条贯穿全图的长锯齿线、6 个标签框全丢，裁边后 6 个框全回来。
    内容本身满幅时 bbox 接近整图，这个函数等于没做事。
    """
    try:
        box = trim_box(im, thresh, margin)
        return im.crop(box) if box else im
    except Exception as e:
        print(f"[web] trim 跳过: {e}", flush=True)
        return im

def pick_size(w: int, h: int) -> int:
    """按内容尺寸选画布：长边 ≤1024 用 1024，否则 2048。

    SVG 是文本，token 量和"画了多少笔画"成正比。输入越锐利，模型越倾向于
    把每条边都当细节细描，输出 token 成倍膨胀；而内容本来就小于 1024 时，
    扩到 2048 只是把同样的信息摊到更多像素上，白烧 token。
    """
    return 1024 if max(w, h) <= 1024 else 2048

def to_data_url(raw: bytes, size: int = SIZE, dn: int = 1, crop: bool = True) -> str:
    """把任意尺寸的图变成 size×size 的方图 data URL。

    巨图（如 50000×30000）的处理策略：
      1. JPEG 先 draft()，让 libjpeg 以 1/2、1/4、1/8 解码，内存直接省一个量级；
      2. 解码后如果长边还超过 2×size，用 reduce()（整数倍盒式滤波，最快）粗缩；
      3. 小图先做一次保边去噪（JPG 的块状噪点会被模型当线条画出）；
      4. 最后才 pad 到 size，做一次高质量重采样。
    """
    im = Image.open(io.BytesIO(raw))
    try:
        d = (size if size > 0 else 2048) * 2
        im.draft("RGB", (d, d))     # 只对 JPEG 生效，PNG 是无操作
    except Exception:
        pass
    im.load()
    src = im.size
    if size <= 0:
        size = pick_size(src[0], src[1])
    im = ImageOps.exif_transpose(im)
    im = flatten_alpha(im)
    if max(im.size) > size * 2:
        factor = max(im.size) // (size * 2)
        if factor >= 2:
            im = im.reduce(factor)
    if crop:
        before = im.size
        im = trim_white(im)
        if im.size != before:
            print(f"[web] 裁白边 {before[0]}x{before[1]} → {im.size[0]}x{im.size[1]}",
                  flush=True)
            src = im.size          # 画布尺寸跟着裁后的内容走
    im, done = denoise(im, dn)
    buf = io.BytesIO()
    # 灰底填充（127）。实测这是必须的：白边会和原图白背景融成一片，
    # 模型失去画布边界的锚点，坐标开始乱飘（plane.png 在 2048+白底下
    # 吐了 24.6k token 全是飞出台面的无效路径，渲染出来几乎空白）。
    # 灰边相当于告诉它"画布到这里为止"。
    ImageOps.pad(im, (size, size),
                 method=Image.Resampling.BICUBIC,
                 color=(127, 127, 127)).save(buf, format="PNG")
    if max(src) > size * 2:
        print(f"[web] 大图 {src[0]}x{src[1]} → {size}x{size}（解码后 {im.size[0]}x{im.size[1]}）",
              flush=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

def img_to_data_url(im, size: int = SIZE, dn: int = 1) -> str:
    """已经解码好的 PIL 图 → size×size 方图 data URL。

    切块时每块单独去噪：块是原生分辨率裁下来的，像素级噪点还在，
    而且块内文字被放大了，去噪的收益比整图更明显。
    """
    im, _done = denoise(im, dn)
    if size <= 0:
        size = pick_size(im.size[0], im.size[1])
    buf = io.BytesIO()
    ImageOps.pad(im.convert("RGB"), (size, size),
                 method=Image.Resampling.BICUBIC,
                 color=(127, 127, 127)).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

def size_for(w: int, h: int) -> int:
    """这张图会用的画布边长（和 to_data_url 里的判断保持一致）。"""
    return SIZE if SIZE and SIZE > 0 else pick_size(w, h)

def pad_box(w: int, h: int, size: int):
    """模型画布是 size×size 的方图，内容居中放。算出内容在画布里的位置。"""
    k = min(size / float(w), size / float(h))
    cw, ch = max(1, int(round(w * k))), max(1, int(round(h * k)))
    return (size - cw) // 2, (size - ch) // 2, cw, ch

def content_size(raw: bytes, crop: bool = True):
    """送模型前"有效内容"的尺寸（裁白边之后），只读尺寸不跑降噪。"""
    im = Image.open(io.BytesIO(raw))
    try:
        im.draft("RGB", (SIZE * 2, SIZE * 2))
    except Exception:
        pass
    im.load()
    if im.getexif().get(0x0112, 1) not in (1, None):
        im = ImageOps.exif_transpose(im)
    im = flatten_alpha(im)
    if crop:
        im = trim_white(im)
    return im.size

def _parse_rot(q: str) -> int:
    """?rot=90 —— 只接受 90 / 180 / 270，其余当没转。"""
    m = re.search(r"(?:^|&)rot=(-?\d+)", q or "")
    if not m:
        return 0
    d = int(m.group(1)) % 360
    return d if d in (90, 180, 270) else 0

def rot_raw(raw: bytes, deg: int) -> bytes:
    """按用户点的方向把图转正再送识别。

    只在内存里转，不动磁盘上的文件；转完统一存 PNG——重编码成 JPEG 会把
    线稿的细笔画和小字磨钝，而那正是要被识别的东西。EXIF 方向先按标准摆正，
    再叠加用户的角度，否则手机照片会转两遍。
    """
    if not deg:
        return raw
    deg %= 360
    if deg not in (90, 180, 270):
        return raw
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        if im.getexif().get(0x0112, 1) not in (1, None):
            im = ImageOps.exif_transpose(im)
        # PIL 的正角是逆时针，用户说的"旋转 90°"是顺时针
        im = im.rotate(-deg, expand=True)
        if im.mode not in ("RGB", "RGBA", "L"):
            im = im.convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()
    except Exception as e:
        print(f"[web] 旋转失败（按原图继续）: {e}", flush=True)
        return raw

def preview_grid(raw: bytes, crop: bool = True, maxw: int = 1360, up: int = 1,
                 ovr: float = None, ovpx: int = None, grid=None, dnspec=None,
                 cell=None):
    """切块预览：压暗被裁掉的白边，画出切块网格。

    给用户点"开始"之前看的，不是效果预览而是"会怎么切"：
    哪块空白被裁、切成几行几列、每块对应原图多大一块。
    """
    im = Image.open(io.BytesIO(raw))
    try:
        im.draft("RGB", (maxw * 2, maxw * 2))      # JPEG 直接降采样解码，省内存
    except Exception:
        pass
    im.load()
    if im.getexif().get(0x0112, 1) not in (1, None):
        im = ImageOps.exif_transpose(im)
    im = flatten_alpha(im)
    W, H = im.size

    box = trim_box(im) if crop else None
    vx0, vy0, vx1, vy1 = box if box else (0, 0, W, H)
    vw, vh = vx1 - vx0, vy1 - vy0
    up = max(1, min(8, int(up or 1)))
    if grid and grid[0] >= 1 and grid[1] >= 1:
        cols, rows = int(grid[0]), int(grid[1])      # 用户指定的切法（旧接口）
    else:
        # cell：每块吃多少原生像素（1024/768/512/256）。块数由它反推，不写"切几乘几"
        cols, rows = pick_grid(W * H, W, H, int(cell or 0), up=up)
    # 切点：从左上角按 cell 步进铺（不是均分）。和 pipeline 用同一套 plan_axis，
    # 而且按【整张原图】算（真正跑的时候切的就是整图，不是裁白边后的有效区），
    # 否则预览说"共 4 块"、实际切了 6 块，两个数字对不上。
    c_eff = eff_cell(int(cell or 0), up)
    legacy = bool(grid and grid[0] >= 1 and grid[1] >= 1)   # 旧接口 tiles=NxM：均分
    bx = ([int(round(i * W / float(cols))) for i in range(cols)] + [W]
          if legacy else plan_axis(W, c_eff)) if cols > 1 else [0, W]
    by = ([int(round(i * H / float(rows))) for i in range(rows)] + [H]
          if legacy else plan_axis(H, c_eff)) if rows > 1 else [0, H]
    cols, rows = len(bx) - 1, len(by) - 1
    if cols * rows > MAX_TILES:
        return {"ok": False, "error": "放大 %d× 要切 %d 块，超过上限 %d 块，请降低倍率"
                                     % (up, cols * rows, MAX_TILES)}

    scale = min(1.0, maxw / float(W))
    disp = im.convert("RGB").resize(
        (max(1, int(W * scale)), max(1, int(H * scale))),
        Image.Resampling.LANCZOS).convert("RGBA")
    plain = disp.copy()                 # 先留一份没画线的，给对比滑块做底图
    pfull = plain.copy()                # 未裁白边的干净底版，降噪层要按它的尺寸合成

    trim_any = bool(box) and (vw < W or vh < H)
    gx0, gy0 = vx0 * scale, vy0 * scale
    gx1, gy1 = min(disp.width - 1, vx1 * scale), min(disp.height - 1, vy1 * scale)
    cw = max(bx[i + 1] - bx[i] for i in range(cols)) if cols > 1 else vw
    ch = max(by[i + 1] - by[i] for i in range(rows)) if rows > 1 else vh

    def decorate(canvas):
        """压暗被裁掉的白边 + 画切块网格。原图层和降噪层走同一个函数，
           保证两张图尺寸、留白、标注完全一致，叠在一起逐像素对齐。"""
        out = canvas
        if trim_any:
            m = Image.new("L", out.size, 122)          # 122 ≈ 48% 遮罩
            ImageDraw.Draw(m).rectangle(
                [vx0 * scale, vy0 * scale, vx1 * scale, vy1 * scale], fill=0)
            out = Image.composite(
                Image.new("RGBA", out.size, (26, 28, 32, 255)), out, m)
        d = ImageDraw.Draw(out)
        lw = max(1, int(min(out.size) / 420))
        if cols * rows > 1:
            for b in bx:          # b 是整图坐标（0..W），不是有效区坐标
                x = min(out.width - 1, b * scale)
                d.line([(x, gy0), (x, gy1)], fill=(0, 176, 255, 255), width=lw)
            for b in by:
                y = min(out.height - 1, b * scale)
                d.line([(gx0, y), (gx1, y)], fill=(0, 176, 255, 255), width=lw)
        elif not trim_any:
            # 1 块（长边 ≤1024）时没有内部网格线，容易让人以为"切块线不见了"，
            # 所以至少把有效区域框出来——辅助线永远有，只是多少的区别
            d.rectangle([gx0, gy0, gx1, gy1], outline=(0, 176, 255, 255), width=lw)
        if trim_any:                 # 只在真裁过白边时才画黄框，否则它跟青框重叠
            d.rectangle([gx0, gy0, gx1, gy1], outline=(255, 196, 0, 255), width=lw + 1)
        return out

    disp = decorate(disp)

    plain = plain.crop((int(gx0), int(gy0),
                        min(plain.width, int(gx1) + 1),
                        min(plain.height, int(gy1) + 1)))
    # 对比滑块的底图：干净、无标注、只保留有效区域，和 SVG 的结果范围对齐
    pbuf = io.BytesIO()
    plain.convert("RGB").save(pbuf, format="PNG", optimize=True)
    praw = pbuf.getvalue()
    if len(praw) > 1_400_000:                      # 太占内存就退 JPEG
        pbuf = io.BytesIO()
        plain.convert("RGB").save(pbuf, format="JPEG", quality=90)
        praw, ptype = pbuf.getvalue(), "image/jpeg"
    else:
        ptype = "image/png"

    buf = io.BytesIO()
    disp.convert("RGB").save(buf, format="PNG", optimize=True)
    tw, th = (int(round(cw)), int(round(ch))) if cols * rows > 1 else (vw, vh)
    # 实际用的重叠像素：和 split_region 同一套算法，前端拿它显示"重叠 N px"
    mn = min(vw / float(cols), vh / float(rows))
    if ovpx is not None:
        ov_px = (0 if ovpx <= 0 else max(2, min(int(ovpx), int(mn * 0.25)))) \
            if cols * rows > 1 else 0
    else:
        p = TILE_OV if ovr is None else max(0.0, min(0.5, ovr))
        ov_px = (0 if p <= 0 else max(2, int(mn * p))) if cols * rows > 1 else 0
    # 顺手做一次噪声体检：量的是"有效内容"（裁掉白边后）在预览分辨率下的噪声，
    # 这正好接近模型实际看到的清晰度，结论比按原图尺寸估更贴切。
    try:
        rec = recommend_dn(im.crop((vx0, vy0, vx1, vy1)))
    except Exception as e:
        print(f"[web] 噪声体检失败: {e}", flush=True)
        rec = None
    # 降噪对比层：拿"裁好白边、无标注"的预览图（和对比滑块底图同源、同尺寸）
    # 原地做一遍降噪，前端叠在上面用 clip-path 切左右，拖动就能比。
    # 在预览分辨率上算，几百毫秒完事；真跑时模型看的是原图，两者结论一致。
    dn_img = None
    dn_note = ""
    if dnspec not in (None, 0, "0", False, ""):
        try:
            if dnspec == "auto":
                if rec and rec.get("cfg"):
                    dnspec = rec["cfg"]
                else:
                    dn_note = "这张图看着不需要降噪"
            if dnspec not in (None, 0, "0"):
                src = plain.convert("RGB")
                dout, did = denoise(src, dnspec)
                if did:
                    dout = dout.convert("RGB")
                    if dout.size != src.size:
                        dout = dout.resize(src.size, Image.Resampling.LANCZOS)
                    # 贴回"未裁白边"的同尺寸底版，再走同一套 decorate：
                    # 这样降噪层和原图层不仅尺寸一样，连留白、网格、黄框都长在同一个位置，
                    # 前端 clip-path 切开才不会出现"左右两半接不上"的错位。
                    lay = pfull.copy()
                    lay.paste(dout, (int(gx0), int(gy0)))
                    lay = decorate(lay).convert("RGB")
                    b2 = io.BytesIO()
                    lay.save(b2, format="PNG", optimize=True)
                    mt = "image/png"
                    if b2.tell() > 1_400_000:
                        b2 = io.BytesIO()
                        lay.save(b2, format="JPEG", quality=92)
                        mt = "image/jpeg"
                    dn_img = ("data:%s;base64," % mt) + \
                        base64.b64encode(b2.getvalue()).decode("ascii")
                    dn_note = _dn_label(dnspec)
                elif not dn_note:
                    dn_note = "降噪没生效（图太大或没装 OpenCV）"
        except Exception as e:
            print(f"[web] 预览降噪失败: {e}", flush=True)
            dn_note = f"降噪失败: {type(e).__name__}"
    return {
        "ok": True,
        "img": "data:image/png;base64," +
               base64.b64encode(buf.getvalue()).decode("ascii"),
        "plain": "data:%s;base64," % ptype +
                 base64.b64encode(praw).decode("ascii"),
        "dnimg": dn_img, "dn_note": dn_note,
        "w": W, "h": H, "vw": vw, "vh": vh,
        "trimmed": bool(box),
        "crop_pct": round(100 * (1 - (vw * vh) / float(W * H)), 1) if W and H else 0,
        "cols": cols, "rows": rows, "total": cols * rows, "up": up,
        "canvas_w": vw * up, "canvas_h": vh * up,      # 放大后的输出画布
        "cell": max(64, (int(cell) if cell else TILE_NATIVE) // up),
        "tile_w": tw, "tile_h": th,
        "ov_px": ov_px,                                # 每块四周实际多给的上下文像素
        "per_block": round(tw * th / 1e6, 2),
        "est_sec": round(cols * rows * 3.2, 0) if cols * rows > 1 else None,
        "rec": rec,
    }

def compare_base(raw: bytes, crop: bool = True, maxw: int = 1600) -> bytes:
    """存一份"原图底版"给历史回看用：裁白边 + 限宽，坐标范围与结果 SVG 一致。

    只裁白边、不降噪：这是**对照用的原图**，不是送模型的输入，
    加了滤波反而看不出模型到底丢没丢细节。
    """
    im = Image.open(io.BytesIO(raw))
    try:
        im.draft("RGB", (maxw * 2, maxw * 2))
    except Exception:
        pass
    im.load()
    if im.getexif().get(0x0112, 1) not in (1, None):
        im = ImageOps.exif_transpose(im)
    im = flatten_alpha(im)
    if crop:
        im = trim_white(im)
    if max(im.size) > maxw:
        k = maxw / float(max(im.size))
        im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))),
                       Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()

