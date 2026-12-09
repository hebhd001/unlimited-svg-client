# -*- coding: utf-8 -*-
"""XML 清洗与修复：模型输出几乎不可能一次就是合法 XML。

顺序很重要：去复读 → 闭合标签 → 去重复属性 → 转义裸 & → 补 viewBox
→ 去占位底色。任何一步跳过都可能导致整图白页。
"""
import re
from xml.etree import ElementTree

from .svgutil import VOID_OK, close_svg, strip_loop

_AMP = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")

_TAG = re.compile(r"<([A-Za-z][\w:-]*)((?:\s+[\w:-]+\s*=\s*\"[^\"]*\")+)\s*(/?)>")

_ATTR = re.compile(r"([\w:-]+)\s*=\s*\"([^\"]*)\"")

def _sanitize_xml(s: str) -> str:
    """模型偶尔吐出裸 & 或控制字符，合并时会让整段 XML 解析失败。"""
    s = _AMP.sub("&amp;", s)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)
    return _dedup_attrs(s)

def _inner_svg(text: str) -> str:
    m = re.search(r"<svg\b[^>]*>(.*)</svg>", text, re.DOTALL)
    return _sanitize_xml(m.group(1)) if m else ""

def _partial_svg(text: str):
    """把"还没写完"的输出补成合法 SVG，供生成过程中预览。

    只取最后一个 <svg 起点之后的内容；截到最后一个 '>'（丢掉写了半截的属性），
    再用 close_svg 补齐标签栈。补不出来就返回 None，1 秒后拿更新的文本再试。
    """
    i = text.rfind("<svg")
    if i > 0 and text[i - 1] == "/":        # 命中的是 </svg> 的尾巴，往前再找真根节点
        i = text.rfind("<svg", 0, i - 1)
    if i < 0:
        return None
    part = text[i:]
    gt = part.rfind(">")
    if gt <= 0:
        return None
    part = part[:gt + 1]
    try:
        # 半途的稿子里也可能有忘了自闭合的空元素，一并补正，别让中间稿时有时无
        s = _fix_xml(close_svg(part))
        ElementTree.fromstring(s)
        return s
    except Exception:
        return None

def _dedup_tag(tag: str) -> str:
    """重建一个开标签：同名属性只留第一份，值统一成双引号。

    模型偶尔会把同一个属性写两遍（`<text x="102" ... x="102">`），XML 里这是
    致命错误——    浏览器给 <img> 喂 data:image/svg+xml 时按严格 XML 解析，整张图
    直接不显示，用户看到的就是"生成成功但预览渲染失败"。
    """
    if tag.startswith("</") or tag.startswith("<!") or tag.startswith("<?"):
        return tag                          # 闭合标签 / 声明原样返回
    n = len(tag)
    i = 1
    while i < n and not tag[i].isspace() and tag[i] not in "/>":
        i += 1
    name = tag[1:i]
    seen, parts, tail = set(), [], ">"
    while i < n:
        while i < n and tag[i].isspace():
            i += 1
        if i >= n:
            break
        if tag[i] == ">":
            tail, i = ">", i + 1
            break
        if tag[i] == "/":
            j = i + 1
            while j < n and tag[j].isspace():
                j += 1
            if j < n and tag[j] == ">":
                tail, i = "/>", j + 1
                break
            i += 1
            continue
        s = i
        while i < n and tag[i] not in "= \t\r\n/>":
            i += 1
        an = tag[s:i].strip()
        if not an:
            i += 1
            continue
        j = i
        while j < n and tag[j].isspace():
            j += 1
        if j < n and tag[j] == "=":
            j += 1
            while j < n and tag[j].isspace():
                j += 1
            if j < n and tag[j] in "\"'":
                q = tag[j]
                j += 1
                vs = j
                while j < n and tag[j] != q:
                    j += 1
                val = tag[vs:j]
                i = j + 1 if j < n else j
            else:
                vs = j
                while j < n and tag[j] not in " \t\r\n/>":
                    j += 1
                val = tag[vs:j]
                i = j
            pair = '%s="%s"' % (an, val.replace('"', "&quot;") if '"' in val else val)
        else:
            pair = an
            i = j
        low = an.lower()
        if low in seen:          # 重复属性：丢掉后来的，XML 才合法
            continue
        seen.add(low)
        parts.append(pair)
    return "<" + name + ((" " + " ".join(parts)) if parts else "") + tail

