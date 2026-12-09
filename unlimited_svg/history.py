# -*- coding: utf-8 -*-
"""历史任务存储：落盘、列表、删除、打包下载。

一次任务在 history/ 下落三样东西：原图、SVG、缩略图，外加一条 meta。
文件名一律经 _safe_id 过滤，防止历史 ID 拼出路径穿越。
"""
import io
import json
import os
import re
import time
import uuid
import zipfile

from .config import BASE
from .imaging import _dn_label, compare_base
from .state import META

# ---------------- 历史记录 ----------------
# 每次成功的结果落盘（history/<id>.svg + <id>.json），刷新/关页都不丢，
# 列表直接内嵌 SVG 当缩略图，下载就是原文件，不用再跑一次。
HIST_DIR = os.path.join(BASE, "history")

def hist_meta(tid, name="", w=0, h=0, temp=0.0, dn=None, grid=None):
    META[tid] = {"name": name or "未命名", "w": w, "h": h,
                 "temp": temp, "dn": dn, "grid": grid}
    if len(META) > 400:
        for k in list(META)[:100]:
            META.pop(k, None)

def hist_save(tid, res, raw: bytes = None):
    """成功的结果存一份（SVG + 对照用原图），返回记录 dict。"""
    try:
        svg = (res or {}).get("svg") or ""
        if not svg or not tid:
            return None
        os.makedirs(HIST_DIR, exist_ok=True)
        with open(os.path.join(HIST_DIR, tid + ".svg"), "w", encoding="utf-8") as f:
            f.write(svg)
        if raw:                        # 存原图底版，历史里才能重新对比
            try:
                with open(os.path.join(HIST_DIR, tid + ".src.png"), "wb") as f:
                    f.write(compare_base(raw))
            except Exception as e:
                print(f"[web] 原图底版保存失败: {e}", flush=True)
        m = META.get(tid, {})
        rec = {"id": tid, "name": m.get("name") or "未命名",
               "ts": int(time.time()), "w": m.get("w"), "h": m.get("h"),
               "grid": res.get("grid") or m.get("grid"),
               "cell": res.get("cell"),
               "chars": res.get("chars") or len(svg),
               "tokens": res.get("tokens"), "sec": res.get("sec"),
               # 实际切缝：历史里重新打开也能画辅助线，回看"当时切在哪"
               "cuts": res.get("cuts"),
               "temp": m.get("temp"), "dn": _dn_label(m.get("dn")),
               "bytes": len(svg)}
        with open(os.path.join(HIST_DIR, tid + ".json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
        _hist_gc()
        return rec
    except Exception as e:
        print(f"[web] 历史保存失败: {e}", flush=True)
        return None

def _hist_gc(keep: int = 400):
    """目录无限长大不是办法：超过 400 条就按时间删最旧的。"""
    try:
        files = [f for f in os.listdir(HIST_DIR) if f.endswith(".json")]
        if len(files) <= keep:
            return
        recs = []
        for f in files:
            try:
                with open(os.path.join(HIST_DIR, f), encoding="utf-8") as fh:
                    recs.append((json.load(fh).get("ts", 0), f[:-5]))
            except Exception:
                recs.append((0, f[:-5]))
        recs.sort()
        for _, tid in recs[:len(files) - keep]:
            hist_delete([tid])
    except Exception:
        pass

def hist_list(limit: int = 120):
    out = []
    try:
        for fn in os.listdir(HIST_DIR):
            if not fn.endswith(".json"):
                continue
            p = os.path.join(HIST_DIR, fn)
            try:
                with open(p, encoding="utf-8") as f:
                    r = json.load(f)
                r["src"] = os.path.exists(
                    os.path.join(HIST_DIR, fn[:-5] + ".src.png"))
                out.append(r)
            except Exception:
                continue
    except FileNotFoundError:
        return []
    out.sort(key=lambda r: r.get("ts", 0), reverse=True)
    return out[:limit]

def hist_delete(ids):
    n = 0
    for i in ids:
        for ext in (".svg", ".json", ".src.png"):
            p = os.path.join(HIST_DIR, _safe_id(i) + ext)
            try:
                os.remove(p)
                n += 1
            except OSError:
                pass
    return n

def _safe_id(s: str) -> str:
    return re.sub(r"[^\w.-]", "", s or "")[:64]

def hist_dl_name(name, tid=None):
    """下载名 = 原图名 + 短 uuid（8 位）。批量打包时一眼能对上是哪张。"""
    base = os.path.splitext(os.path.basename(name or "svg"))[0] or "svg"
    base = re.sub(r'[\\/:*?"<>|]', "_", base)
    suf = uuid.uuid5(uuid.NAMESPACE_URL, str(tid or "")).hex[:8]
    return "%s_%s.svg" % (base, suf)

def hist_zip(ids=None, with_src=True):
    """把选中的（或全部）打包成 zip，文件名 = 原图名 + 短 uuid。

    每张结果旁边配一份**同名原图**（`xxx_ab12cd34_原图.png`），两边 stem 一致，
    解压后按名字就能配对，直接左右比对"原图 → 结果"。原图取历史里的
    `.src.png` 底版（裁过白边、限宽 1600，坐标范围与 SVG 一致）。

    原图已是 PNG，deflate 只能再压掉 1~2%，却要多花几秒 CPU，所以按 STORED 存。
    """
    items = hist_list(9999)
    if ids:
        want = set(ids)
        items = [r for r in items if r["id"] in want]
    buf = io.BytesIO()
    used = {}
    n_svg = n_src = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in items:
            p = os.path.join(HIST_DIR, _safe_id(r["id"]) + ".svg")
            if not os.path.exists(p):
                continue
            stem = hist_dl_name(r.get("name"), r["id"])[:-4]
            # uuid5 由 id 定，理论上不撞；真撞了再加序号兜底
            n = used.get(stem, 0) + 1
            used[stem] = n
            if n > 1:
                stem = "%s-%d" % (stem, n)
            with open(p, encoding="utf-8") as f:
                z.writestr(stem + ".svg", f.read())
            n_svg += 1
            if not with_src:
                continue
            sp = os.path.join(HIST_DIR, _safe_id(r["id"]) + ".src.png")
            if not os.path.exists(sp):
                continue
            zi = zipfile.ZipInfo(stem + "_原图.png")
            zi.compress_type = zipfile.ZIP_STORED
            with open(sp, "rb") as f:
                z.writestr(zi, f.read())
            n_src += 1
    if with_src:
        print(f"[web] 打包 {n_svg} 个 SVG + {n_src} 张原图", flush=True)
    return buf.getvalue()

