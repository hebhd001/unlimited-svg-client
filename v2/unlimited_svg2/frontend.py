# -*- coding: utf-8 -*-
"""9030 的页面：直接复用 1.0.0 的整页 HTML，只在末尾注入一块 2.0.0 的浮层。

为什么注入而不是复制一份前端：1.0.0 的 index.html + app.css + app.js 是 110KB 的
成熟交互（上传、拖拽、进度、对比滑杆、历史），复制一份等于以后每次改前端都要改两处。
2.0.0 目前新增的只是"这次切在哪、切断了什么、有多少同款"这几项诊断信息，
用一块可折叠的小浮层挂在右上角就够，不动原页面任何结构。

浮层数据来自 /api/seg（进程内最近一次切点的统计），3 秒轮询一次；
没有数据时显示"等待首张图"。
"""

from unlimited_svg.frontend import HTML as _V1_HTML

_OVERLAY = r"""
<style>
#v2badge{position:fixed;top:10px;right:10px;z-index:99999;width:246px;
  font:12px/1.55 -apple-system,"Segoe UI",system-ui,sans-serif;color:#1f2328;
  background:rgba(255,255,255,.96);border:1px solid #d0d7de;border-radius:8px;
  box-shadow:0 4px 14px rgba(0,0,0,.12);overflow:hidden}
#v2badge h4{margin:0;padding:7px 10px;font-size:12px;font-weight:600;
  background:#0a6cff;color:#fff;cursor:pointer;display:flex;justify-content:space-between}
#v2badge h4 span{opacity:.85;font-weight:400}
#v2badge .b{padding:8px 10px;display:block}
#v2badge.min .b{display:none}
#v2badge table{width:100%;border-collapse:collapse}
#v2badge td{padding:1px 0;vertical-align:top}
#v2badge td:first-child{color:#57606a;white-space:nowrap}
#v2badge td:last-child{text-align:right;font-variant-numeric:tabular-nums}
#v2badge .warn{color:#bf3989;font-weight:600}
#v2badge .ok{color:#1a7f37;font-weight:600}
#v2badge .hint{margin-top:6px;padding-top:6px;border-top:1px dashed #d8dee4;
  color:#8c959f;font-size:11px}
</style>
<div id="v2badge">
  <h4 onclick="var e=document.getElementById('v2badge');e.classList.toggle('min')">
    2.0.0 · 内容感知切分 <span id="v2grid">—</span>
  </h4>
  <div class="b">
    <table>
      <tr><td>连通域</td><td id="v2comp">—</td></tr>
      <tr><td>切断闭合符号</td><td id="v2closed">—</td></tr>
      <tr><td>切断小图元</td><td id="v2small">—</td></tr>
      <tr><td>切线压墨</td><td id="v2ink">—</td></tr>
      <tr><td>符号复用</td><td id="v2sym">—</td></tr>
      <tr><td>分析耗时</td><td id="v2sec">—</td></tr>
    </table>
    <div class="hint" id="v2hint">等待首张图…（同一张图可在 9040 对比 1.0.0）</div>
  </div>
</div>
<script>
(function(){
  var $=function(i){return document.getElementById(i)};
  var last=0;
  function bad(n,lim){return n>lim?'<span class="warn">'+n+'</span>':String(n)}
  function tick(){
    if(Date.now()-last<2500) return;
    last=Date.now();
    fetch('/api/seg',{cache:'no-store'}).then(function(r){return r.json()}).then(function(d){
      if(!d||!d.ok||!d.data){return}
      var s=d.data;
      $('v2grid').textContent = s.grid[0]+'×'+s.grid[1]+' 格';
      $('v2comp').textContent = s.components;
      $('v2closed').innerHTML = bad(s.cut_closed,3);
      $('v2small').innerHTML = bad(s.cut_small,2);
      $('v2ink').textContent = s.ink_px+' px';
      var sy=s.symbols||{};
      $('v2sym').textContent = (sy.classes&&sy.classes.length)
        ? sy.classes.length+' 类 / '+sy.instances+' 个' : '—';
      $('v2sec').textContent = s.sec+' s';
      $('v2hint').textContent = '同款复用 '+(sy.reused_pct||0)+'% · 建议 <3 个符号被切断';
    }).catch(function(){});
  }
  setInterval(tick,3000); setTimeout(tick,800);
})();
</script>
"""

HTML = _V1_HTML.replace("</body>", _OVERLAY + "</body>", 1) if "</body>" in _V1_HTML \
    else _V1_HTML + _OVERLAY
