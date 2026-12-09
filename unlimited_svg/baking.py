# -*- coding: utf-8 -*-
"""坐标烘焙：把模型的块内坐标直接改写成整图坐标。

做法是"改数字而不加 transform"，因为下游（浏览器、渲染器）对嵌套 transform
的叠加顺序理解不一，改数字最不容易出错。
"""
import re
from xml.etree import ElementTree

# ---------------- 群组烘焙：把切块的 <g transform> 烘焙进坐标，去掉拼接痕迹 ----------------
_BNUM = r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"

_BDTOK = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|(" + _BNUM + r")")

_BCOORD = {"x", "y", "x1", "y1", "x2", "y2", "cx", "cy"}

_BLENGTH = {"width", "height", "r", "rx", "ry", "stroke-width", "stroke-dasharray",
            "font-size", "textLength", "letter-spacing", "word-spacing",
            "stroke-dashoffset"}

_BSEP = re.compile(r"[,\s]+")

def _bfnum(v):
    return ("%.3f" % v).rstrip("0").rstrip(".") or "0"

def _bake_d(d, k, tx, ty):
    """按 path 命令语义变换 d。H/V 单坐标，A 半径+坐标，其余成对坐标。"""
    toks = _BDTOK.findall(d)
    out = []
    cmd = None
    nums = []
    def flush():
        if cmd is None:
            return
        C = cmd.upper()
        rel = cmd.islower()
        a = nums
        if C == "Z":
            out.append(cmd)
            return
        if C == "H":
            for v in a:
                out.append(cmd + " " + _bfnum(v * k + (0 if rel else tx)))
            return
        if C == "V":
            for v in a:
                out.append(cmd + " " + _bfnum(v * k + (0 if rel else ty)))
            return
        if C == "A":
            # rx ry rot large-arc sweep x y  （7 个一组）
            for i in range(0, len(a) - 6, 7):
                rx, ry, rot, la, sw, x, y = a[i:i + 7]
                ox = 0 if rel else tx
                oy = 0 if rel else ty
                out.append("%s %s %s %s %d %d %s %s" % (
                    cmd, _bfnum(rx * k), _bfnum(ry * k), _bfnum(rot),
                    int(la), int(sw), _bfnum(x * k + ox), _bfnum(y * k + oy)))
            return
        # 曲线命令整组处理：C 6 个数(3对)、Q/S 4(2对)、T 2(1对)。
        # 拆成多个独立命令会把控制点当成终点，曲线全变形。
        stride = {"C": 6, "S": 4, "Q": 4, "T": 2}.get(C, 2)
        ox = 0 if rel else tx
        oy = 0 if rel else ty
        for gi, i in enumerate(range(0, len(a) - stride + 1, stride)):
            grp = a[i:i + stride]
            vals = []
            for j in range(0, stride, 2):
                # A 已单独处理；这里都是成对坐标
                vals.append(_bfnum(grp[j] * k + ox))
                vals.append(_bfnum(grp[j + 1] * k + oy))
            # M 后跟多组坐标：第一组是 moveto，后续是隐式 lineto。
            # 全写成 M 会把子路径切断，填充图形就散成碎线。
            c = cmd
            if C == "M" and gi > 0:
                c = "l" if rel else "L"
            out.append(c + " " + " ".join(vals))
    for c, n in toks:
        if c:
            flush()
            cmd, nums = c, []
        elif n:
            nums.append(float(n))
    flush()
    return " ".join(out)

def _bake_points(v, k, tx, ty):
    nums = [float(x) for x in _BSEP.split(v.strip()) if x]
    out = []
    for i in range(0, len(nums) - 1, 2):
        out.append(_bfnum(nums[i] * k + tx) + "," + _bfnum(nums[i + 1] * k + ty))
    return " ".join(out)

def _bake_element(el, k, tx, ty):
    for name, v in list(el.attrib.items()):
        if name in _BCOORD:
            el.set(name, _bfnum(float(v) * k + (tx if name in ("x", "x1", "x2", "cx") else ty)))
        elif name in _BLENGTH:
            if name == "stroke-dasharray":
                el.set(name, " ".join(_bfnum(float(p) * k) for p in _BSEP.split(v) if p))
            else:
                el.set(name, _bfnum(float(v) * k))
        elif name == "d":
            el.set(name, _bake_d(v, k, tx, ty))
        elif name == "points":
            el.set(name, _bake_points(v, k, tx, ty))

_BSKIP = {"defs", "symbol", "marker", "clippath", "mask", "pattern",
          "lineargradient", "radialgradient", "filter", "style",
          "title", "desc", "metadata"}

_BINHERIT = {"fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin",
             "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset",
             "fill-rule", "fill-opacity", "stroke-opacity", "opacity", "color",
             "font-family", "font-size", "font-style", "font-weight",
             "text-anchor", "dominant-baseline", "letter-spacing", "paint-order"}

