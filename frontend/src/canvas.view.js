/* 画布视图：DOM 结构、节点/边渲染、平移缩放、缩略图、Toast、Modal */
"use strict";
const Canvas = window.Canvas = window.Canvas || {};

Canvas.h = function(tag, props, children){
  const el = document.createElement(tag);
  if(props) for(const k in props){
    if(k==="class") el.className=props[k];
    else if(k==="style") el.setAttribute("style",props[k]);
    else if(k==="html") el.innerHTML=props[k];
    else if(k.startsWith("on") && typeof props[k]==="function") el.addEventListener(k.slice(2).toLowerCase(),props[k]);
    else if(k==="data") for(const d in props.data) el.dataset[d]=props.data[d];
    else el.setAttribute(k,props[k]);
  }
  if(children) (Array.isArray(children)?children:[children]).forEach(c=>{ if(c==null) return; el.appendChild(typeof c==="string"?document.createTextNode(c):c); });
  return el;
};

Canvas.toast = (function(){
  let wrap=null; let timers={};
  return function(msg, kind, ms){
    if(!Canvas.dom || !Canvas.dom.root) { console.log("[toast]",kind,msg); return; }
    if(!wrap){ wrap=Canvas.h("div",{class:"cv-toast-wrap"}); Canvas.dom.root.appendChild(wrap); }
    const t=Canvas.h("div",{class:"cv-toast "+(kind||"")}, msg);
    wrap.appendChild(t);
    const id=Math.random().toString(36).slice(2);
    timers[id]=setTimeout(()=>{ t.style.opacity="0"; t.style.transition="opacity .25s"; setTimeout(()=>t.remove(),260); }, ms||2600);
  };
})();

Canvas.modal = function(opts){
  const bg=Canvas.h("div",{class:"cv-modal-bg"});
  const box=Canvas.h("div",{class:"cv-modal"});
  box.appendChild(Canvas.h("h3",{},opts.title||""));
  if(opts.body) box.appendChild(Canvas.h("div",{class:"cv-modal-body"}, opts.body));
  const foot=Canvas.h("div",{class:"cv-modal-foot"});
  const close=()=>bg.remove();
  (opts.buttons||[{label:"关闭",kind:"secondary"}]).forEach(b=>{
    const btn=Canvas.h("button",{class:"cv-tb-btn"+(b.kind==="danger"?" danger":""), onclick:()=>{ if(!b.onClick){ close(); return; } const r=b.onClick(); if(r&&typeof r.then==="function"){ btn.disabled=true; btn.style.opacity="0.6"; r.then(rv=>{ btn.disabled=false; btn.style.opacity=""; if(rv!==false) close(); }).catch(()=>{ btn.disabled=false; btn.style.opacity=""; }); } else { if(r!==false) close(); } }}, b.label);
    foot.appendChild(btn);
  });
  box.appendChild(foot); bg.appendChild(box); bg.addEventListener("mousedown",e=>{ if(e.target===bg && opts.closeOnBackdrop!==false) close(); });
  Canvas.dom.root.appendChild(bg);
  return {close, box};
};

Canvas.dom = { root:null, stage:null, world:null, edges:null, minimap:null };

