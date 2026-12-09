# -*- coding: utf-8 -*-
"""9030 的页面：复用 1.0.0 的整页 HTML，在右上角挂一块 **可操作** 的 2.0 面板。

为什么注入而不是复制一份前端：1.0.0 的 index.html + app.css + app.js 是 110KB 的
成熟交互（上传、拖拽、进度、对比滑杆、历史），复制一份等于以后每次改前端都要改两处。
所以 2.0 的一切差异都收在这一块面板里：

  ① 策略 2.0 内容感知 / 1.0 方格      → POST /api/segcfg?mode=
  ② 避让窗口 ±N%                      → POST /api/segcfg?win=
  ③ 符号保护（闭环/小图元不许被切）    → POST /api/segcfg?blk=
  ④ 「对比切分」：选一张图，**不跑模型**，
     两秒内给出 1.0 与 2.0 的切点并排图 + 各自劈开几个符号
                                        → POST /api/cuts?cell=&win=&blk=

④ 是这一版最关键的东西。之前的浮层只报"这次切了几个"，是事后、只读、
还得先跑完几十块才看得到；现在可以在**出图之前**就把两套切法摊开对比。
一张 9352×3308 的图要跑 108 块、几十分钟，而"切在哪"两秒就能看见。
"""

from unlimited_svg.frontend import HTML as _V1_HTML

