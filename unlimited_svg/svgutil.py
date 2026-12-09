# -*- coding: utf-8 -*-
"""SVG 通用工具：画布尺寸、path 几何解析、裁画布、闭合、去复读。

这里只处理"单个 SVG 字符串"，不涉及切块与坐标变换——那些在 tiling / baking。
"""
import re

def svg_canvas_side(svg: str, default: int) -> int:
    """模型这次用的画布边长（读它自己写的 width/height）。

    必须按它写的来算裁剪框：encoder 内部恒定缩到 1024，模型经常"看到 2048
    的画布、却按 1024 的坐标画"——我们用 pad_box(..., 2048) 去裁，内容就只剩
    左上四分之一，右侧一大片空白。实测 1253×745 截图就是这么废掉的。
    """
    m = re.match(r"<svg\b[^>]*>", svg, re.DOTALL)
    if not m:
        return default
    tag = m.group()

    def num(key):
        mm = re.search(key + r"\s*=\s*[\"']\s*([\d.]+)(?:px)?\s*[\"']", tag)
        return float(mm.group(1)) if mm else None

    w, h = num("width"), num("height")
    if not w or not h:
        mm = re.search(r"viewBox\s*=\s*[\"']([-\d.\s,]+)[\"']", tag)
        if mm:
            v = [float(x) for x in re.split(r"[\s,]+", mm.group(1).strip()) if x]
            if len(v) == 4:
                w, h = v[2], v[3]
    if not w or not h or abs(w - h) > 2:
        return default                 # 不是方画布：按常规兜底
    side = int(round((w + h) / 2.0))
    return side if 512 <= side <= 4096 else default

def svg_wh(svg: str):
    """模型自己写的画布宽高；读不到返回 (0, 0)。"""
    m = re.match(r"<svg\b[^>]*>", svg, re.DOTALL)
    if not m:
        return 0, 0
    tag = m.group()

    def num(key):
        mm = re.search(key + r"\s*=\s*[\"']\s*([\d.]+)(?:px)?\s*[\"']", tag)
        return float(mm.group(1)) if mm else 0.0

    return num("width"), num("height")

_D_RE = re.compile(r"[A-Za-z]|-?\d*\.?\d+(?:e-?\d+)?")

_D_CNT = {"M": 2, "L": 2, "T": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "A": 7, "Z": 0}

def _path_pts(d: str):
    """把 d 粗略展开成一串点，只用来估包围盒。

    控制点、弧的端点都算进去，包围盒会略大一点点——比裁掉内容安全。
    遇到看不懂的（比如缺参数的相对指令）就地停下，返回已算出的部分。
    """
    toks = _D_RE.findall(d or "")
    pts = []
    cx = cy = sx = sy = 0.0
    cmd = None
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.isalpha():
            cmd = t
            i += 1
            if cmd in "Zz":
                pts.append((sx, sy))
                cx, cy = sx, sy
            continue
        if cmd is None:
            i += 1
            continue
        k = _D_CNT.get(cmd.upper(), 2)
        vals = []
        while len(vals) < k and i < len(toks) and not toks[i].isalpha():
            try:
                vals.append(float(toks[i]))
            except ValueError:
                break
            i += 1
        if len(vals) < k:
            break
        rel = cmd.islower()
        u = cmd.upper()
        if u in ("M", "L", "T"):
            x, y = vals[-2], vals[-1]
            if rel:
                x += cx
                y += cy
            if u == "M":
                sx, sy = x, y
            pts.append((x, y))
            cx, cy = x, y
        elif u == "H":
            x = vals[0] + (cx if rel else 0.0)
            pts.append((x, cy))
            cx = x
        elif u == "V":
            y = vals[0] + (cy if rel else 0.0)
            pts.append((cx, y))
            cy = y
        elif u in ("C", "S", "Q"):
            for j in range(0, k, 2):
                x, y = vals[j], vals[j + 1]
                if rel:
                    x += cx
                    y += cy
                pts.append((x, y))
            cx, cy = pts[-1]
        else:                                   # A
            x, y = vals[-2], vals[-1]
            if rel:
                x += cx
                y += cy
            pts.append((x, y))
            cx, cy = x, y
        if cmd == "M":
            cmd = "L"
    return pts

_EL_ATTR = re.compile(r"([\w:-]+)\s*=\s*\"([^\"]*)\"")

_TOK = re.compile(r"<(/?)(g|[A-Za-z][\w:-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*?)(/?)>", re.S)

