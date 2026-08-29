/* 画布状态机：节点/边/视口/选择、撤销重做、按项目持久化（debounce+原子写） */
"use strict";
const Canvas = window.Canvas = window.Canvas || {};

Canvas.store = (function(){
  const state = {
    projectId:null, name:"未命名画布",
    viewport:{x:0,y:0,zoom:1},
    nodes:[], edges:[],
    selectedIds:new Set(),
    dirty:false, saveStatus:"saved", saveTimer:null,
    capabilities:null, // null=未加载, {status,capabilities:{...}}=已加载
    undo:[], redo:[], maxUndo:60,
  };
  let renderFn = ()=>{};
  let saveFn = ()=>Promise.resolve();
  let seq = 1;

  function uid(p){ return p + Date.now().toString(36) + (seq++).toString(36) + Math.random().toString(36).slice(2,5); }

  function snapshot(){
    return { nodes: JSON.parse(JSON.stringify(state.nodes.map(stripTransient))), edges: JSON.parse(JSON.stringify(state.edges)) };
  }
  function stripTransient(n){
    const d = Object.assign({}, n.data||{});
    delete d._previewUrl; // 会话级 object URL 不持久化
    // previewUrl 可能是 blob: 会话预览，不写入 JSON；持久化资产用 url 字段
    delete d.previewUrl;
    // videoPath 仅在为受控 /asset:<32hex> token 时保留；本机绝对路径/blob/data 不持久化
    if(typeof d.videoPath==="string" && /^\/asset:[0-9a-f]{32}$/.test(d.videoPath)){
      // 受控 token，保留（刷新后仍可经 resolver 解析为真实文件）
    } else {
      delete d.videoPath;
    }
    return {id:n.id,type:n.type,x:n.x,y:n.y,data:d,collapsed:!!n.collapsed};
  }
  function pushUndo(){
    state.undo.push(snapshot()); if(state.undo.length>state.maxUndo) state.undo.shift();
    state.redo = [];
  }
  function applySnapshot(s){
    state.nodes = s.nodes.map(n=>Object.assign({},n,{data:Object.assign({},n.data)}));
    state.edges = s.edges.map(e=>Object.assign({},e));
    state.selectedIds = new Set();
  }
  function changed(){ renderFn(); markDirty(); }

  function markDirty(){
    state.dirty = true;
    state.saveStatus = "dirty";
    if(state.saveTimer) clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(doSave, 900);
    renderFn();
  }
  async function doSave(){
    if(!state.projectId) return;
    state.saveStatus = "saving"; renderFn();
    try{
      const doc = { name:state.name, viewport:state.viewport, nodes: state.nodes.map(stripTransient), edges: state.edges.map(e=>({id:e.id,source:e.source,sourceHandle:e.sourceHandle,target:e.target,targetHandle:e.targetHandle,kind:e.kind||Canvas.EDGE_KIND.DATA})) };
      const r = await Canvas.api.saveProject(state.projectId, doc);
      if(r && r.status==="ok"){ state.dirty=false; state.saveStatus="saved"; state.name = (r.project&&r.project.name)||state.name; }
      else { state.saveStatus="error"; Canvas.toast&&Canvas.toast((r&&r.message)||"保存失败","error"); }
    }catch(e){ state.saveStatus="error"; Canvas.toast&&Canvas.toast("保存异常："+e.message,"error"); }
    renderFn();
  }



  // automation 边子集上的有向环检测（DFS + 递归栈）
  function _automationAdj(){
    const adj = {};
    state.edges.forEach(e=>{
      if(e.kind === Canvas.EDGE_KIND.AUTOMATION){
        if(!adj[e.source]) adj[e.source]=[];
        adj[e.source].push(e.target);
      }
    });
    return adj;
  }
  function _reachable(start, target, adj){
    if(start === target) return true;
    const visited = new Set();
    const stack = [start];
    while(stack.length){
      const n = stack.pop();
      if(visited.has(n)) continue;
      visited.add(n);
      for(const nb of (adj[n]||[])){ if(nb === target) return true; if(!visited.has(nb)) stack.push(nb); }
    }
    return false;
  }
  function _wouldCreateAutomationCycle(source, target){
    // 加入 source->target 后形成环 ⟺ target 已能到达 source
    const adj = _automationAdj();
    return _reachable(target, source, adj);
  }
  function _detectAutomationCycle(){
    // DFS 染色法：gray 表示在当前递归栈上，遇到 gray 即有环
    const adj = _automationAdj();
    const WHITE=0, GRAY=1, BLACK=2;
    const color = {};
    const nodes = new Set();
    state.edges.forEach(e=>{ if(e.kind===Canvas.EDGE_KIND.AUTOMATION){ nodes.add(e.source); nodes.add(e.target); } });
    function dfs(u){
      color[u] = GRAY;
      for(const v of (adj[u]||[])){
        if(color[v] === GRAY) return true;
        if(!color[v] && dfs(v)) return true;
      }
      color[u] = BLACK;
      return false;
    }
    for(const n of nodes){ if(!color[n]){ if(dfs(n)) return true; } }
    return false;
  }

  return {
    state,
    setRender(fn){ renderFn = fn; },
    setSaveFn(fn){ saveFn = fn; },
    saveNow(){ if(state.saveTimer) clearTimeout(state.saveTimer); return doSave(); },
    markDirty,
    getSaveStatus(){ return state.saveStatus; },
    isDirty(){ return state.dirty; },

    async init(){
      // 恢复上次项目或新建
      let lastId = null;
      try{ lastId = localStorage.getItem("cv:lastProject"); }catch(e){}
      if(lastId){
        const r = await Canvas.api.getProject(lastId);
        if(r && r.status==="ok" && r.project){ this.loadProject(r.project); return; }
      }
      const r2 = await Canvas.api.listProjects();
      const list = (r2&&r2.projects)||[];
      if(list.length){
        const r3 = await Canvas.api.getProject(list[0].project_id);
        if(r3 && r3.status==="ok" && r3.project){ this.loadProject(r3.project); return; }
      }
      await this.newProject("fission studio 画布");
    },
    loadProject(doc){
      state.projectId = doc.project_id; state.name = doc.name||"未命名画布";
      state.viewport = doc.viewport||{x:0,y:0,zoom:1};
      state.schemaVersion = doc.schema_version||1;
      state.nodes = (doc.nodes||[]).map(n=>Object.assign({},n,{data:Object.assign({},n.data)}));
      state.edges = (doc.edges||[]).map(e=>Object.assign({},e));
      // === 旧布局迁移：删除废弃的 result 节点，为 strategy 补建 audio_workbench ===
      var _migrated = false;
      // 1. 删除 result 节点及其连线
      var _resultIds = state.nodes.filter(function(n){ return n.type==="result"; }).map(function(n){ return n.id; });
      if(_resultIds.length){
        var _resultSet = new Set(_resultIds);
        state.nodes = state.nodes.filter(function(n){ return !_resultSet.has(n.id); });
        state.edges = state.edges.filter(function(e){ return !_resultSet.has(e.source) && !_resultSet.has(e.target); });
        _migrated = true;
      }
      // 2. 为每个 strategy 节点补建 audio_workbench
      state.nodes.forEach(function(n){
        if(n.type !== "strategy") return;
        var _hasAw = state.edges.some(function(e){
          return e.source===n.id && e.sourceHandle==="plan" &&
            state.nodes.some(function(t){ return t.id===e.target && t.type==="audio_workbench"; });
        });
        if(_hasAw) return;
        var _hasWb = state.edges.some(function(e){
          return e.source===n.id && e.sourceHandle==="plan" &&
            state.nodes.some(function(t){ return t.id===e.target && t.type==="editing_workbench"; });
        });
        if(!_hasWb && !(n.data && n.data.plan && n.data.plan.plan_id)) return;
        var _awId = "aw_" + Date.now() + "_" + Math.random().toString(36).slice(2,8);
        state.nodes.push({
          id: _awId, type: "audio_workbench", x: (n.x||0)+280, y: (n.y||0)+220,
          data: {
            title: "配音工作台", plan_id: "",
            generationShots: [],
            generationSettings: { model: "picospark_video", aspect_ratio: "9:16", failure_strategy: "stop_on_error" },
            audioMode: "reuse_original",
            subtitleMode: "preserve_original",
            edl: (Canvas.actions && Canvas.actions.createDefaultEdl) ? Canvas.actions.createDefaultEdl() : { subtitles: [] },
            is_rebuild: (n.data && n.data.strategy === "rebuild"),
          }
        });
        state.edges.push({
          id: "e_" + Date.now() + "_" + Math.random().toString(36).slice(2,8),
          source: _hasWb ? (state.edges.find(function(e){ return e.source===n.id && e.sourceHandle==="plan" && state.nodes.some(function(t){ return t.id===e.target && t.type==="editing_workbench"; }); })||{}).target || n.id : n.id,
          sourceHandle: _hasWb ? "master" : "plan",
          target: _awId, targetHandle: _hasWb ? "master" : "plan",
          kind: Canvas.EDGE_KIND ? Canvas.EDGE_KIND.DATA : "data",
        });
        if(_hasWb){
          var _wbEdge = state.edges.find(function(e){ return e.source===n.id && e.sourceHandle==="plan" && state.nodes.some(function(t){ return t.id===e.target && t.type==="editing_workbench"; }); });
          if(_wbEdge){
            var _wbNode = state.nodes.find(function(t){ return t.id===_wbEdge.target; });
            if(_wbNode && _wbNode.data){
              var _awNode = state.nodes.find(function(t){ return t.id===_awId; });
              if(_awNode) _awNode.data.plan_id = _wbNode.data.plan_id || "";
            }
          }
        }
        _migrated = true;
      });
      // 3. v1.0.8 修复：为 rebuild（一键复刻）strategy 节点补 image_ref→strategy 边
      //    旧模板 tplrebuild001 缺这条边，导致产品图传不到 strategy 节点（v1.0.8 模板已修）
      state.nodes.forEach(function(strat){
        if(strat.type !== "strategy") return;
        if((strat.data && strat.data.strategy) !== "rebuild") return;
        // 找上游 image_ref 节点（按位置：x 小于 strategy 的）
        var _ir = state.nodes.find(function(n){
          return n.type === "image_ref" && (n.x||0) < (strat.x||0);
        });
        if(!_ir) return;
        // 是否已有 image_ref→strategy 边
        var _hasEdge = state.edges.some(function(e){
          return e.source === _ir.id && e.target === strat.id;
        });
        if(_hasEdge) return;
        state.edges.push({
          id: "e_rebuild_mig_" + Date.now() + "_" + Math.random().toString(36).slice(2,8),
          source: _ir.id, sourceHandle: "image",
          target: strat.id, targetHandle: "image",
          kind: Canvas.EDGE_KIND ? Canvas.EDGE_KIND.DATA : "data",
        });
        _migrated = true;
      });
      if(_migrated){ state.dirty = true; state.saveStatus = "unsaved"; }
      state.selectedIds = new Set(); state.undo=[]; state.redo=[]; state.dirty=false; state.saveStatus="saved";
      try{ localStorage.setItem("cv:lastProject", state.projectId); }catch(e){}
      renderFn();
      Canvas.toast&&Canvas.toast("已恢复画布："+state.name,"ok");
    },
    async newProject(name){
      const r = await Canvas.api.createProject(name||"未命名画布");
      if(r && r.status==="ok" && r.project){
        const p = r.project;
        const hasVideo = (p.nodes||[]).some(n=>n.type==="video_source");
        const hasImage = (p.nodes||[]).some(n=>n.type==="image_ref");
        if(!hasVideo || !hasImage){
          Canvas.toast&&Canvas.toast("画布初始化失败：缺少初始素材节点","error",4000);
          return;
        }
        this.loadProject(p);
      }
      else { Canvas.toast&&Canvas.toast((r&&r.message)||"新建项目失败","error"); }
    },
    async switchProject(id){
      const r = await Canvas.api.getProject(id);
      if(r && r.status==="ok" && r.project){ this.loadProject(r.project); }
      else { Canvas.toast&&Canvas.toast((r&&r.message)||"打开项目失败","error"); }
    },
    async refreshProjectList(){ return (await Canvas.api.listProjects()).projects||[]; },
    async deleteProject(projectId){
      // v1.0.14.4: 可选 projectId — 缺省时删当前画布
      const pid=projectId||state.projectId;
      if(!pid){ Canvas.toast&&Canvas.toast("没有可删除的项目","warn"); return []; }
      const isCurrent=!projectId||projectId===state.projectId;
      const r=await Canvas.api.deleteProject(pid);
      if(r&&r.status==="ok"){ Canvas.toast&&Canvas.toast("已删除项目："+(r.name||pid.slice(0,8)),"ok"); }
      else { Canvas.toast&&Canvas.toast((r&&r.message)||"删除失败","error"); return []; }
      // 刷新 projects 列表（不论删的是不是当前画布）
      const list=await this.refreshProjectList();
      // 删的是当前画布 → 切到第一个；删的是非当前画布 → 当前不变
      if(isCurrent){
        try{ localStorage.removeItem("cv:lastProject"); }catch(e){}
        if(list.length){ await this.switchProject(list[0].project_id); }
        else { await this.newProject("fission studio 画布"); }
      }
      return list;
    },

    // 节点
    addNode(type, x, y, dataExtra){
      pushUndo();
      const meta = Canvas.NODE_TYPES[type];
      const data = Object.assign({ title: meta?meta.label:"节点" }, dataExtra||{});
      const node = { id: uid("n"), type, x:Math.round(x), y:Math.round(y), data, collapsed:false };
      state.nodes.push(node); state.selectedIds = new Set([node.id]);
      changed(); return node;
    },
    removeNodes(ids){
      const set = new Set(ids);
      if(!set.size) return;
      pushUndo();
      state.nodes = state.nodes.filter(n=>!set.has(n.id));
      state.edges = state.edges.filter(e=>!set.has(e.source) && !set.has(e.target));
      state.selectedIds = new Set();
      changed();
    },
    duplicateNodes(ids){
      const src = state.nodes.filter(n=>ids.has(n.id));
      if(!src.length) return;
      pushUndo();
      const map = {};
      const newIds = new Set();
      src.forEach(n=>{
        const copy = JSON.parse(JSON.stringify(n));
        copy.id = uid("n"); copy.x = (n.x||0)+36; copy.y=(n.y||0)+36;
        copy.data = Object.assign({}, copy.data, { title:(n.data&&n.data.title||Canvas.NODE_TYPES[n.type].label)+" 副本" });
        map[n.id] = copy.id; newIds.add(copy.id); state.nodes.push(copy);
      });
      // 仅复制节点配置与已有结果引用，不自动触发生成：不复制边（避免自动执行链路）
      state.selectedIds = newIds;
      changed();
      Canvas.toast&&Canvas.toast("已复制 "+src.length+" 个节点（仅配置与引用，未触发生成）","ok");
    },
    updateNode(id, patch){
      const n = state.nodes.find(x=>x.id===id); if(!n) return;
      pushUndo();
      n.data = Object.assign({}, n.data, patch);
      if(patch.x!=null) n.x = patch.x;
      if(patch.y!=null) n.y = patch.y;
      if(patch.collapsed!=null) n.collapsed = patch.collapsed;
      changed();
    },
    moveNodes(ids, dx, dy){
      if(!ids.size) return;
      // 移动不逐次 pushUndo，由拖拽开始时 pushUndo 一次（interact 处理）
      state.nodes.forEach(n=>{ if(ids.has(n.id)){ n.x=Math.round((n.x||0)+dx); n.y=Math.round((n.y||0)+dy); } });
      changed();
    },
    setNodePos(id,x,y){
      const n = state.nodes.find(z=>z.id===id); if(!n) return;
      n.x=Math.round(x); n.y=Math.round(y); changed();
    },
    // 边
    addEdge(source,sourceHandle,target,targetHandle, kind){
      const sNode = state.nodes.find(n=>n.id===source);
      const tNode = state.nodes.find(n=>n.id===target);
      const edgeKind = kind || Canvas.EDGE_KIND.DATA;
      if(edgeKind === Canvas.EDGE_KIND.AUTOMATION){
        // 橙色 automation 边：走独立的校验与环检测，与紫色数据边完全分离
        const v = Canvas.validAutomationConnection(sNode, sourceHandle, tNode, targetHandle);
        if(!v.ok) return {ok:false, reason:v.reason};
        if(state.edges.some(e=>e.kind===Canvas.EDGE_KIND.AUTOMATION && e.source===source&&e.sourceHandle===sourceHandle&&e.target===target&&e.targetHandle===targetHandle))
          return {ok:false, reason:"该自动化连线已存在"};
        // 有向环检测：加入后不能形成环
        if(_wouldCreateAutomationCycle(source, target))
          return {ok:false, reason:"该自动化连线会形成有向环，已拒绝"};
        pushUndo();
        state.edges.push({ id:uid("e"), source, sourceHandle, target, targetHandle, kind:Canvas.EDGE_KIND.AUTOMATION });
        changed(); return {ok:true};
      }
      // 紫色数据/语义边：沿用旧 validConnection（不破坏）
      const v = Canvas.validConnection(sNode, sourceHandle, tNode, targetHandle);
      if(!v.ok) return {ok:false, reason:v.reason};
      if(state.edges.some(e=>(e.kind===Canvas.EDGE_KIND.DATA||!e.kind) && e.source===source&&e.sourceHandle===sourceHandle&&e.target===target&&e.targetHandle===targetHandle))
        return {ok:false, reason:"该连线已存在"};
      pushUndo();
      state.edges.push({ id:uid("e"), source, sourceHandle, target, targetHandle, kind:Canvas.EDGE_KIND.DATA });
      // v3 持久化精简：plan 边连接时只同步 plan_id（不复制完整 plan，仅 strategy 持有完整 plan）。
      // 新流程：strategy.plan 拖线不再自动创建散落 shot 节点；只有目标为旧 shot 节点时才兼容性同步。
      // 目标为 editing_workbench 时同步 plan_id 并触发 workbench 内部 generationShots 同步。
      if(sourceHandle==="plan" && targetHandle==="plan" && sNode && sNode.data){
        const sPlanId = (sNode.data.plan && sNode.data.plan.plan_id) || sNode.data.plan_id;
        if(sPlanId && tNode && tNode.data && tNode.data.plan_id !== sPlanId){
          tNode.data = Object.assign({}, tNode.data||{}, {plan_id:sPlanId});
        }
        // 新流程收束：strategy.plan -> editing_workbench.plan 触发工作台内部 generationShots 同步
        if(sNode.type==="strategy" && tNode && tNode.type==="editing_workbench" &&
           Canvas.actions && Canvas.actions.createOrSyncWorkbenchFromPlan){
          setTimeout(function(){ try{ Canvas.actions.createOrSyncWorkbenchFromPlan(sNode, tNode); }catch(_){} }, 0);
        }
        // 兼容旧项目：strategy.plan -> 旧 shot 节点时才同步该旧节点（不再创建新 shot 节点）
        if(sNode.type==="strategy" && tNode && tNode.type==="shot" &&
           Canvas.actions && Canvas.actions.reconcileShotNodesFromPlan){
          setTimeout(function(){ try{ Canvas.actions.reconcileShotNodesFromPlan(sNode); }catch(_){} }, 0);
        }
      }
      changed(); return {ok:true};
    },
    addAutomationEdge(source, target){ return this.addEdge(source, Canvas.AUTOMATION_PORT, target, Canvas.AUTOMATION_PORT, Canvas.EDGE_KIND.AUTOMATION); },
    // 环检测：automation 边子集上是否有向环
    hasAutomationCycle(){ return _detectAutomationCycle(); },
    // automation 边集合
    automationEdges(){ return state.edges.filter(e=>e.kind===Canvas.EDGE_KIND.AUTOMATION); },
    // data 边集合
    dataEdges(){ return state.edges.filter(e=>e.kind!==Canvas.EDGE_KIND.AUTOMATION); },
    removeEdge(id){ pushUndo(); state.edges = state.edges.filter(e=>e.id!==id); changed(); if(state.autoSave!==false) this.saveNow(); },
    removeEdgesForNode(id){ state.edges = state.edges.filter(e=>e.source!==id && e.target!==id); },
    // 自动化状态：node.data.auto ∈ idle/queued/running/succeeded/failed/skipped
    setAutoState(nodeId, st){
      const n = state.nodes.find(x=>x.id===nodeId); if(!n) return;
      n.data = Object.assign({}, n.data||{}, {auto:st});
      changed();
    },
    getAutoState(nodeId){ const n=state.nodes.find(x=>x.id===nodeId); return (n&&n.data&&n.data.auto)||Canvas.AUTO_STATE.IDLE; },

    // 选择
    select(id, add){ if(add){ state.selectedIds.has(id)?state.selectedIds.delete(id):state.selectedIds.add(id); } else { state.selectedIds = new Set([id]); } renderFn(); },
    selectMany(ids){ state.selectedIds = new Set(ids); renderFn(); },
    clearSel(){ state.selectedIds = new Set(); renderFn(); },
    selected(){ return Array.from(state.selectedIds); },

    // 视口
    setViewport(v){ state.viewport = Object.assign({}, state.viewport, v); renderFn(); },
    panBy(dx,dy){ state.viewport.x+=dx; state.viewport.y+=dy; renderFn(); },
    zoomTo(zoom, cx, cy){
      const z = Math.max(0.25, Math.min(2.2, zoom));
      state.viewport.zoom = z; renderFn();
    },
    resetView(){ state.viewport = {x:0,y:0,zoom:1}; renderFn(); },
    fitView(){
      if(!state.nodes.length){ this.resetView(); return; }
      let minx=1e9,miny=1e9,maxx=-1e9,maxy=-1e9;
      state.nodes.forEach(n=>{ minx=Math.min(minx,n.x); miny=Math.min(miny,n.y); maxx=Math.max(maxx,n.x+200); maxy=Math.max(maxy,n.y+120); });
      const pad=60; const w=maxx-minx+pad*2, h=maxy-miny+pad*2;
      const root = Canvas.dom.root; const rw=root.clientWidth-80, rh=root.clientHeight-120;
      const z = Math.max(0.25, Math.min(1.4, Math.min(rw/Math.max(w,1), rh/Math.max(h,1))));
      state.viewport = { x: -(minx - pad), y: -(miny - pad), zoom: z };
      renderFn();
    },
    // 撤销重做
    undo(){ if(!state.undo.length) return; state.redo.push(snapshot()); applySnapshot(state.undo.pop()); changed(); },
    redo(){ if(!state.redo.length) return; state.undo.push(snapshot()); applySnapshot(state.redo.pop()); changed(); },
    canUndo(){ return state.undo.length>0; },
    canRedo(){ return state.redo.length>0; },
    beginInteraction(){ pushUndo(); },
    // 自动布局
    autoLayout(){
      if(!state.nodes.length) return;
      pushUndo();
      const order = ["video_source","image_ref","analyze","strategy","confirm","task","result","shot","compose","editing_workbench"];
      const lanes = {};
      state.nodes.forEach(n=>{ const idx = order.indexOf(n.type)>=0?order.indexOf(n.type):order.length; (lanes[idx]=lanes[idx]||[]).push(n); });
      let x = 60;
      Object.keys(lanes).sort((a,b)=>a-b).forEach(k=>{
        let y = 60;
        lanes[k].forEach(n=>{ n.x=x; n.y=y; y+=150; });
        x += 280;
      });
      changed();
      this.fitView();
    },
    // 导出当前可持久化文档
    serialize(){ return { name:state.name, viewport:state.viewport, schema_version:state.schemaVersion||2, nodes: state.nodes.map(stripTransient), edges: state.edges.map(e=>({id:e.id,source:e.source,sourceHandle:e.sourceHandle,target:e.target,targetHandle:e.targetHandle,kind:e.kind||Canvas.EDGE_KIND.DATA})) }; },
    getProjectId(){ return state.projectId; },
    getName(){ return state.name; },
  };
})();