_OVERLAY = r"""
<style>
#v2badge{position:fixed;top:10px;right:10px;z-index:99999;width:268px;
  font:12px/1.55 -apple-system,"Segoe UI",system-ui,sans-serif;color:#1f2328;
  background:rgba(255,255,255,.97);border:1px solid #d0d7de;border-radius:8px;
  box-shadow:0 4px 14px rgba(0,0,0,.12);overflow:hidden}
#v2badge h4{margin:0;padding:7px 10px;font-size:12px;font-weight:600;
  background:#0a6cff;color:#fff;cursor:pointer;display:flex;justify-content:space-between}
#v2badge h4 span{opacity:.85;font-weight:400}
#v2badge .b{padding:8px 10px}
#v2badge.min .b{display:none}
#v2badge table{width:100%;border-collapse:collapse}
#v2badge td{padding:1px 0;vertical-align:top}
#v2badge td:first-child{color:#57606a;white-space:nowrap}
#v2badge td:last-child{text-align:right;font-variant-numeric:tabular-nums}
#v2badge .warn{color:#bf3989;font-weight:600}
#v2badge .hint{margin-top:6px;padding-top:6px;border-top:1px dashed #d8dee4;
  color:#8c959f;font-size:11px}
#v2badge .sep{margin:8px 0 6px;padding-top:7px;border-top:1px solid #eaeef2}
#v2badge label.f{display:flex;align-items:center;gap:6px;margin:4px 0;color:#57606a}
#v2badge label.f select{flex:1;padding:3px 4px;border:1px solid #d0d7de;
  border-radius:5px;font-size:12px;background:#fff}
#v2badge input[type=range]{flex:1;margin:0;height:14px}
#v2badge b.v{min-width:34px;text-align:right;color:#1f2328;font-weight:600}
#v2go{width:100%;margin-top:7px;padding:6px;border:0;border-radius:6px;
  background:#0a6cff;color:#fff;font-size:12px;font-weight:600;cursor:pointer}
#v2go:hover{background:#0860e0}
#v2go:disabled{background:#b6c6d8;cursor:default}
#v2res{margin-top:7px;display:none}
#v2res.on{display:block}
#v2res .cmpline{display:flex;justify-content:space-between;gap:4px;
  padding:2px 0;font-variant-numeric:tabular-nums}
#v2res .cmpline u{text-decoration:none;color:#8c959f}
#v2res .big{font-size:15px;font-weight:700;line-height:1.35}
#v2res .r1{color:#d92b46}
#v2res .r2{color:#0a7d43}
#v2res img{width:100%;margin-top:6px;border:1px solid #d8dee4;border-radius:5px;
  cursor:zoom-in;display:block}
#v2zoom{position:fixed;inset:0;z-index:100000;background:rgba(6,10,16,.86);
  display:none;align-items:center;justify-content:center;cursor:zoom-out;padding:16px}
#v2zoom.on{display:flex}
#v2zoom img{max-width:100%;max-height:100%;background:#fff;border-radius:4px}
#v2err{color:#bf3989;margin-top:5px;display:none}
#v2err.on{display:block}
</style>

<div id="v2badge">
  <h4 onclick="var e=document.getElementById('v2badge');e.classList.toggle('min')">
    2.0 内容感知切分 <span id="v2grid">—</span>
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
    <div class="hint" id="v2hint">等待首张图…</div>

    <div class="sep"></div>
    <label class="f">策略
      <select id="v2mode">
        <option value="2">2.0 内容感知</option>
        <option value="1">1.0 方格步进</option>
      </select>
    </label>
    <label class="f">避让窗口
      <input id="v2win" type="range" min="6" max="32" step="1" value="18">
      <b class="v" id="v2winv">±18%</b>
    </label>
    <label class="f"><input id="v2blk" type="checkbox" checked>符号保护</label>
    <button id="v2go">对比切分（不跑模型）</button>
    <input id="v2file" type="file" accept="image/*" style="display:none">
    <div id="v2err"></div>

    <div id="v2res">
      <div class="cmpline"><u>1.0 劈开符号</u>
        <span class="big r1" id="v2c1">—</span></div>
      <div class="cmpline"><u>2.0 劈开符号</u>
        <span class="big r2" id="v2c2">—</span></div>
      <div class="cmpline" id="v2meta"></div>
      <img id="v2img" alt="红=1.0 绿=2.0">
    </div>
  </div>
</div>
<div id="v2zoom"><img id="v2zimg" alt=""></div>

<script>
(function(){
  var $=function(i){return document.getElementById(i)};
  var mode=$('v2mode'),win=$('v2win'),winv=$('v2winv'),blk=$('v2blk'),
      go=$('v2go'),file=$('v2file'),res=$('v2res'),err=$('v2err'),
      img=$('v2img'),zoom=$('v2zoom'),zimg=$('v2zimg');
  var last=0,cfgSent=null;

  // ---- 参数：改一次就同步到服务端（实际生成时用的就是这份）----
  function cfg(){
    return 'mode='+mode.value+'&win='+win.value+'&blk='+(blk.checked?1:0);
  }
  function push(){
    var q=cfg();
    if(q===cfgSent)return Promise.resolve();
    cfgSent=q;
    return fetch('/api/segcfg?'+q,{method:'POST',cache:'no-store'})
      .then(function(r){return r.json()}).catch(function(){cfgSent=null});
  }
  function pull(){
    fetch('/api/segcfg',{cache:'no-store'}).then(function(r){return r.json()})
      .then(function(d){
        if(!d||!d.ok||!d.cfg)return;
        mode.value=String(d.cfg.mode); win.value=d.cfg.win;
        winv.textContent='±'+d.cfg.win+'%';
        blk.checked=!!d.cfg.block; cfgSent=cfg();
      }).catch(function(){});
  }
  mode.onchange=push; blk.onchange=push;
  win.oninput=function(){ winv.textContent='±'+win.value+'%'; };
  win.onchange=push;

  // ---- 面板上的诊断数字（最近一次真实生成的切点）----
  function bad(n,lim){return n>lim?'<span class="warn">'+n+'</span>':String(n)}
  function tick(){
    if(Date.now()-last<2500)return;
    last=Date.now();
    fetch('/api/seg',{cache:'no-store'}).then(function(r){return r.json()}).then(function(d){
      if(!d||!d.ok||!d.data)return;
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

  // ---- 对比切分：只算切点，不跑模型 ----
  go.onclick=function(){ file.click(); };
  file.onchange=function(){
    var f=file.files&&file.files[0];
    if(!f)return;
    go.disabled=true; go.textContent='算切点…';
    err.classList.remove('on');
    push().then(function(){
      var cell=(document.getElementById('grid')||{}).value||'auto';
      var q='/api/cuts?win='+win.value+'&blk='+(blk.checked?1:0);
      if(cell&&cell!=='auto') q+='&cell='+cell;
      return fetch(q,{method:'POST',body:f});
    }).then(function(r){return r.json()}).then(function(j){
      go.disabled=false; go.textContent='对比切分（不跑模型）';
      if(!j||!j.ok)throw new Error((j&&j.error)||'失败');
      $('v2c1').textContent = j.v1.closed;
      $('v2c2').textContent = j.v2.closed;
      var d=j.v1.closed-j.v2.closed;
      var tail = d>0 ? ('少劈 '+d+' 个') : (d===0?'持平':'多劈 '+(-d)+' 个');
      $('v2meta').innerHTML='<u>'+j.grid[0]+'×'+j.grid[1]+' 格 · '+j.w+'×'+j.h
        +'</u><span>'+tail+'</span>';
      img.src=j.img;
      res.classList.add('on');
    }).catch(function(e){
      go.disabled=false; go.textContent='对比切分（不跑模型）';
      err.textContent='失败：'+e.message; err.classList.add('on');
    });
  };
  img.onclick=function(){ if(img.src){zimg.src=img.src;zoom.classList.add('on');} };
  zoom.onclick=function(){ zoom.classList.remove('on'); };

  pull();
})();
</script>
"""

HTML = _V1_HTML.replace("</body>", _OVERLAY + "</body>", 1) if "</body>" in _V1_HTML \
    else _V1_HTML + _OVERLAY