Canvas.view = (function(){
  const elMap = new Map(); // id -> node element
  let dataSig = new Map(); // id -> signature

  function signature(node){
    return JSON.stringify({type:node.type, d:node.data, sel:Canvas.store.state.selectedIds.has(node.id), collapsed:node.collapsed, capRev:Canvas.store.state.capabilitiesRevision||0});
  }
  function invalidateNodeCache(){
    dataSig.clear();
  }

  function build(){
    const root = Canvas.dom.root;
    root.innerHTML = "";
    const stage = Canvas.h("div",{class:"cv-stage"});
    const world = Canvas.h("div",{class:"cv-world"});
    const edges = (function(){ const s=document.createElementNS("http://www.w3.org/2000/svg","svg"); s.setAttribute("class","cv-edges"); return s; })();
    world.appendChild(edges);
    stage.appendChild(world);
    root.appendChild(stage);
    Canvas.dom.stage=stage; Canvas.dom.world=world; Canvas.dom.edges=edges;
    // 缩略图 + 缩放
    const zoom = Canvas.h("div",{class:"cv-zoom"});
    const mm = Canvas.h("div",{class:"cv-minimap"});
    mm.appendChild(Canvas.h("div",{class:"cv-minimap-rect"}));
    zoom.appendChild(mm);
    const zc = Canvas.h("div",{class:"cv-zoom-ctrls"});
    const bMinus=Canvas.h("button",{title:"缩小",onclick:()=>Canvas.store.zoomTo(Canvas.store.state.viewport.zoom-0.15)},"－");
    const bPlus=Canvas.h("button",{title:"放大",onclick:()=>Canvas.store.zoomTo(Canvas.store.state.viewport.zoom+0.15)},"＋");
    const pct=Canvas.h("div",{class:"cv-zoom-pct"},"100%");
    const bFit=Canvas.h("button",{title:"复位/适配",onclick:()=>Canvas.store.fitView()},"⊙");
    zc.appendChild(bMinus); zc.appendChild(pct); zc.appendChild(bPlus); zc.appendChild(bFit);
    zoom.appendChild(zc); root.appendChild(zoom);
    Canvas.dom.minimap=mm;
    // 挂交互
    Canvas.interact.attach();
    render();
  }

  function screenToWorld(sx,sy){
    const rect = Canvas.dom.stage.getBoundingClientRect();
    const v = Canvas.store.state.viewport;
    return { x:(sx-rect.left-v.x)/v.zoom, y:(sy-rect.top-v.y)/v.zoom };
  }
  function worldToScreen(wx,wy){
    const rect = Canvas.dom.stage.getBoundingClientRect();
    const v = Canvas.store.state.viewport;
    return { x:rect.left+v.x+wx*v.zoom, y:rect.top+v.y+wy*v.zoom };
  }

  function applyViewport(){
    const v = Canvas.store.state.viewport;
    Canvas.dom.world.style.transform = `translate(${v.x}px,${v.y}px) scale(${v.zoom})`;
    const pct = Canvas.dom.root.querySelector(".cv-zoom-pct");
    if(pct) pct.textContent = Math.round(v.zoom*100)+"%";
    renderMinimap();
  }

  function portAnchor(nodeId, handle, side){
    const el = elMap.get(nodeId);
    if(!el) return null;
    const portEl = el.querySelector(`.cv-port[data-port="${handle}"][data-side="${side}"]`);
    if(!portEl) return null;
    const r = portEl.getBoundingClientRect();
    const c = screenToWorld(r.left+r.width/2, r.top+r.height/2);
    return c;
  }

  function edgePath(a,b){
    const dx = Math.max(40, Math.abs(b.x-a.x)*0.5);
    return `M ${a.x},${a.y} C ${a.x+dx},${a.y} ${b.x-dx},${b.y} ${b.x},${b.y}`;
  }

  function renderEdges(){
    const svg = Canvas.dom.edges;
    // 清理旧边
    Array.from(svg.querySelectorAll("path.cv-edge,path.cv-edge-hit,path.cv-edge-label,g.cv-edge-del-btn")).forEach(n=>n.remove());
    const s = Canvas.store.state;
    s.edges.forEach(e=>{
      const a = portAnchor(e.source, e.sourceHandle, "out");
      const b = portAnchor(e.target, e.targetHandle, "in");
      if(!a||!b) return;
      const sel = s.selectedIds.has(e.id);
      const isAuto = (e.kind === Canvas.EDGE_KIND.AUTOMATION);
      // 命中层
      const hit = document.createElementNS("http://www.w3.org/2000/svg","path");
      hit.setAttribute("d", edgePath(a,b)); hit.setAttribute("class","cv-edge-hit"); hit.setAttribute("fill","none");
      hit.addEventListener("mousedown", ev=>{ ev.stopPropagation(); Canvas.interact.onEdgeMouseDown(ev,e); });
      svg.appendChild(hit);
      const p = document.createElementNS("http://www.w3.org/2000/svg","path");
      p.setAttribute("d", edgePath(a,b)); p.setAttribute("class","cv-edge"+(isAuto?" auto":"")+(sel?" selected":""));
      svg.appendChild(p);
      // × button on selected edge midpoint
      if(sel){
        var midX=(a.x+b.x)/2, midY=(a.y+b.y)/2;
        var g=document.createElementNS("http://www.w3.org/2000/svg","g");
        g.setAttribute("class","cv-edge-del-btn");
        g.setAttribute("transform","translate("+midX+","+midY+")");
        g.style.cursor="pointer";
        g.addEventListener("mousedown",function(ev){ ev.stopPropagation(); ev.preventDefault();
          // Check automation running
          if(e.kind===Canvas.EDGE_KIND.AUTOMATION && Canvas.automation && Canvas.automation.isRunning && Canvas.automation.isRunning()){
            Canvas.toast("当前流程正在执行，请等待完成后调整连接","warn",3000);
            return;
          }
          Canvas.store.removeEdge(e.id);
          Canvas.store.saveNow && Canvas.store.saveNow();
          Canvas.view.render();
          Canvas.toast("已删除连线","ok",1200);
        });
        var circ=document.createElementNS("http://www.w3.org/2000/svg","circle");
        circ.setAttribute("r","9"); circ.setAttribute("class","cv-edge-del-bg");
        g.appendChild(circ);
        var txt=document.createElementNS("http://www.w3.org/2000/svg","text");
        txt.setAttribute("text-anchor","middle"); txt.setAttribute("dominant-baseline","central");
        txt.setAttribute("font-size","13"); txt.setAttribute("fill","#fff"); txt.setAttribute("pointer-events","none");
        txt.textContent="×";
        g.appendChild(txt);
        svg.appendChild(g);
      }
    });
  }

  var _prevGenStatus="available"; // track for one-time toast

  function renderStatusLabel(){
    var caps = Canvas.store.state.capabilities;
    var label = Canvas.dom.root.querySelector(".cv-gen-status-label");
    if(!label) return;
    if(!caps || !caps.capabilities){
      label.style.display="none";
      return;
    }
    var c = caps.capabilities;
    var disabled = [];
    if(c.text_generation && c.text_generation.available===false) disabled.push("文案/拆解");
    if(c.image_generation && c.image_generation.available===false) disabled.push("图片生成");
    if(c.video_generation && c.video_generation.available===false) disabled.push("视频生成");
    var hasAnyDisabled = disabled.length > 0;
    // Track status change for one-time toast
    var newStatus = hasAnyDisabled ? "unavailable" : "available";
    if(newStatus === "unavailable" && _prevGenStatus === "available"){
      Canvas.toast && Canvas.toast("生成服务暂停："+disabled.join("、"), "warn", 3000);
    }
    _prevGenStatus = newStatus;
    // Update label
    label.style.display = "flex";
    label.className = "cv-gen-status-label " + (hasAnyDisabled ? "disabled" : "available");
    label.textContent = hasAnyDisabled ? "⚠ 生成服务暂停" : "● 生成服务可用";
    label._disabledList = disabled;
    label._reason = hasAnyDisabled ? ((c.video_generation&&c.video_generation.reason) || (c.image_generation&&c.image_generation.reason) || (c.text_generation&&c.text_generation.reason) || "服务暂不可用") : "";
  }

  function showStatusPopover(label){
    // Close existing popover
    var existing = document.querySelector(".cv-gen-status-popover");
    if(existing) existing.remove();
    var disabled = label._disabledList || [];
    var reason = label._reason || "";
    if(!disabled.length) return;
    var local = ["上传素材","画布编辑","项目切换","素材库","本地剪辑","FFmpeg合成"];
    var pop = Canvas.h("div",{class:"cv-gen-status-popover"});
    pop.appendChild(Canvas.h("div",{class:"cv-gen-pop-title"},"生成服务状态"));
    pop.appendChild(Canvas.h("div",{class:"cv-gen-pop-reason"},"原因：" + (reason || "服务暂不可用")));
    pop.appendChild(Canvas.h("div",{class:"cv-gen-pop-section"},"不可用能力"));
    disabled.forEach(function(d){ pop.appendChild(Canvas.h("div",{class:"cv-gen-pop-item disabled"}, "● " + d)); });
    pop.appendChild(Canvas.h("div",{class:"cv-gen-pop-section"},"仍可使用"));
    local.forEach(function(l){ pop.appendChild(Canvas.h("div",{class:"cv-gen-pop-item local"}, "✓ " + l)); });
    document.body.appendChild(pop);
    // Position near label
    var r = label.getBoundingClientRect();
    pop.style.left = (r.left) + "px";
    pop.style.top = (r.bottom + 4) + "px";
    // Close on outside click
    setTimeout(function(){
      document.addEventListener("mousedown", function closePop(e){
        if(!pop.contains(e.target)){ pop.remove(); document.removeEventListener("mousedown", closePop); }
      });
    }, 0);
  }
  function renderNodes(){
    const s = Canvas.store.state;
    const world = Canvas.dom.world;
    const seen = new Set();
    s.nodes.forEach(node=>{
      seen.add(node.id);
      let el = elMap.get(node.id);
      const sig = signature(node);
      if(!el || dataSig.get(node.id)!==sig){
        if(!el){ el = renderNode(node); elMap.set(node.id, el); world.appendChild(el); }
        else { const fresh = renderNode(node); el.replaceWith(fresh); elMap.set(node.id, fresh); el = fresh; }
        dataSig.set(node.id, sig);
      }
      el.style.transform = `translate(${node.x||0}px,${node.y||0}px)`;
      el.classList.toggle("selected", s.selectedIds.has(node.id));
      // 拖拽/连线中不重新挂载端口导致闪烁：renderNode 已重挂
    });
    // 删除消失节点
    elMap.forEach((el,id)=>{ if(!seen.has(id)){ el.remove(); elMap.delete(id); dataSig.delete(id); } });
    renderEdges();
  }

  function renderNode(node){
    const meta = Canvas.NODE_TYPES[node.type]||{icon:"❓",label:node.type};
    const d = node.data||{};
    const head = Canvas.h("div",{class:"cv-node-head", onmousedown:ev=>Canvas.interact.onNodeMouseDown(ev,node)});
    head.appendChild(Canvas.h("div",{class:"cv-node-ico",style:"background:"+(meta.color||"#3a3d6e")},meta.icon||""));
    head.appendChild(Canvas.h("div",{class:"cv-node-title"}, d.title||meta.label));
    if(d.stateBadge) head.appendChild(Canvas.h("span",{class:"cv-node-badge "+d.stateBadge.kind}, d.stateBadge.text));
    // 端口
    const inputs = meta.inputs||[], outputs = meta.outputs||[];
    const inCount = inputs.length, outCount = outputs.length;
    const body = Canvas.h("div",{class:"cv-node-body"});
    body.appendChild(renderNodeBody(node));
    const analyzeDone = node.type==="analyze" && Array.isArray(d.storyboard) && d.storyboard.length>0;
    const wrapClass = "cv-node" + (analyzeDone?" cv-node-analyze-done":"") + (node.type==="editing_workbench"?" cv-wb-inline":"") + (node.type==="strategy"?" cv-node-strategy":"");
    const wrap = Canvas.h("div",{class:wrapClass,"data-node":node.id, style:"position:absolute;left:0;top:0"});
    wrap.appendChild(head); wrap.appendChild(body);
    // 端口元素（绝对定位在 wrap 上）
    inputs.forEach((p,i)=>{
      const top = inCount===1?50: (30 + (i+1)*(60/(inCount+1)));
      const port = Canvas.h("div",{class:"cv-port in","data-port":p.id,"data-side":"in",style:`top:${top}%`, onmousedown:ev=>Canvas.interact.onPortMouseDown(ev,node,p.id,"in")});
      port.appendChild(Canvas.h("div",{class:"cv-port-dot"}));
      port.appendChild(Canvas.h("div",{class:"cv-port-label"},p.label));
      wrap.appendChild(port);
    });
    outputs.forEach((p,i)=>{
      const top = outCount===1?50: (30 + (i+1)*(60/(outCount+1)));
      const port = Canvas.h("div",{class:"cv-port out","data-port":p.id,"data-side":"out",style:`top:${top}%`, onmousedown:ev=>Canvas.interact.onPortMouseDown(ev,node,p.id,"out")});
      port.appendChild(Canvas.h("div",{class:"cv-port-dot"}));
      port.appendChild(Canvas.h("div",{class:"cv-port-label"},p.label));
      wrap.appendChild(port);
    });
    // 底部橙色 automation 端口（输入+输出），与紫色数据边完全分离
    const meta2 = Canvas.NODE_TYPES[node.type]||{};
    if(meta2.automation){
      const aIn = Canvas.h("div",{class:"cv-port auto in","data-port":Canvas.AUTOMATION_PORT,"data-side":"in",title:"自动化输入",onmousedown:ev=>Canvas.interact.onPortMouseDown(ev,node,Canvas.AUTOMATION_PORT,"in")});
      aIn.appendChild(Canvas.h("div",{class:"cv-port-dot auto-dot"}));
      wrap.appendChild(aIn);
      const aOut = Canvas.h("div",{class:"cv-port auto out","data-port":Canvas.AUTOMATION_PORT,"data-side":"out",title:"自动化输出",onmousedown:ev=>Canvas.interact.onPortMouseDown(ev,node,Canvas.AUTOMATION_PORT,"out")});
      aOut.appendChild(Canvas.h("div",{class:"cv-port-dot auto-dot"}));
      wrap.appendChild(aOut);
    }
    // 自动化运行状态徽标
    if(d.auto && d.auto !== Canvas.AUTO_STATE.IDLE){
      const stMap = {queued:"待运行",running:"运行中",succeeded:"✅成功",failed:"❌失败",skipped:"⏭跳过"};
      const stColor = {queued:"#f0c674",running:"#7ee3b8",succeeded:"#7ee3b8",failed:"#ff6b6b",skipped:"#9ea2c4"};
      head.appendChild(Canvas.h("span",{class:"cv-node-badge auto-badge",style:"border-color:#b56a2a;color:"+stColor[d.auto]}, stMap[d.auto]||d.auto));
    }
    return wrap;
  }

  function renderNodeBody(node){

  // 统一 sanitize：去除技术名词，旧数据标记为旧版
  function sanitizeVisualText(text){
    if(!text) return "";
    var techTerms=["OpenCV","HSV","Whisper","\u955c\u5934\u8fb9\u754c","\u76f4\u65b9\u56fe","\u672c\u5730\u89c4\u5219","\u964d\u7ea7","\u672a\u505a\u753b\u9762\u5185\u5bb9\u8bc6\u522b","\u7f6e\u4fe1\u5ea6","inferred","evidence"];
    for(var i=0;i<techTerms.length;i++){
      if(text.indexOf(techTerms[i])>=0) return "";
    }
    return text;
  }
  function isLegacyStoryboard(storyboard){
    if(!storyboard||!storyboard.length) return false;
    for(var i=0;i<storyboard.length;i++){
      var s=storyboard[i];
      if(s.visual_status===undefined) return true;
    }
    return false;
  }

    const d = node.data||{};
    const box = Canvas.h("div");
    const meta = Canvas.NODE_TYPES[node.type];
    box.appendChild(Canvas.h("div",{class:"cv-muted"}, meta?meta.desc:""));
    if(node.type==="video_source"){
      if(d.previewUrl || d.url){
        const thumb=Canvas.h("video",{class:"cv-node-thumb has",src:d.previewUrl||d.url,preload:"metadata",muted:true,style:"object-fit:cover"});
        thumb.addEventListener("loadeddata",()=>{ try{ thumb.currentTime=0.1; }catch(e){} });
        box.appendChild(thumb);
      }
      else box.appendChild(Canvas.h("div",{class:"cv-node-thumb"},"未选择视频"));
      box.appendChild(Canvas.h("div",{class:"cv-meta"}, (d.name||"") + (d.localOnly?" · 本地文件（未上传，预览仅本次会话）":"") + (d.source?(" · 来源："+({local:"本地上传",link:"视频链接",qianchuan:"千川视频库"}[d.source]||d.source)):"")));
      // 节点内主入口：导入视频 / 更换视频（三种来源）
      const hasVideo = !!(d.previewUrl||d.url||d.videoPath);
      const importBtn=Canvas.h("button",{class:"cv-import-btn"+(hasVideo?" change":""),onclick:ev=>{ ev.stopPropagation(); Canvas.actions.openImportMenu(node, ev.currentTarget); }}, hasVideo?"更换视频":"导入视频");
      if(d.importing){ importBtn.disabled=true; importBtn.textContent="导入中…"; }
      box.appendChild(importBtn);
    } else if(node.type==="image_ref"){
      if(d.previewUrl || d.url){ box.appendChild(Canvas.h("div",{class:"cv-node-thumb has",style:`background-image:url('${d.previewUrl||d.url}')`})); }
      else box.appendChild(Canvas.h("div",{class:"cv-node-thumb"},"未选择图片"));
      box.appendChild(Canvas.h("div",{class:"cv-meta"}, (d.name||"") + (d.localOnly?" · 本地文件（未上传）":"")));
      const imgBtn=Canvas.h("button",{class:"cv-import-btn"+(d.url||d.assetId?" change":""),onclick:ev=>{ ev.stopPropagation(); Canvas.actions.offerUpload(node,"image"); }}, (d.url||d.assetId)?"更换图片":"上传图片");
      box.appendChild(imgBtn);
    } else if(node.type==="analyze"){
      var report=d.report||{};
      var analysisStatus=report.analysis_status||"ok";
      var failedCount=(report.visual_failed_count!=null)?report.visual_failed_count:(d.storyboard||[]).filter(function(s){return s.visual_status==="failed";}).length;
      var isLegacy=isLegacyStoryboard(d.storyboard);
      if(d.running){ box.appendChild(Canvas.h("div",{class:"cv-meta"},"拆解中…")); }
      else if(d.storyboard && d.storyboard.length){
        if(isLegacy){
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0a04b"},"⚠ 旧版拆解结果，需要重新拆解"));
        } else if(analysisStatus==="visual_failed"){
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0a04b"},"⚠ 已完成"+d.storyboard.length+"段分镜切分与口播识别，"+failedCount+"镜画面反推失败"));
        } else if(analysisStatus==="partial"){
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0a04b"},"⚠ 已完成"+d.storyboard.length+"段分镜切分与口播识别，"+failedCount+"镜画面反推失败"));
        } else {
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#7ee3b8"},"✅ 已拆解 "+d.storyboard.length+" 镜"));
        }
        if(!node.collapsed && !isLegacy){
          var cardsBox=Canvas.h("div",{class:"cv-shot-cards"});
          d.storyboard.forEach(function(s,si){
            var isHook=s.hook==="是";
            var hasProduct=!!(s.product&&s.product.length);
            var vStatus=s.visual_status||"ok";
            var card=Canvas.h("div",{class:"cv-shot-card"+(isHook?" hook":"")});
            var thumbBox=Canvas.h("div",{class:"cv-shot-thumb"});
            var thumbUrl=s.thumbnail_url||"";
            if(thumbUrl){
              thumbBox.style.backgroundImage="url('"+thumbUrl+"')";
              thumbBox.classList.add("has");
            } else {
              thumbBox.appendChild(Canvas.h("span",{},"无图"));
            }
            card.appendChild(thumbBox);
            var info=Canvas.h("div",{class:"cv-shot-info"});
            var header=Canvas.h("div",{class:"cv-shot-header"});
            header.appendChild(Canvas.h("span",{class:"cv-shot-num"},"镜"+(s.shot_id||si+1)));
            var st=s.start_time!=null?Number(s.start_time):0;
            var et=s.end_time!=null?Number(s.end_time):0;
            var dur=et-st;
            header.appendChild(Canvas.h("span",{class:"cv-shot-time"},st.toFixed(2)+"s–"+et.toFixed(2)+"s (时长"+dur.toFixed(2)+"s)"));
            if(isHook) header.appendChild(Canvas.h("span",{class:"cv-shot-hook-tag"},"钩子"));
            if(vStatus==="failed") header.appendChild(Canvas.h("span",{class:"cv-shot-type",style:"background:#5a3030;color:#ffc2c2"},"画面失败"));
            info.appendChild(header);
            var visualText=sanitizeVisualText(s.visual_summary||"");
            if(visualText) info.appendChild(Canvas.h("div",{class:"cv-shot-desc"},[Canvas.h("b",{style:"color:#cfd2ee"},"画面："),visualText]));
            else if(vStatus==="failed") info.appendChild(Canvas.h("div",{class:"cv-shot-desc",style:"color:#f0a04b"},[Canvas.h("b",{},"画面："),s.visual_error||"画面反推失败：Gemini 暂时不可用"]));
            var details=Canvas.h("div",{class:"cv-shot-details"});
            if(s.transcript) details.appendChild(Canvas.h("div",{class:"cv-shot-detail-row"},[Canvas.h("b",{},"台词："),s.transcript]));
            var screenText="";
            if(s.objective_observation&&s.objective_observation.screen_text){
              screenText=(s.objective_observation.screen_text||[]).join(" ");
            }
            if(screenText) details.appendChild(Canvas.h("div",{class:"cv-shot-detail-row"},[Canvas.h("b",{},"字幕："),screenText]));
            var bgmText="";
            if(s.audio_and_copy){
              if(s.audio_and_copy.bgm) bgmText=s.audio_and_copy.bgm;
              else if(s.audio_and_copy.background_music) bgmText=s.audio_and_copy.background_music;
              else if(s.audio_and_copy.tone) bgmText="调性："+s.audio_and_copy.tone;
            }
            if(bgmText) details.appendChild(Canvas.h("div",{class:"cv-shot-detail-row"},[Canvas.h("b",{},"BGM："),bgmText]));
            var notes=[];
            if(isHook) notes.push("钩子");
            if(hasProduct) notes.push("产品亮相");
            if(s.shot_function) notes.push(s.shot_function);
            if(s.product&&s.product.length) notes.push("产品："+s.product);
            if(s.material&&s.material.length) notes.push("原料："+s.material);
            if(s.replacement_advice) notes.push("复刻："+s.replacement_advice);
            if(notes.length) details.appendChild(Canvas.h("div",{class:"cv-shot-detail-row"},[Canvas.h("b",{},"备注："),notes.join(" · ")]));
            info.appendChild(details);
            card.appendChild(info);
            cardsBox.appendChild(card);
          });
          box.appendChild(cardsBox);
        } else if(!node.collapsed && isLegacy){
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0a04b"},"旧版拆解数据，请点击「执行拆解」重新生成。"));
        }
      }
      else box.appendChild(Canvas.h("div",{class:"cv-meta"}, d.error?("失败："+d.error):"等待连接视频并执行"));
      var acts=Canvas.h("div",{class:"cv-node-actions"});
      if(d.storyboard && d.storyboard.length) acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();Canvas.store.updateNode(node.id,{collapsed:!node.collapsed});}}, node.collapsed?"展开卡片":"折叠卡片"));
      var analyzeBtn=Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();Canvas.actions.runAnalyze(node);}}, d.running?"执行中…":"执行拆解");
      if(Canvas.actions&&Canvas.actions.isGenerationAvailable&&!Canvas.actions.isGenerationAvailable("text_generation")){ analyzeBtn.disabled=true; analyzeBtn.title=Canvas.actions.getGenerationDisabledReason("text_generation")||"生成服务已暂停"; }
      acts.appendChild(analyzeBtn);
      if(d.storyboard && d.storyboard.length && (analysisStatus==="visual_failed"||analysisStatus==="partial")){
        acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",style:"border-color:#f0a04b;color:#f0a04b",onclick:function(ev){ev.stopPropagation();Canvas.actions.retryVisualAnalysis(node);}}, "重新反推画面"));
      }
      box.appendChild(acts);
} else if(node.type==="strategy"){
      const sm = Canvas.STRATEGIES[d.strategy||"replace"]||{name:"分镜替换"};
      box.appendChild(Canvas.h("div",{style:"word-break:break-all;line-height:1.4"}, "策略："+sm.name+" · 模型 "+(d.model||"picospark_video")+" · "+(d.count||1)+"条"));
      if((d.strategy||"replace")==="material"){
        const matInput=Canvas.h("input",{type:"text",placeholder:"目标原料(必填)",value:(d.materialProfile&&d.materialProfile.target_material)||"",style:"width:100%;margin-top:4px;box-sizing:border-box;border:1px solid #31346a;border-radius:6px;padding:4px 6px;font-size:11px;background:#0c0d18;color:#cfd2ee",onclick:ev=>ev.stopPropagation(),onmousedown:ev=>ev.stopPropagation(),onchange:e=>{ const mp=Object.assign({},d.materialProfile||{},{target_material:e.target.value,source_material:(d.materialProfile&&d.materialProfile.source_material)||""}); Canvas.store.updateNode(node.id,{materialProfile:mp}); }});
        box.appendChild(matInput);
        // 展示自动识别的目标产品名和 entity_mode
        if(d.materialProfile && d.materialProfile.replacement_subject_mode) {
          const modeLabel = d.materialProfile.replacement_subject_mode==="product_object" ? "成品物件" : "原料加工";
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#7ec8ff;font-size:10px"}, "模式："+modeLabel));
        }
        if(d.materialProfile && d.materialProfile.target_visual_traits) {
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#a0a3c8;font-size:10px"}, "特征："+escapeHtml(String(d.materialProfile.target_visual_traits).slice(0,40))));
        }
        if(!(d.materialProfile&&d.materialProfile.target_material)) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0c674"},"请填写目标原料或连接产品图自动识别"));
        else if(!(d.plan&&d.plan.plan_id)) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#a0a3c8"},"已连接产品图，点击「生成计划」开始"));
      }
      // rebuild（一键复刻）：只需产品标题
      if((d.strategy||"replace")==="rebuild"){
        var _rbStyle="width:100%;margin-top:4px;box-sizing:border-box;border:1px solid #31346a;border-radius:6px;padding:4px 6px;font-size:11px;background:#0c0d18;color:#cfd2ee";
        var _rbStop=function(ev){ev.stopPropagation();};
        box.appendChild(Canvas.h("input",{type:"text",placeholder:"产品标题（必填）",value:d.productTitle||"",style:_rbStyle,onclick:_rbStop,onmousedown:_rbStop,onchange:e=>{Canvas.store.updateNode(node.id,{productTitle:e.target.value});}}));
        if(!d.productTitle || !d.productTitle.trim()) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0c674"},"请填写产品标题"));
      }
      if(d.planRunning){
        box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#7ee3b8;margin-top:4px"}, "⏳ 正在生成计划…"));
      }
      else if(d.plan && d.plan.plan_id){
        const est=d.plan.execution_estimate||{};
        const warns=d.plan.warnings||[];
        const nc=est.needs_confirmation||0;
        box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#7ee3b8;margin-top:4px"}, "✅ 计划 "+d.plan.plan_id.slice(0,8)));
        if(d.plan.strategy==="rebuild" && d.plan.confirmation_status && d.plan.rebuild_pipeline !== "full_video_v2"){
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:"+(d.plan.confirmation_status==="confirmed"?"#7ee3b8":"#f0c674")}, d.plan.confirmation_status==="confirmed"?"已确认，可生成":"待确认脚本"));
        }
        box.appendChild(Canvas.h("div",{class:"cv-meta"}, "生成 "+(est.generated_clips||0)+" 片 · 复用 "+(est.reused_clips||0)+" 片"+(nc?(" · 待确认 "+nc+" 镜"):"")+" · 产品图 "+(d.plan.product_image_count||0)+" 张"));
        if(warns.length) warns.slice(0,3).forEach(w=>box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0c674"},"⚠ "+w)));
      }
      else box.appendChild(Canvas.h("div",{class:"cv-meta"}, d.error?("失败："+d.error):"等待分镜并生成计划"));
      const acts=Canvas.h("div",{class:"cv-node-actions"});
      var planBtn=Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ev.stopPropagation();Canvas.actions.runPlan(node);}}, d.planRunning?"生成中…":((d.plan&&d.plan.plan_id)?"重新生成计划":"生成计划"));
      if(d.planRunning){ planBtn.disabled=true; }
      if(Canvas.actions&&Canvas.actions.isGenerationAvailable&&!Canvas.actions.isGenerationAvailable("text_generation")){ planBtn.disabled=true; planBtn.title=Canvas.actions.getGenerationDisabledReason("text_generation")||"生成服务已暂停"; }
      acts.appendChild(planBtn);

      box.appendChild(acts);
    } else if(node.type==="confirm"){
      // 修复 Bug C：动态读取上游 plan
      const plan=d.plan||Canvas.actions.getUpstreamPlan(node);
      const hasPlan = !!(plan && plan.plan_id);
      // v 必须在 confirm 节点作用域声明，不能局限在 if(hasPlan) 块内——
      // 后续创建“应用确认”按钮的兄弟 if(hasPlan) 块仍需访问 v.ok。
      // 无 plan 时 v=null，该块根本不会进入，不会误访问。
      const v = hasPlan ? Canvas.actions.validateConfirm(node) : null;
      if(hasPlan){
        const nc=(plan.execution_estimate||{}).needs_confirmation||0;
        const pending=Canvas.actions.getPendingShots(node);
        const cd=Canvas.actions.getConfirmDecisions(node);
        const stateAssets=Canvas.actions.collectStateReferenceAssets(node);
        const hasRaw=!!stateAssets.raw, hasPowder=!!stateAssets.powder, hasLiquid=!!stateAssets.liquid;
        if(nc>0){
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0c674"}, "⚠ "+nc+" 个镜头需人工确认"));
          if(!node.collapsed){
            pending.slice(0,8).forEach(s=>{
              const row=Canvas.h("div",{class:"cv-shot",style:"font-size:10px;line-height:1.45;padding:2px 0"});
              row.appendChild(Canvas.h("span",{},"镜"+s.shot_id));
              row.appendChild(Canvas.h("span",{style:"color:var(--muted)"}, Canvas.actions.shotTimeRange(s)));
              const st=s.source_state||"unknown";
              row.appendChild(Canvas.h("span",{class:"cv-tag "+(st==="unknown"?"confirm":"material")}, st));
              const miss=Canvas.actions.shotMissingStates(s, stateAssets);
              if(miss.length) row.appendChild(Canvas.h("span",{style:"color:#f0c674"},"缺"+miss.join("+")));
              // 当前显式决策（来自 confirmDecisions，不再自动生成）
              const dec=cd[s.shot_id];
              let decTag;
              if(!dec || !dec.action){ decTag=Canvas.h("span",{class:"cv-tag confirm"},"未选"); }
              else if(dec.action==="keep"){ decTag=Canvas.h("span",{class:"cv-tag keep"},"保留原片"); }
              else { const sl=(Canvas.actions.STATE_LABELS&&Canvas.actions.STATE_LABELS[dec.state])||dec.state||"?"; decTag=Canvas.h("span",{class:"cv-tag replace"},"替换·"+sl); }
              row.appendChild(decTag);
              if(s.reason) row.appendChild(Canvas.h("div",{style:"color:var(--muted);font-size:9px"}, "原因："+String(s.reason).slice(0,40)));
              box.appendChild(row);
            });
          }
          // 状态端口连线提示
          const portHint=Canvas.h("div",{class:"cv-hint",style:"margin-top:4px;line-height:1.5"});
          portHint.appendChild(Canvas.h("div",{},"状态参考图："+(hasRaw?"✅raw ":"❌raw ")+(hasPowder?"✅powder ":"❌powder ")+(hasLiquid?"✅liquid ":"❌liquid ")));
          // AI 补齐按钮（真实按钮，非说明文字）
          const aiStatus=Canvas.actions.aiFillStateStatus(node);
          const aiBtn=Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ ev.stopPropagation(); Canvas.actions.aiFillState(node); }}, "🤖 AI补齐状态图");
          if(!aiStatus.canFill){ aiBtn.disabled=true; aiBtn.title=aiStatus.reason; }
          if(Canvas.actions&&Canvas.actions.isGenerationAvailable&&!Canvas.actions.isGenerationAvailable("image_generation")){ aiBtn.disabled=true; aiBtn.title=Canvas.actions.getGenerationDisabledReason("image_generation")||"生成服务已暂停"; }
          portHint.appendChild(aiBtn);
          // 分状态展示 running/succeeded/failed
          const fill=d.aiFillState||{};
          ["powder","liquid"].forEach(st=>{
            const f=fill[st];
            if(!f) return;
            if(f.status==="running") portHint.appendChild(Canvas.h("div",{style:"color:#7ee3b8;font-size:10px"}, st+"：生成中…"));
            else if(f.status==="succeeded") portHint.appendChild(Canvas.h("div",{style:"color:#7ee3b8;font-size:10px"}, st+"：✅ 已补齐"));
            else if(f.status==="failed") portHint.appendChild(Canvas.h("div",{style:"color:#ff6b6b;font-size:10px"}, st+"：❌ "+String(f.error||"失败").slice(0,40)));
          });
          box.appendChild(portHint);
          // 完成度提示
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"font-size:10px"}, "已选择 "+v.complete+"/"+v.total+" 镜"+(v.ok?"":"（未完成不能提交）")));
        } else {
          box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#7ee3b8"}, "✅ 无待确认镜头，可跳过"));
          // 仍有计划要传递
        }
        box.appendChild(Canvas.h("div",{class:"cv-meta"}, "计划 "+plan.plan_id.slice(0,8)));
        if(d.error) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#ff6b6b"}, "错误："+String(d.error).slice(0,60)));
      } else {
        box.appendChild(Canvas.h("div",{class:"cv-meta"}, "等待计划（请连接策略节点）"));
      }
      const acts=Canvas.h("div",{class:"cv-node-actions"});
      if(hasPlan){
        const btn=Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ev.stopPropagation();Canvas.actions.applyConfirm(node);}}, "应用确认");
        if(pendingCount(plan)>0 && !v.ok){ btn.disabled=true; btn.title="请先完成全部镜头的明确选择"; }
        acts.appendChild(btn);
      }
      box.appendChild(acts);
    } else if(node.type==="task"){
      const tplan=d.plan||Canvas.actions.getUpstreamPlan(node);
      box.appendChild(Canvas.h("div",{class:"cv-meta"}, (tplan&&tplan.plan_id)?("计划 "+tplan.plan_id.slice(0,8)+" · "+(d.status||"待执行")):"等待计划"));
      if(d.dryRun) box.appendChild(Canvas.h("div",{class:"cv-meta"}, "干跑检查：生成 "+(d.dryRun.execution_estimate?d.dryRun.execution_estimate.generated_clips:0)+" 片 · 复用 "+(d.dryRun.execution_estimate?d.dryRun.execution_estimate.reused_clips:0)+" 片"));
      const acts=Canvas.h("div",{class:"cv-node-actions"});
      acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ev.stopPropagation();Canvas.actions.runTask(node);}}, "重新生成"));
      box.appendChild(acts);
    } else if(node.type==="result"){
      if(d.real && d.real.video_url){ box.appendChild(Canvas.h("div",{class:"cv-node-thumb has",style:`background-image:url('${d.real.cover||d.real.video_url}')`})); }
      else { box.appendChild(Canvas.h("div",{}, "状态："+(d.status||"待生成")));
        if(!d.real) box.appendChild(Canvas.h("span",{class:"cv-demo-tag"}, "演示 · 未生成真实成片"));
      }
      if(d.shots && d.shots.length){
        const wrap2=Canvas.h("div",{class:"cv-shots"});
        d.shots.slice(0, node.collapsed?0:6).forEach(s=>{ const row=Canvas.h("div",{class:"cv-shot"}); row.appendChild(Canvas.h("span",{},"镜"+s.shot_id)); const op=s.operation||"keep"; row.appendChild(Canvas.h("span",{class:"cv-tag "+(op==="keep"?"keep":op==="replace_material"?"material":op==="replace_hook"?"hook":op==="replace_visual"?"replace":op==="insert_preroll"?"hook":"keep")}, opLabel(op))); if(s.needs_confirmation) row.appendChild(Canvas.h("span",{class:"cv-tag confirm"},"需确认")); if(s.fallback) row.appendChild(Canvas.h("span",{},"↩回退")); wrap2.appendChild(row); });
        if(d.shots.length>6) wrap2.appendChild(Canvas.h("div",{class:"cv-muted"},"…共 "+d.shots.length+" 镜"));
        box.appendChild(wrap2);
      }
      const acts=Canvas.h("div",{class:"cv-node-actions"});
      if(d.real && d.real.video_url) acts.appendChild(Canvas.h("a",{class:"cv-mini-btn",href:d.real.video_url,download:((d.real.title||"成片")+".mp4"),onclick:ev=>ev.stopPropagation()},"下载成片"));
      acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ev.stopPropagation();Canvas.store.updateNode(node.id,{collapsed:!node.collapsed});}}, node.collapsed?"展开分镜":"折叠分镜"));
      box.appendChild(acts);
    } else if(node.type==="shot"){
      var st=d.status||"pending";
      var stMap={"pending":"#f0c674","reuse":"#9ea2c4","generated":"#7ee3b8","failed":"#ff6b6b","执行失败":"#ff6b6b","提交未知":"#f0a04b","blocked":"#f0a04b","obsolete":"#6b6b6b"};
      var stColor=stMap[st]||"#9ea2c4";
      var stText={"pending":"待生成","reuse":"复用原片","generated":"已生成","failed":"失败","执行失败":"失败","提交未知":"提交未知","blocked":"待分析","obsolete":"已废弃"}[st]||st;
      if(/执行中|…/.test(st)){ stColor="#7ee3b8"; }
      box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:"+stColor}, "状态："+stText));
      var proc=d.processing||"reuse_original";
      var procText=proc==="generate_replace"?"替换产品/原料":(proc==="needs_analysis"?"待分析":"复用原片");
      box.appendChild(Canvas.h("div",{class:"cv-meta"}, "处理："+procText));
      if(d.actual_provider) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#9ec5ff"}, "Provider："+d.actual_provider+(d.actual_model?(" · "+d.actual_model):"")));
      if(d.task_id) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"font-family:monospace;font-size:10px;cursor:pointer",title:"点击复制 taskId",onclick:function(ev){ev.stopPropagation();try{navigator.clipboard&&navigator.clipboard.writeText(d.task_id);Canvas.toast("taskId 已复制","ok",1500);}catch(_){}}}, "taskId："+String(d.task_id).slice(0,18)+(String(d.task_id).length>18?"…":"")));
      if(d.timeRange) box.appendChild(Canvas.h("div",{class:"cv-meta"}, "时间："+d.timeRange));
      if(d.thumbnail_url) box.appendChild(Canvas.h("div",{class:"cv-node-thumb has",style:"background-image:url('"+d.thumbnail_url+"')"}));
      if(d.visual_summary) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"line-height:1.4;word-break:break-word"}, "原画面："+d.visual_summary));
      if(d.target_material) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#9ec5ff"}, "目标："+d.target_material+(d.target_state_label?"("+d.target_state_label+")":"")));
      if(d.confirmHint) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0a04b"}, d.confirmHint));
      if(d.reason&&!d.error) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#9ea2c4;font-size:11px"}, String(d.reason).slice(0,60)));
      if(d.error) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#ff6b6b"}, "错误："+String(d.error).slice(0,80)));
      if(d.result_url) box.appendChild(Canvas.h("div",{class:"cv-node-thumb has",style:"background-image:url('"+d.result_url+"')"}));
      var acts=Canvas.h("div",{class:"cv-node-actions"});
      if(st==="pending"||st==="failed"||st==="执行失败") acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ev.stopPropagation();Canvas.actions.runShotAuto(node);}}, "执行生成"));
      if((st==="提交未知"||/执行中|…/.test(st))&&d.job_id&&Canvas.actions.continueQueryShot) acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ev.stopPropagation();Canvas.actions.continueQueryShot(node);}}, "继续查询"));
      box.appendChild(acts);
} else if(node.type==="compose"){
      box.appendChild(Canvas.h("div",{class:"cv-meta"}, "状态："+(d.status||"待合成")+(d.version?(" · v"+d.version):"")));
      if(d.error) box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#ff6b6b"}, "❌ "+String(d.error).slice(0,60)));
      else box.appendChild(Canvas.h("div",{class:"cv-meta",style:"color:#f0c674"}, "前置条件：所有 generate_replace 镜头需有受控资产"));
      if(d.entryId) box.appendChild(Canvas.h("div",{class:"cv-meta"}, "视频库条目："+String(d.entryId).slice(0,8)));
      const acts=Canvas.h("div",{class:"cv-node-actions"});
      acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ev.stopPropagation();Canvas.actions.runComposeAuto(node);}}, "执行合成"));
      box.appendChild(acts);
    } else if(node.type==="editing_workbench"){
      // 剪辑工作台：画布内直接显示完整内容（不再折叠为摘要）
      // cv-wb-inline 类已在 renderNode 的最外层 wrap 上设置，这里不加
      // 顶部工具栏
      var wbToolbar=Canvas.h("div",{class:"cv-wb-inline-toolbar"});
      var genShots=d.generationShots||[];
      var genCount=genShots.filter(function(gs){return gs.processing==="generate_replace";}).length;
      var readyCount=genShots.filter(function(gs){return gs.result_ref;}).length;
      var renderSt=d.renderStatus||"idle";
      wbToolbar.appendChild(Canvas.h("strong",{},"剪辑工作台"));
      wbToolbar.appendChild(Canvas.h("span",{class:"cv-wb-inline-info"}, "分镜 "+genShots.length+" · 生成镜头 "+genCount+" · 就绪 "+readyCount+" · 渲染："+renderSt));
      // 顶部操作按钮
      var wbBtns=Canvas.h("div",{class:"cv-wb-inline-btns"});
      var isFullVidRebuild = false; // rebuild no longer uses full_video_v2
      if(!isFullVidRebuild && !(d.is_rebuild)){
        wbBtns.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();Canvas.actions.confirmAllAnchors(node);}},"确认全部待确认图片"));
      }
      var batchBtn=Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();
        if(isFullVidRebuild && Canvas.actions.generateRebuildFullVideo){
          Canvas.actions.generateRebuildFullVideo(node);
        } else {
          Canvas.actions.batchGenerateWorkbench(node);
        }
      }}, isFullVidRebuild ? "生成完整视频" : "批量生成视频");
      var renderBtn=Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();Canvas.actions.runWorkbenchRender(node);}},"合成并导出");
      var fullBtn=Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();Canvas.actions.openWorkbenchEditor(node);}},"全屏");
      if(renderSt==="running"){ batchBtn.disabled=true; renderBtn.disabled=true; }
      var wbGenDisabled=Canvas.actions&&Canvas.actions.isGenerationAvailable&&!Canvas.actions.isGenerationAvailable("video_generation");
      if(wbGenDisabled){ batchBtn.disabled=true; }
      wbBtns.appendChild(batchBtn);
      wbBtns.appendChild(renderBtn);
      wbBtns.appendChild(fullBtn);
      wbToolbar.appendChild(wbBtns);
      box.appendChild(wbToolbar);
      // 内联渲染完整工作台内容（复用 renderEditor，显式传入 node）
      var inlineBody=Canvas.h("div",{class:"cv-wb-inline-body"});
      box.appendChild(inlineBody);
      Canvas.workbench.renderEditorInto(inlineBody, node);
    }
    // 通用删除/复制
    const util = Canvas.h("div",{class:"cv-node-actions"});
    util.appendChild(Canvas.h("button",{class:"cv-mini-btn danger",onclick:ev=>{ev.stopPropagation();Canvas.store.removeNodes([node.id]);}}, "删除"));
    util.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:ev=>{ev.stopPropagation();Canvas.store.duplicateNodes(new Set([node.id]));}}, "复制"));
    box.appendChild(util);
    return box;
  }
  function opLabel(op){ return {keep:"保留",replace_visual:"替换视觉",replace_material:"替换原料",replace_avatar:"替换人物",replace_hook:"替换钩子",insert_preroll:"新增前贴",remix_visual:"重做混剪",generate_visual:"重新创作（一键复刻）"}[op]||op; }
  function pendingCount(plan){ return (plan&&plan.variants||[]).flatMap(v=>(v.timeline||[])).filter(s=>s.needs_confirmation).length; }

  function renderMinimap(){
    const mm = Canvas.dom.minimap; if(!mm) return;
    Array.from(mm.querySelectorAll(".cv-minimap-node")).forEach(n=>n.remove());
    const rect = mm.getBoundingClientRect();
    const s = Canvas.store.state;
    let minx=0,miny=0,maxx=2000,maxy=1400;
    if(s.nodes.length){
      minx=1e9,miny=1e9,maxx=-1e9,maxy=-1e9;
      s.nodes.forEach(n=>{ minx=Math.min(minx,n.x);miny=Math.min(miny,n.y);maxx=Math.max(maxx,n.x+200);maxy=Math.max(maxy,n.y+120); });
    }
    const w=Math.max(1,maxx-minx), h=Math.max(1,maxy-miny);
    const sx=(rect.width-6)/w, sy=(rect.height-6)/h, sc=Math.min(sx,sy);
    s.nodes.forEach(n=>{ const dot=Canvas.h("div",{class:"cv-minimap-node",style:`left:${2+(n.x-minx)*sc}px;top:${2+(n.y-miny)*sc}px;background:${(Canvas.NODE_TYPES[n.type]||{}).color||"#4b4e8a"}`}); mm.appendChild(dot); });
    // 视口框
    const vr=Canvas.dom.root.getBoundingClientRect();
    const z=s.viewport.zoom;
    const vw=vr.width/z, vh=vr.height/z; const vrx=-s.viewport.x/z, vry=-s.viewport.y/z;
    const r=mm.querySelector(".cv-minimap-rect");
    if(r){ r.style.left=Math.max(2,2+(vrx-minx)*sc)+"px"; r.style.top=Math.max(2,2+(vry-miny)*sc)+"px"; r.style.width=Math.max(4,vw*sc)+"px"; r.style.height=Math.max(4,vh*sc)+"px"; }
  }

  function render(){
    const s = Canvas.store.state;
    renderStatusLabel();
    renderNodes();
    applyViewport();
    // 保存状态点
    const dot = Canvas.dom.root.querySelector(".cv-save-dot");
    const lbl = Canvas.dom.root.querySelector(".cv-save-label");
    if(dot&&lbl){ dot.classList.remove("saved","saving"); let t="已保存"; if(s.saveStatus==="saving"){dot.classList.add("saving");t="保存中…";} else if(s.saveStatus==="error"){t="保存失败";} else if(s.saveStatus==="dirty"){t="未保存";} else {dot.classList.add("saved");t="已保存";} lbl.textContent=t; }
    Canvas.panel&&Canvas.panel.render();
  }

  function fitToNode(nodeId){
    var s=Canvas.store.state;
    var node=s.nodes.find(function(n){return n.id===nodeId;});
    if(!node) return;
    var el=elMap.get(nodeId);
    var nw=el?el.offsetWidth:400;
    var nh=el?el.offsetHeight:200;
    var nx=node.x||0;
    var ny=node.y||0;
    var vr=Canvas.dom.root.getBoundingClientRect();
    var padding=40;
    var availW=vr.width-padding*2;
    var availH=vr.height-padding*2;
    var z=Math.min(availW/nw, availH/nh, 1);
    z=Math.max(0.05, z);
    Canvas.store.state.viewport.zoom=z;
    Canvas.store.state.viewport.x=vr.width/2 - (nx+nw/2)*z;
    Canvas.store.state.viewport.y=vr.height/2 - (ny+nh/2)*z;
    applyViewport();
    invalidateNodeCache();
    renderNodes();
    renderEdges();
    applyViewport();
  }

  return { build, render, screenToWorld, worldToScreen, portAnchor, renderEdges, applyViewport, invalidateNodeCache, fitToNode };
})();

