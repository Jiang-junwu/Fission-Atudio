/* 画布面板：顶部工具栏、左侧千川抽屉、右侧属性面板、添加节点菜单 */
"use strict";
const Canvas = window.Canvas = window.Canvas || {};

Canvas.panel = (function(){
  let root=null, toolbar=null, drawer=null, drawerToggle=null, panel=null, addMenu=null;
  let projects=[]; let qcVideos=[]; let qcLoading=false; let qcDrawerOpen=true; let lastQcStatus=null;

  function build(){
    root=Canvas.dom.root;
    toolbar=Canvas.h("div",{class:"cv-toolbar"});
    buildToolbar(); root.appendChild(toolbar);
    drawer=Canvas.h("div",{class:"cv-drawer"+(qcDrawerOpen?"":" collapsed")});
    buildDrawer(); root.appendChild(drawer);
    drawerToggle=Canvas.h("button",{class:"cv-drawer-toggle",title:"折叠/展开千川抽屉",onclick:()=>{ qcDrawerOpen=!qcDrawerOpen; drawer.classList.toggle("collapsed",!qcDrawerOpen); drawerToggle.textContent=qcDrawerOpen?"◀":"▶"; }}, qcDrawerOpen?"◀":"▶");
    root.appendChild(drawerToggle);
    panel=Canvas.h("div",{class:"cv-panel"}); buildPanel(); root.appendChild(panel);
    // 抽屉初始加载千川
    refreshQianchuan();
    Canvas.api.strategies().then(r=>{ if(r&&r.status==="ok") Canvas._strategiesMeta=r.strategies; });
    Canvas.store.refreshProjectList().then(list=>{ projects=list; rebuildProjectSelect(); });
  }

  function buildToolbar(){
    toolbar.innerHTML="";
    // 顺序：生成服务状态 / 画布选择器 / +新建 / 保存 / 撤销 / 重做 / [弹性空白] / 运行自动 / 发布团队 / 自动布局 / 全屏
    // 1) 生成服务状态标签（紧凑，不撑高工具栏）
    var genStatus=Canvas.h("span",{class:"cv-gen-status-label available",style:"display:none",onclick:function(ev){
      ev.stopPropagation();
      if(Canvas.view&&Canvas.view.showStatusPopover){ Canvas.view.showStatusPopover(this); }
    }});
    genStatus.title="点击查看生成服务状态详情";
    toolbar.appendChild(genStatus);

    // 2) 自定义画布选择器（默认收起，点击展开；每项右侧有 × 删除按钮）
    var projWrap=Canvas.h("div",{class:"cv-project-wrap",style:"position:relative;display:flex;align-items:center;gap:6px;min-width:0"});
    var projBtn=Canvas.h("button",{class:"cv-project-btn",title:"切换画布项目"}, "");
    var projBtnLabel=Canvas.h("span",{class:"cv-project-btn__label"});
    var projBtnCount=Canvas.h("span",{class:"cv-project-btn__count"});
    projBtn.appendChild(projBtnLabel);
    projBtn.appendChild(projBtnCount);
    var projList=Canvas.h("div",{class:"cv-project-list"});
    var projBackdrop=Canvas.h("div",{class:"cv-project-backdrop"});
    projWrap.appendChild(projBtn);
    projWrap.appendChild(projList);
    projWrap.appendChild(projBackdrop);
    projList.style.display="none";
    projBackdrop.style.display="none";
    projBackdrop.addEventListener("click",function(){ closeProjList(); });
    function renderProjList(){
      projList.innerHTML="";
      projects.forEach(function(p){
        var item=Canvas.h("div",{class:"cv-project-list__item",role:"option",title:p.name});
        var nameArea=Canvas.h("span",{class:"cv-project-list__name",style:"flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:pointer"});
        nameArea.textContent=p.name+" · "+(p.node_count||0)+"节点";
        nameArea.addEventListener("click",function(){
          if(Canvas.store.getProjectId()!==p.project_id){
            Canvas.store.switchProject(p.project_id);
          }
          closeProjList();
        });
        var removeBtn=Canvas.h("button",{class:"cv-project-list__remove",title:"删除此画布", "aria-label":"删除画布："+p.name,onclick:function(ev){
          ev.stopPropagation();
          confirmDeleteProject(p);
        }});
        removeBtn.textContent="×";
        item.appendChild(nameArea);
        item.appendChild(removeBtn);
        projList.appendChild(item);
      });
    }
    function updateProjBtn(){
      var cur=projects.find(function(p){ return p.project_id===Canvas.store.getProjectId(); });
      projBtnLabel.textContent=cur?cur.name:"选择画布";
      var cnt=cur?(cur.node_count||0):(projects[0]?(projects[0].node_count||0):0);
      projBtnCount.textContent="· "+cnt+"节点";
    }
    function openProjList(){
      if(projects.length<2){ return; }
      renderProjList();
      projList.style.display="block";
      projBackdrop.style.display="block";
    }
    function closeProjList(){
      projList.style.display="none";
      projBackdrop.style.display="none";
    }
    projBtn.addEventListener("click",function(ev){
      ev.stopPropagation();
      if(projList.style.display==="none"){ openProjList(); } else { closeProjList(); }
    });
    // 画布选择器要可在窄屏缩窄：min-width 0
    projWrap.style.minWidth="0";
    projBtn.style.minWidth="0";
    toolbar.appendChild(projWrap);

    // 3) + 新建
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:async()=>{ const n=await Canvas.prompt("新画布项目名称","fission studio 画幔"); if(n){ await Canvas.store.newProject(n); projects=await Canvas.store.refreshProjectList(); rebuildProjectSelect(); } }},"＋ 新建"));

    // 4) 保存
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>Canvas.store.saveNow().then(()=>Canvas.view.render()),title:"保存 Ctrl+S"},"保存"));

    // 5) 撤销
    var undoBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:()=>{Canvas.store.undo();Canvas.view.render();},title:"撤销 Ctrl+Z"},"↶ 撤销");
    // 6) 重做
    var redoBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:()=>{Canvas.store.redo();Canvas.view.render();},title:"重做 Ctrl+Y"},"↷ 重做");
    toolbar.appendChild(undoBtn); toolbar.appendChild(redoBtn);

    // 弹性空白
    var sp=Canvas.h("div",{class:"cv-tb-spacer"}); toolbar.appendChild(sp);

    // 7) 运行自动流程
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn auto",onclick:()=>runAutomationDialog(),title:"运行橙色自动化流程"},"▶ 运行自动流程"));

    // 8) 发布团队工作流
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>saveToProjectManagementDialog(),title:"发布当前画布为团队工作流"},"📤 发布团队工作流"));

    // 9) 自动布局
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:function(){ Canvas.store.autoLayout(); } ,title:"自动布局"},"⌞ 自动布局"));

    // 10) 全屏
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:toggleFullscreen,title:"全屏"},"⛶ 全屏"));

    // 同步项目选择器按钮文字
    updateProjBtn();
  }

  function rebuildProjectSelect(){
    // v1.0.14.4: 项目选择器改用自定义 div + × 删除按钮；旧 <select> 元素若还在则移除
    var oldSel=document.getElementById("cv-project-sel");
    if(oldSel){ oldSel.remove(); }
    var projBtn=document.querySelector(".cv-project-btn");
    if(projBtn){
      // 刷新列表
      if(typeof renderProjList==="function"){ try{ renderProjList(); }catch(e){} }
      // 刷新按钮文字
      if(typeof updateProjBtn==="function"){ try{ updateProjBtn(); }catch(e){} }
    }
  }

  function closeProjList(){
    try{
      var projList=document.querySelector(".cv-project-list");
      var projBackdrop=document.querySelector(".cv-project-backdrop");
      if(projList){ projList.style.display="none"; }
      if(projBackdrop){ projBackdrop.style.display="none"; }
    }catch(e){}
  }

  function confirmDeleteProject(p){
    // 删除指定画布（可能不是当前画布）
    var warn=Canvas.h("div",{class:"cv-hint",style:"color:#ff6b6b;font-size:11px"}, "将永久删除项目「"+(p.name||p.project_id.slice(0,8))+"」及其视频库、镜头任务、剪辑工作台，不可恢复。");
    Canvas.modal({ title:"删除项目", body:Canvas.h("div",{},[warn]), buttons:[
      {label:"取消",onClick:function(){}},
      {label:"确认删除",onClick:function(){
        Canvas.store.deleteProject(p.project_id).then(function(list){
          // 删除项目后刷新本地 projects 列表（如果 store 已刷新则跳过）
          if(Array.isArray(list) && list.length>0){ projects=list; }
          else { Canvas.store.refreshProjectList().then(function(l){ projects=l||[]; }); }
          rebuildProjectSelect();
        });
      }},
    ]});
  }


  // 运行自动流程
  async function runAutomationDialog(){
    if(!Canvas.automation){ Canvas.toast("自动化模块未加载","error"); return; }
    const hasAuto = Canvas.store.automationEdges().length > 0;
    if(!hasAuto){ Canvas.toast("未连接任何橙色自动化边；请从节点底部橙色端口牵出执行依赖","warn",3600); return; }
    if(Canvas.store.hasAutomationCycle && Canvas.store.hasAutomationCycle()){
      Canvas.toast("automation 图存在有向环，无法运行","error"); return;
    }
    Canvas.toast("开始运行自动流程…","ok");
    try{ await Canvas.automation.runAutomation(); }catch(e){ Canvas.toast("自动流程异常："+e.message,"error"); }
  }

  // 发布团队工作流（从无限画布发布到项目管理）
  async function saveToProjectManagementDialog(){
    const doc = Canvas.store.serialize();
    if(!doc.nodes.length){ Canvas.toast("画布为空，无需发布工作流","warn"); return; }
    const nameIn=Canvas.h("input",{class:"cv-field-input",placeholder:"工作流名称",style:"width:100%;background:#171929;border:1px solid #2f3158;color:#e7e9f5;border-radius:7px;padding:7px 9px;font-size:12px;box-sizing:border-box"});
    nameIn.value = Canvas.store.getName() + " 工作流";
    const descIn=Canvas.h("textarea",{placeholder:"工作流说明（可选）",style:"width:100%;background:#171929;border:1px solid #2f3158;color:#e7e9f5;border-radius:7px;padding:7px 9px;font-size:12px;box-sizing:border-box;min-height:50px;resize:vertical"});
    const authorIn=Canvas.h("input",{class:"cv-field-input",placeholder:"作者名称",style:"width:100%;background:#171929;border:1px solid #2f3158;color:#e7e9f5;border-radius:7px;padding:7px 9px;font-size:12px;box-sizing:border-box;margin-top:6px"});
    // 流程模式选择
    const modeRow=Canvas.h("div",{style:"margin-top:8px"});
    modeRow.appendChild(Canvas.h("label",{style:"font-size:12px;font-weight:600;color:#cfd2ee;margin-right:12px"},"流程模式："));
    const radManual=Canvas.h("input",{type:"radio",name:"cv-wf-mode",value:"manual",style:"margin-right:4px"});
    radManual.checked=true;
    const radAuto=Canvas.h("input",{type:"radio",name:"cv-wf-mode",value:"automation",style:"margin-right:4px;margin-left:10px"});
    modeRow.appendChild(radManual); modeRow.appendChild(Canvas.h("span",{style:"font-size:11px;color:#cfd2ee;margin-right:4px"},"手动工作流"));
    modeRow.appendChild(radAuto); modeRow.appendChild(Canvas.h("span",{style:"font-size:11px;color:#cfd2ee"},"自动化工作流"));
    const modeHint=Canvas.h("div",{class:"cv-hint",style:"color:var(--muted);font-size:10px;margin-top:4px"}, "手动工作流：保存节点和数据连线，使用者手动执行各节点。\n自动化工作流：保存节点、数据连线和自动化连线，保存后可一键运行自动流程。");
    const tip=Canvas.h("div",{class:"cv-hint",style:"color:var(--muted);font-size:10px;margin-top:6px"}, "发布后自动剥离 Access-Token、广告主 ID、asset token、本地路径、blob/data URL、运行结果与私有媒体；只保留节点类型、必要配置、相对位置和两类边。手动模式不保存橙色自动化连线。同一工作流再次发布将产生新版本，旧版本保持不变。");
    const errBox=Canvas.h("div",{class:"cv-hint",style:"color:#ff6b6b;font-size:11px;margin-top:4px;display:none"});
    const m=Canvas.modal({
      title:"发布团队工作流",
      body: Canvas.h("div",{},[nameIn, descIn, authorIn, modeRow, modeHint, tip, errBox]),
      buttons:[
        {label:"取消",onClick:()=>{}},
        {label:"发布",onClick:async()=>{
          const name=nameIn.value.trim(); if(!name){ Canvas.toast("请填写工作流名称","warn"); return false; }
          const mode=document.querySelector('input[name="cv-wf-mode"]:checked');
          const workflowMode=mode?mode.value:"manual";
          // 前端预检（后端也会校验）
          if(workflowMode==="automation"){
            const autoEdges=doc.edges.filter(e=>e.kind==="automation");
            if(!autoEdges.length){ errBox.style.display="block"; errBox.textContent="自动化工作流需要至少一条橙色自动化连线"; return false; }
            if(Canvas.store.hasAutomationCycle && Canvas.store.hasAutomationCycle()){ errBox.style.display="block"; errBox.textContent="自动化连线存在有向环，无法保存"; return false; }
          }
          errBox.style.display="none";
          const r=await Canvas.api.publishWorkflow({name, description:descIn.value.trim(), author:authorIn.value.trim(), workflow_mode:workflowMode, doc});
          if(r&&r.status==="ok"){ Canvas.toast("工作流已发布："+(r.workflow&&r.workflow.name||name)+(r.workflow&&r.workflow.version?(" v"+r.workflow.version):""),"ok"); }
          else { errBox.style.display="block"; errBox.textContent=(r&&r.message)||"发布失败"; return false; }
        }},
      ],
    });
  }

  // 删除当前画布项目
  async function openDeleteProjectDialog(){
    const pid=Canvas.store.getProjectId();
    if(!pid){ Canvas.toast("请先选择项目","warn"); return; }
    const name=Canvas.store.getName();
    const warn=Canvas.h("div",{class:"cv-hint",style:"color:#ff6b6b;font-size:11px"}, "将永久删除当前项目「"+(name||pid.slice(0,8))+"」及其视频库、镜头任务、剪辑工作台，不可恢复。");
    Canvas.modal({ title:"删除项目", body:Canvas.h("div",{},[warn]), buttons:[
      {label:"取消",onClick:()=>{}},
      {label:"确认删除",onClick:()=>{ Canvas.store.deleteProject().then(list=>{ projects=list; rebuildProjectSelect(); }); }},
    ]});
  }
  async function reviseFromLibrary(pid, entryId){
    const r=await Canvas.api.libraryEntry(pid, entryId);
    if(!r||r.status!=="ok"||!r.entry){ Canvas.toast("读取视频库条目失败","error"); return; }
    const segs=r.entry.segments||[];
    if(!segs.length){ Canvas.toast("该条目无镜头","warn"); return; }
    // 把所有 segments 放回画布为 shot 节点，选中用户可重生成
    const baseX=120, baseY=120;
    const shotNodes=[];
    segs.forEach((s,i)=>{
      const shot=Canvas.store.addNode("shot", baseX, baseY+i*120, {
        title:"镜头"+s.shot_id+" · "+(s.processing||""),
        shotId:s.shot_id, shot_id:s.shot_id,
        start_time:s.start_time, end_time:s.end_time, duration:s.duration,
        timeRange:fmtTime(s.start_time)+"–"+fmtTime(s.end_time),
        processing:s.processing, status:s.status||"pending",
        source_ref:s.result_ref||"", result_ref:s.result_ref||"",
        version:s.version||1, has_person:!!s.has_person,
        audio_policy:s.audio_policy||"keep_original",
      });
      shotNodes.push(shot);
    });
    // 询问用户选中哪些镜头重生成
    const ids=segs.map(s=>s.shot_id).join(",");
    const inp=Canvas.h("input",{placeholder:"重生成的 shot_id（逗号分隔，如 1,3）",style:"width:100%;background:#171929;border:1px solid #2f3158;color:#e7e9f5;border-radius:7px;padding:7px 9px;font-size:12px;box-sizing:border-box"});
    Canvas.modal({title:"局部修改：选择重生成镜头", body:Canvas.h("div",{},[Canvas.h("div",{class:"cv-hint"},"可重生成镜头（产品在场即替换，不因人脸复用）："+ids), inp]), buttons:[
      {label:"取消",onClick:()=>{}},
      {label:"创建新版本",onClick:async()=>{
        const shotIds=inp.value.split(",").map(x=>parseInt(x.trim(),10)).filter(x=>!isNaN(x));
        if(!shotIds.length){ Canvas.toast("请输入要重生成的镜头 id","warn"); return false; }
        const rr=await Canvas.api.libraryRevise(pid, entryId, {shot_ids:shotIds});
        if(rr&&rr.status==="ok"){ Canvas.toast("已创建新版本 v"+rr.version+"，选中镜头待重生成，其余复用","ok"); }
        else Canvas.toast((rr&&rr.message)||"局部修改失败","error");
      }},
    ]});
  }
  function fmtTime(v){ const n=Number(v||0); return n.toFixed(2)+"s"; }
  function rebuildProjectSelect(){
    const sel=document.getElementById("cv-project-sel"); if(!sel) return;
    sel.innerHTML="";
    projects.forEach(p=>{ const o=Canvas.h("option",{value:p.project_id}, p.name+" · "+(p.node_count||0)+"节点"); if(p.project_id===Canvas.store.getProjectId()) o.selected=true; sel.appendChild(o); });
  }

  function toggleAddMenu(){
    if(addMenu && addMenu.parentNode){ addMenu.remove(); addMenu=null; return; }
    addMenu=Canvas.h("div",{class:"cv-add-menu"});
    // 添加节点菜单只保留用户可主动追加的节点；AI拆解/策略/工作台只能按拖线顺序产生
    addMenu.appendChild(Canvas.h("div",{class:"cv-am-group"},"添加节点"));
    addNodeItem(addMenu,"视频素材","video_source");
    addNodeItem(addMenu,"产品图","image_ref");
    root.appendChild(addMenu);
    // 定位到添加按钮下方
    const btns=toolbar.querySelectorAll("button"); const addBtn=Array.from(btns).find(b=>b.textContent.includes("添加节点"));
    if(addBtn){ const r=addBtn.getBoundingClientRect(), rr=root.getBoundingClientRect(); addMenu.style.top=(r.bottom-rr.top+4)+"px"; addMenu.style.left=(r.left-rr.left)+"px"; }
    setTimeout(()=>{ document.addEventListener("mousedown", closeAddMenuOnce, {once:true}); },0);
  }
  function closeAddMenuOnce(e){ if(addMenu && !addMenu.contains(e.target)){ addMenu.remove(); addMenu=null; } }
  function addNodeItem(menu,label,type,strategy){
    const btn=Canvas.h("button",{onclick:()=>{ addMenu.remove(); addMenu=null; addNodeCentered(type,strategy,label); }}, label);
    menu.appendChild(btn);
  }
  function addNodeCentered(type,strategy,label){
    const rect=Canvas.dom.stage.getBoundingClientRect();
    const w=Canvas.view.screenToWorld(rect.left+rect.width/2, rect.top+rect.height/2);
    const data={ title: label };
    if(type==="strategy"){ data.strategy=strategy; data.model="picospark_video"; data.count=1; data.prompt=""; }
    if(type==="result"){ data.status="待生成 · 演示"; data.real=null; data.shots=null; data.stateBadge={kind:"demo",text:"演示"}; }
    Canvas.store.addNode(type, w.x-90, w.y-60, data);
  }

  // ---------- 千川抽屉 ----------
  function buildDrawer(){
    drawer.innerHTML="";
    const head=Canvas.h("div",{class:"cv-drawer-head"});
    head.appendChild(Canvas.h("strong",{},"千川数据台 · 素材抽屉"));
    drawer.appendChild(head);
    const body=Canvas.h("div",{class:"cv-drawer-body"}); body.id="cv-drawer-body";
    drawer.appendChild(body);
  }
  async function refreshQianchuan(){
    const body=document.getElementById("cv-drawer-body"); if(!body) return;
    body.innerHTML='<div class="cv-empty">正在读取千川真实账户数据…</div>';
    qcLoading=true;
    try{
      const r=await Canvas.api.qianchuanDashboard(1,50);
      if(r&&r.status==="unconfigured"){ lastQcStatus="unconfigured"; renderQcConfig(body); return; }
      if(!r||r.status!=="ok"){ lastQcStatus="error"; body.innerHTML='<div class="cv-empty">'+escapeHtml((r&&r.message)||"千川数据读取失败")+'</div>'; return; }
      lastQcStatus="ok"; qcVideos=r.videos||[];
      renderQcConfigured(body, r);
    }catch(e){ lastQcStatus="error"; body.innerHTML='<div class="cv-empty">读取失败：'+escapeHtml(e.message)+'</div>'; }
    finally{ qcLoading=false; }
  }
  function renderQcConfig(body){
    body.innerHTML="";
    body.appendChild(Canvas.h("div",{class:"cv-empty",html:"未配置千川授权。这里不会显示演示或伪造数据。<br/>填写官方 Access-Token 与广告主 ID 后读取当前账户真实视频。"}));
    const cfg=Canvas.h("div",{class:"cv-config"});
    const adv=Canvas.h("input",{placeholder:"千川广告主 ID",id:"cv-qc-adv"});
    const tok=Canvas.h("input",{type:"password",placeholder:"Access-Token（仅本机）",id:"cv-qc-tok"});
    const btn=Canvas.h("button",{class:"cv-tb-btn"},"验证并连接");
    btn.addEventListener("click", async()=>{
      const a=document.getElementById("cv-qc-adv").value.trim();
      const t=document.getElementById("cv-qc-tok").value.trim();
      if(!a||!t){ Canvas.toast("请填写广告主 ID 与 Access-Token","warn"); return; }
      btn.disabled=true; btn.textContent="验证中…";
      const r=await Canvas.api.qianchuanConfig(a,t);
      btn.disabled=false; btn.textContent="验证并连接";
      if(r&&r.status==="ok"){ Canvas.toast("千川授权成功","ok"); document.getElementById("cv-qc-tok").value=""; await refreshQianchuan(); }
      else Canvas.toast((r&&r.message)||"授权失败","error");
    });
    cfg.appendChild(adv); cfg.appendChild(tok); cfg.appendChild(btn);
    body.appendChild(cfg);
  }
  function renderQcConfigured(body, r){
    body.innerHTML="";
    const sum=r.summary||{};
    const grid=Canvas.h("div",{class:"cv-qc-summary"});
    grid.appendChild(qcStat("账户视频", sum.video_total!=null?Canvas.compactNum(sum.video_total):"—"));
    grid.appendChild(qcStat("总播放", sum.metrics_available?Canvas.compactNum(sum.total_views):"—"));
    grid.appendChild(qcStat("总互动", sum.metrics_available?Canvas.compactNum(sum.total_interactions):"—"));
    grid.appendChild(qcStat("高潜爆款", sum.metrics_available?Canvas.compactNum(sum.high_potential_count):"—"));
    body.appendChild(grid);
    if(!sum.metrics_available) body.appendChild(Canvas.h("div",{class:"cv-muted",style:"font-size:10px;margin-bottom:8px"}, "当前素材接口未返回互动指标，仍可选择视频拖入画布。"));
    const tools=Canvas.h("div",{class:"cv-qc-tools"});
    const search=Canvas.h("input",{placeholder:"搜索当前账户视频…",oninput:renderWaterfall});
    const sort=Canvas.h("select",{onchange:renderWaterfall});
    [["viral","爆款分"],["views","播放量"],["interactions","互动量"],["newest","最新"]].forEach(o=>sort.appendChild(Canvas.h("option",{value:o[0]},o[1])));
    tools.appendChild(search); tools.appendChild(sort);
    const refresh=Canvas.h("button",{class:"cv-tb-btn",onclick:()=>refreshQianchuan()},"刷新");
    tools.appendChild(refresh);
    body.appendChild(tools);
    const wf=Canvas.h("div",{class:"cv-waterfall"}); wf.id="cv-qc-waterfall";
    body.appendChild(wf);
    renderWaterfall();
  }
  function qcStat(label,val){ return Canvas.h("div",{class:"cv-qc-stat"},[Canvas.h("small",{},label),Canvas.h("b",{},val)]); }
  function renderWaterfall(){
    const wf=document.getElementById("cv-qc-waterfall"); if(!wf) return;
    const q=(wf.previousElementSibling&&wf.previousElementSibling.querySelector("input")||{}).value; // search
    const searchEl=wf.parentElement.querySelector(".cv-qc-tools input");
    const sortEl=wf.parentElement.querySelector(".cv-qc-tools select");
    const query=(searchEl?searchEl.value:"").trim().toLowerCase();
    const sort=sortEl?sortEl.value:"viral";
    let list=qcVideos.filter(v=>!query||String(v.title||"").toLowerCase().includes(query)||String(v.video_id).includes(query));
    const valFor={viral:v=>v.viral_score==null?-1:v.viral_score,views:v=>Number(v.view_count)||0,interactions:v=>Number(v.interaction_count)||0,newest:v=>Date.parse(v.create_time||0)||0}[sort];
    list=list.slice().sort((a,b)=>valFor(b)-valFor(a));
    wf.innerHTML="";
    if(!list.length){ wf.appendChild(Canvas.h("div",{class:"cv-empty"},"当前账户没有可用视频素材")); return; }
    const selecting = !!Canvas._selectingVideoForNode;
    list.forEach((v,i)=>{
      const card=Canvas.h("div",{class:"cv-qc-card",draggable:selecting?undefined:"true","data-idx":i});
      const cover=Canvas.h("div",{class:"cv-qc-cover"}); const cu=Canvas.httpsUrl(v.cover_url); if(cu) cover.style.backgroundImage=`url("${cu}")`; cover.appendChild(document.createTextNode(Canvas.dur(v.duration)));
      const info=Canvas.h("div",{class:"cv-qc-info"});
      info.appendChild(Canvas.h("strong",{}, v.title||"未命名千川素材"));
      info.appendChild(Canvas.h("small",{}, v.metrics_available?("播放 "+Canvas.compactNum(v.view_count)+" · 互动 "+Canvas.compactNum(v.interaction_count)):"互动指标待同步"));
      card.appendChild(cover); card.appendChild(info);
      if(selecting){
        // 选择模式：显示"使用此视频"按钮，填充当前节点（不新增、不重复）；不启用拖拽
        const useBtn=Canvas.h("button",{class:"cv-qc-use-btn",onclick:ev=>{ ev.stopPropagation(); Canvas.actions.applyQianchuanToNode(v); }}, "使用此视频");
        card.appendChild(useBtn);
      } else {
        // 非选择模式：保留拖拽到空白画布以新建节点的能力
        card.addEventListener("dragstart",e=>{ e.dataTransfer.setData("application/x-cv-qcvideo", JSON.stringify(v)); card.classList.add("dragging"); });
        card.addEventListener("dragend",()=>card.classList.remove("dragging"));
      }
      wf.appendChild(card);
    });
  }
  function openDrawer(){
    if(qcDrawerOpen) return;
    qcDrawerOpen=true; drawer.classList.toggle("collapsed",false); drawerToggle.textContent="◀";
  }
  function exitSelectMode(){
    if(drawer){ drawer.classList.remove("selecting"); }
    renderWaterfall();
  }

  // ---------- 右侧属性面板 ----------
  function buildPanel(){
    panel.innerHTML="";
    panel.appendChild(Canvas.h("div",{class:"cv-panel-head",id:"cv-panel-head"},"属性面板"));
    const body=Canvas.h("div",{class:"cv-panel-body",id:"cv-panel-body"});
    panel.appendChild(body);
  }
  function renderPanel(){
    const body=document.getElementById("cv-panel-body"); if(!body) return;
    const sel=Canvas.store.selected();
    const nodeIds=sel.filter(id=>Canvas.store.state.nodes.some(n=>n.id===id));
    if(nodeIds.length!==1){ body.innerHTML='<div class="cv-panel-empty">选中一个节点编辑参数。<br/>支持多选后批量删除/复制。<br/>从节点右侧紫色端口拖线到空白处可创建下游节点。</div>'; return; }
    const node=Canvas.store.state.nodes.find(n=>n.id===nodeIds[0]);
    document.getElementById("cv-panel-head").textContent=(Canvas.NODE_TYPES[node.type]||{}).label+" · 参数";
    body.innerHTML="";
    body.appendChild(renderFields(node));
  }
  function renderFields(node){
    const d=node.data||{}; const box=Canvas.h("div");
    box.appendChild(Canvas.h("div",{class:"cv-field",html:`<label>节点</label><div class="cv-hint">${(Canvas.NODE_TYPES[node.type]||{}).desc||""}</div>`}));
    if(node.type==="video_source"||node.type==="image_ref"){
      box.appendChild(field("名称","title",d.title||"",v=>Canvas.store.updateNode(node.id,{title:v})));
      const btn=Canvas.h("button",{class:"cv-tb-btn",onclick:()=>Canvas.actions.offerUpload(node, node.type==="video_source"?"video":"image")}, (d.localOnly?"上传到服务器（持久化引用）":"重新上传"));
      box.appendChild(Canvas.h("div",{class:"cv-field"},[Canvas.h("label",{},(node.type==="video_source"?"视频":"图片")+"资产"), btn]));
      if(d.videoPath||d.url) box.appendChild(Canvas.h("div",{class:"cv-hint"},"服务器引用："+escapeHtml(d.videoPath||d.url)));
      else if(d.localOnly) box.appendChild(Canvas.h("div",{class:"cv-hint"},"仅本地预览，未上传；刷新后预览会丢失，但节点配置保留。"));
    } else if(node.type==="analyze"){
      box.appendChild(Canvas.h("div",{class:"cv-hint"}, "连线视频素材并点击节点上的「执行拆解」。结果将存储在本节点供策略使用。"));
      if(d.storyboard) box.appendChild(Canvas.h("div",{class:"cv-hint"},"已拆解 "+d.storyboard.length+" 镜。"));
    } else if(node.type==="strategy"){
      const sel=Canvas.h("select",{onchange:e=>{ const data={strategy:e.target.value}; Canvas.store.updateNode(node.id,data); }});
      Object.keys(Canvas.STRATEGIES).forEach(k=>{ const o=Canvas.h("option",{value:k},Canvas.STRATEGIES[k].name); if((d.strategy||"replace")===k) o.selected=true; sel.appendChild(o); });
      box.appendChild(Canvas.h("div",{class:"cv-field"},[Canvas.h("label",{},"裂变策略"), sel]));
      const csel=Canvas.h("select",{onchange:e=>Canvas.store.updateNode(node.id,{count:parseInt(e.target.value,10)})});
      [1,3,6].forEach(c=>{ const o=Canvas.h("option",{value:String(c)},c+"条"); if((d.count||1)===c) o.selected=true; csel.appendChild(o); });
      box.appendChild(Canvas.h("div",{class:"cv-field"},[Canvas.h("label",{},"生成条数"), csel]));
      box.appendChild(field("提示词补充","prompt",d.prompt||"",v=>Canvas.store.updateNode(node.id,{prompt:v}),"textarea"));
      if((d.strategy||"replace")==="material"){
        box.appendChild(field("源原料(可选)","sourceMaterial",(d.materialProfile&&d.materialProfile.source_material)||"",v=>{ const mp=Object.assign({},d.materialProfile||{},{source_material:v,target_material:(d.materialProfile&&d.materialProfile.target_material)||""}); Canvas.store.updateNode(node.id,{materialProfile:mp}); }));
        box.appendChild(field("目标原料(必填)","targetMaterial",(d.materialProfile&&d.materialProfile.target_material)||"",v=>{ const mp=Object.assign({},d.materialProfile||{},{target_material:v,source_material:(d.materialProfile&&d.materialProfile.source_material)||""}); Canvas.store.updateNode(node.id,{materialProfile:mp}); }));
        box.appendChild(Canvas.h("div",{class:"cv-hint"},"原料策略需连接产品图（产品图→本策略 image 输入），低置信镜头将进入人工确认。"));
      } else {
        var sMeta = Canvas.STRATEGIES[d.strategy||"replace"] || {summary:"",accepts_image:false,requires_image:false};
        var imgHint = sMeta.requires_image ? "（需要产品图）" : (sMeta.accepts_image ? "（产品图可选）" : "（不使用产品图）");
        box.appendChild(Canvas.h("div",{class:"cv-hint"}, sMeta.summary + imgHint));
      }
    } else if(node.type==="confirm"){
      box.append(...confirmFields(node));
    } else if(node.type==="task"){
      box.appendChild(Canvas.h("div",{class:"cv-field",html:`<label>状态</label><div class="cv-hint">${d.status||"待执行"}</div>`}));
      box.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>Canvas.actions.runTask(node)},"重新生成（费用提示）"));
      box.appendChild(Canvas.h("div",{class:"cv-hint"},"重新生成将调用 PicoSpark 视频模型，确认费用后逐镜生成并合成。"));
    } else if(node.type==="result"){
      box.appendChild(Canvas.h("div",{class:"cv-field",html:`<label>状态</label><div class="cv-hint">${d.status||"待生成"}</div>`}));
      if(d.real&&d.real.video_url){ box.appendChild(Canvas.h("a",{class:"cv-tb-btn",href:d.real.video_url,download:(d.real.title||"成片")+".mp4"},"下载成片")); }
      else box.appendChild(Canvas.h("div",{class:"cv-hint"},"无真实结果。当前为演示/待生成状态，未伪装生成成功。"));
    } else if(node.type==="editing_workbench"){
      var edl=d.edl||{};
      box.appendChild(Canvas.h("div",{class:"cv-hint"}, "镜头 "+(edl.shots||[]).length+" · 字幕 "+(edl.subtitles||[]).length+" · 渲染："+(d.renderStatus||"待渲染")));
      if(d.masterUrl) box.appendChild(Canvas.h("div",{class:"cv-hint"}, "成片："+escapeHtml(d.masterUrl)));
      if(d.renderError) box.appendChild(Canvas.h("div",{class:"cv-hint",style:"color:#ff6b6b"}, "错误："+escapeHtml(String(d.renderError).slice(0,80))));
      box.appendChild(Canvas.h("button",{class:"cv-tb-btn",style:"margin-left:6px",onclick:()=>Canvas.actions.runWorkbenchRender(node)},"渲染导出"));
    }
    box.appendChild(Canvas.h("button",{class:"cv-tb-btn",style:"margin-top:8px",onclick:()=>Canvas.store.duplicateNodes(new Set([node.id]))},"复制此节点"));
    box.appendChild(Canvas.h("button",{class:"cv-tb-btn danger",style:"margin-left:6px",onclick:()=>Canvas.store.removeNodes([node.id])},"删除此节点"));
    return box;
  }
  function confirmFields(node){
    const d=node.data||{}; const arr=[];
    const plan=d.plan||Canvas.actions.getUpstreamPlan(node);
    if(!plan||!plan.plan_id){ arr.push(Canvas.h("div",{class:"cv-hint"},"请连接策略节点以获取计划")); return arr; }
    const pending=Canvas.actions.getPendingShots(node);
    const cd=Canvas.actions.getConfirmDecisions(node);
    const stateAssets=Canvas.actions.collectStateReferenceAssets(node);
    const v=Canvas.actions.validateConfirm(node);
    arr.push(Canvas.h("div",{class:"cv-hint"}, pending.length?("待确认 "+pending.length+" 镜："+pending.map(s=>s.shot_id).join(",")):"无待确认镜头，可跳过本节点"));

    if(pending.length){
      // 逐镜显式选择：保留原片 / 替换 + 状态
      pending.forEach(s=>{
        const dec=cd[s.shot_id]||{};
        const card=Canvas.h("div",{style:"font-size:11px;margin:6px 0;padding:6px;border:1px solid #31346a;border-radius:6px;background:#0c0d18"});
        // 头：shot_id + 时间段
        card.appendChild(Canvas.h("div",{style:"font-weight:bold"}, "镜"+s.shot_id+" · "+Canvas.actions.shotTimeRange(s)));
        // source_state / 缺失状态 / reason
        const meta=Canvas.h("div",{style:"color:var(--muted);font-size:10px;margin-top:2px"});
        meta.appendChild(Canvas.h("span",{},"source_state: "+(s.source_state||"unknown")));
        const miss=Canvas.actions.shotMissingStates(s, stateAssets);
        if(miss.length) meta.appendChild(Canvas.h("span",{style:"color:#f0c674;margin-left:6px"}, "missing: "+miss.join(",")));
        card.appendChild(meta);
        if(s.reason) card.appendChild(Canvas.h("div",{style:"color:var(--muted);font-size:10px;margin-top:2px"}, "原因："+String(s.reason).slice(0,60)));
        // 决策单选：保留 / 替换（必须用户明确选择，无默认）
        const choice=Canvas.h("div",{style:"margin-top:4px"});
        const radKeep=Canvas.h("input",{type:"radio",name:"cv-dec-"+s.shot_id,value:"keep"});
        const radReplace=Canvas.h("input",{type:"radio",name:"cv-dec-"+s.shot_id,value:"replace"});
        if(dec.action==="keep") radKeep.checked=true;
        if(dec.action==="replace") radReplace.checked=true;
        const lblKeep=Canvas.h("label",{style:"margin-right:10px"},[radKeep, " 保留原片"]);
        const lblReplace=Canvas.h("label",{},[radReplace, " 替换"]);
        choice.appendChild(lblKeep); choice.appendChild(lblReplace);
        card.appendChild(choice);
        // 替换时必须选择状态：五种（raw/feeding/grinding/powder/liquid）
        const stateWrap=Canvas.h("div",{style:"margin-top:4px"});
        const stSel=Canvas.h("select",{});
        stSel.disabled=(dec.action!=="replace");
        stSel.appendChild(Canvas.h("option",{value:""}, "选择替换状态…"));
        Canvas.actions.REPLACE_STATES.forEach(st=>{
          const ports=Canvas.actions.STATE_REF_PORTS[st]||[];
          const missingPorts=ports.filter(p=>!stateAssets[p]);
          let mark="";
          if(!missingPorts.length) mark=" ·已齐";
          else if(missingPorts.length===ports.length) mark=" ·未连";
          else mark=" ·缺"+missingPorts.join("+");
          const o=Canvas.h("option",{value:st}, Canvas.actions.STATE_LABELS[st]+"（"+ports.join("+")+"）"+mark);
          if(dec.action==="replace" && dec.state===st) o.selected=true;
          stSel.appendChild(o);
        });
        stSel.addEventListener("change",e=>{
          const cur=Canvas.actions.getConfirmDecisions(node)[s.shot_id]||{};
          Canvas.actions.setConfirmDecision(node, s.shot_id, { action:"replace", state:e.target.value, source_material:cur.source_material||"" });
          renderPanel();
        });
        const stLabel=Canvas.h("span",{style:"font-size:10px;color:var(--muted);margin-right:6px"}, "替换状态");
        stateWrap.appendChild(stLabel); stateWrap.appendChild(stSel);
        card.appendChild(stateWrap);
        // 当前选中状态所需参考图提示
        if(dec.action==="replace" && dec.state){
          const ports=Canvas.actions.STATE_REF_PORTS[dec.state]||[];
          const hintPorts=ports.map(p=>(stateAssets[p]?"✅":"❌")+p).join(" ");
          card.appendChild(Canvas.h("div",{style:"font-size:10px;color:var(--muted);margin-top:2px"}, "所需参考图："+hintPorts));
        }
        // 选择事件 → 写入 confirmDecisions
        radKeep.addEventListener("change",()=>{ Canvas.actions.setConfirmDecision(node, s.shot_id, { action:"keep" }); renderPanel(); });
        radReplace.addEventListener("change",()=>{ const cur=Canvas.actions.getConfirmDecisions(node)[s.shot_id]||{}; Canvas.actions.setConfirmDecision(node, s.shot_id, { action:"replace", state:cur.state||"", source_material:cur.source_material||"" }); renderPanel(); });
        arr.push(card);
      });

      // 状态参考图概览
      arr.push(Canvas.h("div",{class:"cv-hint",style:"margin-top:6px"}, "状态图: "+(stateAssets.raw?"✅raw ":"❌raw ")+(stateAssets.powder?"✅powder ":"❌powder ")+(stateAssets.liquid?"✅liquid ":"❌liquid ")));

      // AI 补齐状态图按钮（真实按钮，按条件启用/禁用）
      const aiStatus=Canvas.actions.aiFillStateStatus(node);
      const aiBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:()=>Canvas.actions.aiFillState(node)}, "🤖 AI补齐状态图");
      if(!aiStatus.canFill){ aiBtn.disabled=true; aiBtn.title=aiStatus.reason; }
      const aiWrap=Canvas.h("div",{class:"cv-field"},[Canvas.h("label",{},"AI补齐缺失状态图"), aiBtn]);
      if(!aiStatus.canFill) aiWrap.appendChild(Canvas.h("div",{class:"cv-hint",style:"color:var(--muted)"}, aiStatus.reason));
      arr.push(aiWrap);
      // 分状态展示 running/succeeded/failed 及真实错误
      const fill=d.aiFillState||{};
      ["powder","liquid"].forEach(st=>{
        const f=fill[st];
        if(!f) return;
        if(f.status==="running") arr.push(Canvas.h("div",{class:"cv-hint",style:"color:#7ee3b8"}, st+"：生成中…"));
        else if(f.status==="succeeded") arr.push(Canvas.h("div",{class:"cv-hint",style:"color:#7ee3b8"}, st+"：✅ 已补齐"));
        else if(f.status==="failed") arr.push(Canvas.h("div",{class:"cv-hint",style:"color:#ff6b6b"}, st+"：❌ "+String(f.error||"失败").slice(0,60)));
      });
    }

    // 完成度校验：未全部完成时按钮禁用并明确缺哪些镜头
    const applyBtn=Canvas.h("button",{class:"cv-tb-btn"}, "应用确认");
    if(pending.length && !v.ok){
      applyBtn.disabled=true;
      const lacking=v.missing.concat(v.incomplete.map(x=>x.shot_id));
      applyBtn.title="未完成镜头的选择："+lacking.join(",");
    }
    applyBtn.addEventListener("click",()=>Canvas.actions.applyConfirm(node));
    arr.push(Canvas.h("div",{class:"cv-field"},[Canvas.h("label",{},pending.length?("已选择 "+v.complete+"/"+v.total+" 镜"):"无待确认镜头"), applyBtn]));
    if(d.error) arr.push(Canvas.h("div",{class:"cv-hint",style:"color:#ff6b6b"}, "错误："+String(d.error).slice(0,80)));
    return arr;
  }
  function field(label,key,val,onSet,kind){
    const f=Canvas.h("div",{class:"cv-field"});
    f.appendChild(Canvas.h("label",{},label));
    const el=Canvas.h(kind==="textarea"?"textarea":"input", kind==="textarea"?{rows:3}:(kind==="number"?{type:"number"}:{}));
    el.value=val; el.addEventListener("change",()=>onSet(el.value));
    f.appendChild(el); return f;
  }

  function toggleFullscreen(){
    const el=Canvas.dom.root;
    if(!document.fullscreenElement){ (el.requestFullscreen||el.webkitRequestFullscreen||function(){}).call(el); }
    else { (document.exitFullscreen||document.webkitExitFullscreen||function(){}).call(document); }
  }

  function escapeHtml(v){ return String(v==null?"":v).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }

  function render(){ renderPanel(); rebuildProjectSelect&&rebuildProjectSelect(); }

  return { build, render, refreshQianchuan, toggleAddMenu, showAddMenu:(x,y)=>{ toggleAddMenu(); }, rebuildProjectSelect, openDrawer, exitSelectMode };
})();
