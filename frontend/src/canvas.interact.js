/* 画布交互：平移/缩放/框选/节点拖拽/端口连线校验/键盘/文件拖入/拖线到空白菜单 */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

Canvas.interact = (function(){
  let spaceDown=false;
  let mode=null; // 'pan'|'box'|'node'|'connect'
  let start=null; // {sx,sy} 屏幕坐标
  let panStart=null; // {vx,vy}
  let nodeStart=null; // map id -> {x,y}
  let connectFrom=null; // {nodeId, handle}
  let tempEdge=null;
  let rubber=null;
  let moved=false;
  let dragMenu=null; // 拖线到空白处的下拉菜单 DOM

  function worldDelta(dx,dy){ const z=Canvas.store.state.viewport.zoom; return {dx:dx/z, dy:dy/z}; }

  function targetIsBackground(t){
    return t && (t.classList.contains("cv-stage")||t.classList.contains("cv-world")||t.tagName==="svg"||t.tagName==="path"&&t.classList.contains("cv-edge-hit")||t.classList.contains("cv-edges"));
  }

  function attach(){
    const stage=Canvas.dom.stage;
    stage.addEventListener("mousedown", onStageMouseDown);
    stage.addEventListener("wheel", onWheel, {passive:false});
    stage.addEventListener("dblclick", onStageDblClick);
    stage.addEventListener("contextmenu", function(e){ e.preventDefault(); });
    stage.addEventListener("dragover", e=>e.preventDefault());
    stage.addEventListener("drop", onFileDrop);
    document.addEventListener("mousemove", onMouseMove);
    document.addEventListener("mouseup", onMouseUp);
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", ()=>{ spaceDown=false; closeDragMenu(); });
  }

  function onStageMouseDown(e){
    if(!targetIsBackground(e.target)) return;
    closeDragMenu();
    Canvas.store.clearSel();
    const stage=Canvas.dom.stage;
    const panMode = spaceDown || e.button===1;
    start={sx:e.clientX, sy:e.clientY}; moved=false;
    if(panMode){ mode="pan"; panStart={vx:Canvas.store.state.viewport.x, vy:Canvas.store.state.viewport.y}; stage.classList.add("panning"); }
    else { mode="box"; stage.classList.add("boxselect"); rubber=Canvas.h("div",{class:"cv-rubber"}); Canvas.dom.root.appendChild(rubber); rubber.style.left=e.clientX-Canvas.dom.root.getBoundingClientRect().left+"px"; rubber.style.top=e.clientY-Canvas.dom.root.getBoundingClientRect().top+"px"; rubber.style.width="0px"; rubber.style.height="0px"; }
    e.preventDefault();
  }

  function onWheel(e){
    e.preventDefault();
    const z=Canvas.store.state.viewport.zoom;
    const factor=e.deltaY<0?1.12:0.89;
    const newZ=Math.max(0.25,Math.min(2.2,z*factor));
    const rect=Canvas.dom.stage.getBoundingClientRect();
    const v=Canvas.store.state.viewport;
    const mx=e.clientX-rect.left, my=e.clientY-rect.top;
    const wx=(mx-v.x)/z, wy=(my-v.y)/z;
    v.x=mx-wx*newZ; v.y=my-wy*newZ; v.zoom=newZ;
    Canvas.store.setViewport({x:v.x,y:v.y,zoom:newZ});
  }

  function onStageDblClick(e){
    // 新流程：双击空白画布不再创建节点（主流程改为拖线到空白处弹出菜单）
    if(!targetIsBackground(e.target)) return;
    // 不做任何操作
  }

  function onNodeMouseDown(e, node){
    e.stopPropagation();
    closeDragMenu();
    const s=Canvas.store.state;
    if(!s.selectedIds.has(node.id)){ if(!e.shiftKey) s.selectedIds=new Set(); s.selectedIds.add(node.id); Canvas.view.render(); }
    mode="node"; moved=false; start={sx:e.clientX,sy:e.clientY};
    Canvas.store.beginInteraction();
    nodeStart=new Map();
    s.nodes.forEach(n=>{ if(s.selectedIds.has(n.id)) nodeStart.set(n.id,{x:n.x,y:n.y}); });
  }

  function onPortMouseDown(e, node, handle, side){
    e.stopPropagation();
    closeDragMenu();
    // automation 端口：允许从 out 或 in 开始反向连线（方便用户操作），但最终必须是 out->in
    if(handle === Canvas.AUTOMATION_PORT){
      mode="connect"; moved=false; start={sx:e.clientX,sy:e.clientY};
      connectFrom={nodeId:node.id, handle, side, isAuto:true};
      const a=Canvas.view.portAnchor(node.id, handle, side);
      tempEdge=document.createElementNS("http://www.w3.org/2000/svg","path");
      tempEdge.setAttribute("class","cv-edge-temp auto");
      tempEdge.setAttribute("d",`M ${a.x},${a.y} L ${a.x},${a.y}`);
      Canvas.dom.edges.appendChild(tempEdge);
      e.target.closest(".cv-port").classList.add("connecting");
      return;
    }
    if(side!=="out"){ // 也允许从输入端口反向连线？只允许 out->in
      Canvas.toast("请从节点右侧输出端口开始连线","warn"); return;
    }
    mode="connect"; moved=false; start={sx:e.clientX,sy:e.clientY};
    connectFrom={nodeId:node.id, handle};
    const a=Canvas.view.portAnchor(node.id, handle, "out");
    tempEdge=document.createElementNS("http://www.w3.org/2000/svg","path");
    tempEdge.setAttribute("class","cv-edge-temp");
    tempEdge.setAttribute("d",`M ${a.x},${a.y} L ${a.x},${a.y}`);
    Canvas.dom.edges.appendChild(tempEdge);
    e.target.closest(".cv-port").classList.add("connecting");
  }

  function onEdgeMouseDown(e, edge){
    e.stopPropagation();
    if(e.button===2){
      // Right-click: context menu
      _showEdgeContextMenu(e.clientX, e.clientY, edge);
      return;
    }
    // Left-click: select (Shift = multi-select)
    if(e.shiftKey){
      // Toggle in selection
      if(Canvas.store.state.selectedIds.has(edge.id)){
        Canvas.store.state.selectedIds.delete(edge.id);
      } else {
        Canvas.store.state.selectedIds.add(edge.id);
      }
      Canvas.view.render();
    } else {
      // Single select — don't select nodes
      if(!Canvas.store.state.selectedIds.has(edge.id)){
        Canvas.store.state.selectedIds = new Set([edge.id]);
        Canvas.view.render();
      }
    }
  }

  function _showEdgeContextMenu(sx, sy, edge){
    _closeEdgeContextMenu();
    var menu=Canvas.h("div",{class:"cv-edge-ctx-menu"});
    menu.style.left=sx+"px"; menu.style.top=sy+"px";
    var delBtn=Canvas.h("button",{class:"cv-edge-ctx-item",onclick:function(ev){
      ev.stopPropagation();
      _closeEdgeContextMenu();
      // Check if automation edge and workflow is running
      if(edge.kind===Canvas.EDGE_KIND.AUTOMATION && Canvas.automation && Canvas.automation.isRunning && Canvas.automation.isRunning()){
        Canvas.toast("当前流程正在执行，请等待完成后调整连接","warn",3000);
        return;
      }
      Canvas.store.removeEdge(edge.id);
      Canvas.store.saveNow && Canvas.store.saveNow();
      Canvas.view.render();
      Canvas.toast("已删除连线","ok",1200);
    }},"删除连接");
    menu.appendChild(delBtn);
    document.body.appendChild(menu);
    // Close on outside click
    setTimeout(function(){
      document.addEventListener("mousedown", function closeCtx(e){
        if(!menu.contains(e.target)){ _closeEdgeContextMenu(); document.removeEventListener("mousedown", closeCtx); }
      });
    }, 0);
  }

  function _closeEdgeContextMenu(){
    var existing=document.querySelector(".cv-edge-ctx-menu");
    if(existing) existing.remove();
  }

  function onMouseMove(e){
    if(!mode) return;
    if(!moved && (Math.abs(e.clientX-start.sx)>3 || Math.abs(e.clientY-start.sy)>3)) moved=true;
    if(mode==="pan"){
      const dx=e.clientX-start.sx, dy=e.clientY-start.sy;
      Canvas.store.setViewport({x:panStart.vx+dx, y:panStart.vy+dy, zoom:Canvas.store.state.viewport.zoom});
    } else if(mode==="box"){
      const r=Canvas.dom.root.getBoundingClientRect();
      const x=Math.min(e.clientX,start.sx)-r.left, y=Math.min(e.clientY,start.sy)-r.top, w=Math.abs(e.clientX-start.sx), h=Math.abs(e.clientY-start.sy);
      rubber.style.left=x+"px"; rubber.style.top=y+"px"; rubber.style.width=w+"px"; rubber.style.height=h+"px";
    } else if(mode==="node" && moved){
      const d=worldDelta(e.clientX-start.sx, e.clientY-start.sy);
      nodeStart.forEach((p,id)=>{ const n=Canvas.store.state.nodes.find(x=>x.id===id); if(n){ n.x=Math.round(p.x+d.dx); n.y=Math.round(p.y+d.dy); } });
      // 只更新 transform 和边，不重建 DOM（流畅拖拽）
      Canvas.store.state.nodes.forEach(function(n){
        if(nodeStart.has(n.id)){
          const el=Canvas.dom.world.querySelector('.cv-node[data-node="'+n.id+'"]');
          if(el) el.style.transform='translate('+(n.x||0)+'px,'+(n.y||0)+'px)';
        }
      });
      Canvas.view.renderEdges();
    } else if(mode==="connect"){
      const side = connectFrom.side || "out";
      const a=Canvas.view.portAnchor(connectFrom.nodeId, connectFrom.handle, side);
      const w=Canvas.view.screenToWorld(e.clientX,e.clientY);
      if(tempEdge) tempEdge.setAttribute("d",`M ${a.x},${a.y} C ${a.x+60},${a.y} ${w.x-60},${w.y} ${w.x},${w.y}`);
      // 高亮目标端口
      const el=document.elementFromPoint(e.clientX,e.clientY);
      const port=el&&el.closest?el.closest(".cv-port"):null;
      document.querySelectorAll(".cv-port.valid,.cv-port.invalid").forEach(p=>p.classList.remove("valid","invalid"));
      if(connectFrom.isAuto){
        if(port && port.dataset.port === Canvas.AUTOMATION_PORT && port.dataset.side !== side){
          const nn=port.closest(".cv-node"); const tNode=nn?Canvas.store.state.nodes.find(n=>n.id===nn.dataset.node):null;
          const v=Canvas.validAutomationConnection(Canvas.store.state.nodes.find(n=>n.id===connectFrom.nodeId), Canvas.AUTOMATION_PORT, tNode, Canvas.AUTOMATION_PORT);
          port.classList.add(v.ok?"valid":"invalid");
        }
      } else if(port && port.dataset.side==="in"){
        const nn=port.closest(".cv-node"); const tNode=nn?Canvas.store.state.nodes.find(n=>n.id===nn.dataset.node):null;
        const v=Canvas.validConnection(Canvas.store.state.nodes.find(n=>n.id===connectFrom.nodeId), connectFrom.handle, tNode, port.dataset.port);
        port.classList.add(v.ok?"valid":"invalid");
      }
    }
  }

  function onMouseUp(e){
    if(mode==="pan"){ Canvas.dom.stage.classList.remove("panning"); Canvas.store.markDirty&&Canvas.store.markDirty(); }
    else if(mode==="box"){
      Canvas.dom.stage.classList.remove("boxselect");
      const r=Canvas.dom.root.getBoundingClientRect();
      const x1=Math.min(e.clientX,start.sx), y1=Math.min(e.clientY,start.sy), x2=Math.max(e.clientX,start.sx), y2=Math.max(e.clientY,start.sy);
      const ids=[];
      Canvas.store.state.nodes.forEach(n=>{ const el=Canvas.dom.world.querySelector(`.cv-node[data-node="${n.id}"]`); if(!el) return; const b=el.getBoundingClientRect(); const cx=b.left+b.width/2, cy=b.top+b.height/2; if(cx>=x1&&cx<=x2&&cy>=y1&&cy<=y2) ids.push(n.id); });
      if(ids.length) Canvas.store.selectMany(ids);
      if(rubber) rubber.remove(); rubber=null;
    }
    else if(mode==="node"){ if(moved) Canvas.store.markDirty(); else Canvas.view.render(); }
    else if(mode==="connect"){
      document.querySelectorAll(".cv-port.connecting,.cv-port.valid,.cv-port.invalid").forEach(p=>p.classList.remove("connecting","valid","invalid"));
      if(tempEdge){ tempEdge.remove(); tempEdge=null; }
      const el=document.elementFromPoint(e.clientX,e.clientY);
      const port=el&&el.closest?el.closest(".cv-port"):null;
      if(connectFrom.isAuto){
        if(port && port.dataset.port === Canvas.AUTOMATION_PORT && port.dataset.side !== (connectFrom.side||"out")){
          const nn=port.closest(".cv-node"); const tNode=nn?Canvas.store.state.nodes.find(n=>n.id===nn.dataset.node):null;
          const sNode=Canvas.store.state.nodes.find(n=>n.id===connectFrom.nodeId);
          let srcId, tgtId;
          if((connectFrom.side||"out")==="out"){ srcId=sNode.id; tgtId=tNode.id; }
          else { srcId=tNode.id; tgtId=sNode.id; }
          const r=Canvas.store.addEdge(srcId, Canvas.AUTOMATION_PORT, tgtId, Canvas.AUTOMATION_PORT, Canvas.EDGE_KIND.AUTOMATION);
          if(r.ok) Canvas.toast("已连接自动化执行依赖","ok",1200);
          else { Canvas.toast(r.reason,"error",3200); if(port){ port.classList.add("invalid"); setTimeout(()=>port.classList.remove("invalid"),900); } }
        } else {
          Canvas.toast("请连接到目标节点的橙色自动化端口","warn",1800);
        }
      } else if(port && port.dataset.side==="in"){
        // 连到已有节点端口
        const nn=port.closest(".cv-node"); const tNode=nn?Canvas.store.state.nodes.find(n=>n.id===nn.dataset.node):null;
        const sNode=Canvas.store.state.nodes.find(n=>n.id===connectFrom.nodeId);
        const v=Canvas.validConnection(sNode, connectFrom.handle, tNode, port.dataset.port);
        if(v.ok){
          const r=Canvas.store.addEdge(sNode.id, connectFrom.handle, tNode.id, port.dataset.port);
          if(!r.ok) Canvas.toast(r.reason,"error");
          else Canvas.toast("已连接","ok",1200);
        } else {
          Canvas.toast("无效连线："+v.reason,"error",3200);
          if(port){ port.classList.add("invalid"); setTimeout(()=>port.classList.remove("invalid"),900); }
        }
      } else if(targetIsBackground(el)){
        // 拖线到空白处：弹出下拉菜单
        showDragMenu(e.clientX, e.clientY, connectFrom);
      } else {
        Canvas.toast("请连接到节点的输入端口","warn",1800);
      }
    }
    mode=null; start=null; nodeStart=null; connectFrom=null; moved=false;
  }

  // ====== 拖线到空白处下拉菜单 ======
  function showDragMenu(sx, sy, fromInfo){
    closeDragMenu();
    const sNode = Canvas.store.state.nodes.find(n=>n.id===fromInfo.nodeId);
    if(!sNode) return;
    const handle = fromInfo.handle;
    const w = Canvas.view.screenToWorld(sx, sy);
    const items = getMenuItems(sNode, handle);
    if(!items){ return; } // 不显示菜单（已 toast 提示）

    dragMenu = Canvas.h("div",{class:"cv-drag-menu"});
    items.forEach(item=>{
      const btn = Canvas.h("button",{class:"cv-drag-menu-item",onclick:ev=>{
        ev.stopPropagation();
        const menuW = Canvas.view.screenToWorld(sx, sy);
        closeDragMenu();
        if(item.action) item.action(menuW.x, menuW.y, sNode);
      }});
      btn.appendChild(Canvas.h("span",{class:"cv-dm-ico"},item.icon||""));
      const labelWrap = Canvas.h("div",{});
      labelWrap.appendChild(Canvas.h("div",{class:"cv-dm-label"},item.label));
      if(item.desc) labelWrap.appendChild(Canvas.h("div",{class:"cv-dm-desc"},item.desc));
      btn.appendChild(labelWrap);
      dragMenu.appendChild(btn);
    });
    Canvas.dom.root.appendChild(dragMenu);
    const rr = Canvas.dom.root.getBoundingClientRect();
    let mx = sx - rr.left, my = sy - rr.top;
    // 防止超出右/下边界
    dragMenu.style.left = mx + "px";
    dragMenu.style.top = my + "px";
    // 下一个 tick 校正溢出
    requestAnimationFrame(()=>{
      if(!dragMenu) return;
      const dr = dragMenu.getBoundingClientRect();
      if(dr.right > rr.right) dragMenu.style.left = (rr.right - dr.width - 8) + "px";
      if(dr.bottom > rr.bottom) dragMenu.style.top = (rr.bottom - dr.height - 8) + "px";
    });
    // 点击画布空白或按 Esc 关闭菜单
    setTimeout(()=>{
      document.addEventListener("mousedown", closeDragMenuOnce, {once:true});
    },0);
  }

  function closeDragMenuOnce(e){
    if(dragMenu && !dragMenu.contains(e.target)){ closeDragMenu(); }
    else if(dragMenu && dragMenu.contains(e.target)){
      // 点击菜单内部时重新监听
      setTimeout(()=>{ document.addEventListener("mousedown", closeDragMenuOnce, {once:true}); },0);
    }
  }

  function closeDragMenu(){
    if(dragMenu){ dragMenu.remove(); dragMenu=null; }
    document.removeEventListener("mousedown", closeDragMenuOnce);
  }

  function getMenuItems(sNode, handle){
    // 视频素材 → AI拆解
    if(sNode.type==="video_source" && handle==="video"){
      return [{
        icon:"🔍", label:"AI拆解",
        desc:"调用 /api/analyze 生成分镜与结构报告",
        action:(wx, wy, src)=>{
          // 检查是否已有直接连接的 analyze 节点
          const s=Canvas.store.state;
          const existing = s.nodes.find(n=>{
            if(n.type!=="analyze") return false;
            return s.edges.some(e=>e.source===src.id && e.sourceHandle==="video" && e.target===n.id && e.targetHandle==="video");
          });
          if(existing){
            Canvas.store.select(existing.id);
            Canvas.toast("已有AI拆解节点，已选中","warn");
            return;
          }
          const node = Canvas.store.addNode("analyze", wx-90, wy-60, {title:"AI拆解"});
          Canvas.store.addEdge(src.id, "video", node.id, "video");
          Canvas.toast("已创建AI拆解节点并自动连线","ok");
        }
      }];
    }
    // AI拆解 → 六种裂变策略 + auto_rewrite
    if(sNode.type==="analyze" && handle==="storyboard"){
      const sb = sNode.data && sNode.data.storyboard;
      if(!Array.isArray(sb) || !sb.length){
        Canvas.toast("请先执行AI拆解","warn");
        return null;
      }
      // 接口失败时策略为空 → 显示不可操作提示，不用硬编码继续运行
      if(!Canvas.STRATEGIES || !Object.keys(Canvas.STRATEGIES).length){
        Canvas.toast("策略接口不可用，请检查后端服务后刷新页面","error",4000);
        return null;
      }
      const items = [];
      const seenKeys = new Set(); // 防重复保护：即使接口返回重复策略ID也只出现一次
      Object.keys(Canvas.STRATEGIES).forEach(key=>{
        // auto_rewrite 在后面单独分组渲染，不在此处重复添加
        if(key === "auto_rewrite") return;
        // 防重复：同一策略ID只添加一次
        if(seenKeys.has(key)) return;
        seenKeys.add(key);
        const meta = Canvas.STRATEGIES[key];
        items.push({
          icon: meta.icon || "🧩",
          label: meta.name,
          desc: meta.summary,
          action:(wx, wy, src)=>{
            // 检查是否已有相同策略
            const s=Canvas.store.state;
            const existing = s.nodes.find(n=>{
              if(n.type!=="strategy") return false;
              if(n.data && n.data.strategy!==key) return false;
              return s.edges.some(e=>e.source===src.id && e.sourceHandle==="storyboard" && e.target===n.id && e.targetHandle==="storyboard");
            });
            if(existing){
              Canvas.store.select(existing.id);
              Canvas.toast("已有"+meta.name+"策略节点，已选中","warn");
              return;
            }
            // 创建策略节点
            const stratNode = Canvas.store.addNode("strategy", wx-90, wy-60, {
              title: meta.name, strategy: key, model: "picospark_video", count: 1, prompt: "",
            });
            // 自动连接 storyboard
            Canvas.store.addEdge(src.id, "storyboard", stratNode.id, "storyboard");
            // accepts_image：策略是否允许产品图（有则自动连接，无则不强求）
            // requires_image：策略是否必须提供产品图（仅在缺失且 accepts=true 时警告）
            if(meta.accepts_image){
              autoConnectProductImages(stratNode);
              const s2=Canvas.store.state;
              const hasUploadedImages = s2.nodes.some(n=>n.type==="image_ref" && n.data && (n.data.url || n.data.assetId));
              if(!hasUploadedImages && meta.requires_image){
                Canvas.toast("已创建策略节点，但请先上传产品图","warn",3000);
              } else if(hasUploadedImages){
                Canvas.toast("已创建"+meta.name+"策略并自动连接产品图","ok");
              } else {
                Canvas.toast("已创建"+meta.name+"策略节点（产品图可选）","ok");
              }
            } else {
              Canvas.toast("已创建"+meta.name+"策略节点","ok");
            }
          }
        });
      });
      // auto_rewrite 单独分组（主控自动化能力，不是原子策略）
      if(Canvas.STRATEGIES["auto_rewrite"]){
        const arMeta = Canvas.STRATEGIES["auto_rewrite"];
        items.push({
          icon: "✨",
          label: arMeta.name,
          desc: arMeta.summary,
          isAutoRewrite: true,
          action:(wx, wy, src)=>{
            const s=Canvas.store.state;
            const existing = s.nodes.find(n=>{
              if(n.type!=="strategy") return false;
              if(n.data && n.data.strategy!=="auto_rewrite") return false;
              return s.edges.some(e=>e.source===src.id && e.sourceHandle==="storyboard" && e.target===n.id && e.targetHandle==="storyboard");
            });
            if(existing){
              Canvas.store.select(existing.id);
              Canvas.toast("已有"+arMeta.name+"策略节点，已选中","warn");
              return;
            }
            const stratNode = Canvas.store.addNode("strategy", wx-90, wy-60, {
              title: arMeta.name, strategy: "auto_rewrite", model: "picospark_video", count: 1, prompt: "",
            });
            Canvas.store.addEdge(src.id, "storyboard", stratNode.id, "storyboard");
            autoConnectProductImages(stratNode);
            const s2=Canvas.store.state;
            const hasUploadedImages = s2.nodes.some(n=>n.type==="image_ref" && n.data && (n.data.url || n.data.assetId));
            if(arMeta.requires_image && !hasUploadedImages){
              Canvas.toast("已创建"+arMeta.name+"策略，但请先上传产品图","warn",3000);
            } else {
              Canvas.toast("已创建"+arMeta.name+"策略并自动连接产品图","ok");
            }
          }
        });
      }
      return items;
    }
    // 策略 → 剪辑工作台（新流程收束入口）
    if(sNode.type==="strategy" && handle==="plan"){
      var plan = sNode.data && sNode.data.plan;
      if(!plan || !plan.plan_id){
        Canvas.toast("请先填写目标原料或连接产品图，并生成裂变计划。","warn",4000);
        return null;
      }
      return [{
        icon:"✂️", label:"剪辑工作台",
        desc:"从裂变计划收束为单一剪辑工作台节点；每段分镜生成/复用/预览统一在工作台内部完成。",
        action:(wx, wy, src)=>{
          Canvas.actions.createOrSyncWorkbenchAtPosition(src, wx, wy);
        }
      }];
    }
    // 其他有意义的紫色输出端口：提示暂不支持
    var meta = Canvas.NODE_TYPES[sNode.type] || {};
    var outputs = meta.outputs || [];
    var portDef = outputs.find(function(p){ return p.id === handle; });
    if(portDef){
      Canvas.toast("该节点暂不支持继续创建流程","warn",2500);
      return null;
    }
    return null;
  }

  // 自动连接当前画布中所有已上传成功的产品图到策略节点的 image 端口
  function autoConnectProductImages(stratNode){
    const s=Canvas.store.state;
    s.nodes.forEach(n=>{
      if(n.type==="image_ref" && n.data && (n.data.url || n.data.assetId)){
        // 不重复连
        const exists = s.edges.some(e=>e.source===n.id && e.sourceHandle==="image" && e.target===stratNode.id && e.targetHandle==="image");
        if(!exists){
          Canvas.store.addEdge(n.id, "image", stratNode.id, "image");
        }
      }
    });
  }

  function onFileDrop(e){
    e.preventDefault();
    const qcData=e.dataTransfer.getData("application/x-cv-qcvideo");
    if(qcData){
      const w=Canvas.view.screenToWorld(e.clientX,e.clientY);
      let video; try{ video=JSON.parse(qcData); }catch(err){ return; }
      Canvas.toast("正在从千川素材库导入参考视频…","ok",1500);
      Canvas.api.qianchuanImport(video.video_id).then(r=>{
        if(r&&r.status==="ok"&&r.asset_id&&r.url){
          const meta=r.video||video;
          Canvas.store.addNode("video_source", w.x, w.y, { name:r.name||meta.title||video.title||("千川素材 "+video.video_id), url:r.url, assetId:r.asset_id, videoPath:r.videoPath||("/asset:"+r.asset_id), previewUrl:r.url, _previewUrl:r.url, size:r.size, mime:r.mime, kind:"video", source:"qianchuan", videoId:video.video_id, localOnly:false, title:"千川视频 · "+(meta.title||video.title||video.video_id) });
          Canvas.toast("已从千川导入视频到画布","ok");
        } else { Canvas.toast((r&&r.message)||"千川视频导入失败","error"); }
      }).catch(err=>Canvas.toast("千川导入异常："+err.message,"error"));
      return;
    }
    const items=e.dataTransfer.files; if(!items||!items.length) return;
    const w=Canvas.view.screenToWorld(e.clientX,e.clientY);
    Array.from(items).forEach(file=>{
      if(file.type.startsWith("video/")){
        const url=URL.createObjectURL(file);
        Canvas.store.addNode("video_source", w.x, w.y, { name:file.name, previewUrl:url, _previewUrl:url, localOnly:true, kind:"video", size:file.size, mime:file.type, title:"视频素材 · "+file.name });
        Canvas.toast("已拖入视频（本地预览，未上传，未修改原文件）","ok");
      } else if(file.type.startsWith("image/")){
        const url=URL.createObjectURL(file);
        Canvas.store.addNode("image_ref", w.x+30, w.y+30, { name:file.name, previewUrl:url, _previewUrl:url, localOnly:true, kind:"image", size:file.size, mime:file.type, title:"产品图 · "+file.name });
        Canvas.toast("已拖入产品图（本地预览，未上传，未修改原文件）","ok");
      }
    });
  }

  function onKeyDown(e){
    if(e.target && /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if(e.code==="Escape"){ closeDragMenu(); _closeEdgeContextMenu(); Canvas.store.clearSel(); return; }
    if(e.code==="Space"){ spaceDown=true; e.preventDefault(); return; }
    const ctrl=e.ctrlKey||e.metaKey;
    if(ctrl && e.key.toLowerCase()==="z"){ e.preventDefault(); Canvas.store.undo(); Canvas.view.render(); return; }
    if(ctrl && (e.key.toLowerCase()==="y" || (e.shiftKey&&e.key.toLowerCase()==="z"))){ e.preventDefault(); Canvas.store.redo(); Canvas.view.render(); return; }
    if(ctrl && e.key.toLowerCase()==="a"){ e.preventDefault(); Canvas.store.selectMany(Canvas.store.state.nodes.map(n=>n.id)); return; }
    if(ctrl && e.key.toLowerCase()==="c"){ Canvas._clipboard=Canvas.store.selected(); return; }
    if(ctrl && e.key.toLowerCase()==="v" && Canvas._clipboard&&Canvas._clipboard.length){ Canvas.store.duplicateNodes(new Set(Canvas._clipboard)); return; }
    if(e.key==="Delete"||e.key==="Backspace"){
      e.preventDefault();
      const sel=Canvas.store.selected();
      if(!sel.length) return;
      // Separate node IDs from edge IDs
      const nodeIds=sel.filter(id=>Canvas.store.state.nodes.some(n=>n.id===id));
      const edgeIds=sel.filter(id=>Canvas.store.state.edges.some(ed=>ed.id===id));
      // Check if any automation edge is being deleted while workflow is running
      if(edgeIds.length){
        var runningEdge=Canvas.store.state.edges.find(function(ed){ return edgeIds.indexOf(ed.id)>=0 && ed.kind===Canvas.EDGE_KIND.AUTOMATION && Canvas.automation && Canvas.automation.isRunning && Canvas.automation.isRunning(); });
        if(runningEdge){
          Canvas.toast("当前流程正在执行，请等待完成后调整连接","warn",3000);
          return;
        }
      }
      if(nodeIds.length) Canvas.store.removeNodes(nodeIds);
      edgeIds.forEach(id=>Canvas.store.removeEdge(id));
      if(edgeIds.length){ Canvas.store.saveNow && Canvas.store.saveNow(); Canvas.view.render(); }
    }
  }
  function onKeyUp(e){ if(e.code==="Space") spaceDown=false; }

  return { attach, onNodeMouseDown, onPortMouseDown, onEdgeMouseDown, closeDragMenu, _closeEdgeContextMenu };
})();