_ID = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mat_of(s: str):
    """transform 串 → 仿射矩阵 (a,b,c,d,e,f)。

    只认 translate / scale / matrix —— 模型画图几乎只用这三个。
    按 SVG 语义从左到右依次作用（右边的先应用），所以是累乘。
    """
    m = _ID
    for name, arg in re.findall(r"(matrix|translate|scale)\s*\(([^)]*)\)", s or ""):
        v = [float(x) for x in re.findall(r"-?\d*\.?\d+(?:[eE][-+]?\d+)?", arg)]
        if name == "translate":
            tx = v[0] if v else 0.0
            ty = v[1] if len(v) > 1 else 0.0
            n = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif name == "scale":
            sx = v[0] if v else 1.0
            sy = v[1] if len(v) > 1 else sx
            n = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        else:
            n = tuple(v[:6]) if len(v) >= 6 else _ID
        a, b, c, d, e, f = m
        na, nb, nc, nd, ne, nf = n
        m = (a * na + c * nb, b * na + d * nb,
             a * nc + c * nd, b * nc + d * nd,
             a * ne + c * nf + e, b * ne + d * nf + f)
    return m


def _apply(m, x, y):
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def _attr_num(a, key, default=0.0):
    v = a.get(key)
    if not v:
        return default
    m = re.match(r"\s*(-?\d*\.?\d+)", v)
    return float(m.group(1)) if m else default


def vis_count(svg: str, vis=None, cap: int = 30000) -> int:
    """数"现在屏幕上真能看见的图元顶点"。

    vis=None：按模型自己声明的画布（viewBox）判 —— 1x1 路径用这个。
    vis=(k, tx, ty, x0, y0, x1, y1)：模型坐标先按 translate+scale 换到整图坐标，
    再跟这一块的裁剪矩形比 —— 分块路径必须用它。

    为什么分块要单独传：一块把内容画到隔壁格子里时，坐标全部合法（0..1024），
    `_wild_at_tail` 那种"数值超过画布 3 倍"的判据一次都不会响，可这一格屏上就是空的。

    只统计，不判断；阈值在调用方（llm._vis_stall）。
    """
    if not svg:
        return 0
    if vis is None:
        m = re.search(r"viewBox\s*=\s*\"([-\d.\s,]+)\"", svg[:600])
        if m:
            v = [float(x) for x in re.split(r"[\s,]+", m.group(1).strip()) if x]
            box = (v[0], v[1], v[0] + v[2], v[1] + v[3]) if len(v) == 4 else None
        else:
            box = None
        if box is None:
            m = re.search(r"<svg\b[^>]*\bwidth\s*=\s*\"(\d+)", svg[:600])
            w = float(m.group(1)) if m else 1024.0
            box = (0.0, 0.0, w, w)
        if box[2] - box[0] <= 0 or box[3] - box[1] <= 0:
            return 0
        mx, my = (box[2] - box[0]) * 0.02, (box[3] - box[1]) * 0.02
        region = (box[0] - mx, box[1] - my, box[2] + mx, box[3] + my)
        base = _ID
    else:
        k, tx, ty, x0, y0, x1, y1 = vis
        region = (x0, y0, x1, y1)
        base = (k, 0.0, 0.0, k, tx, ty)

    x0, y0, x1, y1 = region
    n = 0
    stack = []
    cur = base
    for t in _TOK.finditer(svg):
        closing, name, attrs, selfclose = t.groups()
        low = name.lower()
        if low == "g":
            if closing:
                if stack:
                    cur = stack.pop()
            elif not selfclose:
                stack.append(cur)
                cur = _compose(cur, _mat_of(dict(_EL_ATTR.findall(attrs)).get("transform", "")))
            continue
        if closing:
            continue
        if low not in ("path", "line", "rect", "circle", "ellipse", "polyline",
                       "polygon", "text", "tspan"):
            continue
        a = dict(_EL_ATTR.findall(attrs))
        m = _compose(cur, _mat_of(a.get("transform", "")))
        pts = []
        if low == "path" and a.get("d"):
            pts = _path_pts(a["d"])
        elif low in ("polyline", "polygon"):
            v = [float(x) for x in re.findall(r"-?\d*\.?\d+", a.get("points", ""))]
            pts = list(zip(v[0::2], v[1::2]))
        elif low == "line":
            pts = [(_attr_num(a, "x1"), _attr_num(a, "y1")),
                   (_attr_num(a, "x2"), _attr_num(a, "y2"))]
        elif low == "rect":
            rx, ry = _attr_num(a, "x"), _attr_num(a, "y")
            pts = [(rx, ry), (rx + _attr_num(a, "width"), ry + _attr_num(a, "height"))]
        elif low == "circle":
            cx, cy, r = _attr_num(a, "cx"), _attr_num(a, "cy"), _attr_num(a, "r")
            pts = [(cx - r, cy - r), (cx + r, cy + r)]
        elif low == "ellipse":
            cx, cy = _attr_num(a, "cx"), _attr_num(a, "cy")
            pts = [(cx - _attr_num(a, "rx"), cy - _attr_num(a, "ry")),
                   (cx + _attr_num(a, "rx"), cy + _attr_num(a, "ry"))]
        else:                                   # text / tspan：标注文字也是可见内容
            if a.get("x") or a.get("y"):
                pts = [(_attr_num(a, "x"), _attr_num(a, "y"))]
        for x, y in pts:
            X, Y = _apply(m, x, y)
            if x0 <= X <= x1 and y0 <= Y <= y1:
                n += 1
                if n >= cap:                    # 长 path 有几十万点，够数就行
                    return n
    return n


