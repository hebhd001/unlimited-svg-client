const drop=document.getElementById('drop'),preview=document.getElementById('preview'),
      result=document.getElementById('result'),
      vSvg=document.getElementById('vSvg'),vOrig=document.getElementById('vOrig'),
      vStage=document.getElementById('vstage'),vBox=document.getElementById('vbox'),
      vLine=document.getElementById('vline'),vKnob=document.getElementById('vknob'),
      vZoomEl=document.getElementById('vzoom'),
      statusEl=document.getElementById('status'),dlBtn=document.getElementById('dl'),
      newBtn=document.getElementById('new'),goBtn=document.getElementById('go'),
      progEl=document.getElementById('prog'),
      progFill=document.getElementById('progfill'),
      progLabel=document.getElementById('proglabel'),
      progPct=document.getElementById('progpct'),
      upSel=document.getElementById('up'),
      tRange=document.getElementById('t'),
      tVal=document.getElementById('tv'),
      dnSel=document.getElementById('dn'),
      autoDn=document.getElementById('autoDn'),
      recTip=document.getElementById('rectip'),
      bilOn=document.getElementById('bilOn'),nlmOn=document.getElementById('nlmOn'),
      bilD=document.getElementById('bilD'),bilSC=document.getElementById('bilSC'),
      bilSS=document.getElementById('bilSS'),
      nlmH=document.getElementById('nlmH'),nlmHC=document.getElementById('nlmHC'),
      nlmT=document.getElementById('nlmT'),nlmS=document.getElementById('nlmS'),
      orderSel=document.getElementById('order'),
      dnSum=document.getElementById('dnsum'),dnBox=document.getElementById('dnbox'),
      dnHint=document.getElementById('dnhint'),
      dnTip=document.getElementById('dntip'),
      cmpBtn=document.getElementById('cmp'),oneBtn=document.getElementById('one'),
      seamBtn=document.getElementById('seam'),vSeam=document.getElementById('vseam'),
      pvSeam=document.getElementById('pseam'),pvSeamBtn=document.getElementById('pseambtn'),
      fitBtn=document.getElementById('fit'),fullBtn=document.getElementById('full'),
      cmpHint=document.getElementById('cmphint'),
      pvInfo=document.getElementById('pvinfo'),pvLegend=document.getElementById('pvlegend'),
      tagOrig=document.getElementById('vtagOrig'),tagSvg=document.getElementById('vtagSvg'),
      pvDen=document.getElementById('pvdenoise'),pvSpl=document.getElementById('pvspl'),
      pvZoomEl=document.getElementById('pvzoom'),
      vLive=document.getElementById('vLive'),
      vLiveBadge=document.getElementById('vLiveBadge'),
      pvDnBtn=document.getElementById('pvdn');