/* 剪辑工作台全屏编辑器（新流程：上半部分分镜生成，下半部分音轨/字幕/参数/批量执行） */
Canvas.workbench = (function(){
  var overlay=null;
  var currentNode=null;

  function open(node){
    if(overlay) close();
    currentNode=node;
    var d=node.data||{};
    var edl=d.edl||Canvas.actions.createDefaultEdl();
    overlay=Canvas.h("div",{class:"cv-wb-overlay"});
    var frame=Canvas.h("div",{class:"cv-wb-frame"});
    var head=Canvas.h("div",{class:"cv-wb-head"});
    head.appendChild(Canvas.h("h3",{},"✂️ 剪辑工作台"));
    var headInfo=Canvas.h("div",{class:"cv-wb-head-info"});
    var genShots=d.generationShots||[];
    headInfo.appendChild(Canvas.h("span",{}, "分镜 "+genShots.length+" · 字幕 "+(edl.subtitles||[]).length));
    head.appendChild(headInfo);
    var headBtns=Canvas.h("div",{class:"cv-wb-head-btns"});
    var closeBtn=Canvas.h("button",{class:"cv-tb-btn"},"✕ 关闭");
    headBtns.appendChild(closeBtn);
    head.appendChild(headBtns);
    frame.appendChild(head);
    var body=Canvas.h("div",{class:"cv-wb-body"});
    frame.appendChild(body);
    overlay.appendChild(frame);
    document.body.appendChild(overlay);
    renderEditor(body, node);
    overlay.addEventListener("mousedown",function(e){ if(e.target===overlay) close(); });
    closeBtn.addEventListener("click",function(){ close(); });
  }

  function close(){
    if(overlay){ overlay.remove(); overlay=null; }
    currentNode=null;
  }

  function getEdl(){ return currentNode?(currentNode.data||{}).edl||{}:{}; }
  function getGenShots(){ return currentNode?(currentNode.data||{}).generationShots||[]:[]; }
  function getCurrentNode(){ return currentNode; }
  function setCurrentNode(n){ currentNode=n; }
  function renderEditorInto(body, wbNode){ renderEditor(body, wbNode); }

  function renderEditor(body, contextNode){
    var wbNode = contextNode || currentNode;
    if(!wbNode) return;
    body.innerHTML="";
    var d=wbNode.data||{};
    var genShots=d.generationShots||[];

    // === rebuild（一键复刻）：脚本标题 ===
    if(d.is_rebuild){
      var scriptSection=Canvas.h("div",{class:"cv-wb-section cv-wb-script-section"});
      var scriptHead=Canvas.h("div",{class:"cv-wb-section-head"});
      scriptHead.appendChild(Canvas.h("strong",{},"脚本"));
      var rs=d.rewritten_script||{};
      if(rs.title){ scriptHead.appendChild(Canvas.h("span",{style:"font-size:11px;color:var(--muted);margin-left:8px"},rs.title)); }
      scriptSection.appendChild(scriptHead);
      body.appendChild(scriptSection);
    }

    // === 上半部分：每段分镜生成 ===
    var upperSection=Canvas.h("div",{class:"cv-wb-section"});
    var upperHead=Canvas.h("div",{class:"cv-wb-section-head"});
    upperHead.appendChild(Canvas.h("strong",{},"分镜生成"));
    var genCount=genShots.filter(function(gs){return gs.processing==="generate_replace";}).length;
    var readyCount=genShots.filter(function(gs){return gs.result_ref;}).length;
    upperHead.appendChild(Canvas.h("span",{style:"font-size:11px;color:var(--muted)"}, "生成镜头 "+genCount+" · 就绪 "+readyCount));
    upperSection.appendChild(upperHead);

    // 实时输入阻塞：从当前画布连线重新计算，展示具体中文原因；无阻塞时不占位。
    var wbBlockers=(Canvas.actions&&Canvas.actions.getWorkbenchInputBlockers)?Canvas.actions.getWorkbenchInputBlockers(wbNode):[];
    if(wbBlockers.length){
      var blockerBox=Canvas.h("div",{class:"cv-wb-blockers"});
      wbBlockers.forEach(function(b){
        blockerBox.appendChild(Canvas.h("div",{class:"cv-wb-blocker-item"}, b.message||""));
      });
      upperSection.appendChild(blockerBox);
    }

    // 上游生成服务暂停提示
    var genDisabled = Canvas.actions && Canvas.actions.isAnyGenerationDisabled && Canvas.actions.isAnyGenerationDisabled();
    if(genDisabled){
      var reason = Canvas.actions.getGenerationDisabledReason("video_generation") || "上游服务额度不足，生成服务暂时不可用";
      var dgBox=Canvas.h("div",{class:"cv-wb-blockers"});
      dgBox.appendChild(Canvas.h("div",{class:"cv-wb-blocker-item"}, "⚠️ 生成服务已暂停："+reason+"。待生成镜头将等待服务恢复。"));
      upperSection.appendChild(dgBox);
    }

    if(!genShots.length){
      upperSection.appendChild(Canvas.h("div",{class:"cv-wb-empty"}, "尚无分镜数据，请从裂变策略拖线到本工作台同步计划"));
    } else {
      var shotList=Canvas.h("div",{class:"cv-wb-gen-list"});
      genShots.forEach(function(gs,i){ shotList.appendChild(renderGenShotCard(gs,i,wbNode)); });
      upperSection.appendChild(shotList);
    }
    body.appendChild(upperSection);

    // === 下半部分：音轨/字幕/统一参数/批量执行 ===
    var lowerSection=Canvas.h("div",{class:"cv-wb-section"});
    lowerSection.appendChild(Canvas.h("div",{class:"cv-wb-section-head"},[Canvas.h("strong",{},"音轨 / 字幕 / 参数 / 批量执行")]));

    // 音频模式
    var audioRow=Canvas.h("div",{class:"cv-wb-param-row"});
    audioRow.appendChild(Canvas.h("label",{class:"cv-wb-param-label"},"音频"));
    var audioMode=d.audioMode||"reuse_original";
    // 旧值 resynthesize 迁移到 regenerate
    if(audioMode==="resynthesize") audioMode="regenerate";
    // rebuild 默认 mute
    if(d.is_rebuild && (!d.audioMode)) audioMode="mute";
    var audioSel=Canvas.h("select",{onchange:function(e){ Canvas.store.updateNode(wbNode.id,{audioMode:e.target.value}); rerender(); }});
    [["reuse_original","复用原声（默认）"],["mute","静音（无音轨）"],["regenerate","重新配音（尚未配置）"]].forEach(function(o){
      var op=Canvas.h("option",{value:o[0]},o[1]);
      if(audioMode===o[0]) op.selected=true;
      if(o[0]==="regenerate") op.disabled=true; // 无真实 TTS Provider
      audioSel.appendChild(op);
    });
    audioRow.appendChild(audioSel);
    if(d.is_rebuild || (d.audio_policy && d.audio_policy.dubbing === "unavailable")){
      if(audioMode === "reuse_original"){
        audioRow.appendChild(Canvas.h("span",{class:"cv-wb-warn-text"},"原声内容可能与新脚本不一致（旧产品口播），请谨慎使用。"));
      } else if(audioMode === "mute"){
        audioRow.appendChild(Canvas.h("span",{class:"cv-wb-hint-text"},"已静音（无真实配音服务）"));
      } else {
        audioRow.appendChild(Canvas.h("span",{class:"cv-wb-warn-text"},"重新配音尚未配置，无法使用。"));
      }
    } else {
      audioRow.appendChild(Canvas.h("span",{class:"cv-wb-hint-text"},"最终 EDL 使用原视频受控 token 作为音轨源"));
    }
    lowerSection.appendChild(audioRow);

    // 字幕模式
    var subRow=Canvas.h("div",{class:"cv-wb-param-row"});
    subRow.appendChild(Canvas.h("label",{class:"cv-wb-param-label"},"字幕"));
    var subMode=d.subtitleMode||"preserve_original";
    var subSel=Canvas.h("select",{onchange:function(e){ Canvas.store.updateNode(wbNode.id,{subtitleMode:e.target.value}); Canvas.actions._syncWorkbenchEdl(wbNode); rerender(); }});
    var subOptions=[["preserve_original","保留原片字幕（默认）"],["overlay_transcript","叠加拆解转录字幕"],["regenerate","从新脚本生成字幕"],["none","不新增字幕"]];
    if(d.is_rebuild){ subOptions=[["regenerate","从新脚本生成字幕（默认）"],["reuse_original","保留原片字幕"],["none","不新增字幕"]]; }
    subOptions.forEach(function(o){
      var op=Canvas.h("option",{value:o[0]},o[1]);
      if(subMode===o[0]) op.selected=true;
      subSel.appendChild(op);
    });
    subRow.appendChild(subSel);
    if(subMode==="overlay_transcript"){
      var inputs=Canvas.actions.collectWorkbenchInputs(wbNode);
      var sbCount=(inputs.storyboard||[]).filter(function(sb){return sb.transcript;}).length;
      subRow.appendChild(Canvas.h("span",{class:"cv-wb-hint-text"},"将从拆解转录生成 "+sbCount+" 条字幕（可编辑）"));
    } else if(subMode==="regenerate"){
      subRow.appendChild(Canvas.h("span",{class:"cv-wb-hint-text"},"将从重写脚本的口播段落生成字幕，与镜头时间段对齐"));
    } else if(subMode==="preserve_original"){
      subRow.appendChild(Canvas.h("span",{class:"cv-wb-hint-text"},"原片已烧录字幕时默认选择，避免重复字幕"));
    }
    lowerSection.appendChild(subRow);

    // 统一参数
    var gs2=d.generationSettings||{};
    var paramRow=Canvas.h("div",{class:"cv-wb-param-row"});
    paramRow.appendChild(Canvas.h("label",{class:"cv-wb-param-label"},"参数"));
    paramRow.appendChild(Canvas.h("span",{class:"cv-wb-param-val"},"PicoSpark Video"));
    paramRow.appendChild(Canvas.h("span",{class:"cv-wb-param-sep"},"|"));
    paramRow.appendChild(Canvas.h("span",{class:"cv-wb-param-val"},"9:16 竖屏"));
    paramRow.appendChild(Canvas.h("span",{class:"cv-wb-param-sep"},"|"));
    var failSel=Canvas.h("select",{style:"font-size:11px",onchange:function(e){ var ngs=Object.assign({},wbNode.data.generationSettings||{},{failure_strategy:e.target.value}); Canvas.store.updateNode(wbNode.id,{generationSettings:ngs}); }});
    [["stop_on_error","遇错停止"],["continue_on_error","继续其他镜头"]].forEach(function(o){
      var op=Canvas.h("option",{value:o[0]},o[1]);
      if((gs2.failure_strategy||"stop_on_error")===o[0]) op.selected=true;
      failSel.appendChild(op);
    });
    paramRow.appendChild(failSel);
    lowerSection.appendChild(paramRow);

    // 字幕列表（overlay_transcript 时可编辑）
    if(subMode==="overlay_transcript"){
      var edl=d.edl||{};
      var subs=edl.subtitles||[];
      if(subs.length){
        var subList=Canvas.h("div",{class:"cv-wb-sub-list"});
        subs.forEach(function(sub,si){
          subList.appendChild(Canvas.h("div",{class:"cv-wb-sub-row"},[
            Canvas.h("input",{type:"number",step:"0.01",value:(sub.start||0).toFixed(2),style:"width:55px",onchange:function(e){ sub.start=parseFloat(e.target.value)||0; Canvas.actions._syncWorkbenchEdl(wbNode); }}),
            Canvas.h("span",{},"–"),
            Canvas.h("input",{type:"number",step:"0.01",value:(sub.end||0).toFixed(2),style:"width:55px",onchange:function(e){ sub.end=parseFloat(e.target.value)||0; Canvas.actions._syncWorkbenchEdl(wbNode); }}),
            Canvas.h("input",{type:"text",value:sub.text||"",style:"flex:1;min-width:120px",onchange:function(e){ sub.text=e.target.value; Canvas.actions._syncWorkbenchEdl(wbNode); }}),
          ]));
        });
        lowerSection.appendChild(subList);
      }
    }

    // 成片预览
    var preview=Canvas.h("div",{class:"cv-wb-preview"});
    if(d.masterUrl){
      preview.appendChild(Canvas.h("video",{src:d.masterUrl,controls:true,preload:"metadata",style:"width:100%;max-height:240px;border-radius:8px;background:#000"}));
    } else if(d.renderStatus==="running"){
      preview.appendChild(Canvas.h("div",{class:"cv-wb-preview-empty"},"渲染中…"));
    } else {
      preview.appendChild(Canvas.h("div",{class:"cv-wb-preview-empty"},"成片预览 — 渲染后显示"));
    }
    lowerSection.appendChild(preview);

    // 渲染状态
    var renderSt=d.renderStatus||"idle";
    var stColor=renderSt==="ok"?"#7ee3b8":(renderSt==="running"?"#7ee3b8":(renderSt==="failed"?"#ff6b6b":"#a0a3c8"));
    var stText={idle:"待渲染",running:"渲染中…",ok:"✅ 渲染成功",failed:"❌ 渲染失败"}[renderSt]||renderSt;
    lowerSection.appendChild(Canvas.h("div",{class:"cv-wb-meta",style:"color:"+stColor},"渲染："+stText+(d.renderError?(" · "+String(d.renderError).slice(0,60)):"")));

    // 按钮区
    var btnRow=Canvas.h("div",{class:"cv-wb-btn-row"});
    var batchLabel=(d.rebuild_pipeline==="full_video_v2")
      ? ((d.full_video_status||"pending")==="completed"?"使用回拆分镜本地合成":"生成整片（1个任务）")
      : "批量生成并合成";
    var batchBtn=Canvas.h("button",{class:"cv-tb-btn auto",onclick:function(){ Canvas.actions.batchGenerateWorkbench(wbNode); }},batchLabel);
    var renderBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:function(){ Canvas.actions.runWorkbenchRender(wbNode); }},"仅渲染导出");
    if(renderSt==="running"){ batchBtn.disabled=true; renderBtn.disabled=true; }
    var wbGenDisabled = Canvas.actions && Canvas.actions.isGenerationAvailable && !Canvas.actions.isGenerationAvailable("video_generation");
    if(wbGenDisabled){ batchBtn.disabled=true; batchBtn.title=Canvas.actions.getGenerationDisabledReason("video_generation")||"生成服务已暂停"; }
    btnRow.appendChild(batchBtn);
    btnRow.appendChild(renderBtn);
    lowerSection.appendChild(btnRow);

    body.appendChild(lowerSection);
  }

  // 渲染单个分镜生成卡片：原参考图 | 锚点图 | 分镜视频
  function renderGenShotCard(gs,i,wbNode){
    // 向后兼容：补全新字段
    gs = _ensureShotFields(gs);
    var isFullVideoFlow=!!(wbNode.data&&wbNode.data.is_rebuild&&wbNode.data.rebuild_pipeline==="full_video_v2");
    var card=Canvas.h("div",{class:"cv-wb-gen-card"});
    // 头部
    var head=Canvas.h("div",{class:"cv-wb-gen-head"});
    head.appendChild(Canvas.h("span",{class:"cv-wb-gen-id"},"#"+gs.shot_id));
    head.appendChild(Canvas.h("span",{class:"cv-wb-gen-time"},gs.time_range||((gs.start_time||0).toFixed(2)+"s–"+(gs.end_time||0).toFixed(2)+"s")));
    var procText={generate_replace:"生成替换",reuse_original:"复用原片",needs_analysis:"待分析",needs_confirmation:"待确认"}[gs.processing]||gs.processing;
    var procColor=gs.processing==="generate_replace"?"#9ec5ff":(gs.processing==="reuse_original"?"#9ea2c4":"#f0a04b");
    head.appendChild(Canvas.h("span",{class:"cv-wb-gen-proc",style:"color:"+procColor},procText));
    card.appendChild(head);

    // rebuild 策略：两栏（分镜提示词 | 分镜视频）
    if(wbNode.data && wbNode.data.is_rebuild){
      var cols=Canvas.h("div",{class:"cv-wb-gen-3col",style:"grid-template-columns:1fr 1fr"});

      // === 第1栏：分镜提示词 ===
      var col1=Canvas.h("div",{class:"cv-wb-gen-col"});
      col1.appendChild(Canvas.h("div",{class:"cv-wb-gen-col-label"},"分镜提示词"));
      var promptBox=Canvas.h("div",{class:"cv-wb-gen-imgbox",style:"height:auto;min-height:120px;overflow-y:auto;cursor:pointer"});
      var vp=gs.video_prompt||gs.prompt||"";
      if(vp){
        promptBox.appendChild(Canvas.h("div",{style:"font-size:10px;line-height:1.5;color:#cfd2ee;padding:6px;white-space:pre-wrap;word-break:break-all"},vp));
        promptBox.onclick=function(ev){ ev.stopPropagation(); _openPromptOverlay("video",wbNode,gs,ev); };
      } else {
        promptBox.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgbox-empty"},"暂无提示词"));
        promptBox.style.cursor="default";
      }
      col1.appendChild(promptBox);
      cols.appendChild(col1);

      // === 第2栏：分镜视频 ===
      var col3=Canvas.h("div",{class:"cv-wb-gen-col"});
      col3.appendChild(Canvas.h("div",{class:"cv-wb-gen-col-label"},"分镜视频"));
      var box3=Canvas.h("div",{class:"cv-wb-gen-imgbox cv-wb-gen-video-box"});
      var vidUrl=gs.active_video_url||gs.result_url||"";
      var isGen=/执行中|生成中|generating|queued|running|轮询|提交|submitting|polling/.test(gs.status||"");
      if(vidUrl){
        var vid=Canvas.h("video",{src:vidUrl,preload:"metadata",style:"width:100%;height:100%;object-fit:contain;border-radius:5px;background:#000"});
        box3.appendChild(vid);
        var playBtn=Canvas.h("div",{class:"cv-wb-gen-play-btn"},"▶");
        box3.appendChild(playBtn);
        playBtn.onclick=function(ev){ ev.stopPropagation(); if(vid.paused){vid.play();vid.setAttribute("controls","");playBtn.style.display="none";} else {vid.pause();playBtn.style.display="flex";} };
        box3.onclick=function(ev){ ev.stopPropagation(); if(ev.target===playBtn) return; _openPromptOverlay("video",wbNode,gs,ev); };
        box3.style.cursor="pointer";
      } else if(isGen){
        var sp=Canvas.h("div",{style:"display:flex;flex-direction:column;align-items:center;justify-content:center;height:100%;gap:8px"});
        sp.appendChild(Canvas.h("div",{style:"width:24px;height:24px;border:3px solid #31346a;border-top-color:#7ee3b8;border-radius:50%;animation:cv-spin 1s linear infinite"}));
        sp.appendChild(Canvas.h("div",{style:"font-size:10px;color:#7ee3b8;text-align:center;padding:0 4px"},gs.status||"生成中…"));
        box3.appendChild(sp);
        box3.style.cursor="default";
      } else {
        var vph="尚未生成视频";
        if(gs.video_status==="failed"||/failed|失败/.test(gs.status||"")) vph="生成失败";
        box3.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgbox-empty"},vph));
        box3.style.cursor="default";
      }
      col3.appendChild(box3);
      var vStatusText=isGen?"生成中…":({missing:"未生成",pending:"待生成",generating:"生成中",completed:"已生成",failed:"失败"}[gs.video_status]||"未生成");
      var sClass=isGen?"generating":(gs.video_status||"missing");
      col3.appendChild(Canvas.h("div",{class:"cv-wb-gen-videostatus "+sClass},vStatusText));
      if(gs.task_id){
        col3.appendChild(Canvas.h("div",{class:"cv-wb-gen-vidinfo",style:"font-family:monospace"},"taskId:"+String(gs.task_id).slice(0,12)));
      }
      cols.appendChild(col3);

      card.appendChild(cols);
    } else {
    // 原三栏布局（非 rebuild 策略）
    var cols=Canvas.h("div",{class:"cv-wb-gen-3col",style:isFullVideoFlow?"grid-template-columns:1fr 1fr":""});

    // === 第1栏：原参考图（只读） ===
    var col1=Canvas.h("div",{class:"cv-wb-gen-col"});
    col1.appendChild(Canvas.h("div",{class:"cv-wb-gen-col-label"},isFullVideoFlow?"回拆画面信息":"原参考图"));
    var box1=Canvas.h("div",{class:"cv-wb-gen-imgbox"});
    if(gs.source_frame_url){
      var img1=Canvas.h("img",{src:gs.source_frame_url,alt:"原参考图",loading:"lazy"});
      img1.onerror=function(){ box1.innerHTML=""; box1.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgbox-error"},"图片加载失败")); };
      box1.appendChild(img1);
      box1.style.cursor="zoom-in";
      box1.onclick=function(ev){ ev.stopPropagation(); _previewImage(gs.source_frame_url); };
    } else if(gs.thumbnail_url){
      var img1b=Canvas.h("img",{src:gs.thumbnail_url,alt:"原参考图",loading:"lazy"});
      img1b.onerror=function(){ box1.innerHTML=""; box1.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgbox-error"},"图片加载失败")); };
      box1.appendChild(img1b);
      box1.style.cursor="zoom-in";
      box1.onclick=function(ev){ ev.stopPropagation(); _previewImage(gs.thumbnail_url); };
    } else {
      box1.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgbox-empty"},isFullVideoFlow?(gs.shot_description||gs.new_scene_description||"整片完成后显示实际回拆画面"):"无参考图"));
      box1.style.cursor="default";
    }
    col1.appendChild(box1);
    col1.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgstatus"},isFullVideoFlow?(gs.full_video_split?"实际成片回拆":"计划分镜"):(gs.source_frame_url?"原片帧":"无")));
    cols.appendChild(col1);

    // === 第2栏：锚点图（可修改） ===
    // 整片一键复刻不存在图片/锚点图生成环节，该栏完全不渲染。
    if(!isFullVideoFlow){
    var col2=Canvas.h("div",{class:"cv-wb-gen-col"});
    col2.appendChild(Canvas.h("div",{class:"cv-wb-gen-col-label"},"锚点图"));
    var box2=Canvas.h("div",{class:"cv-wb-gen-imgbox"});
    var anchorUrl=gs.active_anchor_url||"";
    var anchorVer=_activeAnchorVersion(gs);
    if(anchorUrl){
      var img2=Canvas.h("img",{src:anchorUrl,alt:"锚点图",loading:"lazy"});
      img2.onerror=function(){ box2.innerHTML=""; box2.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgbox-error"},"图片加载失败")); };
      box2.appendChild(img2);
      if(anchorVer){
        box2.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgversion"},"v"+anchorVer.version));
      }
      box2.style.cursor="pointer";
      box2.onclick=function(ev){ ev.stopPropagation(); _openPromptOverlay("image",wbNode,gs,ev); };
    } else {
      box2.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgbox-empty"},"尚未生成替换图"));
      box2.style.cursor="default";
    }
    var aBtns=Canvas.h("div",{class:"cv-wb-gen-imgbtns"});
    if(gs.processing==="generate_replace"||gs.processing==="needs_confirmation"){
      var wbData = wbNode.data || {};
      if(wbData.is_rebuild){
        var productInputs = [];
        if(Canvas.actions && Canvas.actions.collectWorkbenchInputs){
          var wbInputs = Canvas.actions.collectWorkbenchInputs(wbNode);
          productInputs = (wbInputs.images || []).map(function(node){
            var nd = node.data || {};
            var token = "";
            if(Canvas.actions && Canvas.actions._safeAssetToken){
              token = Canvas.actions._safeAssetToken(nd);
            } else {
              for(var k in nd){
                if(typeof nd[k]==="string" && /^\/asset:[0-9a-f]{32}$/.test(nd[k])){ token = nd[k]; break; }
              }
            }
            if(!token) return null;
            return { asset_token: token, name: nd.name || nd.title || "", preview_url: nd.url || nd.previewUrl || "" };
          }).filter(function(img){ return img; });
        }
        if(productInputs.length > 1){
          var prodSel = Canvas.h("select",{class:"cv-mini-btn",style:"font-size:10px;margin-bottom:4px",
            onchange:function(e){
              e.stopPropagation();
              var newShots = (wbNode.data.generationShots||[]).map(function(s){
                if(s.shot_id === gs.shot_id){
                  var ns = Object.assign({}, s);
                  ns.selected_product_asset_id = e.target.value;
                  ns.anchor_confirmed = false;
                  ns.anchor_status = "missing";
                  ns.active_anchor_asset_id = "";
                  ns.active_anchor_url = "";
                  ns.confirmed_anchor_asset_id = "";
                  ns.confirmed_anchor_url = "";
                  ns.anchor_versions = [];
                  ns.result_ref = "";
                  ns.result_url = "";
                  ns.video_versions = [];
                  ns.job_id = "";
                  ns.task_id = "";
                  ns.error = null;
                  return ns;
                }
                return s;
              });
              Canvas.store.updateNode(wbNode.id, {generationShots:newShots, confirmation_status:"pending"});
              _rerenderWorkbench();
            }
          });
          productInputs.forEach(function(img, idx){
            var opt = Canvas.h("option", {value: img.asset_token},
              "产品图" + (idx+1) + (img.name ? ":" + img.name.slice(0,15) : ""));
            if(gs.selected_product_asset_id === img.asset_token){
              opt.selected = true;
            }
            prodSel.appendChild(opt);
          });
          aBtns.appendChild(prodSel);
        } else if(productInputs.length === 1 && !gs.selected_product_asset_id){
          gs.selected_product_asset_id = productInputs[0].asset_token;
        }
      }
      if(!gs.active_anchor_asset_id && !(wbNode.data&&wbNode.data.is_rebuild)){
        var genAnchorBtn=Canvas.h("button",{class:"cv-mini-btn",style:"border-color:#9ec5ff;color:#9ec5ff",onclick:function(ev){ev.stopPropagation();_generateAnchor(wbNode,gs.shot_id);}},"生成替换图");
        if(Canvas.actions&&Canvas.actions.isGenerationAvailable&&!Canvas.actions.isGenerationAvailable("image_generation")){genAnchorBtn.disabled=true;genAnchorBtn.title="生成服务已暂停";}
        aBtns.appendChild(genAnchorBtn);
      }
      aBtns.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();_uploadAnchorImage(wbNode,gs.shot_id);}},"上传替换图"));
      if(gs.active_anchor_asset_id && gs.anchor_status!=="confirmed"){
        aBtns.appendChild(Canvas.h("button",{class:"cv-mini-btn",style:"border-color:#7ee3b8;color:#7ee3b8",onclick:function(ev){ev.stopPropagation();_confirmAnchor(wbNode,gs.shot_id);}},"确认此图"));
        aBtns.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();_generateAnchor(wbNode,gs.shot_id);}},"重新生成"));
      }
      if(gs.active_anchor_asset_id){
        aBtns.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();_openImageEditor(wbNode,gs.shot_id);}},"编辑提示词"));
      }
      if(gs.anchor_versions && gs.anchor_versions.length>1){
        aBtns.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();_showAnchorHistory(wbNode,gs.shot_id);}},"历史版本"));
      }
    }
    col2.appendChild(aBtns);
    cols.appendChild(col2);
    }

    // === 第3栏：分镜视频 ===
    var col3=Canvas.h("div",{class:"cv-wb-gen-col"});
    col3.appendChild(Canvas.h("div",{class:"cv-wb-gen-col-label"},isFullVideoFlow?"整片回拆片段":"分镜视频"));
    var box3=Canvas.h("div",{class:"cv-wb-gen-imgbox cv-wb-gen-video-box"});
    var vidUrl=gs.active_video_url||gs.result_url||"";
    if(vidUrl){
      var vid=Canvas.h("video",{src:vidUrl,preload:"metadata",poster:isFullVideoFlow?"":(gs.active_anchor_url||""),style:"width:100%;height:100%;object-fit:contain;border-radius:5px;background:#000"});
      box3.appendChild(vid);
      var playBtn=Canvas.h("div",{class:"cv-wb-gen-play-btn"},"▶");
      box3.appendChild(playBtn);
      playBtn.onclick=function(ev){ ev.stopPropagation(); if(vid.paused){vid.play();vid.setAttribute("controls","");playBtn.style.display="none";} else {vid.pause();playBtn.style.display="flex";} };
      box3.onclick=function(ev){ ev.stopPropagation(); if(ev.target===playBtn) return; _openPromptOverlay("video",wbNode,gs,ev); };
      box3.style.cursor="pointer";
      var vVer=_activeVideoVersion(gs);
      if(vVer){
        box3.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgversion"},"v"+vVer.version));
      }
    } else {
      var vph="尚未生成视频";
      if(gs.processing==="needs_analysis") vph="需重新分析";
      else if(gs.processing==="reuse_original") vph="复用原片";
      else if(gs.video_status==="failed") vph="生成失败";
      box3.appendChild(Canvas.h("div",{class:"cv-wb-gen-imgbox-empty"},vph));
      box3.style.cursor="default";
    }
    col3.appendChild(box3);
    var vStatusText={missing:"未生成",pending:"待生成",generating:"生成中",completed:"已生成",failed:"失败",outdated:"已过时"}[gs.video_status]||gs.video_status||"未生成";
    col3.appendChild(Canvas.h("div",{class:"cv-wb-gen-videostatus "+(gs.video_status||"missing")},vStatusText));
    var vVer=_activeVideoVersion(gs);
    if(!isFullVideoFlow && vVer && vVer.anchor_asset_id){
      col3.appendChild(Canvas.h("div",{class:"cv-wb-gen-vidinfo"},"由锚点 v"+(vVer.anchor_version||"?")+"生成"));
    }
    if(gs.task_id){
      col3.appendChild(Canvas.h("div",{class:"cv-wb-gen-vidinfo",style:"font-family:monospace;cursor:pointer",title:"点击复制 taskId",onclick:function(ev){ev.stopPropagation();try{navigator.clipboard&&navigator.clipboard.writeText(gs.task_id);Canvas.toast("taskId 已复制","ok",1500);}catch(_){}}},"taskId:"+String(gs.task_id).slice(0,12)));}
    cols.appendChild(col3);

    card.appendChild(cols);
    }

    // 精简状态行（不展开详细技术信息）
    var statusParts = [];
    if(!isFullVideoFlow){
      if(gs.anchor_status === "confirmed") statusParts.push("图片已确认");
      else if(gs.anchor_status === "needs_confirmation") statusParts.push("图片待确认");
      else if(gs.anchor_status === "missing") statusParts.push("尚未生成图片");
    }
    if(gs.video_status === "completed") statusParts.push("视频 " + Number(gs.duration||0).toFixed(2) + "s");
    else if(gs.video_status === "outdated") statusParts.push("视频已过时");
    else if(gs.video_status === "missing" || !gs.active_video_asset_id) statusParts.push("尚未生成视频");
    else if(gs.video_status === "failed") statusParts.push("视频失败");
    if(gs.video_prompt_modified || gs.image_prompt_modified) statusParts.push("提示词已修改");
    if(statusParts.length) {
      card.appendChild(Canvas.h("div", {class:"cv-wb-gen-statusline"}, statusParts.join(" · ")));
    }

    // 操作按钮（保留在卡片底部，不展开提示词）
    var acts=Canvas.h("div",{class:"cv-wb-gen-actions"});
    var st=gs.status||gs.video_status||"pending";
    if(gs.processing==="generate_replace"){
      var genDisabled=Canvas.actions&&Canvas.actions.isGenerationAvailable&&!Canvas.actions.isGenerationAvailable("video_generation");
      var canGenerate=(wbNode.data&&wbNode.data.is_rebuild)||gs.anchor_status==="confirmed"||gs.confirmed_anchor_asset_id;
      if(isFullVideoFlow && (wbNode.data||{}).full_video_status!=="completed"){
        acts.appendChild(Canvas.h("span",{class:"cv-wb-gen-reuse",style:"color:#f0a04b"},"等待整片生成与回拆，暂不允许单镜提交"));
      } else if(!canGenerate && gs.processing==="generate_replace" && !gs.confirmed_anchor_asset_id && !(wbNode.data&&wbNode.data.is_rebuild)){
        acts.appendChild(Canvas.h("span",{class:"cv-wb-gen-reuse",style:"color:#f0a04b"},"需确认锚点图后生成"));
      } else if(st==="pending"||st==="failed"||st==="missing"||st==="未生成"){
        var genBtn=Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();Canvas.actions.generateWorkbenchShot(wbNode,gs.shot_id,false);}},canGenerate?"生成视频":"生成（未确认）");
        if(genDisabled||(!canGenerate && !(wbNode.data&&wbNode.data.is_rebuild))){genBtn.disabled=true;genBtn.title=genDisabled?"生成服务已暂停":"请先确认锚点图";}
        acts.appendChild(genBtn);
      }
      if((st==="completed"||st==="generated"||st==="outdated")&&gs.active_video_asset_id){
        var regenBtn=Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();Canvas.actions.generateWorkbenchShot(wbNode,gs.shot_id,true);}},"重新生成");
        if(genDisabled){regenBtn.disabled=true;regenBtn.title="生成服务已暂停";}
        acts.appendChild(regenBtn);
      }
      if(gs.job_id&&(/执行中|…|generating/.test(st))){
        acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",onclick:function(ev){ev.stopPropagation();Canvas.actions.continueQueryWorkbenchShot(wbNode,gs.shot_id);}},"继续查询"));
      }
    } else if(gs.processing==="reuse_original"){
      acts.appendChild(Canvas.h("span",{class:"cv-wb-gen-reuse"},"复用原片（无需生成）"));
    }
    if(gs.processing==="needs_analysis"||gs.processing==="needs_confirmation"){
      acts.appendChild(Canvas.h("button",{class:"cv-mini-btn",disabled:true},"生成（已阻塞）"));
    }
    card.appendChild(acts);

    return card;
  }

  // 向后兼容：确保 generationShot 有新字段
  function _ensureShotFields(gs){
    if(!gs) return gs;
    if(gs.anchor_versions===undefined) gs.anchor_versions=[];
    if(gs.active_anchor_asset_id===undefined) gs.active_anchor_asset_id="";
    if(gs.confirmed_anchor_asset_id===undefined) gs.confirmed_anchor_asset_id=gs.active_anchor_asset_id||"";
    if(gs.anchor_status===undefined){
      if(gs.result_ref||gs.active_video_asset_id) gs.anchor_status="confirmed";
      else gs.anchor_status="missing";
    }
    if(gs.video_versions===undefined) gs.video_versions=[];
    if(gs.active_video_asset_id===undefined) gs.active_video_asset_id=gs.result_ref||"";
    if(gs.video_status===undefined) gs.video_status=gs.status==="generated"?"completed":"missing";
    if(gs.active_anchor_url===undefined){
      gs.active_anchor_url=_getAnchorUrl(gs);  // _getAnchorUrl no longer falls back to thumbnail_url
    }
    if(gs.active_video_url===undefined){
      gs.active_video_url=gs.result_url||"";
    }
    if(gs.source_frame_url===undefined){
      gs.source_frame_url=gs.thumbnail_url||"";
    }
    if(gs.source_frame_asset_id===undefined){
      gs.source_frame_asset_id="";
    }
    // 提示词草稿字段（向后兼容）
    if(gs.image_prompt_draft===undefined) gs.image_prompt_draft="";
    if(gs.video_prompt_draft===undefined) gs.video_prompt_draft="";
    if(gs.image_prompt_snapshot===undefined) gs.image_prompt_snapshot="";
    if(gs.video_prompt_snapshot===undefined) gs.video_prompt_snapshot="";
    if(gs.image_prompt_version===undefined) gs.image_prompt_version=0;
    if(gs.video_prompt_version===undefined) gs.video_prompt_version=0;
    if(gs.image_prompt_modified===undefined) gs.image_prompt_modified=false;
    if(gs.video_prompt_modified===undefined) gs.video_prompt_modified=false;
    if(gs.image_gen_params===undefined) gs.image_gen_params={};
    if(gs.video_gen_params===undefined) gs.video_gen_params={};
    if(gs.user_prompt===undefined) gs.user_prompt="";
    if(gs.scene_frame_url===undefined) gs.scene_frame_url="";
    return gs;
  }

  function _getAnchorUrl(gs){
    if(gs.anchor_versions&&gs.anchor_versions.length){
      var active=gs.anchor_versions.filter(function(v){return v.status==="active";});
      if(active.length) return active[0].url||"";
      return gs.anchor_versions[0].url||"";
    }
    return "";
  }

  function _activeAnchorVersion(gs){
    if(!gs.anchor_versions||!gs.anchor_versions.length) return null;
    for(var i=0;i<gs.anchor_versions.length;i++){
      if(gs.anchor_versions[i].status==="active") return gs.anchor_versions[i];
    }
    return gs.anchor_versions[0];
  }

  function _activeVideoVersion(gs){
    if(!gs.video_versions||!gs.video_versions.length) return null;
    for(var i=0;i<gs.video_versions.length;i++){
      if(gs.video_versions[i].status==="completed"||gs.video_versions[i].status==="generating") return gs.video_versions[i];
    }
    return gs.video_versions[gs.video_versions.length-1];
  }

  // 图片放大预览
  function _previewImage(url){
    if(!url) return;
    var bg=Canvas.h("div",{class:"cv-modal-bg"});
    bg.style.cssText="position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.8);z-index:99999;display:flex;align-items:center;justify-content:center";
    var img=Canvas.h("img",{src:url,class:"cv-wb-gen-modal-preview"});
    bg.appendChild(img);
    bg.addEventListener("click",function(){bg.remove();});
    document.body.appendChild(bg);
  }

  // === 锚点图操作（委托 Canvas.actions） ===
  function _uploadAnchorImage(node,shotId){
    if(Canvas.actions&&Canvas.actions.uploadAnchorImage){
      Canvas.actions.uploadAnchorImage(node,shotId);
    }
  }
  function _generateAnchor(node,shotId){
    if(Canvas.actions&&Canvas.actions.regenerateAnchorImage){
      Canvas.actions.regenerateAnchorImage(node,shotId);
    }
  }
  function _confirmAnchor(node,shotId){
    if(Canvas.actions&&Canvas.actions.confirmAnchorImage){
      Canvas.actions.confirmAnchorImage(node,shotId);
    }
  }
  function _openImageEditor(node,shotId){
    if(Canvas.actions&&Canvas.actions.openImageEditor){
      Canvas.actions.openImageEditor(node,shotId);
    }
  }
  function _showAnchorHistory(node,shotId){
    if(Canvas.actions&&Canvas.actions.showAnchorHistory){
      Canvas.actions.showAnchorHistory(node,shotId);
    }
  }

  function markDirty(){ if(currentNode){ Canvas.store.updateNode(currentNode.id,{edl:getEdl()}); } }
  function rerender(){
    if(overlay){ var body=overlay.querySelector(".cv-wb-body"); if(body) renderEditor(body, currentNode); }
    // 同时触发画布重新渲染（内联工作台节点）
    if(Canvas.view && Canvas.view.render) Canvas.view.render();
  }


  // === 提示词浮层系统 ===
  var _promptOverlay=null;

  function _openPromptOverlay(type, wbNode, gs, ev){
    _closePromptOverlay();
    if(!wbNode||!gs) return;
    gs=_ensureShotFields(gs);

    // 获取策略上下文（从实际连线读取，不使用静态摘要）
    var s=Canvas.store.state;
    var stratNode=null;
    var planEdge=s.edges.find(function(e){return e.target===wbNode.id && e.targetHandle==="plan" && e.kind==="data";});
    if(planEdge){ stratNode=s.nodes.find(function(n){return n.id===planEdge.source;}); }
    var stratKey=(stratNode&&stratNode.data&&stratNode.data.strategy)||"replace";
    var stratMeta=Canvas.STRATEGIES[stratKey]||{name:"未知策略",summary:""};
    var stratName=stratMeta.name;

    // 读取策略节点上用户填写的目标和要求
    var stratTarget="";
    if(stratNode&&stratNode.data){
      var mp=stratNode.data.materialProfile||{};
      if(mp.target_material) stratTarget="目标："+mp.target_material;
      if(stratNode.data.targetMaterial) stratTarget="目标："+stratNode.data.targetMaterial;
    }

    // 读取实际连线到策略节点的产品图（不是全画布图片）
    var connectedImageNodes=[];
    if(stratNode){
      s.edges.forEach(function(e){
        if(e.target===stratNode.id && e.targetHandle==="image" && e.kind==="data"){
          var imgNode=s.nodes.find(function(n){return n.id===e.source;});
          if(imgNode&&imgNode.data&&(imgNode.data.url||imgNode.data.assetId)){
            connectedImageNodes.push(imgNode);
          }
        }
      });
    }
    var imageCount=connectedImageNodes.length;

    // 构建浮层
    var bg=Canvas.h("div",{class:"cv-prompt-overlay-bg"});
    bg.addEventListener("mousedown",function(e){ if(e.target===bg) _closePromptOverlay(); });

    var panel=Canvas.h("div",{class:"cv-prompt-overlay"});
    var maxH=Math.round(window.innerHeight*0.75);
    panel.style.maxHeight=maxH+"px";

    // 标题
    var title=type==="image"?"镜头"+gs.shot_id+" · 图片生成":"镜头"+gs.shot_id+" · 视频生成";
    panel.appendChild(Canvas.h("div",{class:"cv-prompt-ov-title"},title));

    // 继承自
    var inheritRow=Canvas.h("div",{class:"cv-prompt-ov-inherit"});
    inheritRow.appendChild(Canvas.h("span",{class:"cv-prompt-ov-inherit-label"},"继承自："));
    var inheritText=stratName+" · 镜头"+gs.shot_id;
    if(type==="video") inheritText+=" · 已确认图片";
    else inheritText+=" · 产品图×"+imageCount;
    inheritRow.appendChild(Canvas.h("span",{class:"cv-prompt-ov-inherit-val"},inheritText));
    panel.appendChild(inheritRow);

    // 可折叠策略要求
    var stratReqParts=[];
    if(stratMeta.summary) stratReqParts.push(stratMeta.summary);
    if(stratTarget) stratReqParts.push(stratTarget);
    if(gs.target_material) stratReqParts.push("镜头原料："+gs.target_material);
    if(gs.required_reference_states&&gs.required_reference_states.length) stratReqParts.push("需补状态图："+gs.required_reference_states.join(", "));
    if(stratReqParts.length){
      var stratToggle=Canvas.h("div",{class:"cv-prompt-ov-strat-toggle",onclick:function(){
        var d=this.nextElementSibling;
        d.style.display=d.style.display==="none"?"block":"none";
      }},"策略要求 ▶");
      var stratBody=Canvas.h("div",{class:"cv-prompt-ov-strat-body",style:"display:none"});
      stratReqParts.forEach(function(p){ stratBody.appendChild(Canvas.h("div",{},p)); });
      panel.appendChild(stratToggle);
      panel.appendChild(stratBody);
    }

    // 内容区（可滚动）
    var content=Canvas.h("div",{class:"cv-prompt-ov-content"});

    if(type==="image"){
      content.appendChild(_buildImagePromptSection(gs));
    } else {
      content.appendChild(_buildVideoPromptSection(gs));
    }

    panel.appendChild(content);

    // 有未保存修改时关闭前提示
    bg._hasUnsaved=false;
    bg._checkUnsaved=function(){
      var ta=panel.querySelector(".cv-prompt-ov-edit");
      if(!ta||ta.readOnly) return false;
      var type2=type;
      var draft=ta.value;
      var saved=type2==="image"?gs.image_prompt_draft:gs.video_prompt_draft;
      return draft!==(saved||"");
    };
    var origCloseBg=bg.addEventListener;
    bg.addEventListener("mousedown",function(e){
      if(e.target!==bg) return;
      if(bg._checkUnsaved && bg._checkUnsaved()){
        if(!confirm("有未保存的修改，确定关闭？")) return;
      }
      _closePromptOverlay();
    });

    // 底部操作栏
    var foot=Canvas.h("div",{class:"cv-prompt-ov-foot"});
    var copyBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:function(){
      var ta=panel.querySelector(".cv-prompt-ov-edit");
      if(ta){ try{navigator.clipboard&&navigator.clipboard.writeText(ta.value);Canvas.toast("已复制","ok",1500);}catch(_){} }
    }},"复制");
    var editBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:function(){
      var ta=panel.querySelector(".cv-prompt-ov-edit");
      if(ta){
        ta.readOnly=!ta.readOnly;
        if(!ta.readOnly){
          ta.focus();
          // 实时更新预览
          ta.addEventListener("input",function(){
            var pvBody=panel.querySelector(".cv-prompt-ov-preview-body");
            if(pvBody){
              var previewText=[
                gs.shot_description||"",
                gs.prompt_cn||"",
                ta.value,
              ].filter(Boolean).join("\n+\n");
              pvBody.textContent=previewText||"暂无内容";
            }
          });
        }
        editBtn.textContent=ta.readOnly?"编辑":"完成编辑";
      }
    }},"编辑");
    var restoreBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:function(){
      var ta=panel.querySelector(".cv-prompt-ov-edit");
      var snap=type==="image"?gs.image_prompt_snapshot:gs.video_prompt_snapshot;
      var orig=type==="image"?(gs.prompt_cn||gs.shot_description||""):(gs.prompt_cn||gs.shot_description||"");
      if(ta){ ta.value=snap||orig||""; Canvas.toast("已恢复","ok",1500); }
    }},"恢复AI版本");
    var saveBtn=Canvas.h("button",{class:"cv-tb-btn",style:"border-color:#7ee3b8;color:#7ee3b8",onclick:function(){
      var ta=panel.querySelector(".cv-prompt-ov-edit");
      if(!ta) return;
      var draft=ta.value;
      _savePromptDraft(wbNode,gs.shot_id,type,draft);
      Canvas.toast("提示词草稿已保存","ok",2000);
      // 更新浮层中的预览
      var pvBody=panel.querySelector(".cv-prompt-ov-preview-body");
      if(pvBody){
        var previewText=[
          gs.shot_description||"",
          gs.prompt_cn||"",
          draft,
        ].filter(Boolean).join("\n+\n");
        pvBody.textContent=previewText||"暂无内容";
      }
      // 更新修改提示
      var modDiv=panel.querySelector(".cv-prompt-ov-modified");
      if(modDiv) modDiv.remove();
    }},"保存");
    var regenBtn=Canvas.h("button",{class:"cv-tb-btn",style:"border-color:#8a7aff;color:#8a7aff",onclick:function(){
      // 检查未保存修改
      if(bg._checkUnsaved && bg._checkUnsaved()){
        if(!confirm("有未保存的提示词修改，重新生成将使用已保存的版本。继续？")) return;
      }
      _closePromptOverlay();
      if(type==="image"){
        // 图片重新生成：通过工作台卡片的锚点图操作
        if(Canvas.actions&&Canvas.actions.regenerateAnchorImage){
          Canvas.actions.regenerateAnchorImage(wbNode,gs.shot_id);
        } else {
          Canvas.toast("图片重新生成请通过工作台卡片操作","warn",3000);
        }
      } else {
        if(Canvas.actions&&Canvas.actions.generateWorkbenchShot){
          Canvas.actions.generateWorkbenchShot(wbNode,gs.shot_id,true);
        }
      }
    }},type==="image"?"重新生成图片":"重新生成视频");

    foot.appendChild(copyBtn);
    foot.appendChild(editBtn);
    foot.appendChild(restoreBtn);
    foot.appendChild(saveBtn);
    foot.appendChild(regenBtn);
    panel.appendChild(foot);

    bg.appendChild(panel);
    document.body.appendChild(bg);
    _promptOverlay=bg;

    // 定位：尽量靠近点击位置
    _positionOverlay(panel,ev);

    // Esc 关闭
    var escHandler=function(e){ if(e.key==="Escape"){ _closePromptOverlay(); document.removeEventListener("keydown",escHandler); } };
    document.addEventListener("keydown",escHandler);
  }

  function _closePromptOverlay(){
    if(_promptOverlay){ _promptOverlay.remove(); _promptOverlay=null; }
  }

  function _positionOverlay(panel,ev){
    if(!panel) return;
    var pw=620, ph=panel.offsetHeight||400;
    var vw=window.innerWidth, vh=window.innerHeight;
    var x=80, y=80;
    if(ev&&ev.clientX){
      x=ev.clientX+20; y=ev.clientY-20;
    } else {
      x=Math.round((vw-pw)/2); y=Math.round((vh-400)/2);
    }
    if(x+pw>vw-20) x=vw-pw-20;
    if(y+ph>vh-20) y=vh-ph-20;
    if(x<10) x=10;
    if(y<10) y=10;
    panel.style.left=x+"px";
    panel.style.top=y+"px";
  }

  function _buildImagePromptSection(gs){
    var div=Canvas.h("div",{});
    // 本次图片使用的提示词（快照，只读）
    var snapshot=gs.image_prompt_snapshot||"";
    var origPrompt=gs.prompt_cn||gs.shot_description||"";
    var displaySnapshot=snapshot||origPrompt;
    div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label"},"本次图片使用的提示词"));
    var snapArea=Canvas.h("textarea",{class:"cv-prompt-ov-snapshot",readonly:true,rows:3});
    snapArea.value=displaySnapshot||"暂无提示词记录";
    snapArea.onclick=function(ev){ ev.stopPropagation(); if(snapArea.value&&snapArea.value!=="暂无提示词记录"){try{navigator.clipboard&&navigator.clipboard.writeText(snapArea.value);Canvas.toast("已复制","ok",1500);}catch(_){}} };
    div.appendChild(snapArea);

    // 下次生成提示词（可编辑草稿）
    div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label",style:"margin-top:12px"},"下次生成提示词"));
    var draft=gs.image_prompt_draft||displaySnapshot||"";
    var editArea=Canvas.h("textarea",{class:"cv-prompt-ov-edit",rows:4,placeholder:"输入下次生成图片的提示词…"});
    editArea.value=draft;
    editArea.readOnly=false;
    editArea.onclick=function(ev){ ev.stopPropagation(); };
    div.appendChild(editArea);

    if(gs.image_prompt_modified){
      div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-modified"},"提示词已修改，尚未应用"));
    }

    // 参考资源
    div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label",style:"margin-top:12px"},"参考资源"));
    var refs=Canvas.h("div",{class:"cv-prompt-ov-refs"});
    if(gs.source_frame_url) refs.appendChild(Canvas.h("div",{class:"cv-prompt-ov-ref-item"},"原镜头参考帧"));
    if(gs.active_anchor_url) refs.appendChild(Canvas.h("div",{class:"cv-prompt-ov-ref-item"},"当前锚点图 v"+(_activeAnchorVersion(gs)?_activeAnchorVersion(gs).version:1)));
    if(!refs.children.length) refs.appendChild(Canvas.h("div",{class:"cv-prompt-ov-ref-empty"},"无参考资源"));
    div.appendChild(refs);

    // 生成参数
    var params=gs.image_gen_params||{};
    var hasParams=params.ratio||params.size||params.provider||params.count;
    if(hasParams){
      div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label",style:"margin-top:12px"},"生成参数"));
      var paramList=Canvas.h("div",{class:"cv-prompt-ov-params"});
      if(params.ratio) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"比例："+params.ratio));
      if(params.size) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"尺寸："+params.size));
      if(params.provider) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"Provider："+params.provider));
      if(params.count) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"数量："+params.count));
      div.appendChild(paramList);
    }

    // 最终发送内容预览（折叠）
    var previewToggle=Canvas.h("div",{class:"cv-prompt-ov-preview-toggle",onclick:function(){
      var p=this.nextElementSibling; p.style.display=p.style.display==="none"?"block":"none";
    }},"最终发送内容预览 ▶");
    var previewBody=Canvas.h("div",{class:"cv-prompt-ov-preview-body",style:"display:none"});
    var previewText=[
      gs.shot_description||"",
      gs.prompt_cn||"",
      editArea.value||"",
    ].filter(Boolean).join("\n+\n");
    previewBody.textContent=previewText||"暂无内容";
    div.appendChild(previewToggle);
    div.appendChild(previewBody);

    return div;
  }

  function _buildVideoPromptSection(gs){
    var div=Canvas.h("div",{});
    // 本次视频使用的提示词
    var snapshot=gs.video_prompt_snapshot||"";
    var origPrompt=gs.video_prompt||gs.video_generation_prompt||gs.prompt_cn||"";
    var displaySnapshot=snapshot||origPrompt;
    div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label"},"本次视频使用的提示词"));
    var snapArea=Canvas.h("textarea",{class:"cv-prompt-ov-snapshot",readonly:true,rows:3});
    snapArea.value=displaySnapshot||"暂无提示词记录";
    snapArea.onclick=function(ev){ ev.stopPropagation(); if(snapArea.value&&snapArea.value!=="暂无提示词记录"){try{navigator.clipboard&&navigator.clipboard.writeText(snapArea.value);Canvas.toast("已复制","ok",1500);}catch(_){}} };
    div.appendChild(snapArea);

    // 下次生成提示词
    div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label",style:"margin-top:12px"},"下次生成提示词"));
    var draft=gs.video_prompt_draft||displaySnapshot||gs.video_prompt||"";
    var editArea=Canvas.h("textarea",{class:"cv-prompt-ov-edit",rows:4,placeholder:"输入下次生成视频的提示词…"});
    editArea.value=draft;
    editArea.readOnly=true;
    editArea.onclick=function(ev){ ev.stopPropagation(); };
    div.appendChild(editArea);

    if(gs.video_prompt_modified){
      div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-modified"},"提示词已修改，尚未应用"));
    }

    // 负面提示词
    var negPrompt=gs.video_negative_prompt||gs.negative_prompt||"";
    if(negPrompt){
      div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label",style:"margin-top:12px"},"负面提示词"));
      var negArea=Canvas.h("textarea",{class:"cv-prompt-ov-snapshot",readonly:true,rows:2});
      negArea.value=String(negPrompt).slice(0,300);
      negArea.onclick=function(ev){ ev.stopPropagation(); try{navigator.clipboard&&navigator.clipboard.writeText(negArea.value);Canvas.toast("已复制","ok",1500);}catch(_){} };
      div.appendChild(negArea);
    }

    // 参考资源
    div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label",style:"margin-top:12px"},"参考资源"));
    var refs=Canvas.h("div",{class:"cv-prompt-ov-refs"});
    if(gs.active_anchor_url) refs.appendChild(Canvas.h("div",{class:"cv-prompt-ov-ref-item"},"已确认的分镜图片"));
    if(gs.thumbnail_url) refs.appendChild(Canvas.h("div",{class:"cv-prompt-ov-ref-item"},"原镜头运动参考"));
    if(!refs.children.length) refs.appendChild(Canvas.h("div",{class:"cv-prompt-ov-ref-empty"},"无参考资源"));
    div.appendChild(refs);

    // 生成参数
    var params=gs.video_gen_params||{};
    var hasParams=params.ratio||params.duration||params.provider||params.generate_audio!==undefined;
    if(hasParams){
      div.appendChild(Canvas.h("div",{class:"cv-prompt-ov-section-label",style:"margin-top:12px"},"生成参数"));
      var paramList=Canvas.h("div",{class:"cv-prompt-ov-params"});
      if(params.ratio) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"画幅："+params.ratio));
      if(params.duration) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"请求时长："+params.duration+"s"));
      if(gs.duration) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"最终裁切时长："+Number(gs.duration).toFixed(2)+"s"));
      if(params.generate_audio!==undefined) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"生成音频："+(params.generate_audio?"是":"否")));
      if(params.provider) paramList.appendChild(Canvas.h("div",{class:"cv-prompt-ov-param"},"Provider："+params.provider));
      div.appendChild(paramList);
    }

    // 最终发送内容预览
    var previewToggle=Canvas.h("div",{class:"cv-prompt-ov-preview-toggle",onclick:function(){
      var p=this.nextElementSibling; p.style.display=p.style.display==="none"?"block":"none";
    }},"最终发送内容预览 ▶");
    var previewBody=Canvas.h("div",{class:"cv-prompt-ov-preview-body",style:"display:none"});
    var previewText=[
      gs.active_anchor_url?"已确认分镜图片":"",
      gs.shot_description||"",
      gs.prompt_cn||"",
      editArea.value||"",
    ].filter(Boolean).join("\n+\n");
    previewBody.textContent=previewText||"暂无内容";
    div.appendChild(previewToggle);
    div.appendChild(previewBody);

    return div;
  }

  function _savePromptDraft(wbNode, shotId, type, draft){
    if(!wbNode) return;
    var d=wbNode.data||{};
    var genShots=(d.generationShots||[]).map(function(gs){
      if(gs.shot_id===shotId){
        gs=Object.assign({},gs);
        if(type==="image"){
          gs.image_prompt_draft=draft;
          gs.image_prompt_modified=true;
          // P0-2: 写回 canonical 字段，确保保存/确认读取同一值
          gs.image_prompt_cn=draft;
          gs.prompt=draft;
          gs.image_prompt=draft;
          // P0-5: 图片提示词修改 → 旧锚点、锚点确认、锚点版本、旧视频结果、视频版本全部失效
          gs.anchor_confirmed=false;
          gs.anchor_status="missing";
          gs.active_anchor_asset_id="";
          gs.active_anchor_url="";
          gs.confirmed_anchor_asset_id="";
          gs.confirmed_anchor_url="";
          gs.anchor_versions=[];
          gs.active_video_asset_id="";
          gs.active_video_url="";
          gs.video_versions=[];
          gs.video_status="";
          gs.status="";
          gs.result_ref="";
          gs.result_url="";
          gs.job_id="";
          gs.task_id="";
          gs.error=null;
        } else {
          gs.video_prompt_draft=draft;
          gs.video_prompt_modified=true;
          gs.video_prompt=draft;
          // P0-5: 视频提示词修改 → 保留已确认锚点图；仅使旧视频结果及任务/状态失效
          gs.active_video_asset_id="";
          gs.active_video_url="";
          gs.video_versions=[];
          gs.video_status="";
          gs.status="";
          gs.result_ref="";
          gs.result_url="";
          gs.job_id="";
          gs.task_id="";
          gs.error=null;
        }
        return gs;
      }
      return gs;
    });
    // P0-2/P0-5: 编辑提示词后整份计划 confirmation_status=pending，清除确认快照
    Canvas.store.updateNode(wbNode.id,{
      generationShots:genShots,
      confirmation_status:"pending",
      confirmed_plan_hash:null,
      confirmed_at:null,
    });
    Canvas.store.saveNow&&Canvas.store.saveNow();
    _rerenderWorkbench();
  }

  function _rerenderWorkbench(){
    if(Canvas.view&&Canvas.view._workbenchEditor&&Canvas.view._workbenchEditor.rerender){
      Canvas.view._workbenchEditor.rerender();
    }
  }


  return { open:open, close:close, rerender:rerender, getCurrentNode:getCurrentNode, setCurrentNode:setCurrentNode, renderEditorInto:renderEditorInto, _recomputeTimeline:function(){} };
})();