def _compose(p, c):
    """p ∘ c：先 c 再 p。"""
    a, b, cc, d, e, f = p
    na, nb, nc, nd, ne, nf = c
    return (a * na + cc * nb, b * na + d * nb,
            a * nc + cc * nd, b * nc + d * nd,
            a * ne + cc * nf + e, b * ne + d * nf + f)


def crop_svg_canvas(svg: str, box):
    """把结果 SVG 的外框从"补过灰边的方画布"裁到实际内容范围。

    1×1 时模型看到的是 1024×1024 的方图，内容居中、四周是灰边；
    直接显示会在宽屏里浪费一大圈空白，原图对比也跟着变小。
    只改最外层 <svg> 的 width/height/viewBox，内部坐标原样不动。
    """
    ox, oy, cw, ch = box
    m = re.match(r"<svg\b[^>]*>", svg, re.DOTALL)
    if not m:
        return svg
    tag = re.sub(r"\s(viewBox|width|height)\s*=\s*[\"'][^\"']*[\"']", "", m.group())
    tag = tag[:-1].rstrip() + (' width="%d" height="%d" viewBox="%d %d %d %d">'
                               % (cw, ch, ox, oy, cw, ch))
    return tag + svg[m.end():]

def _rename_ids(inner: str, prefix: str) -> str:
    """切块合并时不同块可能有同名 id（marker/clipPath/gradient），加前缀避免串味。"""
    ids = set(re.findall(r'\bid="([^"]+)"', inner))
    for i in sorted(ids, key=len, reverse=True):
        inner = inner.replace(f'id="{i}"', f'id="{prefix}{i}"')
        inner = re.sub(rf'url\(#{re.escape(i)}\)', f'url(#{prefix}{i})', inner)
        inner = re.sub(rf'href="#{re.escape(i)}"', f'href="#{prefix}{i}"', inner)
    return inner

def strip_loop(text: str) -> str:
    """模型偶尔会陷进死循环（典型是无限喷 " 0 0 0..."、" 6 6 6..."），从重复起点切掉。

    注意退化可能发生得很早（实测在 2500 字符处就开始、一直喷到 32k），
    所以必须扫全文，不能只看尾巴。
    """
    # 1) 同一个短 token 连续重复 80 次以上 —— 退化最典型的样子
    m = re.search(r"\b(\S{1,6})\b(?:[ \t,]*\1\b){79,}", text)
    if m:
        return text[:m.start()] + "\n"

    # 2) 较长的重复块（一段 path 被反复重画）
    for size in (400, 300, 200, 120, 80):
        limit = len(text) - size * 4
        if limit <= 0:
            continue
        i = 0
        while i < limit:
            blk = text[i:i + size]
            if len(blk.strip()) < size // 2:
                i += 1
                continue
            cnt, j = 1, i + size
            while text[j:j + size] == blk:
                cnt += 1
                j += size
            if cnt >= 4:
                return text[:i] + "\n"
            i += size if cnt == 1 else j        # 跳过已确认不重复的区域
    return text

VOID_OK = {"path", "circle", "rect", "line", "polygon", "polyline",
           "ellipse", "image", "use", "stop", "br"}

def close_svg(partial: str) -> str:
    """把被截断的 SVG 补成合法 XML：丢掉尾部碎片，按标签栈补齐所有未闭合元素。"""
    s = partial
    lt = s.rfind("<")
    if lt != -1 and ">" not in s[lt:]:                # 尾部半个标签，直接扔
        s = s[:lt]
    stack = []
    for m in re.finditer(r"<(/?)([a-zA-Z][\w:-]*)([^>]*?)(/?)>", s):
        closing, name, _attrs, selfclose = m.groups()
        if closing:
            if name in stack:
                while stack and stack.pop() != name:
                    pass
        elif selfclose or name.lower() in VOID_OK or name.lower() == "svg":
            continue                             # 根节点 svg 由函数末尾统一补，别重复
        else:
            stack.append(name)
    tail = "".join(f"</{n}>" for n in reversed(stack))
    return s + "\n" + tail + "\n</svg>"