def _dedup_attrs(svg: str) -> str:
    """逐个标签去重复属性；注释 / CDATA / 处理指令原样跳过。"""
    if not svg or "=" not in svg:
        return svg
    out, i, n = [], 0, len(svg)
    while True:
        j = svg.find("<", i)
        if j < 0:
            out.append(svg[i:])
            break
        out.append(svg[i:j])
        if j + 1 >= n:
            out.append(svg[j:])
            break
        c = svg[j + 1]
        if c in "!?":                        # <!-- --> / <![CDATA[ ]]> / <?xml ?>
            k = svg.find("-->", j) if svg.startswith("<!--", j) else -1
            if k < 0:
                k = svg.find("]]>", j) if svg.startswith("<![CDATA[", j) else -1
            if k < 0:
                k = svg.find("?>", j) if c == "?" else -1
            k = n if k < 0 else k + (3 if svg.startswith(("<!--", "<![CDATA["), j) else 2)
            out.append(svg[j:k])
            i = k
            continue
        k, q = j + 1, ""
        while k < n:
            ch = svg[k]
            if q:
                if ch == q:
                    q = ""
            elif ch in "\"'":
                q = ch
            elif ch == ">":
                break
            k += 1
        if k >= n:                           # 没闭合的尾巴，原样留着
            out.append(svg[j:])
            break
        out.append(_dedup_tag(svg[j:k + 1]))
        i = k + 1
    return "".join(out)

# SVG 里不可能有子元素的标签。模型偶尔会写成 <path d="...">（忘了自闭合），
# 后面的 </g> 撞上来就是 mismatched tag，浏览器按严格 XML 解析整张白屏。
_EMPTY_EL = VOID_OK | {"stop", "animate", "animatetransform", "set"}

def _fix_xml(svg: str) -> str:
    """一次扫描同时做两件事：去重复属性 + 把标签结构补正。

    模型输出的两种致命伤都会让 <img src="data:image/svg+xml,..."> 整张不显示：

      1) 同一标签写两遍同名属性  → duplicate attribute
      2) <path ...> 忘了自闭合    → mismatched tag

    这里按标签栈重建：空元素强制自闭合、多余的闭合标签丢掉、缺的补上。
    只动标签，元素之间的文本原样保留，图形内容一个不删。
    """
    if not svg or "<" not in svg:
        return svg
    out, stack = [], []
    i, n = 0, len(svg)
    while True:
        j = svg.find("<", i)
        if j < 0:
            out.append(svg[i:])
            break
        out.append(svg[i:j])
        if j + 1 >= n:
            break                                   # 尾部半个标签，丢掉
        c = svg[j + 1]
        if c not in "/!?" and not c.isalpha():
            out.append("<")                         # 文本里的裸 '<'，不是标签
            i = j + 1
            continue
        if c in "!?":                               # <!-- --> / <![CDATA[ ]]> / <?xml ?>
            k = -1
            if svg.startswith("<!--", j):
                k = svg.find("-->", j)
            elif svg.startswith("<![CDATA[", j):
                k = svg.find("]]>", j)
            elif c == "?":
                k = svg.find("?>", j)
            if k < 0:
                break                               # 没闭合，后面都不要了
            end = k + (3 if svg.startswith(("<!--", "<![CDATA["), j) else 2)
            out.append(svg[j:end])
            i = end
            continue
        k, q = j + 1, ""
        while k < n:
            ch = svg[k]
            if q:
                if ch == q:
                    q = ""
            elif ch in "\"'":
                q = ch
            elif ch == ">":
                break
            k += 1
        if k >= n:
            break                                   # 标签写到一半被截断，丢掉
        raw = svg[j:k + 1]
        i = k + 1
        if raw.startswith("</"):
            name = raw[2:-1].strip().split()[0] if raw[2:-1].strip() else ""
            low = name.lower()
            if low in _EMPTY_EL:
                continue                            # 空元素已自闭合，伪闭合标签丢掉
            lows = [x.lower() for x in stack]
            if low not in lows:
                continue                            # 没有对应开标签的多余 </g>
            while stack and stack[-1].lower() != low:
                out.append("</" + stack.pop() + ">")   # 先补齐中间忘关的
            if stack:
                out.append("</" + stack.pop() + ">")
            continue
        tag = _dedup_tag(raw)
        m = re.match(r"<([a-zA-Z][\w:.-]*)", tag)
        name = m.group(1) if m else ""
        low = name.lower()
        closed = tag.rstrip().endswith("/>")
        if low in _EMPTY_EL:
            if not closed:
                tag = tag[:-1].rstrip() + "/>"      # 忘了自闭合 → 补上
            out.append(tag)
            continue
        out.append(tag)
        if not closed:
            stack.append(name)
    while stack:
        out.append("</" + stack.pop() + ">")        # 兜底：把没关的补齐
    return "".join(out)

