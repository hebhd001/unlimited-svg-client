#!/usr/bin/env python3
"""Unlimited-SVG 网页服务（纯标准库，零第三方 Web 依赖）

服务器没有外网，装不了 Flask/FastAPI，所以用 http.server 手写。
模型只加载一次常驻显存，之后每张图只花生成时间。

启动:
    cd /opt/unlimited-svg
    setsid nohup env MODEL_PATH=/opt/unlimited-svg/models/Unlimited-SVG \
        venv/bin/python -u server.py > logs/web.log 2>&1 < /dev/null &

访问: http://192.168.1.99:8000
"""

import io
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from pathlib import Path
from xml.etree import ElementTree

import torch
from PIL import Image, ImageOps
from transformers import AutoModel, AutoTokenizer

MODEL_PATH = os.environ.get("MODEL_PATH", "/opt/unlimited-svg/models/Unlimited-SVG")
SIZE = int(os.environ.get("SIZE", "2048"))
PORT = int(os.environ.get("PORT", "8000"))

_lock = threading.Lock()
_model = None
_tokenizer = None


def flatten_alpha(im):
    if im.mode not in ("RGBA", "LA", "PA") and "transparency" not in im.info:
        return im.convert("RGB")
    rgba = im.convert("RGBA")
    white = Image.new("RGB", rgba.size, (255, 255, 255))
    white.paste(rgba, mask=rgba.getchannel("A"))
    return white


def boot():
    global _model, _tokenizer
    t0 = time.time()
    print(f"[boot] 加载 {MODEL_PATH}", flush=True)
    _tokenizer = AutoTokenizer.from_pretrained(MODEL_PATH, trust_remote_code=True)
    _model = AutoModel.from_pretrained(
        MODEL_PATH, trust_remote_code=True, use_safetensors=True,
        torch_dtype=torch.bfloat16, attn_implementation="eager",
        low_cpu_mem_usage=True,
    ).eval().cuda()

    original = _model.generate

    def generate(*a, **kw):
        kw.pop("temperature", None)
        kw.update(max_new_tokens=30000, no_repeat_ngram_size=0,
                  do_sample=False, repetition_penalty=1)
        return original(*a, **kw)

    _model.generate = generate
    print(f"[boot] 就绪 {time.time() - t0:.1f}s  显存 "
          f"{torch.cuda.memory_allocated() / 1024 ** 3:.2f} GB", flush=True)


def infer(raw: bytes) -> str:
    with TemporaryDirectory() as d:
        p = Path(d) / "in.png"
        with Image.open(io.BytesIO(raw)) as im:
            im = ImageOps.exif_transpose(im)
            ImageOps.pad(flatten_alpha(im), (SIZE, SIZE),
                         method=Image.Resampling.BICUBIC,
                         color=(127, 127, 127)).save(p)
        with torch.inference_mode():
            return _model.infer(
                _tokenizer, prompt="<image> SVG:", image_file=str(p),
                output_path=d, base_size=SIZE, image_size=SIZE,
                crop_mode=False, eval_mode=True,
            )


HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>图片转 SVG</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  :root{
    --bg:#f4f3ef; --card:#fff; --fg:#191919; --muted:#7a7973;
    --line:#e3e1da; --accent:#1a5cff; --ok:#0f9d58;
  }
  @media (prefers-color-scheme:dark){
    :root{--bg:#101010;--card:#1a1a1a;--fg:#ededed;--muted:#8f8f8a;
           --line:#2a2a2a;--accent:#5b8bff;--ok:#38d17b}
  }
  body{background:var(--bg);color:var(--fg);min-height:100vh;
       font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",
            "PingFang SC","Microsoft YaHei",sans-serif;
       -webkit-font-smoothing:antialiased}
  .wrap{max-width:1120px;margin:0 auto;padding:40px 22px 60px}
  header{margin-bottom:28px}
  h1{font-size:26px;font-weight:650;letter-spacing:-.02em}
  h1 em{font-style:normal;color:var(--accent)}
  .sub{color:var(--muted);font-size:13.5px;margin-top:6px}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:18px;align-items:start}
  @media (max-width:820px){.grid{grid-template-columns:1fr}}
  .card{background:var(--card);border:1px solid var(--line);
        border-radius:16px;padding:18px}
  .card h2{font-size:12px;font-weight:600;color:var(--muted);
           letter-spacing:.08em;text-transform:uppercase;margin-bottom:14px}
  #drop{border:2px dashed var(--line);border-radius:12px;
        min-height:300px;display:flex;flex-direction:column;
        align-items:center;justify-content:center;gap:14px;
        cursor:pointer;transition:.18s;padding:24px;text-align:center;
        position:relative;overflow:hidden}
  #drop:hover,#drop.over{border-color:var(--accent);
        background:color-mix(in srgb,var(--accent) 5%,transparent)}
  #drop .ico{width:46px;height:46px;border-radius:12px;
        background:color-mix(in srgb,var(--accent) 12%,transparent);
        display:flex;align-items:center;justify-content:center;
        font-size:22px;color:var(--accent)}
  #drop p{font-size:14px}
  #drop small{color:var(--muted);font-size:12.5px}
  #preview{position:absolute;inset:0;width:100%;height:100%;
        object-fit:contain;padding:12px;background:var(--card);display:none}
  #drop.has #preview{display:block}
  #drop.has .ico,#drop.has p,#drop.has small{display:none}
  #result{min-height:300px;display:flex;align-items:center;
          justify-content:center;background:
          repeating-conic-gradient(var(--line) 0% 25%,transparent 0% 50%)
          50%/18px 18px;border-radius:12px;overflow:hidden;position:relative}
  #result img{max-width:100%;max-height:420px;display:none;background:#fff}
  #result.has img{display:block}
  #result .ph{color:var(--muted);font-size:13px;padding:20px;text-align:center}
  #result.has .ph{display:none}
  .bar{display:flex;align-items:center;gap:12px;margin-top:16px;flex-wrap:wrap}
  button{border:0;border-radius:9px;padding:10px 20px;font-size:14px;
         font-weight:550;cursor:pointer;transition:.15s;font-family:inherit}
  #dl{background:var(--accent);color:#fff}
  #dl:hover{filter:brightness(1.08)}
  #dl:disabled{opacity:.42;cursor:not-allowed}
  #new{background:transparent;color:var(--muted);border:1px solid var(--line)}
  #new:hover{color:var(--fg)}
  #status{font-size:13px;color:var(--muted);margin-left:auto;
          display:flex;align-items:center;gap:7px}
  #status.ok{color:var(--ok)}
  #status.err{color:#d93025}
  .spin{width:13px;height:13px;border:2px solid var(--line);
        border-top-color:var(--accent);border-radius:50%;
        animation:sp .7s linear infinite}
  @keyframes sp{to{transform:rotate(360deg)}}
  footer{margin-top:34px;color:var(--muted);font-size:12px;line-height:1.9}
  footer code{background:color-mix(in srgb,var(--fg) 8%,transparent);
        padding:1px 6px;border-radius:4px;font-size:11.5px}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>图片 <em>&rarr;</em> SVG</h1>
    <p class="sub">百度 Unlimited-SVG &middot; RTX 5090 本地推理 &middot; 输出可编辑矢量</p>
  </header>

  <div class="grid">
    <section class="card">
      <h2>原图</h2>
      <div id="drop">
        <div class="ico">+</div>
        <p>点击选择，或把图片拖到这里</p>
        <small>PNG / JPG / WEBP &middot; 上传后自动开始</small>
        <img id="preview" alt="">
      </div>
      <div class="bar">
        <button id="new" style="display:none">换一张</button>
        <span id="status">等待图片</span>
      </div>
    </section>

    <section class="card">
      <h2>SVG 结果</h2>
      <div id="result">
        <span class="ph">结果会显示在这里</span>
        <img id="out" alt="SVG 结果">
      </div>
      <div class="bar">
        <button id="dl" disabled>下载 .svg</button>
      </div>
    </section>
  </div>

  <footer>
    输出固定为 <code>1024&times;1024</code> viewBox，不是原图比例 &mdash; 这是模型 base 网格决定的。<br>
    图标 / 图表 / CAD 效果好；照片会偏「矢量概括」风格。
  </footer>