let svgText='',busy=false,lastBeat=0,runSeq=0,lastRec=null;
// 原图区的"降噪对比"：降噪层叠在原图上，clip-path 只露右半边，圆点分界可拖；
// 另外带滚轮缩放 / 拖动平移 / 双击全屏，跟结果区那套手势保持一致。
let pvDnOn=false,pvDnImg='',pvPos=.5,pvDrag=false,pvMoved=false,pvTimer=null;
let pvz=1,pvtx=0,pvty=0,pvPan=null;
function pvClamp(){
  const W=drop.clientWidth||1,H=drop.clientHeight||1;
  if(pvz<=1.001){pvtx=0;pvty=0;return;}           // 没放大就没得平移，回中
  const sx=(pvz-1)/2*W+W*.15, sy=(pvz-1)/2*H+H*.15;
  pvtx=Math.min(sx,Math.max(-sx,pvtx));
  pvty=Math.min(sy,Math.max(-sy,pvty));
}
// 线固定在框内的 pvPos 处，两层底图一起缩放平移；所以裁剪比例要反算回
// "变换前的局部坐标"——clip-path 是在 transform 之前生效的
function pvClipPct(){
  const W=drop.clientWidth||1,cx=W/2;
  return (cx+((pvPos*W)-cx-pvtx)/pvz)/W*100;
}
function pvApply(){
  const p=Math.max(.02,Math.min(.98,pvPos));
  const P=Math.max(-4,Math.min(104,pvClipPct()));
  pvDen.style.clipPath='inset(0 0 0 '+P.toFixed(2)+'%)';
  pvSpl.style.left=(p*100).toFixed(2)+'%';
  const xf='translate('+pvtx.toFixed(1)+'px,'+pvty.toFixed(1)+'px) scale('+pvz.toFixed(3)+')';
  preview.style.transform=xf;pvDen.style.transform=xf;
  const on=pvDnOn&&!!pvDnImg;
  drop.classList.toggle('pvsplit',on);
  drop.classList.toggle('zoomed',pvz>1.001);
  pvDnBtn.classList.toggle('on',on);
  pvDnBtn.textContent=on?'退出对比':'降噪对比';
  pvDen.classList.toggle('on',on);
  pvZoomEl.textContent=Math.round(pvz*100)+'%';
  pvSeamPlace();          // 原图上的切缝跟着缩放/平移一起走
}
function pvFit(){pvz=1;pvtx=0;pvty=0;pvApply();}
function pvSetDn(on){
  pvDnOn=!!on&&!!pvDnImg;
  if(pvDnImg)pvDen.src=pvDnImg;
  pvApply();
}
// 生成中的实时中间稿：服务端每收一段就补成合法 SVG 推过来（见 _partial_svg），
// 这里盖在原图上画出来——密集图 1x1 要跑几分钟，看得见"在画"比只看秒数踏实。
// 生成中的实时中间稿：服务端每收一段就补成合法 SVG 推过来（见 _partial_svg）。
// 画在【结果区】——那才是"它正在长出来的东西"；原图区是输入，盖上去只会挡住原图。
let liveChars=-1,liveOn=false,liveW=0,liveH=0,liveMode='';
// 取中间稿的间隔。模型实测吐字约 680 字符/秒，服务端 0.15 秒推一版；
// 以前这里写 2000（2 秒），等于每 2 秒才去看一眼正在长到哪儿——
// 用户看到的就成了"隔两秒蹦出一大块"，明明底下是真流。
const LIVE_POLL=170;
function pvLive(j){
  if(!j||!j.svg)return;
  if(j.chars===liveChars)return;                 // 同一版不重复换图
  liveChars=j.chars;
  let s=dedupAttrs(j.svg);
  const m=s.match(/viewBox\s*=\s*["']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)/);
  let w=m?parseFloat(m[1]):0,h=m?parseFloat(m[2]):0;
  // 1x1 送进去的是方图，原图可能是竖的：内容是居中放在方画布里的。
  // 服务端把那个内容框（box）一起推过来，这里拿来当 viewBox，
  // 实时稿就按原图比例显示、和左边原图块一样大。
  //
  // 但 box 是按"送进模型前的画布"算的（SIZE，1080×1599 这种图是 2048），
  // 而模型经常只按 1024 坐标画（自己写 viewBox="0 0 1024 1024"）。
  // 直接把 2048 的框套到 1024 画布上：视图从画布右半边开始、高度是画布的 2 倍
  // → 只看见一角、还放大 1.35 倍，于是"结果块里一小块白底图，比左边原图小一截"。
  // box 在方画布里是居中布局（短边留白、长边铺满），所以它的"基准画布边长"
  // 就是 max(框宽,框高)；按模型实际声明的画布边长（viewBox 宽）等比缩放过去。
  if(j.box&&j.box[2]>0&&j.box[3]>0&&Math.abs(w-h)<=2){
    const bS=Math.max(j.box[2],j.box[3]);
    let k=bS>0?w/bS:1;
    k=Math.max(.125,Math.min(8,k));           // 画布声明离谱时别把视图缩没了
    const bx=j.box[0]*k,by=j.box[1]*k,bw=j.box[2]*k,bh=j.box[3]*k;
    s=s.replace(/viewBox\s*=\s*["'][^"']*["']/,
                'viewBox="'+bx.toFixed(2)+' '+by.toFixed(2)+' '
                +bw.toFixed(2)+' '+bh.toFixed(2)+'"');
    w=bw;h=bh;
  }
  if(!liveOn){
    liveOn=true;
    result.classList.add('live');
    if(splitOn)setSplit(false);                  // 生成中不摆对比：只有它在画
    revealResult();                              // 结果区常在视口外，第一笔就带过来
  }
  if(w&&h&&(w!==liveW||h!==liveH)){
    const first=!liveW;
    // 画布整体换了（1x1 的方画布 → 撞上限降级成 2×2 的原图画布）也要重 fit：
    // 否则 vz 还是按旧画布算的，新画布要么被裁掉一截、要么缩在左上角。
    const big=!first&&(Math.abs(w-liveW)>liveW*.15||Math.abs(h-liveH)>liveH*.15);
    liveW=w;liveH=h;
    vW=w;vH=h;                                   // 缩放/平移按新画布算
    vStage.style.width=w+'px';vStage.style.height=h+'px';
    // 只在第一版、以及画布整体换掉时 fit。之后模型把 viewBox 微调，若每次重 fit，
    // 用户刚拖到的位置会被反复重置，看着就是"画面一直错位乱跳"。
    if(first||big)vFitAll();
  }
  // 没有 viewBox 时才靠 naturalWidth 兜；有就用 viewBox，免得中途尺寸跳
  vLive.onload=()=>{
    if(w&&h)return;
    const nw=vLive.naturalWidth,nh=vLive.naturalHeight;
    if(nw&&nh&&(nw!==liveW||nh!==liveH)){
      liveW=nw;liveH=nh;vW=nw;vH=nh;
      vStage.style.width=nw+'px';vStage.style.height=nh+'px';vFitAll();
    }
  };
  vLive.onerror=()=>{};                          // 这一版解不开就静默，下一版再来
  vLive.src='data:image/svg+xml;charset=utf-8,'+
    encodeURIComponent(fixSvgSize(w&&h?svgSizeTo(s,w,h):s));
  vLiveBadge.textContent='实时绘制中 · 已生成 '
    +(j.chars>=1000?(j.chars/1000).toFixed(1)+'k':j.chars)+' 字符';
}
function pvLiveOff(){
  liveChars=-1;liveW=0;liveH=0;
  if(!liveOn)return;
  liveOn=false;
  result.classList.remove('live');
  vLiveBadge.textContent='';
  vLive.removeAttribute('src');
}
// 当前这条同步任务的服务端 id。关页/重跑/点"停"时凭它喊 /cancel，
// 否则浏览器走了、服务端那块还在往 30700 token 吐，GPU 就一直满着。
let curTid='',curName='';   // curName：当前原图名，下载用「原名_短id」
function cancelCur(){
  if(!curTid)return;
  const t=curTid;curTid='';
  try{
    if(navigator.sendBeacon)navigator.sendBeacon('/cancel?id='+t);
    else fetch('/cancel?id='+t,{method:'POST',keepalive:true});
  }catch(e){}
}
addEventListener('pagehide',cancelCur);      // 关标签页 / 刷新 / 跳走
// 每次真正有进展就打个点。批量/分块任务里服务被重启、任务线程丢了，
// 前端原来会一直轮询、busy 永远不落，表现就是"选图没反应、拖进去也没反应"。
function beat(){lastBeat=Date.now();}
function forceIdle(msg){
  runSeq++;busy=false;lastBeat=0;
  cancelCur();pvLiveOff();          // 停了就别继续显示"实时绘制中"
  // 这条路径把 busy 抬起来了但没走 run() 的 finally，停止按钮会一直挂在页面上
  const sb=document.getElementById('stop');
  if(sb)sb.style.display='none';
  // 后台(异步)任务也一起停，不然"点了停"GPU 还在转
  const jt=localStorage.getItem('svg_job');
  if(jt){try{fetch('/cancel?id='+jt,{method:'POST',keepalive:true});}catch(e){}}
  localStorage.removeItem('svg_job');
  hideProg();
  if(curFile){goBtn.disabled=false;goBtn.textContent='重新生成';}
  else{goBtn.disabled=true;goBtn.textContent='开始生成';}
  if(msg)setStatus(msg,'warn');
}
const input=document.createElement('input');
input.type='file';input.accept='image/*';

/* 网页全屏：只铺满浏览器窗口（不动系统全屏），元素还在原 DOM 里，
   所以降噪对比层、分割线、缩放状态全都保留，Esc 退出。 */
function wfSet(el,on){
  el.classList.toggle('webfull',on);
  const btn=el.querySelector('.wfx');
  if(btn)btn.hidden=!on;
  document.body.classList.toggle('wf',!!document.querySelector('.webfull'));
}
function pvFull(){
  if(!curFile)return;
  wfSet(drop,!drop.classList.contains('webfull'));
  setTimeout(()=>{pvFit();},30);            // 换尺寸后按新框重新摆，别留在旧缩放
}
// 1:1：让图上的 1 个像素 = 屏幕 1 个像素（预览是 object-fit:contain，
// 所以要先反算 baseline 缩放比，否则"1:1"只是"适应"）
function pvOneToOne(){
  if(!curFile)return;
  const W=drop.clientWidth||1,H=drop.clientHeight||1;
  const nw=preview.naturalWidth||W,nh=preview.naturalHeight||H;
  const base=Math.min(W/nw,H/nh)||1;
  const z=Math.min(8,Math.max(.05,1/base));
  const cx=W/2,cy=H/2,k=z/pvz;
  pvtx=cx-k*(cx-pvtx);pvty=cy-k*(cy-pvty);pvz=z;
  pvClamp();pvApply();
}
preview.addEventListener('dblclick',e=>{e.stopPropagation();pvFull();});
document.getElementById('pvfull').onclick=e=>{e.stopPropagation();pvFull();};
document.getElementById('pvone').onclick=e=>{e.stopPropagation();pvOneToOne();};
document.getElementById('pvfit').onclick=e=>{e.stopPropagation();pvFit();};
// 旋转：只改"送去识别的那张"的方向，不动用户原文件。每点一次顺时针 90°，
// 预览重新出一版（服务端转完再画切块线），生成时同一个角度一起带上。
const pvRotBtn=document.getElementById('pvrot');
let rotDeg=0;
pvRotBtn.onclick=e=>{
  e.stopPropagation();
  if(!curFile)return;
  rotDeg=(rotDeg+90)%360;
  pvRotBtn.textContent='旋转 '+rotDeg+'°';
  plainSrc='';plainKey='';          // 旧对比底图是没转过的，作废
  cmpBtn.disabled=true;setSplit(false);
  pvLiveOff();
  pvLoad(curFile,true);
};
document.getElementById('pvwfx').onclick=e=>{
  e.stopPropagation();wfSet(drop,false);setTimeout(pvFit,30);};
pvZoomEl.addEventListener('click',e=>{
  e.stopPropagation();e.preventDefault();pvFit();});
document.addEventListener('keydown',e=>{
  if(e.key!=='Escape')return;
  const el=document.querySelector('.webfull');
  if(!el)return;
  wfSet(el,false);
  if(el===drop)setTimeout(pvFit,30);
  else setTimeout(()=>{vFit?vFitAll():(vClamp(),vApply());},30);
});

/* ---------------- 单画布对比查看器 ----------------
   原图（/preview 的 plain：已裁白边、无标注）和 SVG 放在同一个 #vstage 里，
   尺寸都取 SVG 的原生宽高，所以两层天然同大；平移/缩放只改外层 transform，
   两边永远同步，不会错位。对比时把原图按分割线裁到左半边，
   左=原图、右=SVG；拖动分割线以外的位置是平移，滚轮缩放。       */
let plainSrc='',plainKey='',splitOn=false,split=.5;
let vW=0,vH=0,vz=1,vtx=0,vty=0,vFit=true,vDrag=null,hasResult=false;

function vApply(){
  if((!hasResult&&!liveOn)||!vW||!vH)return;   // 生成中的中间稿也要能缩放/平移
  const cw=result.clientWidth||1,ch=result.clientHeight||1;
  vStage.style.transform='translate('+vtx+'px,'+vty+'px) scale('+vz+')';
  const lx=vtx+split*vW*vz;
  vLine.style.left=lx+'px';vKnob.style.left=lx+'px';
  const vis=splitOn&&lx>-4&&lx<cw+4;
  vLine.style.display=vis?'block':'none';
  vKnob.style.display=vis?'grid':'none';
  cmpHint.textContent=splitOn?'左=原图 · 右=SVG · 拖动分割线对比'
                             :'拖动平移 · 滚轮缩放';
  vOrig.style.clipPath=splitOn?'inset(0 '+((1-split)*100).toFixed(2)+'% 0 0)':'none';
  vZoomEl.textContent=Math.round(vz*100)+'%';
  // 结果区同样按缩放反算线宽：滚轮放大后不重画，虚线会越放越糊
  if(curCuts&&seamOn&&Math.abs((vz||1)-(seamPx||vz||1))>1e-3)drawSeams();
  result.dataset.info=vW+'x'+vH+'@'+vz.toFixed(3)+' box='+cw+'x'+ch;
}
function vClamp(){
  const cw=result.clientWidth||1,ch=result.clientHeight||1;
  const w=vW*vz,h=vH*vz;
  if(w<=cw)vtx=(cw-w)/2;
  else{const m=Math.min(90,cw*0.3);vtx=Math.min(m,Math.max(cw-w-m,vtx));}
  if(h<=ch)vty=(ch-h)/2;
  else{const m=Math.min(90,ch*0.3);vty=Math.min(m,Math.max(ch-h-m,vty));}
}
function vFitAll(){
  const cw=result.clientWidth||1,ch=result.clientHeight||1;
  if(!vW||!vH)return;
  // 和左栏原图块同一条规则：等比铺满整个框（contain）。
  // 以前这里有 min(1,...) —— 结果只能缩小、不放大，于是同一张图
  // 左边铺满、右边缩到 47%，看着"两边不一样大"，没法并排对照。
  // 结果是 SVG（矢量），放大不糊；对比时的位图原图也跟着同步缩放，仍然对齐。
  vz=Math.min(cw/vW,ch/vH);
  vtx=(cw-vW*vz)/2;vty=(ch-vH*vz)/2;
  vFit=true;vApply();
}
function vOneToOne(){
  const cw=result.clientWidth||1,ch=result.clientHeight||1;
  if(!vW||!vH)return;
  const ix=(cw/2-vtx)/vz,iy=(ch/2-vty)/vz;   // 视野中心对应的图上坐标
  vz=1;vtx=cw/2-ix;vty=ch/2-iy;
  vFit=false;vClamp();vApply();
}
function setSplit(on){
  splitOn=!!on&&!!plainSrc&&hasResult;
  result.classList.toggle('split',splitOn);
  cmpBtn.classList.toggle('on',splitOn);
  cmpBtn.textContent=splitOn?'退出对比':'对比原图';
  cmpHint.classList.toggle('on',splitOn);
  if(splitOn&&vOrig.src!==plainSrc)vOrig.src=plainSrc;
  vApply();
}
function vSplitReset(){
  if(!plainSrc)setSplit(false);
  vFitAll();          // 新结果先给"适应窗口"，要看细节再点 1:1
}
cmpBtn.onclick=()=>setSplit(!splitOn);

// 块数 / 每块多大：结果里 grid 是 "列x行"，切缝带画布尺寸 → 每块 ≈ 画布/列数。
// 界面上只说"每块 Npx · 共 M 块"，不再出现"切 3×3"这种写法。
function gcount(j){
  // 有切缝就直接用真实块数（降档细分之后会比计划多）
  if(j&&j.cuts&&j.cuts.n)return j.cuts.n;
  const m=/(\d+)x(\d+)/.exec((j&&j.grid)||'');
  return m?(+m[1])*(+m[2]):0;
}
function gcell(j){
  const m=/(\d+)x(\d+)/.exec((j&&j.grid)||'');
  if(!m)return 0;
  const c=+m[1], w=(j.cuts&&j.cuts.w)||0;
  return c>1&&w?Math.round(w/c):0;
}

/* ---------------- 切缝辅助线 ----------------
   服务端把实际切点（画布坐标）推过来，这里画成红虚线，两块地方都画：
     · 结果块：铺满整个舞台，切在哪儿就画在哪儿
     · 原图块：按 object-fit 的内容框落位，缩放平移跟着 #preview 走
   切点在推理开始前就定了（静线切点），所以生成过程中就随 /progress 推过来；
   以前只在最终结果 JSON 里带，于是流式全程一条线都没有，等最后一个字节
   才"啪"地冒出几条——那时候想知道"削掉了哪个零件"早就来不及了。 */
let curCuts=null;
/* 红虚线（实际切缝）在原图和结果上**各有一个开关**：
   原图看"这条缝劈开了什么"，结果看"这条缝拼得齐不齐"，两个需求不同时出现，
   一个总开关要么挡住原图线稿、要么挡住结果对照，所以拆成 seamOn / pvSeamOn。
   OffByUser 记"是用户自己关的"，降档重切推新切点、结果回来时都别替他打开。 */
let seamOn=false,seamOffByUser=false;
let pvSeamOn=false,pvSeamOffByUser=false;
/* 线宽/虚线一律按**屏幕像素**画，所以要除以当前缩放。
   坑就在这儿：结果块的 #vseam 铺满 vstage（布局尺寸 = 画布坐标上万像素），
   再被 transform scale(vz≈0.05) 缩进框里；dasharray="9 6" 是"用户单位"，
   乘 0.05 之后成了 0.45px / 0.3px —— 看着就是一条实线。而原图块的盒子是
   fit 后几百像素、缩放比又不同，于是同一个函数画出来两边长得完全不一样。
   现在把 2 / 4.5 / 9 / 6 都除以 scale（屏幕像素 ÷ 用户像素），两边就都是
   屏幕上的 2px 红虚线、4.5px 白衬线、9 实 6 空。 */
let seamPx=0,pvSeamPx=0;      // 上次绘制时的屏幕缩放，缩放变了才重画
function seamLines(W,H,scale){
  const k=1/(scale>0?scale:1);
  const xs=curCuts.x||[],ys=curCuts.y||[];
  const one=(x1,y1,x2,y2)=>
    '<line x1="'+x1+'" y1="'+y1+'" x2="'+x2+'" y2="'+y2+'" stroke="#fff" '
    +'stroke-opacity=".85" stroke-width="'+(4.5*k).toFixed(2)+'"/>'
   +'<line x1="'+x1+'" y1="'+y1+'" x2="'+x2+'" y2="'+y2+'" stroke="#ff2d55" '
    +'stroke-width="'+(2*k).toFixed(2)+'" stroke-dasharray="'
    +(9*k).toFixed(2)+' '+(6*k).toFixed(2)+'"/>';
  let s='';
  xs.forEach(x=>{s+=one(x,0,x,H);});
  ys.forEach(y=>{s+=one(0,y,W,y);});
  return s;
}
function drawSeams(){
  if(!curCuts||!seamOn){
    result.classList.remove('seam');
    vSeam.innerHTML='';
    return;
  }
  const W=curCuts.w||vW||1024,H=curCuts.h||vH||1024;
  // vstage 的 CSS 尺寸就是画布像素，缩放由 transform scale(vz) 承担
  vSeam.setAttribute('viewBox','0 0 '+W+' '+H);
  vSeam.innerHTML=seamLines(W,H,vz||1);
  seamPx=vz||1;
  result.classList.add('seam');
}
// 原图块上的同一条缝：视图框仍是画布坐标，盒子=图片真正显示的那块内容框，
// 所以线在图上的相对位置和结果块逐条对得上（不同倍率/裁白边也一样）。
function pvSeams(){
  if(!curCuts||!pvSeamOn||!preview.naturalWidth){
    drop.classList.remove('pseam');
    pvSeam.innerHTML='';
    pvSeamPx=0;
    pvSeamLegend(false);
    return;
  }
  const W=curCuts.w||0,H=curCuts.h||0;
  if(!W||!H)return;
  pvSeam.setAttribute('viewBox','0 0 '+W+' '+H);
  drop.classList.add('pseam');
  pvSeamPlace();          // 位置尺寸算完后由它按真实缩放画线
  pvSeamLegend(true);
}
function pvSeamsOn(){return !!(curCuts&&pvSeamOn&&preview.naturalWidth);}
// 盒子的屏幕宽 / viewBox 宽 = 每用户单位多少屏幕像素；线宽虚线段都乘它的倒数
function pvSeamDraw(cw,ch){
  if(!curCuts)return;
  const W=curCuts.w||cw||1;
  const s=(cw||W)/W*(pvz||1);
  if(Math.abs(s-(pvSeamPx||-1))<1e-3)return;   // 缩放没变：拖动平移时不必重画
  pvSeamPx=s;
  pvSeam.innerHTML=seamLines(W,curCuts.h||ch||1,s);
}
function pvSeamPlace(){
  if(!pvSeamsOn())return;
  const nw=preview.naturalWidth,nh=preview.naturalHeight;
  if(!nw||!nh)return;
  const bw=drop.clientWidth||1,bh=drop.clientHeight||1;
  const cs=getComputedStyle(preview);
  const pl=parseFloat(cs.paddingLeft)||0,pr=parseFloat(cs.paddingRight)||0;
  const pt=parseFloat(cs.paddingTop)||0,pb=parseFloat(cs.paddingBottom)||0;
  const s=Math.min((bw-pl-pr)/nw,(bh-pt-pb)/nh)||1;
  const cw=nw*s,ch=nh*s;
  pvSeam.style.left=((bw-cw)/2).toFixed(1)+'px';
  pvSeam.style.top=((bh-ch)/2).toFixed(1)+'px';
  pvSeam.style.width=cw.toFixed(1)+'px';
  pvSeam.style.height=ch.toFixed(1)+'px';
  pvSeam.style.transform='translate('+pvtx.toFixed(1)+'px,'+pvty.toFixed(1)+'px)'
    +' scale('+pvz.toFixed(3)+')';
  pvSeamDraw(cw,ch);            // 缩放变了要按新比例重画线宽和虚线段
}
// 图例里补一条"红虚线=实际切缝"：青色是/预览/按格齐分的计划线，
// 红色是真正跑起来的静线切点，两者常常不在一处，不说明会以为画错了。
function pvSeamLegend(on){
  let el=document.getElementById('lgseam');
  if(!on){if(el)el.style.display='none';return;}
  if(!el){
    if(pvLegend.style.display==='none')return;
    el=document.createElement('span');el.id='lgseam';
    el.innerHTML='　<i class="r">红虚线</i> = 实际切缝';
    pvLegend.appendChild(el);
  }
  el.style.display='';
}
// 生成中就已经确定的切缝（细分重切会追加）：到一条画一条，不用等最后一笔
function pvCutLive(c){
  if(!c)return;
  const same=curCuts&&curCuts.w===c.w&&curCuts.h===c.h&&curCuts.up===c.up
    &&(curCuts.x||[]).join(',')===(c.x||[]).join(',')
    &&(curCuts.y||[]).join(',')===(c.y||[]).join(',');
  if(same)return;
  const first=!curCuts;
  curCuts=c;
  pvSeamPx=0;                       // 切点变了，缩放缓存作废，必须重画
  seamBtn.disabled=false;pvSeamBtn.disabled=false;
  if(first){                        // 第一条缝出现：两边都默认亮着，这正是最该看的时候
    seamOn=true;seamBtn.classList.add('on');
    pvSeamOn=true;pvSeamBtn.classList.add('on');
  }
  drawSeams();pvSeams();
}
seamBtn.onclick=()=>{                // 结果区
  if(!curCuts)return;
  seamOn=!seamOn;
  seamOffByUser=!seamOn;      // 用户自己关掉的，结果回来时也别替他打开
  seamBtn.classList.toggle('on',seamOn);
  drawSeams();
};
pvSeamBtn.onclick=()=>{              // 原图区：独立开关，互不影响
  if(!curCuts)return;
  pvSeamOn=!pvSeamOn;
  pvSeamOffByUser=!pvSeamOn;
  pvSeamBtn.classList.toggle('on',pvSeamOn);
  pvSeams();
};

oneBtn.onclick=vOneToOne;
fitBtn.onclick=vFitAll;
fullBtn.onclick=()=>{
  wfSet(result,!result.classList.contains('webfull'));
  setTimeout(()=>{vFit?vFitAll():(vClamp(),vApply());},30);
};
document.getElementById('vwfx').onclick=e=>{
  e.stopPropagation();wfSet(result,false);
  setTimeout(()=>{vFit?vFitAll():(vClamp(),vApply());},30);
};

result.addEventListener('pointerdown',e=>{
  if(!hasResult)return;
  // 退出全屏按钮在 #result 里面：这里一旦 preventDefault / 抢指针，
  // 浏览器就不再把 pointerup 合成 click，按钮看着高亮却永远点不动。
  if(e.target.closest&&e.target.closest('button'))return;
  const r=result.getBoundingClientRect();
  const lx=vtx+split*vW*vz;
  if(splitOn&&Math.abs(e.clientX-r.left-lx)<18){vDrag={mode:'split'};}
  else{vDrag={mode:'pan',sx:e.clientX,sy:e.clientY,tx:vtx,ty:vty};result.classList.add('drag');}
  try{result.setPointerCapture(e.pointerId);}catch(_){}
  e.preventDefault();
});
result.addEventListener('pointermove',e=>{
  if(!vDrag||!hasResult)return;
  if(vDrag.mode==='split'){
    const r=result.getBoundingClientRect();
    split=Math.min(1,Math.max(0,(e.clientX-r.left-vtx)/(vW*vz)));
    vApply();
  }else{
    vtx=vDrag.tx+(e.clientX-vDrag.sx);vty=vDrag.ty+(e.clientY-vDrag.sy);
    vFit=false;vClamp();vApply();
  }
});
['pointerup','pointercancel'].forEach(t=>result.addEventListener(t,()=>{
  vDrag=null;result.classList.remove('drag');
}));
result.addEventListener('dblclick',e=>{
  if(!hasResult)return;
  e.preventDefault();
  if(splitOn){split=.5;vApply();}else vFitAll();
});
result.addEventListener('wheel',e=>{
  if(!hasResult)return;
  e.preventDefault();
  const r=result.getBoundingClientRect();
  const factor=Math.exp(-e.deltaY*0.0015);
  const nz=Math.min(8,Math.max(0.03,vz*factor));
  const cx=e.clientX-r.left,cy=e.clientY-r.top;
  vtx=cx-(cx-vtx)*(nz/vz);vty=cy-(cy-vty)*(nz/vz);vz=nz;
  vFit=false;vApply();
},{passive:false});
document.addEventListener('keydown',e=>{
  if(!splitOn||(e.key!=='ArrowLeft'&&e.key!=='ArrowRight'))return;
  split=Math.min(1,Math.max(0,split+(e.key==='ArrowRight'?.02:-.02)));
  vApply();e.preventDefault();
});
window.addEventListener('resize',()=>{vFit?vFitAll():vApply();pvSeamPlace();});

tRange.oninput=()=>{tVal.textContent=tRange.value;};

/* ---------------- 降噪：两个算法拆开，各自调参再组合 ----------------
   预设只是把下面这堆控件填好，改任何一项都会变成"自定义"，
   所以预设和手调不会打架，也不会有两套互不相干的参数。           */
const PRESETS={
  '6':{bil:[5,25,25],nlm:[8,10,7,21],order:'bn'},
  '7':{bil:[5,15,15],nlm:[4,3,7,21],order:'bn'},
  '5':{bil:null,     nlm:[8,10,7,21],order:'bn'},
  '4':{bil:null,     nlm:[5,6,7,21], order:'bn'},
  '3':{bil:null,     nlm:[3,4,5,15], order:'bn'},
  '1':{bil:[5,25,25],nlm:null,       order:'bn'},
  '2':{bil:[7,45,45],nlm:null,       order:'bn'},
  '0':{bil:null,     nlm:null,       order:'bn'},
};
function setRange(el,box,v){el.value=v;document.getElementById(box).textContent=v;}
function cfgNow(){
  return {
    bil: bilOn.checked?[+bilD.value,+bilSC.value,+bilSS.value]:null,
    nlm: nlmOn.checked?[+nlmH.value,+nlmHC.value,+nlmT.value,+nlmS.value]:null,
    order: orderSel.value,
  };
}
function sumText(c){
  const p=[];
  if(c.bil)p.push('双边 '+c.bil[0]+'/'+c.bil[1]+'/'+c.bil[2]);
  if(c.nlm)p.push('NLM '+c.nlm[0]+' ('+c.nlm[1]+'/'+c.nlm[2]+'/'+c.nlm[3]+')');
  if(!p.length)return '不降噪';
  return p.join(c.order==='bn'?' → ':' ← ');
}
function syncUI(){
  const c=cfgNow();
  bilBoxToggle();nlmBoxToggle();
  dnSum.textContent=sumText(c)||'不降噪';
  dnBox.classList.toggle('off',!c.bil&&!c.nlm);
  dnTip.textContent=c.order==='bn'
    ?'先打散块噪再抹平，适合 JPEG 压缩图'
    :'先保住边缘再轻平滑，适合本身较干净的图';
}
function bilBoxToggle(){[bilD,bilSC,bilSS].forEach(e=>e.disabled=!bilOn.checked);}
function nlmBoxToggle(){[nlmH,nlmHC,nlmT,nlmS].forEach(e=>e.disabled=!nlmOn.checked);}
function applyPreset(v){
  const p=PRESETS[v];if(!p)return;
  bilOn.checked=!!p.bil;nlmOn.checked=!!p.nlm;
  if(p.bil){setRange(bilD,'bilDv',p.bil[0]);setRange(bilSC,'bilSCv',p.bil[1]);
            setRange(bilSS,'bilSSv',p.bil[2]);}
  if(p.nlm){setRange(nlmH,'nlmHv',p.nlm[0]);setRange(nlmHC,'nlmHCv',p.nlm[1]);
            setRange(nlmT,'nlmTv',p.nlm[2]);setRange(nlmS,'nlmSv',p.nlm[3]);}
  p.order&&(orderSel.value=p.order);
  syncUI();
}
function applyCfg(c){
  bilOn.checked=!!(c&&c.bil);nlmOn.checked=!!(c&&c.nlm);
  if(c&&c.bil){setRange(bilD,'bilDv',c.bil[0]);setRange(bilSC,'bilSCv',c.bil[1]);
               setRange(bilSS,'bilSSv',c.bil[2]);}
  if(c&&c.nlm){setRange(nlmH,'nlmHv',c.nlm[0]);setRange(nlmHC,'nlmHCv',c.nlm[1]);
               setRange(nlmT,'nlmTv',c.nlm[2]);setRange(nlmS,'nlmSv',c.nlm[3]);}
  if(c&&c.order)orderSel.value=c.order;
  syncUI();
}
// 自动模式：控件只作展示，改不动（要自己调就把"自动推荐"取消勾选）
const DN_CTRLS=[bilOn,nlmOn,bilD,bilSC,bilSS,nlmH,nlmHC,nlmT,nlmS,orderSel];
function setAutoUI(on){
  dnBox.classList.toggle('auto',on);
  dnSel.disabled=on;
  dnHint.hidden=!on;
  if(on){dnSel.value='auto';DN_CTRLS.forEach(e=>e.disabled=true);}
  else{
    // 先把整组解开：以前只调了 bilBoxToggle/nlmBoxToggle（那是管滑块的），
    // 两个复选框本身一直是 disabled，退出自动后点不动，就是"自定义改不了"
    DN_CTRLS.forEach(e=>e.disabled=false);
    if(dnSel.value==='auto')dnSel.value='custom';
    bilBoxToggle();nlmBoxToggle();
  }
}
// 把服务端体检结论铺到界面上：既显示结论，也把参数填进控件让人看得见
function applyRec(r){
  lastRec=r||null;
  if(!r){recTip.className='rec';recTip.textContent='这张图的体检没做成，按当前设置走';return;}
  const off=!r.cfg;
  recTip.className='rec '+(off?'on':'');
  recTip.innerHTML=(off?'<b>不用降噪</b> · ':'<b>推荐</b> · ')+r.text+
    (off?'':' → '+sumText(r.cfg))+
    '<span class="why">'+r.why+'</span>';
  if(autoDn.checked){
    applyCfg(r.cfg);
    dnSel.value='auto';
    setAutoUI(true);
  }
}
// 选"自定义"＝不套预设、保持当前参数；顺手解掉自动推荐的锁，不然控件是灰的点不动
dnSel.onchange=()=>{
  if(dnSel.value==='custom'){
    if(autoDn.checked){autoDn.checked=false;}
    setAutoUI(false);
    syncUI();
    recTip.className='rec';
    recTip.textContent='自定义：下面参数照你调的发，不再自动判断';
    pvChanged();
    return;
  }
  if(autoDn.checked){autoDn.checked=false;setAutoUI(false);}
  applyPreset(dnSel.value);
  pvChanged();
};
[bilD,bilSC,bilSS,nlmH,nlmHC,nlmT,nlmS].forEach(el=>{
  el.addEventListener('input',()=>{
    document.getElementById(el.id+'v').textContent=el.value;
    dnSel.value='custom';syncUI();pvChanged();
  });
});
orderSel.onchange=()=>{dnSel.value='custom';syncUI();pvChanged();};
bilOn.onchange=nlmOn.onchange=()=>{dnSel.value='custom';syncUI();pvChanged();};
// 请求串：自动模式交给服务端逐张判断；否则按控件拼（两边都不勾就明确关掉）
function dnQuery(){
  if(autoDn.checked)return '&dn=auto';
  const c=cfgNow();
  if(!c.bil&&!c.nlm)return '&dn=0&order='+c.order;
  let s='';
  if(c.bil)s+='&bil='+c.bil.join(',');
  if(c.nlm)s+='&nlm='+c.nlm.join(',');
  return s+'&order='+c.order+'&dn='+dnSel.value.replace('custom','6');
}
autoDn.onchange=()=>{
  setAutoUI(autoDn.checked);
  if(autoDn.checked&&lastRec){applyRec(lastRec);}
  else if(autoDn.checked){recTip.className='rec';
    recTip.textContent='自动：每张图先体检再决定要不要降噪（批量时逐张判断）';}
  else{recTip.className='rec';
    recTip.textContent='手动模式：下面参数照你调的发，不再自动判断';}
  pvChanged();
};
applyPreset('6');
setAutoUI(autoDn.checked);

// 文件夹批量时，run() 内部会不断 setStatus（上传中/推理中/完成…）把
// "批量 i/n · 文件名"冲掉，用户只见状态乱跳、看不到当前处理到第几张。
// 用一个持久前缀，让每次状态更新都自动带上批量上下文。
let batchCtx='';
function setStatus(text,cls,spin){statusEl.className=cls||'';
  const prefix=batchCtx?'<b style="color:#2b6cb0">'+esc(batchCtx)+'</b> · ':'';
  statusEl.innerHTML=(spin?'<span class="spin"></span>':'')+prefix+text;}

// p 为 null 表示"在跑但不知道总进度"，走不确定动画
function setProg(p,label){
  progEl.classList.add('on');
  if(p===null||p===undefined){
    progEl.classList.add('indet');
    progFill.style.width='';
    progPct.textContent='···';
  }else{
    progEl.classList.remove('indet');
    const v=Math.max(0,Math.min(100,Math.round(p*100)));
    progFill.style.width=v+'%';
    progPct.textContent=v+'%';
  }
  if(label)progLabel.textContent=label;
}
function hideProg(){progEl.classList.remove('on','indet');progFill.style.width='0%';}

// 忙的时候别静默吞掉点击：要么提示，要么在明显停滞后自动解锁
function guardBusy(){
  if(busy&&lastBeat&&Date.now()-lastBeat>20000){
    forceIdle('上一次任务像是中断了（服务可能重启），已解锁，可以重新上传');
  }
  if(busy){setStatus('正在生成中，这张跑完才能换图（多块任务可在进度条旁看进度）','warn');return false;}
  return true;
}
drop.onclick=()=>{
  if(pvMoved){pvMoved=false;return;}
  if(drop.classList.contains('webfull'))return;   // 全屏时点图是在看细节，别弹选文件框
  if(guardBusy())input.click();
};
newBtn.onclick=()=>{if(guardBusy()){input.value='';input.click();}};
input.onchange=()=>{if(input.files[0])pick(input.files[0]);};

let curFile=null;
function pick(f){
  if(busy)return;
  curFile=f;
  rotDeg=0;                                  // 换图：方向回到原样
  if(pvRotBtn){pvRotBtn.textContent='旋转 0°';pvRotBtn.disabled=false;}
  preview.src=URL.createObjectURL(f);
  drop.classList.add('has');
  pvFit();                                   // 换图后回到原始比例，别接着上一张的缩放
  ['pvdn','pvone','pvfit','pvfull'].forEach(id=>{
    const b=document.getElementById(id);if(b)b.disabled=false;});
  // 换了图：旧的对比底图作废，免得拿上一张去比
  plainSrc='';plainKey=f.name+'|'+f.size;
  hasResult=false;setSplit(false);cmpBtn.disabled=true;
  curCuts=null;seamOn=false;seamOffByUser=false;pvSeamOn=false;pvSeamOffByUser=false;
  seamBtn.disabled=true;seamBtn.classList.remove('on');
  pvSeamBtn.disabled=true;pvSeamBtn.classList.remove('on');
  drawSeams();pvSeams();
  pvInfo.textContent='';pvLegend.style.display='none';
  goBtn.disabled=true;newBtn.style.display='';
  goBtn.textContent='开始生成';
  const mb=(f.size/1048576).toFixed(1);
  setStatus('已选择 '+f.name+'（'+mb+'MB），正在算切块…','',true);
  setProg(null,'生成切块预览');
  pvLoad(f,true);
}

// 预览请求：切法 / 倍率 / 降噪参数一变就得重算，不然"选的"和"画的"对不上
// ——选了 3x3 却还画着 1x1，看着就像辅助线丢了。
function pvQuery(){
  const pw=Math.round(Math.min(2200,Math.max(900,window.innerWidth/2*1.6)));
  const g=document.getElementById('grid').value;
  let u='/preview?w='+pw+'&up='+upSel.value;
  if(rotDeg)u+='&rot='+rotDeg;     // 转了 90/180/270，预览也得按转过的画
  if(g!=='auto')u+='&cell='+g;      // 块尺寸=每块多少原生像素
  if(pvDnOn)u+=dnQuery();          // dn=1 时服务端多回一张降噪后的同尺寸图
  return u;
}
function pvLoad(f,full){
  fetch(pvQuery(),{method:'POST',body:f})
    .then(r=>r.json())
    .then(j=>{
      if(!j.ok)throw new Error(j.error||'预览失败');
      preview.src=j.img;                 // 带青色计划网格；plain 另存给"对比原图"
      if(full){plainSrc=j.plain||'';plainKey=f.name+'|'+f.size;}
      let t=j.w+'×'+j.h;
      if(j.trimmed)t+=' → 裁掉 '+j.crop_pct+'% 空白，有效 '+j.vw+'×'+j.vh;
      // 块尺寸是长度（每块吃多少原生像素），不再说"切几乘几"：
      // 同一张图选同一个值、块大小就稳定，不会被宽高比带偏。
      t+=' · '+(j.total>1?('每块 '+j.cell+'px · 共 '+j.total+' 块'):'整图 1 块');
      if(j.up>1)t+=' · 放大 '+j.up+'×';
      setStatus(t,'ok');
      setProg(0, j.total>1?('共 '+j.total+' 块，约 '+Math.round(j.est_sec)+' 秒'):'整图 1 块');
      // 预览上的信息条：明确"为什么没有网格线"，省得以为功能丢了
      pvInfo.textContent=(j.total>1
        ? ('每块 '+j.cell+'px（'+j.tile_w+'×'+j.tile_h+'）· 共 '+j.total+' 块')
        : '整图 1 块 · 不切')
        +(j.up>1?(' · 再放大 '+j.up+'× → 画布 '+j.canvas_w+'×'+j.canvas_h):'')
        +(j.ov_px?(' · 重叠 '+j.ov_px+'px'):'');
      pvLegend.innerHTML=j.total>1
        ? '<i class="c">青色</i> = 切块线'+(j.trimmed?'　<i class="y">黄色</i> = 有效区域':'')
        : ('未分块，没有内部网格线 &middot; '+
           (j.trimmed?'<i class="y">黄框</i> = 裁白边后的有效区域'
                     :'<i class="c">青框</i> = 整张图送进模型'));
      pvDnImg=j.dnimg||'';
      pvSetDn(pvDnOn&&!!pvDnImg);
      if(pvDnImg&&j.dn_note)
        pvLegend.innerHTML+='　<i class="y">右半 = '+j.dn_note+'</i>';
      else if(pvDnOn){
        pvLegend.innerHTML+='　<i class="y">这张不需要降噪</i>';
        setStatus('体检认为这张够干净，没有降噪层可对比（想强制降噪就把「去噪」选成具体预设）','warn');
      }
      pvLegend.style.display='block';
      if(full){applyRec(j.rec);goBtn.disabled=false;}   // 体检结论 + 自动填参数
    })
    .catch(e=>{setStatus('预览失败: '+e.message,'err');hideProg();});
}
function pvChanged(){                 // 参数动了：防抖重取一张降噪层
  if(!pvDnOn||!curFile||busy)return;
  clearTimeout(pvTimer);
  pvTimer=setTimeout(()=>pvLoad(curFile,false),320);
}
// 换倍率 / 换切法都要重画预览（但不动已经生成的结果）
upSel.onchange=()=>{if(curFile&&!busy)pvLoad(curFile,false);};
document.getElementById('grid').onchange=()=>{if(curFile&&!busy)pvLoad(curFile,false);};
// 降噪对比开关：第一次点先取一张带降噪的预览，之后切换显示
pvDnBtn.onclick=e=>{
  e.stopPropagation();e.preventDefault();
  if(!curFile||busy)return;
  if(pvDnOn){pvSetDn(false);return;}         // 已经开着 → 收回
  pvDnOn=true;                               // 先置位，pvQuery 才会带 dn
  if(pvDnImg){pvSetDn(true);return;}
  setStatus('正在算降噪预览…','',true);
  pvLoad(curFile,false);
};
// 拖分割线
function pvMoveTo(e){
  const r=drop.getBoundingClientRect();
  pvPos=(e.clientX-r.left)/Math.max(1,r.width);
  pvApply();
}
// 拖分割线 / 平移：离圆点近就是拖分界，其余位置（放大后）是平移，
// 跟结果区的判定一模一样，两边手感一致
drop.addEventListener('pointerdown',e=>{
  if(e.target.closest&&e.target.closest('button,#pvzoom'))return;
  if(!curFile)return;
  const r=drop.getBoundingClientRect();
  const lx=r.left+pvPos*r.width;
  if(pvDnOn&&pvDnImg&&Math.abs(e.clientX-lx)<20){
    pvDrag=true;pvMoved=false;
    try{drop.setPointerCapture(e.pointerId);}catch(_){}
    e.preventDefault();return;
  }
  if(pvz>1.001){
    pvPan={sx:e.clientX,sy:e.clientY,tx:pvtx,ty:pvty};pvMoved=false;
    try{drop.setPointerCapture(e.pointerId);}catch(_){}
    drop.classList.add('panning');
    e.preventDefault();
  }
});
drop.addEventListener('pointermove',e=>{
  if(pvDrag){pvMoved=true;pvMoveTo(e);}
  else if(pvPan){
    pvMoved=true;
    pvtx=pvPan.tx+(e.clientX-pvPan.sx);pvty=pvPan.ty+(e.clientY-pvPan.sy);
    pvClamp();pvApply();
  }
});
drop.addEventListener('pointerup',e=>{
  if(!pvDrag&&!pvPan)return;
  pvDrag=false;pvPan=null;drop.classList.remove('panning');
  try{drop.releasePointerCapture(e.pointerId);}catch(_){}
});
// 滚轮缩放：以光标为锚点，光标下的那块图不动
drop.addEventListener('wheel',e=>{
  if(!curFile)return;
  e.preventDefault();
  const r=drop.getBoundingClientRect();
  const nz=Math.min(8,Math.max(.2,pvz*Math.exp(-e.deltaY*0.0015)));
  if(Math.abs(nz-pvz)<1e-4)return;
  const k=nz/pvz, dx=e.clientX-r.left-r.width/2, dy=e.clientY-r.top-r.height/2;
  pvtx=dx-k*(dx-pvtx);pvty=dy-k*(dy-pvty);pvz=nz;
  pvClamp();pvApply();
},{passive:false});
goBtn.onclick=()=>{if(curFile&&!busy){stopFlag=false;run(curFile);}};

/* ---------------- 目录批量：选一个文件夹，按图片逐个跑 ---------------- */
const dirBtn=document.getElementById('dir'),stopBtn=document.getElementById('stop');
const dirInput=document.createElement('input');
dirInput.type='file';dirInput.multiple=true;dirInput.webkitdirectory=true;
let stopFlag=false;
dirBtn.onclick=()=>{if(!busy)dirInput.click();};
dirInput.onchange=()=>{
  const fs=[...dirInput.files].filter(f=>
    (f.type||'').indexOf('image/')===0||/\.(jpe?g|png|webp|bmp|gif)$/i.test(f.name));
  dirInput.value='';
  if(!fs.length){setStatus('这个文件夹里没有图片','warn');return;}
  fs.sort((a,b)=>(a.webkitRelativePath||a.name).localeCompare(b.webkitRelativePath||b.name));
  runBatch(fs);
};
stopBtn.onclick=()=>{
  stopFlag=true;
  // 两条路都要掐：同步任务记在 curTid，后台大图任务记在 localStorage
  const jt=localStorage.getItem('svg_job');
  if(jt){try{fetch('/cancel?id='+jt,{method:'POST',keepalive:true});}catch(e){}
         localStorage.removeItem('svg_job');}
  if(curTid)cancelCur();
  setStatus('正在停止：已通知服务端掐断请求…','warn');
};

async function runBatch(files){
  if(busy)return;
  stopFlag=false;busy=true;             // 整批期间占住 busy：拖图 / 换图都不许挤进来
  let ok=0,fail=0;
  dirBtn.disabled=true;stopBtn.style.display='';
  histEl.open=true;
  for(let i=0;i<files.length;i++){
    if(stopFlag)break;
    const f=files[i];
    batchCtx='批量 '+(i+1)+'/'+files.length+' · '+(f.webkitRelativePath||f.name).split('/').pop();
    setStatus('处理中…','',true);
    setProg(i/files.length,batchCtx);
    const j=await run(f,true).catch(()=>null);
    // 主动停止掐断的那张不算"失败"：用户要的是"停"，不是"这张坏了"
    if(j&&j.ok)ok++;else if(!stopFlag)fail++;
    setProg((i+1)/files.length,'已完成 '+(i+1)+'/'+files.length+' · 成功 '+ok+
      (fail?' / 失败 '+fail:''));
  }
  batchCtx='';
  dirBtn.disabled=false;stopBtn.style.display='none';
  busy=false;
  goBtn.textContent='开始生成';
  if(curFile)goBtn.disabled=false;
  if(stopFlag)hideProg();          // 半截的进度条别留在页面上
  setStatus('批量结束：成功 '+ok+(fail?'，失败 '+fail:'')+(stopFlag?'（已中断）':''),
            fail?'warn':'ok');
  loadHist();
}

// 拖拽：整页接。落在卡片外、结果区、标题栏上都算——否则浏览器会把
// 那个文件当成新页面直接打开（用户看到的就是"拖进去没反应、页面还跳了"）。
let dragN=0;
document.addEventListener('dragenter',ev=>{
  ev.preventDefault();dragN++;if(!busy)drop.classList.add('over');
});
document.addEventListener('dragover',ev=>{
  ev.preventDefault();
  if(ev.dataTransfer)ev.dataTransfer.dropEffect='copy';
});
document.addEventListener('dragleave',ev=>{
  ev.preventDefault();
  if(--dragN<=0){dragN=0;drop.classList.remove('over');}
});
document.addEventListener('drop',ev=>{
  ev.preventDefault();dragN=0;drop.classList.remove('over');
  const f=[...(ev.dataTransfer?.files||[])][0];
  if(!f)return;
  const isImg=/^image\//.test(f.type||'')||/\.(jpe?g|png|webp|bmp|gif|tif?f)$/i.test(f.name);
  if(!isImg){setStatus('只支持图片（jpg/png/webp/bmp/gif/tif）','warn');return;}
  if(!guardBusy())return;
  pick(f);
});
document.addEventListener('paste',ev=>{
  const it=[...(ev.clipboardData?.items||[])].find(i=>i.type.startsWith('image/'));
  if(it&&guardBusy())pick(it.getAsFile());});

async function run(file,batch){
  // 批量里每张跑完到下一张开始之间有个空档，busy 是 false：
  // 这会儿往页面上拖图会被 pick() 收下，打乱批量的文件名和进度。
  // 所以批量期间 busy 一直是 true（runBatch 进来就置位、结束才落），
  // 只有 batch 自己的调用能穿过这道门。
  if(busy&&!batch)return null;busy=true;const mySeq=++runSeq;beat();
  stopFlag=false;stopBtn.style.display='';
  svgText='';dlBtn.disabled=true;
  tagOrig.textContent='原图';tagSvg.textContent='SVG';  // 清掉上次历史的文件名
  pvLiveOff();liveMode='';         // 上一张的实时中间稿别留到这一张
  goBtn.disabled=true;goBtn.textContent=batch?'批量中…':'生成中…';
  result.classList.remove('has');newBtn.style.display='none';
  hasResult=false;setSplit(false);
  curCuts=null;
  seamOn=false;seamOffByUser=false;pvSeamOn=false;pvSeamOffByUser=false;
  seamBtn.disabled=true;seamBtn.classList.remove('on');
  pvSeamBtn.disabled=true;pvSeamBtn.classList.remove('on');
  drawSeams();pvSeams();
  // 批量/换图时这张没有体检底图，就别留着上一张的对比图
  const same=(file.name+'|'+file.size)===plainKey;
  if(!same){plainSrc='';}
  cmpBtn.disabled=!plainSrc;
  if(!same){                       // 同一张就别覆盖预览：否则切块辅助线会被原图顶掉
    preview.src=URL.createObjectURL(file);drop.classList.add('has');
    pvInfo.textContent='';pvLegend.style.display='none';
  }
  setStatus('上传中…','',true);
  setProg(null,'上传中');
  const t0=Date.now();
  const tid='t'+Date.now().toString(36)+Math.random().toString(36).slice(2,6);
  cancelCur();                 // 上一张还没跑完就先掐掉，别让它偷偷占着 GPU
  curTid=tid;
  curName=file.webkitRelativePath||file.name||'';
  const g=document.getElementById('grid').value;
  let poll=null;
  try{
    const timer=setTimeout(()=>setStatus('推理中（vLLM）…','',true),1200);
    poll=setInterval(async()=>{
      if(mySeq!==runSeq)return;          // 已被强制解锁/新任务顶掉
      try{
        const pr=await (await fetch('/progress?id='+tid)).json();
        const p=pr.progress;
        const el=((Date.now()-t0)/1000).toFixed(0);
        const lc=p&&p.live_chars?p.live_chars:0;
        if(p&&p.total>1){
          beat();
          // 从 1x1 降到分块时清一次旧残稿；之后分块每完成一块自己推新图，
          // 每一轮都清会把刚推上来的图又撤掉
          if(liveMode!=='grid'){liveMode='grid';pvLiveOff();}
          setStatus('分块推理 '+p.done+'/'+p.total+' · '+p.stage,'',true);
          setProg(p.done/p.total,'第 '+p.done+'/'+p.total+' 块 · '+p.stage);
        }else if(p&&p.stage){
          liveMode='single';
          // 整图不切（1x1）时没有块进度，但至少要让秒数在走：
          // 以前只写"推理中"，看着像卡死了，跑久了只能干等。
          beat();
          const tail=lc?' · 已生成 '+(lc>=1000?(lc/1000).toFixed(1)+'k':lc)+' 字符':'';
          setStatus('推理中 · 已用 '+el+' 秒'+tail,'',true);
          setProg(null,'已用 '+el+' 秒'+tail);
        }
        if(pr.live)pvLive(pr.live);      // 边生成边把中间稿画出来
        if(pr.cuts)pvCutLive(pr.cuts);   // 切缝：切点一开始就定了，边画边看得见
      }catch(e){}
    },LIVE_POLL);
    let url='/api/svg?t='+tRange.value+'&id='+tid;
    url+=dnQuery();
    url+='&name='+encodeURIComponent(file.webkitRelativePath||file.name||'');
    if(g!=='auto') url+='&cell='+g;   // 块尺寸（1024/512/256），不是"切几乘几"
    // up 必须无条件传：服务端 DEFAULT_UP 现在是 2，不传就按 2 跑。
    // 原来写的是 if(up!=1) 才传，默认值还是 1 时正好等价；1.4.4 把默认
    // 改成 2 之后，用户选「1× 原始」反而不传 → 服务端按 2 放大跑，
    // 界面写着 1×、实际切块数是 2× 的两倍，预览网格和结果永远对不上。
    url+='&up='+upSel.value;
    if(rotDeg) url+='&rot='+rotDeg;      // 用户转过的角度，服务端转完再切块识别
    const res=await fetch(url,{method:'POST',
      headers:{'Content-Type':file.type||'application/octet-stream'},body:file});
    let j=await res.json();
    if(j.async){
      // 大图已转后台线程：这里改为轮询取结果，页面关掉也不影响服务端继续算
      localStorage.setItem('svg_job',tid);
      curTid='';                   // 后台任务由服务端托管，别在关页时误取消
      clearInterval(poll);poll=null;
      result.classList.remove('has');
      setProg(0,'共 '+j.total+' 块 · 排队中');
      let idleAt=Date.now();                 // 最后一次"有进展"的时刻
      for(;;){
        await new Promise(r=>setTimeout(r,LIVE_POLL));
        if(mySeq!==runSeq)return null;
        if(stopFlag)throw new Error('已停止');
        try{
          const pr=await (await fetch('/progress?id='+tid)).json();
          const p=pr.progress;
          const el=((Date.now()-t0)/1000).toFixed(0);
          if(pr.result){j=pr.result;break;}
          if(pr.known===false)throw new Error('后台任务已不存在（服务重启过），请重新上传');
          if(pr.live)pvLive(pr.live);      // 后台大图才是最该"边画边看"的那条路
          if(pr.cuts)pvCutLive(pr.cuts);   // 切缝：一开始就定了，别等结果
          const lc=p&&p.live_chars?p.live_chars:0;
          if(p&&p.total>1){
            idleAt=Date.now();beat();
            setStatus('分块推理 '+p.done+'/'+p.total+' · 已用 '+el+' 秒', '', true);
            setProg(p.done/p.total,'第 '+p.done+'/'+p.total+' 块 · '+p.stage);
          }else if(p&&p.stage){
            // 1x1 没有块进度，但它确实在跑：以前这里会一路跌进下面的"排队中"，
            // 90 秒后把还在长的任务判成丢失去报错
            idleAt=Date.now();beat();
            const tail=lc?' · 已生成 '+(lc>=1000?(lc/1000).toFixed(1)+'k':lc)+' 字符':'';
            setStatus('推理中 · 已用 '+el+' 秒'+tail,'',true);
            setProg(null,'已用 '+el+' 秒'+tail);
          }else{
            // 没有进度 = 可能还在排队，也可能任务线程已经没了（服务重启）。
            // 以前这里会永远等下去，busy 不落，页面就"点不动、拖不动"了。
            // 判据是"多久没进展"，不是"轮询了几次"——轮询间隔改小了，次数就不作数了。
            if(Date.now()-idleAt>90000)throw new Error('后台任务超过 90 秒没有进展，可能服务重启了，请重新上传');
            setStatus('排队中 · 已用 '+el+' 秒','',true);
            setProg(0,'共 '+j.total+' 块 · 等待中');
          }
        }catch(e){
          if(/没有进展|已不存在/.test(e.message||''))throw e;
        }
      }
      localStorage.removeItem('svg_job');
    }
    clearTimeout(timer);clearInterval(poll);
    if(!j.ok)throw new Error(j.error||'转换失败');
    showSvg(j);
    let msg='完成 · '+((Date.now()-t0)/1000).toFixed(1)+' 秒 · '+j.chars+' 字符';
    if(gcount(j)>1) msg+=' · 每块 '+gcell(j)+'px · 共 '+gcount(j)+' 块';
    if(j.size&&String(j.size).includes('->')) msg+=' · 已降分辨率重试('+j.size+')';
    if(j.truncated){
      msg='⚠ 达到 '+(j.tokens||'上限')+' token 被截断，已自动补全结构，图形可能不完整 · '+
          ((Date.now()-t0)/1000).toFixed(1)+' 秒 · '+j.chars+' 字符';
    }
    setStatus(msg+(batch?'':' · 已存历史'), j.truncated?'warn':'ok');
    setProg(1, gcount(j)>1 ? ('完成 · 每块 '+gcell(j)+'px · 共 '+gcount(j)+' 块') : '完成');
    if(!batch)revealResult();
    setTimeout(loadHist,80);            // 结果已存服务端，刷一下历史就行
    return j;
  }catch(e){
    clearInterval(poll);
    if(mySeq===runSeq){busy=batch?true:false;lastBeat=0;
      // 主动停止时 fetch 是被我们掐断的，别把 AbortError 当成"失败"报给用户
      if(stopFlag)setStatus('已停止 · 服务端请求已掐断，GPU 正在释放','warn');
      else setStatus('失败: '+e.message,'err');
      hideProg();}
    return null;}
  finally{clearInterval(poll);
    // 只有自己还是"当前任务"才解锁，否则会把后来那次任务的状态清掉
    if(mySeq===runSeq){busy=batch?true:false;lastBeat=0;curTid='';
      if(!batch)stopBtn.style.display='none';
      if(batch){goBtn.disabled=true;goBtn.textContent='批量中…';}
      // 单张结束后按钮一定要能再点（无论 curFile 还在不在，
      // 否则取消/失败一次之后就卡在"生成中…"再也点不动）
      else{goBtn.disabled=!curFile;goBtn.textContent=curFile?'重新生成':'开始生成';}}}
}

function showSvg(j){
  // 模型偶尔写重复属性（<text x="1" ... x="1">），XML 严格解析会整张图失败，
  // 浏览器只报"渲染失败"。这里先洗一遍——服务端也洗，但历史里的旧文件靠它兜。
  j=Object.assign({},j,{svg:dedupAttrs(j.svg)});
  svgText=j.svg;
  hasResult=true;
  pvLiveOff();                     // 正式结果来了，把实时中间稿撤掉
  vOrig.src=plainSrc||'';
  const onLoaded=()=>{
    vW=vSvg.naturalWidth||0;vH=vSvg.naturalHeight||0;
    if(!vW||!vH){
      // 少数 SVG 只写百分比宽高（width="100%"），<img> 量不出固有尺寸：
      // 这时 vstage 会被撑成 0×0，图就"生成了但看不见"。退回 viewBox。
      const m=(j.svg||'').match(/viewBox\s*=\s*["']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)/);
      vW=m?parseFloat(m[1]):1024;vH=m?parseFloat(m[2]):1024;
      if(!vW||!vH){vW=1024;vH=1024;}
    }
    vStage.style.width=vW+'px';vStage.style.height=vH+'px';
    vSplitReset();
  };
  vSvg.onload=onLoaded;
  // 万一这张 SVG 浏览器解不开（坏 XML / 超长），别让结果区只剩棋盘格：
  // 状态里说清楚，并留着"下载 .svg"给它，用户至少能拿到文件
  vSvg.onerror=()=>setStatus('结果已生成，但预览渲染失败（SVG 解析出错），可直接点「下载 .svg」','err');
  vSvg.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(fixSvgSize(j.svg));
  if(vSvg.complete)setTimeout(onLoaded,0);   // 缓存命中时 onload 可能已经错过
  result.classList.add('has');dlBtn.disabled=false;newBtn.style.display='';
  cmpBtn.disabled=!plainSrc;
  [oneBtn,fitBtn,fullBtn].forEach(b=>{b.disabled=false;});
  // 切缝：有分块就默认亮出来（这正是"切在哪儿"最该被看见的时候），按钮可关
  curCuts=(j.cuts&&((j.cuts.x||[]).length||(j.cuts.y||[]).length))?j.cuts:null;
  seamBtn.disabled=!curCuts;pvSeamBtn.disabled=!curCuts;
  // 生成中就看过的，结果回来时沿着用户的选择：他没关就继续亮，关了就别再弹出来
  seamOn=!!curCuts&&!seamOffByUser;
  seamBtn.classList.toggle('on',seamOn);
  pvSeamOn=!!curCuts&&!pvSeamOffByUser;
  pvSeamBtn.classList.toggle('on',pvSeamOn);
  drawSeams();pvSeams();
  if(!plainSrc&&splitOn)setSplit(false);
}
// <img> 遇到只有 viewBox、没有 width/height 的 SVG 会按 300×150 估固有尺寸，
// 撑到容器里就成横条变形。按 viewBox 补上尺寸，比例才对。
function fixSvgSize(svg){
  if(/\swidth\s*=/.test(svg)&&/\sheight\s*=/.test(svg))return svg;
  const m=svg.match(/viewBox\s*=\s*["']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)/);
  if(!m)return svg;
  return svg.replace(/<svg\b/, '<svg width="'+m[1]+'" height="'+m[2]+'"');
}
// 把根 <svg> 的宽高强制成指定值（中间稿按 viewBox 定舞台，尺寸得对得上才不变形）
function svgSizeTo(svg,w,h){
  return svg.replace(/<svg\b([^>]*)>/,function(m,a){
    a=a.replace(/\swidth\s*=\s*("[^"]*"|'[^']*')/,'').replace(/\sheight\s*=\s*("[^"]*"|'[^']*')/,'');
    return '<svg'+a+' width="'+w+'" height="'+h+'">';
  });
}
// 去掉同一标签里重复的属性：XML 里这是致命错误，浏览器按严格 XML 解析 SVG，
// 一张图上万个元素里只要有一处重复，整张就白屏，只剩"渲染失败"。
// 逐字符扫（不用正则）：属性值里可能带 > 或引号，正则很容易把自闭合的 / 吃掉。
function dedupTag(tag){
  if(tag.indexOf('</')===0||tag.indexOf('<!')===0||tag.indexOf('<?')===0)return tag;
  const n=tag.length;let i=1;
  while(i<n&&!/\s/.test(tag[i])&&tag[i]!=='/'&&tag[i]!=='>')i++;
  const name=tag.slice(1,i),seen={},parts=[];let tail='>';
  while(i<n){
    while(i<n&&/\s/.test(tag[i]))i++;
    if(i>=n)break;
    if(tag[i]==='>'){tail='>';i++;break;}
    if(tag[i]==='/'){
      let k=i+1;while(k<n&&/\s/.test(tag[k]))k++;
      if(k<n&&tag[k]==='>'){tail='/>';i=k+1;break;}
      i++;continue;
    }
    let s2=i;
    while(i<n&&'= \t\r\n/>'.indexOf(tag[i])<0)i++;
    const an=tag.slice(s2,i).trim();
    if(!an){i++;continue;}
    let j=i;
    while(j<n&&/\s/.test(tag[j]))j++;
    let pair=an;
    if(j<n&&tag[j]==='='){
      j++;while(j<n&&/\s/.test(tag[j]))j++;
      let val;
      if(j<n&&(tag[j]==='"'||tag[j]==="'")){
        const q=tag[j];j++;const vs=j;
        while(j<n&&tag[j]!==q)j++;
        val=tag.slice(vs,j);i=Math.min(j+1,n);
      }else{
        const vs=j;
        while(j<n&&' \t\r\n/>'.indexOf(tag[j])<0)j++;
        val=tag.slice(vs,j);i=j;
      }
      pair=an+'="'+val.replace(/"/g,'&quot;')+'"';
    }else{i=j;}
    const low=an.toLowerCase();
    if(seen[low])continue;
    seen[low]=1;parts.push(pair);
  }
  return '<'+name+(parts.length?' '+parts.join(' '):'')+tail;
}
// 空元素：SVG 里不可能有子标签。模型偶尔写成 <path d="...">（忘了自闭合），
// 后面紧跟的 </g> 撞上来就是 mismatched tag —— 浏览器按严格 XML 解析，
// 整张图直接白屏，前端只能报"渲染失败"。
const EMPTY_EL=new Set(['path','circle','rect','line','polygon','polyline',
  'ellipse','image','use','stop','br','animate','animatetransform','set']);

// 一次扫完：去重复属性 + 按标签栈把结构补正（空元素强制自闭合、多余的闭合
// 标签丢掉、缺的补上）。这是服务端 _fix_xml 的 JS 影子实现，历史里的坏文件靠它兜。
function repairStruct(s){
  if(!s||s.indexOf('<')<0)return s;
  let out='',i=0;const n=s.length,stack=[];
  for(;;){
    const j=s.indexOf('<',i);
    if(j<0){out+=s.slice(i);break;}
    out+=s.slice(i,j);
    const c=s[j+1];
    if(!c)break;
    if(c!=='/'&&c!=='!'&&c!=='?'&&!/[A-Za-z]/.test(c)){out+='<';i=j+1;continue;}
    if(c==='!'||c==='?'){                 // 注释 / CDATA / 处理指令，整段原样带走
      let k=-1,len=2;
      if(s.startsWith('<!--',j)){k=s.indexOf('-->',j);len=3;}
      else if(s.startsWith('<![CDATA[',j)){k=s.indexOf(']]>',j);len=3;}
      else if(c==='?'){k=s.indexOf('?>',j);len=2;}
      if(k<0)break;
      out+=s.slice(j,k+len);i=k+len;continue;
    }
    let k=j+1,q='';
    while(k<n){
      const ch=s[k];
      if(q){if(ch===q)q='';}
      else if(ch==='"'||ch==="'")q=ch;
      else if(ch==='>')break;
      k++;
    }
    if(k>=n)break;                        // 标签写到一半被截断，丢掉
    const raw=s.slice(j,k+1);i=k+1;
    if(raw.startsWith('</')){
      const nm=(raw.slice(2,-1).trim().split(/\s+/)[0]||'').toLowerCase();
      if(EMPTY_EL.has(nm))continue;                        // 空元素的伪闭合
      const idx=stack.map(x=>x.toLowerCase()).lastIndexOf(nm);
      if(idx<0)continue;                                   // 没有对应开标签的多余 </g>
      while(stack.length>idx+1)out+='</'+stack.pop()+'>';   // 先补齐中间忘关的
      out+='</'+stack.pop()+'>';
      continue;
    }
    let tag=dedupTag(raw);
    const mm=tag.match(/^<([A-Za-z][\w:.-]*)/);
    const nm=mm?mm[1]:'';
    const low=nm.toLowerCase(),closed=/\/>\s*$/.test(tag);
    if(EMPTY_EL.has(low)){
      if(!closed)tag=tag.slice(0,-1).replace(/\s+$/,'')+'/>';
      out+=tag;continue;
    }
    out+=tag;
    if(!closed)stack.push(nm);
  }
  while(stack.length)out+='</'+stack.pop()+'>';
  return out;
}

// viewBox 原点拉回 (0,0)：模型偶尔写 viewBox="151 0 721 1024"，但它画的图形是从 0
// 开始的，浏览器按 viewBox 映射就把左边 151 裁掉、整张图整体错位（看起来"缺一块"）。
// 画布取 (x+w, y+h)：内容一个都不裁，最多右边多点留白。服务端 _norm_viewbox 的 JS 版。
function normVB(s){
  const m=s.match(/<svg\b[^>]*?\bviewBox\s*=\s*["']\s*(-?[\d.]+)[\s,]+(-?[\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*["']/);
  if(!m)return s;
  const x=parseFloat(m[1]),y=parseFloat(m[2]),w=parseFloat(m[3]),h=parseFloat(m[4]);
  if(!x&&!y)return s;
  const W=x+w,H=y+h;
  const st=s.indexOf('<svg');
  const en=s.indexOf('>',st);
  if(st<0||en<0)return s;
  const tag=s.slice(st,en+1)
    .replace(/viewBox\s*=\s*"[^"]*"/,'viewBox="0 0 '+W+' '+H+'"')
    .replace(/\swidth\s*=\s*["'][^"']*["']/,' width="'+W+'"')
    .replace(/\sheight\s*=\s*["'][^"']*["']/,' height="'+H+'"');
  return s.slice(0,st)+tag+s.slice(en+1);
}

// 兼容旧调用点：名字还叫 dedupAttrs，实际做的事已经包括结构补正
function dedupAttrs(s){return repairStruct(s);}

// 生成完把结果送到眼前：原图预览区占掉大半屏，结果卡经常整个落在视口外，
// 状态写着"完成"、屏幕上却只有原图，看着就像没生成。只在确实看不到时才滚一下，
// 已经在看（或手动滚到别处但结果仍可见）就不打扰。
function revealResult(){
  const r=result.getBoundingClientRect();
  const vh=window.innerHeight||document.documentElement.clientHeight;
  if(r.top<vh-90&&r.bottom>56)return;      // 结果还露着大半，不动
  const card=result.closest('.card')||result;
  try{card.scrollIntoView({behavior:'smooth',block:'start'});}
  catch(_){card.scrollIntoView(true);}
}

// 刷新页面后，如果还有未完成的异步任务，凭 id 接着轮询取回
(function resume(){
  const t=localStorage.getItem('svg_job');
  if(!t)return;
  busy=true;beat();const mySeq=++runSeq;
  let idleAt=Date.now();
  (async()=>{
    for(;;){
      await new Promise(r=>setTimeout(r,LIVE_POLL));
      if(mySeq!==runSeq)return;
      try{
        const pr=await (await fetch('/progress?id='+t)).json();
        if(pr.result){
          showSvg(pr.result);
          setStatus('已取回后台任务的结果','ok');
          revealResult();
          localStorage.removeItem('svg_job');busy=false;return;
        }
        const p=pr.progress;
        if(pr.known===false){                // 服务重启，这个任务已经不存在了
          localStorage.removeItem('svg_job');
          busy=false;lastBeat=0;
          setStatus('上次的任务已随服务重启丢失，可以直接重新上传','warn');return;
        }
        if(p&&p.stage){idleAt=Date.now();beat();
          if(p.total>1){
            setStatus('分块推理 '+p.done+'/'+p.total+' · 恢复中','',true);
            setProg(p.done/p.total,'第 '+p.done+'/'+p.total+' 块 · 恢复中');
          }else{                            // 1x1 没有块进度：以前这里会掉进下面的
            const lc=p.live_chars||0;       // "30 秒无进度"分支，把还在跑的任务误判成丢了
            setStatus('推理中 · 已生成 '+lc+' 字符','',true);
            setProg(null,'已生成 '+lc+' 字符');
          }
          if(pr.live)pvLive(pr.live);      // 刷新后接着看它画，不必重新生成
          if(pr.cuts)pvCutLive(pr.cuts);   // 切缝同样继续显示
        }
        else if(Date.now()-idleAt>30000){    // 30 秒没有任何进度，任务已丢（服务重启）
          localStorage.removeItem('svg_job');
          setStatus('上次的任务已丢失，请重新上传','err');busy=false;lastBeat=0;return;
        }
      }catch(e){}
    }
  })();
})();

dlBtn.onclick=()=>{
  if(!svgText)return;
  const blob=new Blob([svgText],{type:'image/svg+xml'});
  const a=document.createElement('a');
  a.href=URL.createObjectURL(blob);
  a.download=(curName?curName.replace(/\.\w+$/,'')+'_'+curTid.slice(-8):'output-'+Date.now())+'.svg';
  a.click();setTimeout(()=>URL.revokeObjectURL(a.href),4000);
};

/* ---------------- 历史记录：服务端落盘，可单张下载 / 打包 / 清空 ---------------- */
const histEl=document.getElementById('hist'),histGrid=document.getElementById('histgrid'),
      histCnt=document.getElementById('histcnt'),histEmpty=document.getElementById('histempty');
let HIST=[];
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,
  c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function fmtT(ts){
  const d=new Date((ts||0)*1000),p=n=>String(n).padStart(2,'0');
  return p(d.getMonth()+1)+'/'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes());
}
function renderHist(){
  histCnt.textContent=HIST.length+' 条'+(HIST.length>=120?'（只显示最近 120）':'');
  histEmpty.style.display=HIST.length?'none':'';
  histGrid.innerHTML=HIST.map(r=>{
    const l1=[fmtT(r.ts)];
    if(r.w)l1.push(r.w+'×'+r.h);
    const l2=[];
    if(r.cell)l2.push('每块 '+r.cell+'px');        // 块尺寸是长度，不写"切几乘几"
    else if(r.grid&&r.grid!=='1x1')l2.push(r.grid);
    if(r.sec)l2.push(r.sec+'s');
    if(r.dn)l2.push(r.dn);
    const nm=(r.name||'未命名').replace(/\\/g,'/');
    const short=nm.split('/').pop();
    return '<div class="hc" data-id="'+esc(r.id)+'" title="点击载入，和原图对比">'
      +'<img src="/history/'+encodeURIComponent(r.id)+'.svg" loading="lazy" alt="">'
      +'<div class="m" title="'+esc(nm)+' · '+esc(l1.concat(l2).join(' · '))+'">'
      +'<b>'+esc(short)+'</b>'
      +'<span>'+esc(l1.join(' · '))+'</span>'
      +'<span>'+esc(l2.join(' · ')||'—')+'</span></div>'
      +'<div class="b"><a class="mini act" href="/history/'+encodeURIComponent(r.id)
      +'.svg?dl=1" download="'+esc(short.replace(/\.\w+$/,''))+'.svg">下载</a>'
      +'<button class="mini" data-del="1">删除</button></div></div>';
  }).join('');
}
async function loadHist(){
  try{
    const j=await (await fetch('/history')).json();
    HIST=j.items||[];renderHist();
    const m=location.hash.match(/^#h=([\w.-]+)$/);   // #h=<id> 直接载入某条历史
    if(m&&HIST.some(r=>r.id===m[1]))loadHistItem(m[1]);
  }catch(e){}
}
// 点历史卡片 → 把它重新载入上面的查看器，直接和原图左右对比
async function loadHistItem(id){
  const it=HIST.find(r=>r.id===id);if(!it)return;
  try{
    const svg=await (await fetch('/history/'+encodeURIComponent(id)+'.svg')).text();
    if(!svg||svg.indexOf('<svg')<0)throw new Error('文件是空的');
    plainSrc=it.src?('/history/'+encodeURIComponent(id)+'.src.png'):'';
    plainKey='';curFile=null;
    goBtn.disabled=true;goBtn.textContent='开始生成';   // 历史不是当前文件，得重新选图才能再生成
    // 文件名放到两处角标：原图区 pvInfo + 结果区 cmptag，历史查看也能认出是哪张
    const hname=(it.name||id).replace(/\\/g,'/').split('/').pop();
    tagOrig.textContent='原图 · '+hname;
    tagSvg.textContent='SVG · '+hname;
    if(plainSrc){                     // 上面那张卡也放上当时的原图，一眼知道是哪张
      preview.src=plainSrc;drop.classList.add('has');
      pvInfo.textContent='历史原图 · '+hname+(it.w?' · '+it.w+'×'+it.h:'');
      pvLegend.style.display='none';
    }
    showSvg({svg:svg,grid:it.grid,cuts:it.cuts});
    setSplit(!!plainSrc);
    histEl.open=true;
    setStatus('已载入历史 · '+(it.name||id)+(it.grid?' · 切 '+it.grid:'')+
      (plainSrc?' · 可左右对比原图':' · 这条没存原图，只能看结果'),'ok');
    window.scrollTo({top:0,behavior:'smooth'});
  }catch(e){setStatus('载入历史失败: '+e.message,'err');}
}
histGrid.addEventListener('click',async ev=>{
  const card=ev.target.closest('.hc');if(!card)return;
  const id=card.dataset.id;
  if(ev.target.closest('a'))return;                 // 下载链接走自己的
  if(ev.target.dataset.del){
    ev.preventDefault();
    await fetch('/history/del',{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    HIST=HIST.filter(r=>r.id!==id);renderHist();
    return;
  }
  loadHistItem(id);
});
// summary 里的按钮别触发折叠
document.querySelector('.hist>summary .sp').addEventListener('click',e=>e.stopPropagation());
document.getElementById('histall').onclick=async e=>{
  e.stopPropagation();
  if(!HIST.length){setStatus('还没有可下载的记录','warn');return;}
  location.href='/history/zip';
};
document.getElementById('histclr').onclick=async e=>{
  e.stopPropagation();
  if(!HIST.length)return;
  if(!confirm('清空全部 '+HIST.length+' 条历史？文件会从服务器删除，不可恢复。'))return;
  await fetch('/history/del',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({ids:HIST.map(r=>r.id)})});
  HIST=[];renderHist();setStatus('历史已清空','ok');
};
loadHist();
if(location.hash==='#hist')histEl.open=true;   // 直达历史（也方便截图检查）

/* ---- 页签：生成 / API 接口（#api 可直达，方便发给同事） ---- */
const viewApp=document.getElementById('view-app'),
      viewApi=document.getElementById('view-api'),
      tabBtns=[...document.querySelectorAll('.tab')];
function setTab(name){
  const api=(name==='api');
  viewApi.hidden=!api;viewApp.hidden=api;
  tabBtns.forEach(b=>b.classList.toggle('on',b.dataset.tab===(api?'api':'app')));
  window.scrollTo(0,0);
}
tabBtns.forEach(b=>b.onclick=()=>{
  const h=(b.dataset.tab==='api')?'#api':'#';
  if(location.hash!==h)history.replaceState(null,'',h);
  setTab(b.dataset.tab);
});
window.addEventListener('hashchange',()=>{
  if(location.hash==='#api')setTab('api');
  else if(location.hash==='#hist'){histEl.open=true;setTab('app');}
  else if(location.hash.indexOf('#h=')===0)setTab('app');
});
if(location.hash==='#api')setTab('api');
// 示例代码右上角的复制按钮
document.querySelectorAll('.code .cp').forEach(btn=>{
  btn.onclick=async()=>{
    const pre=btn.parentNode.querySelector('pre');
    try{await navigator.clipboard.writeText(pre.innerText);btn.textContent='已复制';}
    catch(e){btn.textContent='复制失败';}
    setTimeout(()=>{btn.textContent='复制';},1500);
  };
});