_VB_RE = re.compile(r"""(<svg\b[^>]*?\bviewBox\s*=\s*["'])\s*
                     (-?[\d.]+)[\s,]+(-?[\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*(["'])""",
                    re.X)

def _norm_viewbox(svg: str) -> str:
    """viewBox 的原点拉回 (0,0)。

    模型偶尔把 viewBox 起点写成非 0（`viewBox="151 0 721 1024"`），但它画的图形
    是从 0 开始的 —— 浏览器按 viewBox 映射，就会把左边 151 裁掉、整张图整体错位。
    画布尺寸取 (x+w, y+h)：内容一个都不裁，最多右边多留白。
    """
    m = _VB_RE.search(svg)
    if not m:
        return svg
    x, y, w, h = (float(m.group(i)) for i in range(2, 6))
    if x == 0 and y == 0:
        return svg
    st = m.start()                     # group(1) 就是以 <svg 开头的，不用再往回找
    en = svg.find(">", m.end())
    if en < 0:
        return svg
    W, H = x + w, y + h
    tag = _VB_RE.sub(lambda mm: "%s0 0 %g %g%s" % (mm.group(1), W, H, mm.group(6)),
                     svg[st:en + 1], count=1)
    tag = re.sub(r"""(\swidth\s*=\s*["'])\s*[-\d.]+\s*(["'])""",
                 lambda mm: "%s%g%s" % (mm.group(1), W, mm.group(2)), tag, count=1)
    tag = re.sub(r"""(\sheight\s*=\s*["'])\s*[-\d.]+\s*(["'])""",
                 lambda mm: "%s%g%s" % (mm.group(1), H, mm.group(2)), tag, count=1)
    return svg[:st] + tag + svg[en + 1:]

# 模型给空白块铺的占位底色，固定就这几档（见 image4/26/41/2 的实测输出）
_PLACEHOLDER_FILLS = {"#f5f5f5", "#e9e9e9", "#fafafa", "#ededed", "#f0f0f0", "#eeeeee",
                      "#e5e5e5", "#e6e6e6", "#e8e8e8", "#eaeaea", "#ececec",
                      "#f2f2f2", "#f4f4f4", "#f7f7f7", "#f8f8f8", "#f9f9f9"}
_BG_WHITES = {"#fff", "#ffffff", "#fefefe", "#fdfdfd", "white"}