_BINH_LEN = {"stroke-width", "font-size", "letter-spacing", "stroke-dashoffset"}

def _bake_inherit(el, inher, k, scale=True):
    """把被拆掉的 wrapper 上的样式补到子元素（子元素自己有的不覆盖）。
    scale=True 时长度类要乘 k，因为外层 scale 已经被烘进坐标、不再存在。"""
    for a, v in inher.items():
        if el.get(a) is not None:
            continue
        if scale and a in _BINH_LEN:
            try:
                el.set(a, _bfnum(float(v) * k))
                continue
            except ValueError:
                pass
        if scale and a == "stroke-dasharray":
            try:
                el.set(a, " ".join(_bfnum(float(p) * k) for p in _BSEP.split(v) if p))
                continue
            except ValueError:
                pass
        el.set(a, v)

def _bake_walk(el, k, tx, ty):
    """递归烘焙。自带 transform 的元素绝不能再烘焙坐标——把外层变换前置到它的
    transform 里（transform 里已有 scale(k)，描边宽度会跟着缩放，不用再乘）。
    这是之前“整条内容消失”的原因：坐标烘一次 + transform 再作用一次 = 位移两倍，
    全被 clip 裁掉。
    defs/symbol/marker 里的是被 <use> 复用的定义，绝不能烘焙——否则每个引用点
    都会多叠一次变换，整组零件直接飞出画布（实测丢的是括号状支架那组）。"""
    if el.tag.split("}")[-1].lower() in _BSKIP:
        return
    tag = el.tag.split("}")[-1].lower()
    own = (el.get("transform") or "").strip()
    if tag == "use":
        # <use> 引用的是 defs 里的共用图形，那部分坐标不能烘（否则所有引用点一起错），
        # 所以只能把切块变换挂到 <use> 自己的 transform 上。
        el.set("transform", ("translate(%s,%s) scale(%s) %s"
                             % (_bfnum(tx), _bfnum(ty), _bfnum(k), own)) if own
               else "translate(%s,%s) scale(%s)" % (_bfnum(tx), _bfnum(ty), _bfnum(k)))
        return
    if own:
        el.set("transform", "translate(%s,%s) scale(%s) %s"
               % (_bfnum(tx), _bfnum(ty), _bfnum(k), own.strip()))
        return
    _bake_element(el, k, tx, ty)
    for c in list(el):
        _bake_walk(c, k, tx, ty)

def _bake_groups(svg):
    """返回烘焙后的 svg 字符串；失败则返回原样。"""
    try:
        ElementTree.register_namespace("", "http://www.w3.org/2000/svg")
        root = ElementTree.fromstring(svg)
    except Exception as _e:
        print(f"[web] 群组烘焙解析失败（保留原样）: {_e}", flush=True)
        return svg
    # 遍历所有 <g clip-path><g transform>...</g></g>
    parent_map = {c: p for p in root.iter() for c in p}
    for g in list(root.iter()):
        if g.tag != "{http://www.w3.org/2000/svg}g":
            continue
        cp = g.get("clip-path")
        if not cp or len(g) != 1:
            continue
        inner = g[0]
        tf = inner.get("transform")
        if not tf:
            continue
        m = re.fullmatch(r"translate\(\s*(" + _BNUM + r")\s*,\s*(" + _BNUM + r")\s*\)\s*scale\(\s*(" + _BNUM + r")\s*\)", tf.strip())
        if not m:
            continue
        tx, ty, k = map(float, m.groups())
        for el in list(inner):
            _bake_walk(el, k, tx, ty)
        # 拆掉 wrapper 后，wrapper 上的继承样式（font-size/fill/stroke…）会丢，
        # 表现为文字变小、线条变细。把 wrapper 的样式落到子元素上补齐。
        inher = {a: v for a, v in inner.attrib.items()
                 if a in _BINHERIT and a != "transform"}
        # clip 下放到元素本身。注意：clip-path 是相对"元素自身 transform 之后的用户坐标系"
        # 解析的，所以自带 transform 的元素不能直接挂 clip（裁框会跟着一起位移），
        # 要裹一层无 transform 的 <g clip-path> 来裁。
        kids = []
        skip = {"title", "desc", "metadata", "style", "defs"}
        for el in list(inner):
            if el.tag.split("}")[-1] in skip:
                kids.append(el)
                continue
            own_tf = (el.get("transform") or "").strip()
            _bake_inherit(el, inher, k, scale=not own_tf)
            if own_tf:
                shell = ElementTree.Element(g.tag)
                shell.set("clip-path", cp)
                inner.remove(el)
                shell.append(el)
                kids.append(shell)
            else:
                el.set("clip-path", cp)
                kids.append(el)
        p = parent_map.get(g)
        if p is None:
            continue
        idx = list(p).index(g)
        p.remove(g)
        for j, el in enumerate(kids):
            p.insert(idx + j, el)
    return ElementTree.tostring(root, encoding="unicode")