</div>

<script>
const drop = document.getElementById('drop');
const input = document.createElement('input');
input.type = 'file';
input.accept = 'image/*';
const preview = document.getElementById('preview');
const outImg = document.getElementById('out');
const result = document.getElementById('result');
const statusEl = document.getElementById('status');
const dlBtn = document.getElementById('dl');
const newBtn = document.getElementById('new');
let svgText = '', busy = false;

function setStatus(text, cls, spin) {
  statusEl.className = cls || '';
  statusEl.innerHTML = (spin ? '<span class="spin"></span>' : '') + text;
}

drop.onclick = () => { if (!busy) input.click(); };
newBtn.onclick = () => { input.value = ''; input.click(); };
input.onchange = () => { if (input.files[0]) run(input.files[0]); };

['dragenter','dragover'].forEach(e => drop.addEventListener(e, ev => {
  ev.preventDefault(); if (!busy) drop.classList.add('over');
}));
['dragleave','drop'].forEach(e => drop.addEventListener(e, ev => {
  ev.preventDefault(); drop.classList.remove('over');
}));
drop.addEventListener('drop', ev => {
  const f = ev.dataTransfer.files[0];
  if (f && !busy) run(f);
});
document.addEventListener('paste', ev => {
  const it = [...(ev.clipboardData?.items || [])].find(i => i.type.startsWith('image/'));
  if (it && !busy) run(it.getAsFile());
});

async function run(file) {
  if (busy) return;
  busy = true;
  svgText = '';
  dlBtn.disabled = true;
  result.classList.remove('has');
  newBtn.style.display = 'none';

  preview.src = URL.createObjectURL(file);
  drop.classList.add('has');
  setStatus('上传中…', '', true);

  const t0 = Date.now();
  try {
    const timer = setTimeout(() => setStatus('推理中，约 15~30 秒…', '', true), 1200);
    const res = await fetch('/api/svg', {
      method: 'POST',
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      body: file
    });
    clearTimeout(timer);
    const j = await res.json();
    if (!j.ok) throw new Error(j.error || '转换失败');

    svgText = j.svg;
    outImg.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(j.svg);
    result.classList.add('has');
    dlBtn.disabled = false;
    newBtn.style.display = '';
    const sec = ((Date.now() - t0) / 1000).toFixed(1);
    setStatus('完成 · ' + sec + ' 秒 · ' + j.chars + ' 字符', 'ok');
  } catch (e) {
    setStatus('失败: ' + e.message, 'err');
  } finally {
    busy = false;
  }
}

dlBtn.onclick = () => {
  if (!svgText) return;
  const blob = new Blob([svgText], { type: 'image/svg+xml' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'output-' + Date.now() + '.svg';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
};
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "UnlimitedSVG/1.0"

    def log_message(self, fmt, *args):
        print(f"[web] {self.address_string()} {fmt % args}", flush=True)

    def _send(self, body: bytes, ctype: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", code)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/health":
            self._json({"ok": True, "model": MODEL_PATH,
                        "vram_gb": round(torch.cuda.memory_allocated() / 1024 ** 3, 2)})
        else:
            self._send(b"not found", "text/plain", 404)

    def do_POST(self):
        if self.path != "/api/svg":
            self._send(b"not found", "text/plain", 404)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                self._json({"ok": False, "error": "没有收到图片数据"}, 400)
                return
            raw = self.rfile.read(n)
            t0 = time.time()
            with _lock:
                out = infer(raw)
            m = re.search(r"<svg\b.*?</svg>", out, re.DOTALL)
            if not m:
                self._json({"ok": False,
                            "error": "未得到完整 SVG（多半撞到 30000 token 上限）"}, 500)
                return
            svg = m.group()
            ElementTree.fromstring(svg)
            self._json({"ok": True, "svg": svg, "chars": len(out),
                        "sec": round(time.time() - t0, 1)})
            print(f"[web] 完成 {time.time() - t0:.1f}s  {len(svg)} bytes", flush=True)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)


def main():
    boot()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[web] http://0.0.0.0:{PORT}  就绪", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