def _drop_placeholder_bg(svg: str) -> str:
    """删掉模型铺的"底板"：浅灰占位块 + 整幅纯白背景。

    两类底板，判据不同：

    1. **浅灰占位**（`#f5f5f5` 等）：切块时某块接近纯白，模型会铺一块浅灰底
       示意"这块没内容"，例如 `<path fill="#f5f5f5" d="M0 0H512V512H0Z"/>`。
       多块拼起来就是棋盘状灰块（用户实测 image4/26/41/2 都有）。这些矩形覆盖
       画布 1/4 以上、无描边、颜色固定几档浅灰，删掉不影响真实线条。

    2. **纯白底**（`white` / `#fff`）：模型有时会把整块刷成白底，输出贴到深色
       文档/PPT 上就是一块白板。只删"几乎盖满整幅画布"（边长 ≥800、面积 ≥64 万，
       对 1024 视口约 78% 边长 / 61% 面积）且无描边的——图纸里真实的小白块
       （孔、遮罩、箭头 marker 的 `<rect width="6">`）都远小于这个阈值，不会误删。

    不依赖根 viewBox（分块时传进来的是 <svg> 内部片段），直接按模型 1024 画布判断。
    同时认 `<path>`（M/H/V 闭合矩形）和 `<rect>` 两种写法——之前只认 path，
    所以模型改用 `<rect width="512" height="512">` 时灰块会漏网。
    """
    def box_of(tag: str, name: str):
        """取出 (x0, y0, w, h)；只认矩形，不认曲线。"""
        if name == "rect":
            def num(k, d=0.0):
                m = re.search(r'\b%s="(-?[\d.]+)"' % k, tag)
                return float(m.group(1)) if m else d
            return num("x"), num("y"), num("width"), num("height")
        d = re.search(r'\bd="([^"]*)"', tag)
        if not d:
            return None
        path = d.group(1)
        # 必须是纯 H/V 闭合矩形。含弧(A/a)或曲线(C/S/Q/T)的一律不算——
        # 这些指令的参数里有半径和旗标（如 "A 3.76 3.76 0 1 1 919 190"），
        # 当坐标取 max/min 会凭空撑出几百像素的假包围盒，把 7px 的小圆判成整幅白底。
        if re.search(r'[AaCcSsQqTt]', path):
            return None
        pts = re.findall(r'[MHVZmhvz]|-?\d*\.?\d+', path)
        if not pts or pts[0] != "M" or "Z" not in "".join(pts):
            return None
        nums = [float(p) for p in pts if re.match(r'^-?\d', p)]
        if len(nums) < 4:
            return None
        xs_, ys_ = nums[0::2], nums[1::2]
        x0, y0 = min(xs_), min(ys_)
        return x0, y0, max(xs_) - x0, max(ys_) - y0

    def kind_of(tag: str, name: str) -> int:
        """0 = 不动，1 = 浅灰占位，2 = 纯白底板。"""
        f = re.search(r'\bfill="([^"]+)"', tag)
        if not f or "stroke" in tag:
            return 0
        fill = f.group(1).lower()
        bb = box_of(tag, name)
        if not bb:
            return 0
        x0, y0, w_, h_ = bb
        if fill in _PLACEHOLDER_FILLS:
            return 1 if (w_ >= 300 and h_ >= 300 and w_ * h_ >= 90000) else 0
        # 白底还要求"从画布原点铺开"（左上角贴边），否则图纸里真实的白色面板
        # （比如 900×900 居中）会被当成底板删掉，内容直接缺一块。
        if fill in _BG_WHITES:
            return 2 if (w_ >= 800 and h_ >= 800 and w_ * h_ >= 640000
                         and abs(x0) <= 8 and abs(y0) <= 8) else 0
        return 0

    n = [0, 0]

    def repl(mt):
        name = mt.group(1)
        tag = mt.group(0)
        k = kind_of(tag, name)
        if k:
            n[k - 1] += 1
            return ""
        return tag

    out = re.sub(r"<(path|rect)\b[^>]*/>", repl, svg)
    if n[0] or n[1]:
        print(f"[web] 移除底板：浅灰占位 {n[0]} 块、白底 {n[1]} 块", flush=True)
    return out

def _svg_or_repair(out: str):
    """从模型输出里取 SVG；没写完就切掉死循环尾巴再补结构。

    返回 (svg 文本 或 None, 是否截断, finish 由调用方另取)
    """
    m = re.search(r"<svg\b.*?</svg>", out, re.DOTALL)
    if m:
        svg = _fix_xml(m.group())
        try:
            ElementTree.fromstring(svg)
        except Exception as e:
            # 还有别的毛病：截到最后能闭合的地方再补一次，能救就救
            svg2 = _fix_xml(close_svg(svg))
            try:
                ElementTree.fromstring(svg2)
                print(f"[web] SVG 结构不合法（{e}），修复后返回", flush=True)
                svg = svg2
            except Exception:
                print(f"[web] SVG 仍不合法（{e}），原样返回", flush=True)
        return _drop_placeholder_bg(svg), False
    part = re.search(r"<svg\b.*", out, re.DOTALL)
    if not part:
        return None, True
    fixed = _fix_xml(close_svg(strip_loop(part.group())))
    try:
        ElementTree.fromstring(fixed)
        return _drop_placeholder_bg(fixed), True
    except Exception:
        return None, True

