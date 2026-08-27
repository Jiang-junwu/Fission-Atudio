/* fission studio 无限画布 — 自动构建产物（零运行时依赖，无外部 CDN）。
 * 由 frontend/build.mjs 拼接 frontend/src 生成，请勿手动编辑。
 * 重新构建：cd frontend && node build.mjs （或 npm run build）
 */
(function(){

/* ====== canvas.const.js ====== */
/* 画布常量：节点类型、端口规格、连线有效性规则、策略元数据 */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

// 自动化边种类：data=紫色语义/数据边；automation=橙色执行依赖边。两者完全分离。
Canvas.EDGE_KIND = { DATA: "data", AUTOMATION: "automation" };
// 自动化端口 id：所有可参与自动化的节点底部独立的橙色圆形 handle
Canvas.AUTOMATION_PORT = "auto";
// 自动化运行状态机
Canvas.AUTO_STATE = { IDLE:"idle", QUEUED:"queued", RUNNING:"running", SUCCEEDED:"succeeded", FAILED:"failed", SKIPPED:"skipped" };

// 七种原子裂变策略 + 1个主控自动化能力 auto_rewrite
// 从后端 /api/canvas/strategies 加载，不在前端硬编码策略定义。
// 接口失败时 STRATEGIES 为空，拖线菜单显示"策略接口不可用"提示，不用硬编码继续运行。
Canvas.STRATEGIES = {};
Canvas._strategiesLoaded = false;

Canvas.loadStrategies = function(){
  if(!Canvas.api || !Canvas.api.strategies) return Promise.resolve();
  return Canvas.api.strategies().then(function(r){
    if(r && r.status==="ok" && Array.isArray(r.strategies)){
      Canvas.STRATEGIES = {};
      r.strategies.forEach(function(s){
        if(s && s.id){ Canvas.STRATEGIES[s.id] = s; }
      });
      Canvas._strategiesLoaded = true;
    }
  }).catch(function(){ /* 接口失败保持空 */ });
};

// 节点类型元数据：图标、标题、输入/输出端口（id + 标签）
Canvas.NODE_TYPES = {
  video_source: {
    icon:"🎬", label:"视频素材", color:"#3a5a8e",
    inputs:[], outputs:[{id:"video", label:"视频"}],
    desc:"导入或拖入的视频，作为拆解源。",
  },
  image_ref: {
    icon:"🖼", label:"产品图", color:"#2f6a4a",
    inputs:[], outputs:[{id:"image", label:"图片"}],
    desc:"用户上传的产品图，可新增多个并自由连线，供需产品图的策略使用。",
  },
  analyze: {
    icon:"🔍", label:"AI拆解", color:"#5b4aa0",
    inputs:[{id:"video", label:"视频"}], outputs:[{id:"storyboard", label:"分镜"}],
    desc:"",
  },
  strategy: {
    icon:"🧩", label:"裂变策略", color:"#6955f5",
    inputs:[{id:"storyboard", label:"分镜"}, {id:"image", label:"产品图(可选)"}],
    outputs:[{id:"plan", label:"计划"}],
    desc:"选择策略或智能创意复刻，编排裂变计划。",
  },
  confirm: {
    icon:"✋", label:"人工确认", color:"#7a6030",
    inputs:[
      {id:"plan", label:"计划"},
      {id:"raw", label:"raw整粒"},
      {id:"powder", label:"powder粉末"},
      {id:"liquid", label:"liquid液态"},
    ], outputs:[{id:"plan", label:"计划"}],
    desc:"对低置信/未知状态镜头人工确认；通过连线表达状态图用途，确认后传递更新计划。",
  },
  task: {
    icon:"⚙️", label:"生成任务", color:"#3a3d6e",
    inputs:[{id:"plan", label:"计划"}], outputs:[{id:"task", label:"任务"}],
    desc:"重新生成只创建待执行任务并提示费用风险，不自动调用模型。",
  },
  result: {
    icon:"🎞", label:"成片结果", color:"#2f7a5e",
    inputs:[{id:"task", label:"任务"}], outputs:[{id:"storyboard", label:"再拆解"}],
    desc:"每条成片一个结果主节点；无真实结果时显示待生成/演示状态。",
  },
  shot: {
    icon:"🎬", label:"镜头生成", color:"#b56a2a",
    inputs:[{id:"plan", label:"计划"}], outputs:[{id:"shot", label:"镜头"}],
    desc:"逐镜头生成/结果节点：保存 shot_id/时间/处理方式/状态/资产引用/版本。",
    automation: {in:true, out:true},
  },
  compose: {
    icon:"🎞", label:"整片合成", color:"#8a5a2a",
    inputs:[{id:"shot", label:"镜头"}], outputs:[{id:"master", label:"成片"}],
    desc:"整片合成主节点：所有镜头有真实可用资产时才能执行；按原时间顺序合成，沿用原音轨。",
    automation: {in:true, out:true},
  },
  editing_workbench: {
    icon:"✂️", label:"剪辑工作台", color:"#2a6a8a",
    inputs:[
      {id:"video", label:"原视频"},
      {id:"storyboard", label:"分镜/字幕"},
      {id:"shot", label:"镜头视频"},
      {id:"image", label:"产品图"},
      {id:"plan", label:"计划"},
    ], outputs:[{id:"master", label:"成片"}],
    desc:"",
    automation: {in:true, out:true},
  },
};

// 所有节点都参与自动化：底部独立的橙色 automation 输入/输出 handle
// （shot/compose 已显式声明；其余在此统一补齐，保证旧节点类型也支持）
Object.keys(Canvas.NODE_TYPES).forEach(function(k){
  if(!Canvas.NODE_TYPES[k].automation) Canvas.NODE_TYPES[k].automation = {in:true, out:true};
});

// 端口类型（用于有效性判定）：节点类型 -> 端口id -> 语义类型
Canvas.PORT_SEM = {
  video_source:{video:"video"},
  image_ref:{image:"image"},
  analyze:{video:"video", storyboard:"storyboard"},
  strategy:{storyboard:"storyboard", image:"image", plan:"plan"},
  confirm:{plan:"plan", raw:"image", powder:"image", liquid:"image"},
  task:{plan:"plan", task:"task"},
  result:{task:"task", storyboard:"storyboard"},
  shot:{plan:"plan", shot:"shot"},
  compose:{shot:"shot", master:"master"},
  editing_workbench:{video:"video", storyboard:"storyboard", shot:"shot", image:"image", plan:"plan", master:"master"},
};

// 有效连接表：source(nodeType.sem) -> 允许的 target(nodeType.sem)
// 特殊：image -> strategy 仅在策略 needs_image 时有效；result.storyboard -> analyze.video（结果再拆解）
Canvas.validConnection = function(srcNode, srcPort, tgtNode, tgtPort){
  if(!srcNode || !tgtNode || srcNode.id === tgtNode.id){
    return {ok:false, reason:"不能连接到同一节点"};
  }
  const sem = Canvas.PORT_SEM[srcNode.type] || {};
  const srcSem = sem[srcPort];
  const tSem = Canvas.PORT_SEM[tgtNode.type] || {};
  const tgtSem = tSem[tgtPort];
  if(!srcSem || !tgtSem) return {ok:false, reason:"端口类型未知"};
  // 视频 -> 拆解
  if(srcSem==="video" && tgtSem==="video") return {ok:true};
  // 分镜 -> 策略
  if(srcSem==="storyboard" && tgtSem==="storyboard" && tgtNode.type==="strategy") return {ok:true};
  // 结果再拆解：result.storyboard -> analyze.video
  if(srcSem==="storyboard" && srcNode.type==="result" && tgtSem==="video" && tgtNode.type==="analyze") return {ok:true};
  // 图片 -> 策略（仅需产品图的策略）
  if(srcSem==="image" && tgtSem==="image" && tgtNode.type==="strategy"){
    const stratKey = (tgtNode.data && tgtNode.data.strategy) || "replace";
    const meta = Canvas.STRATEGIES[stratKey];
    if(!meta || !meta.needs_image) return {ok:false, reason:"该策略不使用产品图（仅分镜替换/原料替换/人物替换需要）"};
    return {ok:true};
  }
  // 产品图 -> 确认节点状态端口（raw/powder/liquid），用户通过连线表达用途
  if(srcSem==="image" && tgtSem==="image" && tgtNode.type==="confirm" &&
     ["raw","powder","liquid"].includes(tgtPort)){
    return {ok:true};
  }
  // 计划 -> 确认 / 任务
  if(srcSem==="plan" && tgtSem==="plan" && (tgtNode.type==="confirm" || tgtNode.type==="task")) return {ok:true};
  // 确认 -> 任务
  if(srcSem==="plan" && srcNode.type==="confirm" && tgtSem==="plan" && tgtNode.type==="task") return {ok:true};
  // 任务 -> 结果
  if(srcSem==="task" && tgtSem==="task" && tgtNode.type==="result") return {ok:true};
  // 计划/确认 -> 镜头生成节点（逐镜头数据连线）
  if(srcSem==="plan" && tgtSem==="plan" && tgtNode.type==="shot") return {ok:true};
  // 镜头 -> 整片合成（逐镜头到合成主节点）
  if(srcSem==="shot" && tgtSem==="shot" && tgtNode.type==="compose") return {ok:true};
  // 合成成片 -> 结果节点（合成→成片）
  if(srcSem==="master" && srcNode.type==="compose" && tgtSem==="task" && tgtNode.type==="result") return {ok:true};
  // 剪辑工作台输入：视频→workbench.video, 分镜→workbench.storyboard, 镜头→workbench.shot, 图片→workbench.image
  if(tgtNode.type==="editing_workbench"){
    if(srcSem==="video" && tgtSem==="video") return {ok:true};
    if(srcSem==="storyboard" && tgtSem==="storyboard") return {ok:true};
    if(srcSem==="shot" && tgtSem==="shot") return {ok:true};
    if(srcSem==="image" && tgtSem==="image") return {ok:true};
    // 策略计划 → 工作台计划端口（新流程收束入口）
    if(srcSem==="plan" && tgtSem==="plan" && srcNode.type==="strategy") return {ok:true};
    // 确认节点计划 → 工作台计划端口（经确认后连入工作台）
    if(srcSem==="plan" && tgtSem==="plan" && srcNode.type==="confirm") return {ok:true};
    // compose 成片 → workbench（成片再剪辑）
    if(srcSem==="master" && srcNode.type==="compose" && tgtSem==="video") return {ok:true};
  }
  // 剪辑工作台成片 → 结果节点
  if(srcSem==="master" && srcNode.type==="editing_workbench" && tgtSem==="task" && tgtNode.type==="result") return {ok:true};
  // 剪辑工作台成片 → 再拆解
  if(srcSem==="master" && srcNode.type==="editing_workbench" && tgtSem==="video" && tgtNode.type==="analyze") return {ok:true};
  return {ok:false, reason:"该连线不被允许（可用：视频→拆解、拆解→策略、产品图→需产品图策略、产品图→确认状态端口、策略→确认/任务/镜头/工作台、任务→结果、计划→镜头、镜头→合成/工作台、合成→成片、结果→再拆解、视频/分镜/镜头/图片→工作台、工作台→成片/再拆解）"};
};

// 橙色 automation 边有效性：与紫色语义/数据边完全分离，只负责执行依赖
// 规则：必须是 automation 端口（"auto"）、禁止自连；重复边/有向环由 store 检测
Canvas.validAutomationConnection = function(srcNode, srcPort, tgtNode, tgtPort){
  if(!srcNode || !tgtNode) return {ok:false, reason:"节点不存在"};
  if(srcNode.id === tgtNode.id) return {ok:false, reason:"自动化边不能连接到同一节点"};
  if(srcPort !== Canvas.AUTOMATION_PORT || tgtPort !== Canvas.AUTOMATION_PORT)
    return {ok:false, reason:"自动化边必须连接 automation 端口"};
  if(!(Canvas.NODE_TYPES[srcNode.type]||{}).automation || !(Canvas.NODE_TYPES[tgtNode.type]||{}).automation)
    return {ok:false, reason:"该节点类型不参与自动化"};
  return {ok:true};
};

// 端口默认朝向偏移（用于命中与锚点估算）
Canvas.portIndex = function(node, side, id){
  const arr = side==="in" ? (Canvas.NODE_TYPES[node.type].inputs||[]) : (Canvas.NODE_TYPES[node.type].outputs||[]);
  return arr.findIndex(p=>p.id===id);
};


/* ====== canvas.api.js ====== */
/* 画布 API 客户端：复用现有后端接口 + 新增画布持久化/资产接口 */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

Canvas.api = {
  async j(res){
    let data=null;
    try{ data = await res.json(); }catch(e){ data={status:"error",message:"响应不是合法 JSON"}; }
    if(!res.ok && data && !data.status) data.status="error";
    return data;
  },
  // 能力状态
  fetchCapabilities(){ return fetch("/api/capabilities").then(r=>this.j(r)); },
  // 画布项目
  listProjects(){ return fetch("/api/canvas/projects").then(r=>this.j(r)); },
  createProject(name, templateId){ const f=new FormData(); f.append("name",name||"未命名画布"); if(templateId) f.append("template_id",templateId); return fetch("/api/canvas/projects",{method:"POST",body:f}).then(r=>this.j(r)); },
  getProject(id){ return fetch("/api/canvas/projects/"+encodeURIComponent(id)).then(r=>this.j(r)); },
  saveProject(id, doc){ return fetch("/api/canvas/projects/"+encodeURIComponent(id),{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(doc)}).then(r=>this.j(r)); },
  deleteProject(id){ return fetch("/api/canvas/projects/"+encodeURIComponent(id),{method:"DELETE"}).then(r=>this.j(r)); },
  // 流程模板
  saveTemplate(payload){ return fetch("/api/canvas/templates",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)}).then(r=>this.j(r)); },
  listTemplates(){ return fetch("/api/canvas/templates").then(r=>this.j(r)); },
  getTemplate(id){ return fetch("/api/canvas/templates/"+encodeURIComponent(id)).then(r=>this.j(r)); },
  deleteTemplate(id){ return fetch("/api/canvas/templates/"+encodeURIComponent(id),{method:"DELETE"}).then(r=>this.j(r)); },
  // 团队工作流（发布到项目管理）
  publishWorkflow(payload){ return fetch("/api/workflows",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)}).then(r=>this.j(r)); },
  listWorkflows(){ return fetch("/api/workflows").then(r=>this.j(r)); },
  // 逐镜头 / 合成 / 视频库
  buildShots(projectId, body){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/shots",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})}).then(r=>this.j(r)); },
  compose(projectId, body){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/compose",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})}).then(r=>this.j(r)); },
  libraryList(projectId){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/library").then(r=>this.j(r)); },
  libraryEntry(projectId, entryId){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/library/"+encodeURIComponent(entryId)).then(r=>this.j(r)); },
  libraryRevise(projectId, entryId, body){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/library/"+encodeURIComponent(entryId)+"/revise",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})}).then(r=>this.j(r)); },
  // 逐镜真实执行
  executeShot(projectId, shotId, body){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/shots/"+encodeURIComponent(shotId)+"/execute",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})}).then(r=>this.j(r)); },
  getShotJob(projectId, jobId){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/shot-jobs/"+encodeURIComponent(jobId)).then(r=>this.j(r)); },
  generateRebuildFullVideo(projectId, planId, payload){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/rebuild/"+encodeURIComponent(planId)+"/full-video",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload||{})}).then(r=>this.j(r)); },
  getRebuildFullJob(projectId, jobId){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/rebuild-full-jobs/"+encodeURIComponent(jobId)).then(r=>this.j(r)); },
  // 生成锚点替换图（PicoSpark 关键帧预处理）
  generateShotAnchor(projectId, shotId, body){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/shots/"+encodeURIComponent(shotId)+"/anchor",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})}).then(r=>this.j(r)); },
  // 批量导出
  batchExport(projectId, body){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/batch",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})}).then(r=>this.j(r)); },
  // 资产
  uploadAsset(file, projectId){ const f=new FormData(); f.append("file",file); if(projectId) f.append("project_id",projectId); return fetch("/api/canvas/asset",{method:"POST",body:f}).then(r=>this.j(r)); },
  // 剪辑工作台 EDL
  saveWorkbench(projectId, payload){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/workbench",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload||{})}).then(r=>this.j(r)); },
  loadWorkbench(projectId, workbenchId){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/workbench/"+encodeURIComponent(workbenchId)).then(r=>this.j(r)); },
  renderWorkbench(projectId, workbenchId){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/workbench/"+encodeURIComponent(workbenchId)+"/render",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}).then(r=>this.j(r)); },
  getWorkbenchJob(projectId, jobId){ return fetch("/api/canvas/projects/"+encodeURIComponent(projectId)+"/workbench-jobs/"+encodeURIComponent(jobId)).then(r=>this.j(r)); },
  // 策略列表（画布版，已过滤 expand）
  strategies(){ return fetch("/api/canvas/strategies").then(r=>this.j(r)); },
  // 复用：导入视频（本地上传）
  importVideoFile(file){ const f=new FormData(); f.append("file",file); return fetch("/api/import",{method:"POST",body:f}).then(r=>this.j(r)); },
  // 复用：导入视频（视频链接）—— /api/import 在链接成功时由后端登记受控资产，返回 asset_id+url
  importLink(url){ const f=new FormData(); f.append("url",url||""); return fetch("/api/import",{method:"POST",body:f}).then(r=>this.j(r)); },
  // 复用：拆解
  analyze(videoPath){ const f=new FormData(); f.append("video_path",videoPath||""); return fetch("/api/analyze",{method:"POST",body:f}).then(r=>this.j(r)); },
  // 复用：裂变计划
  createPlan(payload){ // payload: {strategy,storyboard,report,count,model,videoPath,productImages?,productContext?,options?,materialProfile?,...}
    const f=new FormData();
    f.append("strategy",payload.strategy);
    f.append("storyboard",JSON.stringify(payload.storyboard||[]));
    f.append("report",JSON.stringify(payload.report||{}));
    f.append("count",String(payload.count||1));
    f.append("model",payload.model||"picospark_video");
    f.append("video_path",payload.videoPath||"");
    f.append("product_context",payload.productContext||"");
    f.append("options",JSON.stringify(payload.options||{}));
    if(payload.materialProfile) f.append("material_profile",JSON.stringify(payload.materialProfile));
    // 产品图（多张受控 /asset:<32hex> token 数组），兼容旧单图（payload.productFile/rawRefFile）
    const productImages = Array.isArray(payload.productImages) ? payload.productImages : [];
    if(productImages.length) f.append("product_images",JSON.stringify(productImages));
    const ref = payload.rawRefFile || payload.productFile;
    if(ref) f.append("file",ref);
    if(payload.strategy === "rebuild"){
      if(payload.productTitle) f.append("product_title",payload.productTitle);
      if(payload.productCopy) f.append("product_copy",payload.productCopy);
      if(payload.visualBrief) f.append("visual_brief",payload.visualBrief);
      if(payload.audience) f.append("audience",payload.audience);
      if(payload.cta) f.append("cta",payload.cta);
      if(payload.stylePreferences) f.append("style_preferences",JSON.stringify(payload.stylePreferences));
    }
    return fetch("/api/fission/plan",{method:"POST",body:f}).then(r=>this.j(r));
  },
  getPlan(planId){ return fetch("/api/fission/plan/"+encodeURIComponent(planId)).then(r=>this.j(r)); },
  applyConfirmations(planId, decisions, stateReferenceAssets){ // stateReferenceAssets: {raw:"/asset:..", powder:"/asset:..", liquid:"/asset:.."}
    const f=new FormData();
    f.append("decisions",JSON.stringify(decisions||[]));
    if(stateReferenceAssets && typeof stateReferenceAssets==="object") f.append("state_reference_assets",JSON.stringify(stateReferenceAssets));
    return fetch("/api/fission/plan/"+encodeURIComponent(planId)+"/confirmations",{method:"POST",body:f}).then(r=>this.j(r));
  },
  // AI 补齐缺失状态图：Gemini 生成提示词 + PicoSpark 生成 powder/liquid，返回受控资产
  aiFillState(planId, neededStates, rawAsset){ // neededStates:["powder"|"liquid"], rawAsset:"/asset:<32hex>"
    const f=new FormData();
    f.append("needed_states",JSON.stringify(Array.isArray(neededStates)?neededStates:[]));
    f.append("raw_asset",rawAsset||"");
    f.append("requested_provider","picospark");
    return fetch("/api/fission/plan/"+encodeURIComponent(planId)+"/ai_fill_state",{method:"POST",body:f}).then(r=>this.j(r));
  },
  // 复用：渲染（dry_run=true 不调用付费模型）
  validatePlan(planId){ return fetch("/api/fission/plan/"+encodeURIComponent(planId)+"/validate",{method:"POST"}).then(r=>this.j(r)); },
  rebuildUpdate(planId, body){
    return fetch("/api/fission/plan/"+encodeURIComponent(planId)+"/rebuild_update",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})}).then(r=>this.j(r));
  },
  rebuildConfirm(planId, body){
    return fetch("/api/fission/plan/"+encodeURIComponent(planId)+"/rebuild_confirm",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})}).then(r=>this.j(r));
  },
  // 复用：千川
  qianchuanDashboard(page=1,size=50){ return fetch(`/api/qianchuan/dashboard?page=${page}&page_size=${size}`).then(r=>this.j(r)); },
  qianchuanVideos(page=1,size=20){ return fetch(`/api/qianchuan/videos?page=${page}&page_size=${size}`).then(r=>this.j(r)); },
  qianchuanConfig(advertiser,token){ const f=new FormData(); f.append("advertiser_id",advertiser); f.append("access_token",token); return fetch("/api/qianchuan/config",{method:"POST",body:f}).then(r=>this.j(r)); },
  qianchuanImport(videoId){ const f=new FormData(); f.append("video_id",videoId); return fetch("/api/qianchuan/import",{method:"POST",body:f}).then(r=>this.j(r)); },
  qianchuanStatus(){ return fetch("/api/qianchuan/status").then(r=>this.j(r)); },
};

Canvas.compactNum = function(v){ try{ return new Intl.NumberFormat("zh-CN",{notation:"compact",maximumFractionDigits:1}).format(Number(v)||0); }catch(e){ return String(v||0); } };
Canvas.httpsUrl = function(v){ try{ const u=new URL(String(v||"")); return u.protocol==="https:"?u.href:""; }catch(e){ return ""; } };
Canvas.dur = function(v){ const s=Math.max(0,Math.round(Number(v)||0)); return String(Math.floor(s/60)).padStart(2,"0")+":"+String(s%60).padStart(2,"0"); };


/* ====== canvas.store.js ====== */
/* 画布状态机：节点/边/视口/选择、撤销重做、按项目持久化（debounce+原子写） */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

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

  function ensureProject(){ return state.projectId; }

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
    async deleteProject(){
      const pid=state.projectId; if(!pid){ Canvas.toast&&Canvas.toast("没有可删除的项目","warn"); return []; }
      const r=await Canvas.api.deleteProject(pid);
      if(r&&r.status==="ok"){ Canvas.toast&&Canvas.toast("已删除项目："+(r.name||pid.slice(0,8)),"ok"); }
      else { Canvas.toast&&Canvas.toast((r&&r.message)||"删除失败","error"); return []; }
      try{ localStorage.removeItem("cv:lastProject"); }catch(e){}
      const list=await this.refreshProjectList();
      if(list.length){ await this.switchProject(list[0].project_id); }
      else { await this.newProject("fission studio 画布"); }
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


/* ====== canvas.actions.js ====== */
/* 画布节点动作：调用现有后端接口（拆解/计划/确认/干跑），未上传本地文件时如实提示，不伪装生成 */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

Canvas.actions = (function(){
  function findSource(nodeId, handle){
    const s=Canvas.store.state;
    const edge=s.edges.find(e=>e.target===nodeId && e.targetHandle===handle);
    if(!edge) return null;
    return s.nodes.find(n=>n.id===edge.source);
  }
  // 收集与目标任务（策略节点）连通的所有产品图：不只取第一张，按连线顺序收集全部
  function collectProductImages(strategyNode){
    const s=Canvas.store.state;
    const imgEdges=s.edges.filter(e=>e.target===strategyNode.id && e.targetHandle==="image");
    const images=imgEdges.map(e=>s.nodes.find(n=>n.id===e.source))
      .filter(n=>n&&n.type==="image_ref");
    return images||[];
  }
  function findConnected(strategyNode){
    // 找到分镜来源（analyze 节点）与产品图来源（所有连通的 image_ref 节点）
    const sbEdge=Canvas.store.state.edges.find(e=>e.target===strategyNode.id && e.targetHandle==="storyboard");
    const analyze = sbEdge?Canvas.store.state.nodes.find(n=>n.id===sbEdge.source):null;
    const imgEdges=Canvas.store.state.edges.filter(e=>e.target===strategyNode.id && e.targetHandle==="image");
    const images=imgEdges.map(e=>Canvas.store.state.nodes.find(n=>n.id===e.source)).filter(n=>n&&n.type==="image_ref");
    return { analyze, images, imgEdges, sbEdge, img: images[0]||null };
  }

  // plan_id → plan 缓存（GET /api/fission/plan/{plan_id} 回退，避免重复请求）
  var _planCache = {};
  // 正在进行的请求去重：同一 plan_id 只发一次 GET，多个 await 共享同一 Promise
  var _planFetchInFlight = {};
  function _getCachedPlan(planId){
    if(!planId) return null;
    if(_planCache[planId]) return _planCache[planId];
    return null; // 异步填充由 _fetchPlanIfNeeded 处理
  }
  async function _fetchPlanIfNeeded(planId){
    if(!planId) return null;
    if(_planCache[planId]) return _planCache[planId];
    // 去重：同一 plan_id 的并发请求共享同一 Promise
    if(_planFetchInFlight[planId]) return _planFetchInFlight[planId];
    var promise = (async function(){
      try{
        const r = await Canvas.api.getPlan(planId);
        if(r && r.status==="ok" && r.plan){ _planCache[planId]=r.plan; return r.plan; }
      }catch(e){}
      return null;
    })();
    _planFetchInFlight[planId] = promise;
    try{ return await promise; }
    finally{ delete _planFetchInFlight[planId]; }
  }
  // 可等待的 plan resolver：所有需要完整 plan 的 async action 必须 await 本函数。
  // 同步 view 若只有 plan_id，可调用本函数触发去重加载并在成功后安全 rerender。
  async function _resolvePlan(node){
    var plan = (node.data && node.data.plan) || getUpstreamPlan(node);
    if(plan && plan.plan_id) return plan;
    var planId = (node.data && node.data.plan_id) || "";
    if(!planId) return null;
    if(_planCache[planId]) return _planCache[planId];
    return await _fetchPlanIfNeeded(planId);
  }
  // 沿 plan 边向上遍历直到 strategy 节点（v3：唯一持有完整 plan 的节点）。
  // 非 strategy 节点不再保存 data.plan，故需遍历；找不到时按 plan_id 从缓存读取。
  function getUpstreamPlan(node){
    const s=Canvas.store.state;
    let cur=node;
    const visited={};
    for(let i=0;i<32;i++){
      const planEdge=s.edges.find(e=>e.target===cur.id && e.targetHandle==="plan" && !visited[e.source]);
      if(!planEdge) break;
      const src=s.nodes.find(n=>n.id===planEdge.source);
      if(!src) break;
      if(src.type==="strategy" && src.data && src.data.plan) return src.data.plan;
      visited[src.id]=true;
      cur=src;
    }
    // 沿边找不到时按 plan_id 从缓存回退
    const pid = (node.data && node.data.plan_id) || "";
    if(pid && _planCache[pid]) return _planCache[pid];
    return null;
  }
  // 查找上游 strategy 节点（沿 plan 边遍历）
  function findUpstreamStrategy(node){
    const s=Canvas.store.state;
    let cur=node; const visited={};
    for(let i=0;i<32;i++){
      const planEdge=s.edges.find(e=>e.target===cur.id && e.targetHandle==="plan" && !visited[e.source]);
      if(!planEdge) break;
      const src=s.nodes.find(n=>n.id===planEdge.source);
      if(!src) break;
      if(src.type==="strategy") return src;
      visited[src.id]=true; cur=src;
    }
    return null;
  }
  // v3：下游节点只同步 plan_id，不复制完整 plan（仅 strategy 持有完整 plan）。
  function syncPlanDownstream(node){
    const s=Canvas.store.state;
    const plan=node.data&&node.data.plan;
    const planId=plan?plan.plan_id:(node.data&&node.data.plan_id);
    if(!planId) return;
    s.edges.filter(e=>e.source===node.id && e.sourceHandle==="plan" && e.targetHandle==="plan")
      .forEach(e=>{
        const tgt=s.nodes.find(n=>n.id===e.target);
        if(tgt && tgt.type!=="strategy" && tgt.data && tgt.data.plan_id!==planId){
          Canvas.store.updateNode(tgt.id,{plan_id:planId});
        }
      });
  }

  async function runAnalyze(node){
    if(!isGenerationAvailable("text_generation")){ Canvas.toast(getGenerationDisabledReason("text_generation")||"生成服务已暂停","warn",4000); return {ok:false,reason:"generation_disabled"}; }
    const src=findSource(node.id,"video");
    if(!src){ Canvas.toast("请先用连线把视频素材连接到拆解节点的视频输入","warn"); return {ok:false,reason:"缺视频源"}; }
    const videoPath=src.data.videoPath||src.data.video_path||"";
    if(!videoPath){ Canvas.toast("该视频为本地预览文件（未上传到服务器），无法真实拆解；可点击「上传到服务器」后再试","warn",3200);
      // 提供上传入口
      offerUpload(src, "video"); return {ok:false,reason:"本地预览文件未上传"}; }
    Canvas.store.updateNode(node.id,{running:true,error:null});
    try{
      const r=await Canvas.api.analyze(videoPath);
      if(r&&r.status==="ok"){
        var _sb=r.storyboard||[];
        var _report=r.report||{};
        var _vFailed=(_report.visual_failed_count!=null)?_report.visual_failed_count:_sb.filter(function(s){return s.visual_status==="failed";}).length;
        var _aStatus=_report.analysis_status||"ok";
        Canvas.store.updateNode(node.id,{running:false,storyboard:_sb,report:_report,videoPath:videoPath,error:null});
        if(_aStatus==="visual_failed"){ Canvas.toast("已完成"+_sb.length+"段分镜切分与口播识别，"+_vFailed+"镜画面反推失败","warn",4000); }
        else if(_aStatus==="partial"){ Canvas.toast("已完成"+_sb.length+"段分镜切分与口播识别，"+_vFailed+"镜画面反推失败","warn",4000); }
        else { Canvas.toast("拆解完成："+_sb.length+" 镜","ok"); }
        return {ok:true};
      }
      else { Canvas.store.updateNode(node.id,{running:false,error:(r&&r.message)||"拆解失败"}); Canvas.toast((r&&r.message)||"拆解失败","error"); return {ok:false,reason:(r&&r.message)||"拆解失败"}; }
    }catch(e){ Canvas.store.updateNode(node.id,{running:false,error:e.message}); Canvas.toast("拆解异常："+e.message,"error"); return {ok:false,reason:e.message}; }
  }

  function offerUpload(srcNode, kind){
    const inp=Canvas.h("input",{type:"file",accept:kind==="video"?"video/*":"image/*"});
    inp.style.display="none"; document.body.appendChild(inp);
    inp.onchange=async()=>{
      const f=inp.files[0]; if(!f){ inp.remove(); return; }
      try{
        const r=await Canvas.api.uploadAsset(f, Canvas.store.getProjectId());
        if(r&&r.status==="ok"){
          Canvas.store.updateNode(srcNode.id,{ name:r.name, url:r.url, assetId:r.asset_id, videoPath: kind==="video"?("/asset:"+r.asset_id):undefined, imagePath: kind==="image"?("/asset:"+r.asset_id):undefined, localOnly:false, previewUrl:r.url, _previewUrl:r.url, size:r.size, mime:r.mime });
          Canvas.toast("已上传到服务器并持久化引用（asset_id）","ok");
        } else Canvas.toast((r&&r.message)||"上传失败","error");
      }catch(e){ Canvas.toast("上传异常："+e.message,"error"); }
      inp.remove();
    };
    inp.click();
  }

  async function runPlan(node){
    if(!isGenerationAvailable("text_generation")){ Canvas.toast(getGenerationDisabledReason("text_generation")||"生成服务已暂停","warn",4000); return {ok:false,reason:"generation_disabled"}; }
    const d=node.data||{};
    const {analyze,images}=findConnected(node);
    if(!analyze||!analyze.data.storyboard){ Canvas.toast("请先把拆解节点连到本策略，并执行拆解","warn"); return {ok:false,reason:"缺拆解分镜"}; }
    // 画面反推失败时不允许生成裂变计划
    var _aStatus=(analyze.data.report||{}).analysis_status||"ok";
    if(_aStatus==="visual_failed"){ Canvas.toast("画面反推失败，请先重新反推画面再生成裂变计划","warn",4000); return {ok:false,reason:"visual_failed"}; }
    if(_aStatus==="partial"){ Canvas.toast("部分镜头画面反推失败，请先重新反推再生成裂变计划","warn",4000); return {ok:false,reason:"partial_visual"}; }
    Canvas.store.updateNode(node.id,{error:null, planRunning:true});
    try{
      // 收集所有连通产品图为受控 /asset:<32hex> token 数组（不暴露本地路径），兼容旧单图
      const productImages=(images||[]).map(img=>{
        const id=img.data||{};
        const token=id.imagePath||("/asset:"+(id.assetId||""))||"";
        return { asset_token: token, asset_id: id.assetId||"", image_path: id.imagePath||"", name: id.name||"" };
      }).filter(p=>p.asset_token && /^\/asset:[0-9a-f]{32}$/.test(p.asset_token));
      // 源视频路径：优先用拆解节点缓存的 videoPath，为空时回退到连通的视频源节点
      let videoPath = analyze.data.videoPath || "";
      if (!videoPath) {
        const videoSrc = findSource(analyze.id, "video");
        if (videoSrc) {
          videoPath = (videoSrc.data && (videoSrc.data.videoPath || videoSrc.data.video_path)) || "";
        }
      }
      // rebuild 前端预校验：缺必填项时不发送计划请求
      if(d.strategy === "rebuild"){
        if(!videoPath){ Canvas.toast("一键复刻必须连接源视频","warn",4000); Canvas.store.updateNode(node.id,{planRunning:false}); return {ok:false,reason:"缺源视频"}; }
        if(!productImages.length){ Canvas.toast("一键复刻必须连接至少一张产品图","warn",4000); Canvas.store.updateNode(node.id,{planRunning:false}); return {ok:false,reason:"缺产品图"}; }
        if(!d.productTitle || !d.productTitle.trim()){ Canvas.toast("一键复刻必须填写产品标题","warn",4000); Canvas.store.updateNode(node.id,{planRunning:false}); return {ok:false,reason:"缺产品标题"}; }
      }
      const r=await Canvas.api.createPlan({
        strategy:d.strategy||"replace", storyboard:analyze.data.storyboard, report:analyze.data.report||{},
        count:d.count||1, model:d.model||"picospark_video",
        videoPath: videoPath,
        productImages,
        productContext: (images&&images[0]&&images[0].data.name)||"",
        options: d.options||{hook_seconds:5,remix_strength:"medium",avatar_provider_configured:false},
        materialProfile: d.materialProfile||null,
        productTitle: d.productTitle||"",
        productCopy: d.productCopy||"",
        visualBrief: d.visualBrief||"",
        audience: d.audience||"",
        cta: d.cta||"",
        stylePreferences: d.stylePreferences||null,
      });
      if(r&&r.status==="ok"){
        Canvas.store.updateNode(node.id,{plan:r.plan,error:null,planRunning:false});
        var _toastMsg = (d.strategy==="rebuild") ? "一键复刻计划已生成，已进入剪辑工作台，请编辑并确认脚本后开始生成。" : "替换计划已生成，已进入剪辑工作台，请生成并确认锚点图片。";
        Canvas.toast(_toastMsg,"ok",4000);
        syncPlanDownstream(node);
        // 自动创建或同步唯一的剪辑工作台，不再需要用户手动拖线
        ensureWorkbenchForPlan(node);
        return {ok:true};
      }
      else { Canvas.store.updateNode(node.id,{error:(r&&r.message)||"计划失败",planRunning:false}); Canvas.toast((r&&r.message)||"计划失败","error"); return {ok:false,reason:(r&&r.message)||"计划失败"}; }
    }catch(e){ Canvas.store.updateNode(node.id,{error:e.message,planRunning:false}); Canvas.toast("计划异常："+e.message,"error"); return {ok:false,reason:e.message}; }
  }

  // 从确认节点的 raw/powder/liquid 端口收集连通产品图 token
  function collectStateReferenceAssets(node){
    const s=Canvas.store.state;
    const result={};
    ["raw","powder","liquid"].forEach(port=>{
      const edges=s.edges.filter(e=>e.target===node.id && e.targetHandle===port);
      const tokens=edges.map(e=>{ const n=s.nodes.find(x=>x.id===e.source); return n&&n.data&&(n.data.imagePath||("/asset:"+(n.data.assetId||""))); }).filter(t=>t && /^\/asset:[0-9a-f]{32}$/.test(t));
      if(tokens.length) result[port]=tokens[0]; // 每个状态取第一张
    });
    return result;
  }

  // ====== 人工确认：显式决策（不再自动生成“已知替换/未知保留”）======
  // 替换可选状态：与后端 apply_confirmations 允许的五种状态一致
  // 后端 STATE_REFERENCE_KEYS 映射：raw->raw, feeding->raw, grinding->raw+powder, powder->powder, liquid->liquid
  // 确认节点状态端口仍只有 raw/powder/liquid 三个图片端口；feeding/grinding 不是图片资产端口
  const REPLACE_STATES=["raw","feeding","grinding","powder","liquid"];
  // 每种替换状态所需的状态参考图端口（端口固定为 raw/powder/liquid）
  const STATE_REF_PORTS={"raw":["raw"],"feeding":["raw"],"grinding":["raw","powder"],"powder":["powder"],"liquid":["liquid"]};
  // 替换状态中文标签
  const STATE_LABELS={"raw":"原态","feeding":"投料中","grinding":"研磨中","powder":"粉末态","liquid":"液态"};

  // 收集当前全部待确认镜头（跨 variant 去重，保持首次出现顺序）
  function getPendingShots(node){
    const plan=(node.data&&node.data.plan)||getUpstreamPlan(node);
    if(!plan) return [];
    const seen=new Set(); const out=[];
    (plan.variants||[]).forEach(v=>(v.timeline||[]).forEach(s=>{
      if(s&&s.needs_confirmation && !seen.has(s.shot_id)){ seen.add(s.shot_id); out.push(s); }
    }));
    return out;
  }
  // 读取已保存的显式决策：{ shot_id: {action:"keep"|"replace", state?, source_material?} }
  function getConfirmDecisions(node){
    const cd=(node.data&&node.data.confirmDecisions)||null;
    return cd&&typeof cd==="object"?cd:{};
  }
  // 写入单镜决策到 node.data.confirmDecisions（按 shot_id 映射，结构稳定）
  function setConfirmDecision(node, shotId, decision){
    const cd=Object.assign({}, getConfirmDecisions(node));
    if(decision===null){ delete cd[shotId]; }
    else { cd[shotId]=decision; }
    Canvas.store.updateNode(node.id, { confirmDecisions: cd });
    return cd;
  }
  // 校验：所有 pending 镜头都有完整显式选择
  // 返回 {ok, total, complete, missing:[shot_id...], incomplete:[{shot_id, reason}]}
  function validateConfirm(node){
    const pending=getPendingShots(node);
    const cd=getConfirmDecisions(node);
    const total=pending.length;
    const missing=[]; const incomplete=[];
    let complete=0;
    pending.forEach(s=>{
      const dec=cd[s.shot_id];
      if(!dec || !dec.action){ missing.push(s.shot_id); return; }
      if(dec.action!=="keep" && dec.action!=="replace"){ incomplete.push({shot_id:s.shot_id, reason:"动作无效"}); return; }
      if(dec.action==="replace"){
        const st=String(dec.state||"").toLowerCase();
        if(!st || REPLACE_STATES.indexOf(st)<0){ incomplete.push({shot_id:s.shot_id, reason:"替换未选择有效状态"}); return; }
      }
      complete++;
    });
    return { ok: total>0 && missing.length===0 && incomplete.length===0, total, complete, missing, incomplete };
  }
  // 镜头时间段：优先 start_time/end_time，其次 start/end；缺失则“时间待补齐”，禁止编造
  function shotTimeRange(s){
    const st=(s.start_time!=null?s.start_time:s.start);
    const en=(s.end_time!=null?s.end_time:s.end);
    const hasSt=typeof st==="number" && isFinite(st);
    const hasEn=typeof en==="number" && isFinite(en);
    if(hasSt && hasEn) return st.toFixed(2)+"s–"+en.toFixed(2)+"s";
    if(hasSt) return st.toFixed(2)+"s–?"; // 仅起止不全，不编造
    return "时间待补齐";
  }
  // 缺失状态：shot.required_reference_states 中未连到确认节点的状态
  function shotMissingStates(s, stateAssets){
    const reqd=Array.isArray(s.required_reference_states)?s.required_reference_states:[];
    return reqd.filter(st=>!stateAssets[st]);
  }

  async function applyConfirm(node){
    const d=node.data||{};
    // 可等待 plan resolver：顾及 d.plan / 上游 / 缓存 / GET fallback（同一 plan_id 并发去重）
    const plan = await _resolvePlan(node);
    if(!plan||!plan.plan_id){ Canvas.toast("本节点尚无计划，请先把策略节点连到本节点","warn"); return {ok:false,reason:"缺计划"}; }
    const pending=getPendingShots(node);
    if(!pending.length){ Canvas.toast("无待确认镜头","warn"); return {ok:true,reason:"无待确认镜头"}; }
    // 必须由用户为每个 pending 镜头做出明确、完整的选择，否则不调用 API
    const v=validateConfirm(node);
    if(!v.ok){
      const lacking=v.missing.concat(v.incomplete.map(x=>x.shot_id));
      Canvas.toast("请先完成全部镜头的明确选择（未完成："+lacking.join(",")+"）","warn",3600);
      return {ok:false,reason:"未完成全部镜头选择"};
    }
    const cd=getConfirmDecisions(node);
    // 仅发送用户已保存的显式 decisions，精确覆盖 pending IDs（顺序与 pending 一致）
    const decisions=pending.map(s=>{
      const dec=cd[s.shot_id];
      if(dec.action==="keep"){
        return { shot_id:s.shot_id, action:"keep", state:"", source_material:s.source_material||"" };
      }
      // replace
      return { shot_id:s.shot_id, action:"replace", state:String(dec.state).toLowerCase(), source_material:dec.source_material||(s.source_material||"") };
    });
    try{
      // 收集确认节点状态端口的图片 token
      const stateAssets=collectStateReferenceAssets(node);
      const r=await Canvas.api.applyConfirmations(plan.plan_id, decisions, stateAssets);
      if(r&&r.status==="ok"){
        // 后端成功：更新计划、清空确认状态并持久化（保留选择为空对象，即清空）
        // v3：把更新后的 plan 写回上游 strategy 节点（唯一持久化 plan 的节点），confirm 节点不存 plan
        const strat=findUpstreamStrategy(node);
        if(strat){ Canvas.store.updateNode(strat.id,{plan:r.plan}); }
        else { Canvas.store.updateNode(node.id,{plan:r.plan}); }
        Canvas.store.updateNode(node.id,{ confirmDecisions:{}, pendingShots:[], error:null, aiFillState:{} });
        const repN=decisions.filter(x=>x.action==="replace").length, keepN=decisions.filter(x=>x.action==="keep").length;
        Canvas.toast("人工确认已应用（"+repN+"替换 / "+keepN+"保留）","ok");
        syncPlanDownstream(strat||node);
        // 新流程：确认后同步已连工作台的 generationShots，不再创建散落 shot 节点
        _syncConnectedWorkbenches(strat||node);
        return {ok:true};
      }
      else { Canvas.store.updateNode(node.id,{ error:(r&&r.message)||"确认失败" }); Canvas.toast((r&&r.message)||"确认失败","error",3200); return {ok:false,reason:(r&&r.message)||"确认失败"}; }
    }catch(e){ Canvas.store.updateNode(node.id,{ error:e.message }); Canvas.toast("确认异常："+e.message,"error"); return {ok:false,reason:e.message}; }
  }

  // ====== AI 补齐状态图 ======
  // 判定可否补齐：依据当前待确认镜头实际需要的参考图状态，只补齐 powder/liquid
  // raw 必须已有且为受控 /asset:<32hex> token；现有连线已有目标状态时不重复请求
  function aiFillStateStatus(node){
    const stateAssets=collectStateReferenceAssets(node);
    if(!stateAssets.raw) return { canFill:false, reason:"需先连接有效 raw 产品图到确认节点 raw 端口", missing:[], stateAssets };
    const pending=getPendingShots(node);
    if(!pending.length) return { canFill:false, reason:"无待确认镜头，无需 AI 补齐", missing:[], stateAssets };
    // 计算当前待确认镜头实际需要的参考图状态
    const neededSet=new Set();
    pending.forEach(s=>{
      let reqd=Array.isArray(s.required_reference_states)&&s.required_reference_states.length?s.required_reference_states:null;
      if(!reqd){
        // 缺/空则按 source_state 用 STATE_REF_PORTS 推导
        const ss=String(s.source_state||"").toLowerCase();
        reqd=STATE_REF_PORTS[ss]||[];
      }
      reqd.forEach(st=>neededSet.add(st));
    });
    // 只考虑可由 AI 补齐的 powder/liquid（raw 必须已有且为受控 token）
    const aiFillable=["powder","liquid"].filter(st=>neededSet.has(st));
    if(!aiFillable.length) return { canFill:false, reason:"当前待确认镜头不需要补齐 powder/liquid", missing:[], stateAssets };
    // 现有连线已有目标状态时不重复请求
    const missing=aiFillable.filter(st=>!stateAssets[st]);
    if(!missing.length) return { canFill:false, reason:"所需 powder/liquid 状态图均已连接，无需 AI 补齐", missing:[], stateAssets };
    return { canFill:true, reason:"", missing, rawAsset:stateAssets.raw, stateAssets };
  }
  function stateLabel(state){ return state==="powder"?"产品粉末图":(state==="liquid"?"产品液态图":("产品图·"+state)); }
  // 幂等：查找已连接到“本确认节点该状态端口”的 AI 状态图节点，存在则更新，否则新建并连线
  function upsertStateImageNode(confirmNode, state, assetToken, url){
    const s=Canvas.store.state;
    const assetId=assetToken.replace(/^\/asset:/,"");
    // 仅查找连接到本确认节点 {state} 端口且由 AI 生成的图片节点（按 _aiState 标记）
    let node=null;
    const edges=s.edges.filter(e=>e.target===confirmNode.id && e.targetHandle===state);
    for(const e of edges){
      const n=s.nodes.find(x=>x.id===e.source);
      if(n && n.type==="image_ref" && n.data && n.data._aiState===state){ node=n; break; }
    }
    if(node){
      Canvas.store.updateNode(node.id, { imagePath:assetToken, assetId:assetId, url:url, previewUrl:url, _previewUrl:url, localOnly:false, name:stateLabel(state), title:stateLabel(state) });
    } else {
      const offset = state==="powder" ? { x:-260, y:-70 } : { x:-260, y:90 };
      node=Canvas.store.addNode("image_ref", (confirmNode.x||0)+offset.x, (confirmNode.y||0)+offset.y,
        { imagePath:assetToken, assetId:assetId, url:url, previewUrl:url, _previewUrl:url, localOnly:false, name:stateLabel(state), title:stateLabel(state), _aiState:state });
    }
    // 确保对应状态端口连线存在（image_ref.image -> confirm.{state}）
    if(!s.edges.some(e=>e.source===node.id && e.sourceHandle==="image" && e.target===confirmNode.id && e.targetHandle===state)){
      Canvas.store.addEdge(node.id, "image", confirmNode.id, state);
    }
    return node;
  }
  async function aiFillState(node){
    if(!isGenerationAvailable("image_generation")){ Canvas.toast(getGenerationDisabledReason("image_generation")||"生成服务已暂停","warn",4000); return; }
    const d=node.data||{};
    const plan = await _resolvePlan(node);
    if(!plan||!plan.plan_id){ Canvas.toast("本节点尚无计划，请先把策略节点连到本节点","warn"); return; }
    const status=aiFillStateStatus(node);
    if(!status.canFill){ Canvas.toast(status.reason,"warn",3200); return; }
    // 标记 running
    const running=Object.assign({}, d.aiFillState||{});
    status.missing.forEach(st=>{ running[st]={ status:"running" }; });
    Canvas.store.updateNode(node.id, { aiFillState: running });
    try{
      const r=await Canvas.api.aiFillState(plan.plan_id, status.missing, status.rawAsset);
      const results=(r&&r.results)||{};
      const newFill=Object.assign({}, d.aiFillState||{});
      // 仅处理真实成功状态；失败/partial 不创建伪成功节点
      status.missing.forEach(st=>{
        const res=results[st];
        if(res && res.status==="succeeded" && res.asset_token && /^\/asset:[0-9a-f]{32}$/.test(res.asset_token)){
          newFill[st]={ status:"succeeded", asset_token:res.asset_token, url:res.url||"" };
        } else {
          newFill[st]={ status:"failed", error:(res&&res.error)||(r&&r.message)||"生成失败" };
        }
      });
      Canvas.store.updateNode(node.id, { aiFillState: newFill });
      // 为每个真实成功状态创建/更新图片节点并连线，触发保存
      let okCount=0;
      status.missing.forEach(st=>{
        const res=results[st];
        if(res && res.status==="succeeded" && res.asset_token && /^\/asset:[0-9a-f]{32}$/.test(res.asset_token)){
          upsertStateImageNode(node, st, res.asset_token, res.url||"");
          okCount++;
        }
      });
      if(okCount>0){ Canvas.store.markDirty&&Canvas.store.markDirty(); Canvas.view&&Canvas.view.render&&Canvas.view.render(); }
      if(r&&r.status==="ok"){ Canvas.toast("AI补齐完成："+okCount+"/"+status.missing.length+" 状态成功","ok"); }
      else if(r&&r.status==="partial_error"){ Canvas.toast("AI补齐部分完成："+okCount+"/"+status.missing.length+"，失败状态见节点","warn",3600); }
      else { Canvas.toast("AI补齐失败："+((r&&r.message)||"未知错误"),"error",3600); }
    }catch(e){
      const failFill=Object.assign({}, d.aiFillState||{});
      status.missing.forEach(st=>{ failFill[st]={ status:"failed", error:e.message }; });
      Canvas.store.updateNode(node.id, { aiFillState: failFill });
      Canvas.toast("AI补齐异常："+e.message,"error");
    }
  }


  async function runTask(node){
    const d=node.data||{};
    // 可等待 plan resolver：顾及 d.plan / 上游 / 缓存 / GET fallback（同一 plan_id 并发去重）
    const plan = await _resolvePlan(node);
    if(!plan||!plan.plan_id){ Canvas.toast("请先生成裂变计划并连接到本任务","warn"); return {ok:false,reason:"缺裂变计划"}; }
    // v3：只同步 plan_id，不复制完整 plan（仅 strategy 持有完整 plan）
    if(d.plan_id!==plan.plan_id){ Canvas.store.updateNode(node.id,{plan_id:plan.plan_id}); }
    // 走同一幂等/锁定的视频生成入口：找到连通的剪辑工作台，调用其批量生成
    // batchGenerateWorkbench 内部显示 PicoSpark 费用确认弹窗，确认后按幂等/锁定逐镜提交，取消则不提交
    var strat = findUpstreamStrategy(node);
    var s = Canvas.store.state;
    var wbEdges = s.edges.filter(function(e){
      return e.source===(strat?strat.id:node.id) && e.sourceHandle==="plan" && e.targetHandle==="plan";
    });
    var wb = null;
    for(var i=0; i<wbEdges.length; i++){
      var n = s.nodes.find(function(x){ return x.id===wbEdges[i].target; });
      if(n && n.type==="editing_workbench"){ wb = n; break; }
    }
    if(!wb){ Canvas.toast("请先创建剪辑工作台并连接到策略节点","warn"); return {ok:false,reason:"缺工作台"}; }
    return await batchGenerateWorkbench(wb);
  }

  async function dryRun(node){
    const d=node.data||{};
    const plan = await _resolvePlan(node);
    if(!plan||!plan.plan_id){ Canvas.toast("请先生成裂变计划并连接到本任务","warn"); return {ok:false,reason:"缺裂变计划"}; }
    Canvas.store.updateNode(node.id,{status:"干跑中…"});
    try{
      const r=await Canvas.api.validatePlan(plan.plan_id);
      if(r&&r.status==="ok"){ Canvas.store.updateNode(node.id,{status:"待执行（干跑通过）", dryRun:r}); Canvas.toast("干跑检查通过","ok");
        return {ok:true};
      } else if(r&&r.status==="blocked"){ Canvas.store.updateNode(node.id,{status:"被阻止", dryRun:null}); Canvas.toast(r.message||"执行被阻止","warn"); return {ok:false,reason:r.message||"执行被阻止"}; }
      else { Canvas.store.updateNode(node.id,{status:"干跑失败"}); Canvas.toast((r&&r.message)||"干跑失败","error"); return {ok:false,reason:(r&&r.message)||"干跑失败"}; }
    }catch(e){ Canvas.store.updateNode(node.id,{status:"干跑失败"}); Canvas.toast("干跑异常："+e.message,"error"); return {ok:false,reason:e.message}; }
  }

  // 自动化执行专用：task 节点直接干跑（不弹费用提示窗），复用 dryRun 逻辑
  async function runTaskAuto(node){ return dryRun(node); }

  // ====== 节点内视频导入：三种来源，更新同一 node id ======
  let _importMenu=null;
  function closeImportMenu(){
    if(_importMenu){ _importMenu.remove(); _importMenu=null; }
    document.removeEventListener("mousedown", _closeImportMenuOnce, true);
  }
  function _closeImportMenuOnce(e){ if(_importMenu && !_importMenu.contains(e.target)){ closeImportMenu(); } }

  function openImportMenu(node, anchorEl){
    closeImportMenu();
    const menu=Canvas.h("div",{class:"cv-import-menu"});
    const localItem=Canvas.h("button",{class:"cv-import-menu-item",onclick:ev=>{ ev.stopPropagation(); closeImportMenu(); importLocal(node); }}, [Canvas.h("span",{class:"cv-im-ico"},"⬆"),"本地上传"]);
    const linkItem=Canvas.h("button",{class:"cv-import-menu-item",onclick:ev=>{ ev.stopPropagation(); closeImportMenu(); importLink(node); }}, [Canvas.h("span",{class:"cv-im-ico"},"🔗"),"视频链接"]);
    const qcItem=Canvas.h("button",{class:"cv-import-menu-item",onclick:ev=>{ ev.stopPropagation(); closeImportMenu(); importQianchuan(node); }}, [Canvas.h("span",{class:"cv-im-ico"},"▣"),"千川视频库"]);
    menu.appendChild(localItem); menu.appendChild(linkItem); menu.appendChild(qcItem);
    Canvas.dom.root.appendChild(menu);
    _importMenu=menu;
    // 定位到锚点下方
    if(anchorEl){
      const r=anchorEl.getBoundingClientRect(), rr=Canvas.dom.root.getBoundingClientRect();
      let left=r.left-rr.left, top=r.bottom-rr.top+4;
      // 防止溢出右侧
      const mw=menu.offsetWidth||168;
      if(left+mw>rr.width) left=rr.width-mw-4;
      if(left<4) left=4;
      menu.style.left=left+"px"; menu.style.top=top+"px";
    } else { menu.style.left="50%"; menu.style.top="60px"; menu.style.transform="translateX(-50%)"; }
    setTimeout(()=>{ document.addEventListener("mousedown", _closeImportMenuOnce, true); },0);
  }

  // 视频导入后自动拆解：自动创建拆解节点、连线、触发拆解
  async function autoAnalyzeAfterImport(videoNode){
    if(!videoNode || videoNode.type !== "video_source") return;
    const videoPath = videoNode.data.videoPath || "";
    if(!videoPath) return;
    // 检查是否已有连出的拆解节点
    const s = Canvas.store.state;
    const existingEdge = s.edges.find(e => e.source === videoNode.id && e.sourceHandle === "video");
    if(existingEdge){
      const existingNode = s.nodes.find(n => n.id === existingEdge.target);
      if(existingNode && existingNode.type === "analyze" && existingNode.data && existingNode.data.storyboard && existingNode.data.storyboard.length){
        return; // 已有拆解结果，不重复
      }
      if(existingNode && existingNode.type === "analyze"){
        // 已有拆解节点但没结果，直接触发拆解
        runAnalyze(existingNode);
        return;
      }
    }
    // 创建拆解节点并自动连线
    const analyzeNode = Canvas.store.addNode("analyze", (videoNode.x||0) + 420, (videoNode.y||0) + 120, {});
    Canvas.store.addEdge(videoNode.id, "video", analyzeNode.id, "video", Canvas.EDGE_KIND.DATA);
    Canvas.toast("正在自动拆解视频...","info",3000);
    // 等待画布刷新后再触发
    setTimeout(function(){ runAnalyze(analyzeNode); }, 100);
  }

  // 本地上传：选择文件后通过 /api/canvas/asset 上传为受控资产，更新当前节点（不新建节点）；取消不改变节点
  function importLocal(node){
    const inp=Canvas.h("input",{type:"file",accept:"video/*"});
    inp.style.display="none"; document.body.appendChild(inp);
    inp.onchange=async()=>{
      const f=inp.files[0]; if(!f){ inp.remove(); return; } // 取消选择不改变节点
      try{
        const r=await Canvas.api.uploadAsset(f, Canvas.store.getProjectId());
        if(r&&r.status==="ok"){
          Canvas.store.updateNode(node.id,{ name:r.name, url:r.url, assetId:r.asset_id, videoPath:"/asset:"+r.asset_id, localOnly:false, previewUrl:r.url, _previewUrl:r.url, size:r.size, mime:r.mime, kind:"video", source:"local", title:"视频素材 · "+r.name });
          Canvas.toast("已上传并导入视频到当前节点","ok");
          autoAnalyzeAfterImport(node);
        } else Canvas.toast((r&&r.message)||"上传失败","error");
      }catch(e){ Canvas.toast("上传异常："+e.message,"error"); }
      inp.remove();
    };
    inp.click();
  }

  // 视频链接：校验非空和 http/https；调用 /api/import；用返回的受控 asset_id/url 写回当前节点；失败明示，不假成功
  function importLink(node){
    const url=(window.prompt("请输入视频链接（http/https）：","")||"").trim();
    if(!url){ return; } // 取消不改变节点
    if(!/^https?:\/\//i.test(url)){ Canvas.toast("链接必须以 http:// 或 https:// 开头","error"); return; }
    Canvas.store.updateNode(node.id,{importing:true});
    Canvas.api.importLink(url).then(r=>{
      if(r&&r.status==="ok"&&r.asset_id&&r.url){
        Canvas.store.updateNode(node.id,{ name:r.name||"链接视频", url:r.url, assetId:r.asset_id, videoPath:"/asset:"+r.asset_id, localOnly:false, previewUrl:r.url, _previewUrl:r.url, size:r.size, mime:r.mime||"video/mp4", kind:"video", source:"link", importing:false, title:"视频素材 · "+(r.name||"链接视频") });
        Canvas.toast("已从链接导入视频到当前节点","ok");
        autoAnalyzeAfterImport(node);
      } else {
        Canvas.store.updateNode(node.id,{importing:false});
        Canvas.toast((r&&r.message)||"链接导入失败，未更新节点","error",3200);
      }
    }).catch(e=>{ Canvas.store.updateNode(node.id,{importing:false}); Canvas.toast("链接导入异常："+e.message,"error"); });
  }

  // 千川视频库：打开左侧千川抽屉并进入"为当前节点选择视频"模式
  function importQianchuan(node){
    Canvas._selectingVideoForNode=node.id;
    if(Canvas.panel&&Canvas.panel.openDrawer){
      Canvas.panel.openDrawer();
      // 标记抽屉为选择模式（显示提示 + 渲染"使用此视频"按钮）
      const dr=Canvas.dom.root.querySelector(".cv-drawer");
      if(dr) dr.classList.add("selecting");
      Canvas.panel.refreshQianchuan&&Canvas.panel.refreshQianchuan();
    } else Canvas.toast("千川抽屉未就绪","warn");
  }

  // 千川选择填充：用户在抽屉点"使用此视频"后，把该千川视频导入为受控资产并写回当前节点
  async function applyQianchuanToNode(video){
    const nodeId=Canvas._selectingVideoForNode;
    if(!nodeId){ return; }
    const node=Canvas.store.state.nodes.find(n=>n.id===nodeId);
    if(!node){ Canvas._selectingVideoForNode=null; return; }
    Canvas.store.updateNode(node.id,{importing:true});
    try{
      const r=await Canvas.api.qianchuanImport(video.video_id);
      if(r&&r.status==="ok"&&r.asset_id&&r.url){
        // /api/qianchuan/import 已在后端登记受控资产，返回统一 /asset:<hex> + /output URL
        const meta=r.video||video;
        Canvas.store.updateNode(node.id,{ name:r.name||meta.title||video.title||("千川素材 "+video.video_id), url:r.url, assetId:r.asset_id, videoPath:r.videoPath||("/asset:"+r.asset_id), localOnly:false, kind:"video", source:"qianchuan", videoId:video.video_id, previewUrl:r.url, _previewUrl:r.url, size:r.size, mime:r.mime, importing:false, title:"千川视频 · "+(meta.title||video.title||video.video_id) });
        Canvas.toast("已从千川导入视频到当前节点","ok");
        autoAnalyzeAfterImport(node);
      } else if(r&&r.status==="unconfigured"){
        Canvas.store.updateNode(node.id,{importing:false});
        Canvas.toast("千川未配置，请先在抽屉中配置授权","warn",3200);
      } else {
        Canvas.store.updateNode(node.id,{importing:false});
        Canvas.toast((r&&r.message)||"千川视频导入失败","error",3200);
      }
    }catch(e){ Canvas.store.updateNode(node.id,{importing:false}); Canvas.toast("千川导入异常："+e.message,"error"); }
    Canvas._selectingVideoForNode=null;
    if(Canvas.panel&&Canvas.panel.exitSelectMode) Canvas.panel.exitSelectMode();
  }

  // ====== 逐镜头节点生成、整片合成与项目视频库 ======
  // 镜头处理判定（与后端 canonical decide_shot_processing 对齐）：
  // 基于 objective_observation.product.present 裁决，不因人脸/人物退回原片。
  // 产品在场即替换（保留人脸/人物/背景/构图/原音频，只替换产品）。
  var _GEN_OPS = {"replace_visual":1,"replace_material":1,"replace_avatar":1,"replace_hook":1,"insert_preroll":1,"generate_visual":1};
  function _shotProcessing(shot, plan){
    var op = shot.operation || "keep";
    var needs = !!shot.needs_confirmation;
    var objective = shot.objective_observation || {};
    var product = objective.product || {};
    var present = product.present;
    var material = shot.material_analysis || (shot.flags && shot.flags.material_analysis) || {};
    var isMaterial = !!material.is_material_shot;
    var mode = shot.replacement_subject_mode
      || (plan && plan.material_profile && plan.material_profile.replacement_subject_mode)
      || (shot.product_object_mode ? "product_object" : "");
    // 产品/原料替换链路：product_object 模式 / 原料镜头 / replace_material 操作。
    // 通用 replace_visual 不在此链路，按各自裂变方式的生成逻辑执行。
    var inProductLink = (mode==="product_object") || isMaterial || op==="replace_material";
    // needs_confirmation 仅表示参考图不足，是独立阻塞态，不转为 reuse_original
    if(needs) return "needs_confirmation";
    if(inProductLink){
      // 统一按 product.present 三态裁决：is_material 不得覆盖此三态。
      // is_material=true + present=null 同样必须 needs_analysis。
      if(present === true) return "generate_replace";
      if(present === false) return "reuse_original";
      // present is None/unknown → 绝不能作为正常 reuse_original
      return "needs_analysis";
    }
    if(_GEN_OPS[op]) return "generate_replace";
    return "reuse_original";
  }
  // ====== 统一状态映射（所有函数共用，不各写一套三元表达式）======
  // needs_confirmation: "缺少产品/状态参考图，补齐后可生成"
  // needs_analysis: "产品识别未知，需重新拆解/识别"
  function _shotStatusLabel(processing){
    if(processing==="generate_replace") return "生成";
    if(processing==="needs_analysis") return "待分析";
    if(processing==="needs_confirmation") return "待确认";
    return "复用原片";
  }
  function _shotStatusValue(processing){
    if(processing==="reuse_original") return "reuse";
    if(processing==="needs_analysis"||processing==="needs_confirmation") return "blocked";
    return "pending";
  }
  function _shotConfirmHint(shot){
    var p = _shotProcessing(shot);
    if(p==="needs_confirmation") return "缺少产品/状态参考图，补齐后可生成";
    if(p==="needs_analysis") return "产品识别未知，需重新拆解/识别";
    return "";
  }
  function _fmtTime(v){ const n=Number(v||0); return (isFinite(n)?n:0).toFixed(2)+"s"; }
  function _shotTimeRange(s){
    const st = (s.start_time!=null?s.start_time:s.start);
    const en = (s.end_time!=null?s.end_time:s.end);
    if(typeof st==="number" && typeof en==="number" && isFinite(st) && isFinite(en)) return _fmtTime(st)+"–"+_fmtTime(en);
    return "时间待补齐";
  }
  // 受控资产 token 统一提取 helper：兼容多种键名，仅接受形如 /asset:<32hex> 的受控引用
  // （拒绝绝对路径/blob/data URL/空值）。键顺序按"真实生成结果优先"排列，避免把复用原片
  // 冒充为生成结果：
  //   - 生成 shot 写 result_ref；复用 shot 优先 result_ref（真实受控结果引用），缺则回退 source_ref
  //   - compose 成片写 master；视频/图片素材写 videoPath/imagePath/asset_token
  const _ASSET_RE = /^\/asset:[0-9a-f]{32}$/;
  const _ASSET_TOKEN_KEYS = ["result_ref","resultRef","source_ref","sourceRef","asset_token","assetToken","master","masterToken","videoPath","imagePath"];
  function _safeAssetToken(obj){
    if(!obj || typeof obj!=="object") return "";
    for(const k of _ASSET_TOKEN_KEYS){
      const v = obj[k];
      if(typeof v==="string" && _ASSET_RE.test(v)) return v;
    }
    return "";
  }
  function _isAssetToken(v){ return typeof v==="string" && _ASSET_RE.test(v); }
  // 受控预览 URL 提取 helper：仅在节点受控 token 与 expectedToken 完全相同时，
  // 从 url/previewUrl/result_url/resultUrl/master_url/masterUrl 取可预览 URL。
  // 不得仅凭"有 URL"误配，token 不匹配返回空。
  const _PREVIEW_URL_KEYS = ["url","previewUrl","result_url","resultUrl","master_url","masterUrl"];
  function _safePreviewUrl(obj, expectedToken){
    if(!obj || typeof obj!=="object" || !_isAssetToken(expectedToken)) return "";
    if(_safeAssetToken(obj) !== expectedToken) return "";
    for(const k of _PREVIEW_URL_KEYS){
      const v = obj[k];
      if(typeof v==="string" && v) return v;
    }
    return "";
  }

  // 从计划生成逐镜头节点 + 合成主节点 + 数据连线
  // fromNode: strategy 或 confirm 节点（有 plan）
  async function buildShotNodes(fromNode){
    const d = fromNode.data||{};
    const plan = await _resolvePlan(fromNode);
    if(!plan || !plan.plan_id){ Canvas.toast("请先生成裂变计划","warn"); return {ok:false,reason:"缺计划"}; }
    const planId = plan.plan_id;
    const variants = plan.variants || [];
    if(!variants.length){ Canvas.toast("计划无 variant","warn"); return {ok:false,reason:"无 variant"}; }
    const baseX = (fromNode.x||0) + 240, baseY = (fromNode.y||0) - 40;
    const shotNodes = [];
    // 为首个 variant 的 timeline 生成 shot 节点（多 variant 时用户可重复生成）
    const timeline = variants[0].timeline || [];
    timeline.forEach((s, i)=>{
      const processing = _shotProcessing(s, plan);
      const node = Canvas.store.addNode("shot", baseX, baseY + i*130, {
        title:"镜头"+s.shot_id+" · "+_shotStatusLabel(processing),
        shotId:s.shot_id, shot_id:s.shot_id, plan_id:planId,
        start_time:s.start_time, end_time:s.end_time, duration:s.duration_seconds,
        timeRange:_shotTimeRange(s),
        processing, status: _shotStatusValue(processing),
        operation:s.operation, source_ref:"", result_ref:"",
        version:1, has_person:!!((s.flags||{}).has_person),
        // 三态客观字段穿透到节点（前端不得把 null 当 false）
        face_visible:(s.objective_observation||{}).person ? (s.objective_observation||{}).person.face_visible : (s.face_visible!=null?s.face_visible:(s.flags||{}).has_face),
        speaking:(s.objective_observation||{}).person ? (s.objective_observation||{}).person.speaking : (s.speaking!=null?s.speaking:(s.flags||{}).is_speaking),
        is_primary_visual:(s.objective_observation||{}).product ? (s.objective_observation||{}).product.is_primary_visual : (s.is_primary_visual!=null?s.is_primary_visual:undefined),
        is_material:!!((s.material_analysis||(s.flags||{}).material_analysis||{}).is_material_shot),
        audio_policy:s.audio_policy||"keep_original",
      });
      shotNodes.push(node);
      // 数据连线：fromNode.plan → shot.plan
      Canvas.store.addEdge(fromNode.id, "plan", node.id, "plan");
    });
    // 合成主节点
    const compose = Canvas.store.addNode("compose", baseX + 280, baseY, {
      title:"整片合成", status:"待合成", audio_policy:"keep_original", version:1,
    });
    // 数据连线：每个 shot.shot → compose.shot
    shotNodes.forEach(sn=>Canvas.store.addEdge(sn.id, "shot", compose.id, "shot"));
    // 可选：compose.master → 新建 result 节点
    const result = Canvas.store.addNode("result", baseX + 520, baseY, {
      title:"成片结果", status:"待生成", real:null, shots:timeline.map(s=>({shot_id:s.shot_id,operation:s.operation,needs_confirmation:s.needs_confirmation,fallback:false})),
    });
    Canvas.store.addEdge(compose.id, "master", result.id, "task");
    Canvas.toast("已生成 "+shotNodes.length+" 个镜头节点 + 合成主节点","ok");
    return {ok:true, shotNodes, compose, result};
  }

  // 唯一镜头节点同步：按 shot_id 把 strategy plan 的镜头同步到画布 shot 节点。
  // - 新增镜头 → 创建缺失节点并连线
  // - 减少镜头 → 标记 obsolete（不直接删除）
  // - 同 plan_id 重复同步幂等，不重置 generated 镜头
  // - plan_id 改变或 processing 改变 → 只重置受影响镜头
  function reconcileShotNodesFromPlan(strategyNode, options){
    options = options || {};
    const s = Canvas.store.state;
    const plan = (strategyNode.data && strategyNode.data.plan) || getUpstreamPlan(strategyNode);
    if(!plan || !plan.plan_id) return {ok:false, reason:"缺计划"};
    const planId = plan.plan_id;
    const materialProfile = plan.material_profile || {};
    const timeline = (plan.variants && plan.variants[0] && plan.variants[0].timeline) || [];
    const shotMap = {};
    timeline.forEach(sh=>{ if(sh.shot_id!=null) shotMap[sh.shot_id]=sh; });

    // 找已连接到本 strategy 的 shot 节点（plan 边）或 plan_id 匹配的 shot 节点
    const planShotEdges = s.edges.filter(e=>e.source===strategyNode.id && e.targetHandle==="plan");
    const connectedShotIds = new Set(planShotEdges.map(e=>e.target));
    const shotNodes = s.nodes.filter(n=>n.type==="shot" && (
      connectedShotIds.has(n.id) || (n.data && n.data.plan_id===planId)
    ));

    // 找 compose 节点（连到已有 shot 的）
    let composeNode = null;
    for(const sn of shotNodes){
      const ce = s.edges.find(e=>e.source===sn.id && e.sourceHandle==="shot" && e.targetHandle==="shot");
      if(ce){ composeNode = s.nodes.find(n=>n.id===ce.target); if(composeNode) break; }
    }

    const matched = new Set();
    shotNodes.forEach(sn=>{
      const sid = sn.data && sn.data.shot_id;
      if(shotMap[sid]!=null){
        _syncOneShotNode(sn, shotMap[sid], planId, materialProfile);
        matched.add(sid);
      } else if(sid!=null){
        // 镜头已不在计划中 → 标记 obsolete
        Canvas.store.updateNode(sn.id, {status:"obsolete", reason:"镜头已不在计划中"});
      }
    });

    // 创建缺失镜头节点
    const baseX = (strategyNode.x||0) + 240, baseY = (strategyNode.y||0) - 40;
    let created = 0;
    timeline.forEach((sh, i)=>{
      if(matched.has(sh.shot_id)) return;
      const processing = _shotProcessing(sh, plan);
      const node = Canvas.store.addNode("shot", baseX, baseY + i*130, {
        title:"镜头"+sh.shot_id+" · "+_shotStatusLabel(processing),
        shotId:sh.shot_id, shot_id:sh.shot_id, plan_id:planId,
        start_time:sh.start_time, end_time:sh.end_time, duration:sh.duration_seconds,
        timeRange:_shotTimeRange(sh),
        processing, status: _shotStatusValue(processing),
        operation:sh.operation, source_ref:"", result_ref:"",
        version:1, has_person:!!((sh.flags||{}).has_person),
        face_visible:(sh.objective_observation||{}).person ? (sh.objective_observation||{}).person.face_visible : (sh.face_visible!=null?sh.face_visible:(sh.flags||{}).has_face),
        is_primary_visual:(sh.objective_observation||{}).product ? (sh.objective_observation||{}).product.is_primary_visual : (sh.is_primary_visual!=null?sh.is_primary_visual:undefined),
        is_material:!!((sh.material_analysis||(sh.flags||{}).material_analysis||{}).is_material_shot),
        audio_policy:sh.audio_policy||"keep_original",
        objective_observation:sh.objective_observation||{},
        required_reference_states:sh.required_reference_states||[],
        reference_assets:sh.reference_assets||[],
        needs_confirmation:!!sh.needs_confirmation,
        reason:sh.reason||"",
      });
      Canvas.store.addEdge(strategyNode.id, "plan", node.id, "plan");
      if(composeNode){ Canvas.store.addEdge(node.id, "shot", composeNode.id, "shot"); }
      created++;
    });
    if(created>0){ Canvas.toast("已同步 "+created+" 个新镜头节点","ok"); }
    Canvas.view && Canvas.view.render && Canvas.view.render();
    return {ok:true, created:created};
  }

  // 同步单个 shot 节点（幂等：不重置 generated；plan_id/processing 改变才重置受影响镜头）
  function _syncOneShotNode(sn, sh, planId, materialProfile){
    const processing = _shotProcessing(sh, {material_profile:materialProfile});
    const oldProc = sn.data.processing;
    const oldStatus = sn.data.status;
    const oldPlanId = sn.data.plan_id;
    const planChanged = oldPlanId && oldPlanId !== planId;
    const procChanged = processing !== oldProc;
    const updates = {
      plan_id: planId,
      operation: sh.operation || sn.data.operation || "keep",
      start_time: sh.start_time, end_time: sh.end_time, duration: sh.duration_seconds,
      objective_observation: sh.objective_observation || sn.data.objective_observation || {},
      required_reference_states: sh.required_reference_states || sn.data.required_reference_states || [],
      reference_assets: sh.reference_assets || sn.data.reference_assets || [],
      needs_confirmation: !!sh.needs_confirmation,
      processing: processing,
    };
    // plan_id 改变或 processing 改变 → 重置受影响镜头（保留 result_ref 作回退，不删资产）
    if(planChanged || procChanged){
      if(processing === "generate_replace"){
        updates.status = "pending";
        updates.reason = "产品在场，仅替换产品（保留人脸/人物/背景/构图/原音频）";
      } else if(processing === "needs_analysis"){
        updates.status = "blocked";
        updates.reason = "产品识别未知，需重新识别";
      } else {
        updates.status = "reuse";
        updates.reason = sh.reason || "复用原片";
      }
    } else {
      updates.reason = sh.reason || sn.data.reason || "";
    }
    Canvas.store.updateNode(sn.id, updates);
  }

  // shot 节点自动化执行：真实调用后端 provider
  // 语义：reuse_original 直接裁剪原片；generate_replace 调用 PicoSpark Video 生成
  // 只有真实文件校验通过才进入 succeeded；失败允许重试
  async function runShotAuto(node){
    const d = node.data||{};
    const pid = Canvas.store.getProjectId();
    if(!pid){ return {ok:false, reason:"无项目 ID"}; }

    // 可等待 plan resolver：顾及 d.plan / 上游 / 缓存 / GET fallback（同一 plan_id 并发去重）
    const plan = await _resolvePlan(node);
    if(!plan || !plan.plan_id){ return {ok:false, reason:"缺少 plan_id，无法执行镜头"}; }
    const planId = plan.plan_id;
    const shotId = d.shot_id || d.shotId;
    if(!shotId){ return {ok:false, reason:"缺少 shot_id"}; }

    Canvas.store.updateNode(node.id, {status:"执行中…", error:null, job_id:null});

    try{
      const r = await Canvas.api.executeShot(pid, shotId, {plan_id: planId});
      if(!r || !(r.status==="queued" || r.status==="submitted") || !r.job_id){
        const msg = (r&&r.message)||"镜头执行启动失败";
        Canvas.store.updateNode(node.id, {status:"执行失败", error:msg});
        Canvas.toast("镜头"+shotId+" 执行失败："+msg, "error", 5000);
        return {ok:false, reason:msg};
      }
      const jobId = r.job_id;
      let job = r.job;

      Canvas.store.updateNode(node.id, {job_id:jobId});

      // 轮询到终态（reuse_original 裁剪原片快速完成；generate_replace 等待 provider 生成）。
      // queued/running 时只更新节点可见状态，不结束自动流程；轮询到 ok/failed/超时 才返回。
      let pollCount = 0;
      const maxPolls = 240; // 最多轮询 240 次（~20 分钟）
      while(job && (job.status==="queued" || job.status==="running")){
        if(pollCount >= maxPolls){
          const msg = "镜头"+shotId+" 轮询超时（等待 provider 响应超过时限）";
          Canvas.store.updateNode(node.id, {status:"执行失败", error:msg});
          Canvas.toast(msg, "error", 5000);
          return {ok:false, reason:msg};
        }
        // 更新可见进度（不结束流程）
        const stage = job.stage || job.status || "";
        const pmsg = job.message || "";
        Canvas.store.updateNode(node.id, {status: stage + (pmsg?(" · "+pmsg):""), error:null, job_id:jobId});
        Canvas.view&&Canvas.view.render&&Canvas.view.render();
        await new Promise(res=>setTimeout(res, 5000));
        pollCount++;
        const pr = await Canvas.api.getShotJob(pid, jobId);
        if(pr && pr.status==="ok" && pr.job){
          job = pr.job;
        } else {
          break;
        }
      }

      if(!job){ return {ok:false, reason:"轮询失败"}; }

      // 轮询中断（getShotJob 返回非 ok）且 job 仍为 queued/running → 判失败
      if(job.status === "queued" || job.status === "running"){
        const errMsg = job.error || (job.result && job.result.error) || job.message || "轮询中断：无法获取 job 终态";
        Canvas.store.updateNode(node.id, {status:"执行失败", error:errMsg});
        Canvas.toast("镜头"+shotId+" 执行失败："+errMsg, "error", 5000);
        return {ok:false, reason:errMsg};
      }

      if(job.status === "ok" || (job.result && job.result.status === "ok")){
        const result = job.result || {};
        const resultRef = result.result_ref || "";
        const resultUrl = result.result_url || "";
        const processing = result.processing || job.processing || d.processing;
        const provider = result.provider || "";
        const mode = result.mode || "";
        const stateRefs = result.state_references || [];
        const requiredStates = result.required_reference_states || [];
        // generate_replace 镜头严格校验：返回 reuse / provider 缺失 / result_ref 缺失 均判失败
        // （不能把复用原片冒充为生成成功，否则合成步骤会误用）
        const expectedGen = (d.processing === "generate_replace");
        if(expectedGen){
          if(processing === "reuse_original"){
            const msg = "镜头"+shotId+" 期望生成但返回复用原片（reuse），判失败";
            Canvas.store.updateNode(node.id, {status:"执行失败", error:msg});
            Canvas.toast(msg,"error",5000);
            return {ok:false, reason:msg};
          }
          if(!provider){
            const msg = "镜头"+shotId+" 生成结果缺少 provider provenance，判失败";
            Canvas.store.updateNode(node.id, {status:"执行失败", error:msg});
            Canvas.toast(msg,"error",5000);
            return {ok:false, reason:msg};
          }
          if(!_isAssetToken(resultRef)){
            const msg = "镜头"+shotId+" 生成结果缺少受控 result_ref，判失败";
            Canvas.store.updateNode(node.id, {status:"执行失败", error:msg});
            Canvas.toast(msg,"error",5000);
            return {ok:false, reason:msg};
          }
        }
        Canvas.store.updateNode(node.id, {
          status: processing==="reuse_original" ? "reuse" : "generated",
          result_ref: resultRef, result_url: resultUrl,
          processing: processing, provider: provider, mode: mode,
          actual_provider: result.actual_provider || job.actual_provider || provider,
          actual_model: result.actual_model || job.actual_model || "",
          task_id: result.task_id || job.task_id || "",
          job_id: jobId,
          submission_state: result.submission_state || job.video_stage || "",
          fallback: !!result.fallback,
          state_references: stateRefs, required_reference_states: requiredStates,
          start_time: result.start_time, end_time: result.end_time, duration: result.duration,
          error: null, version: (d.version||1)+1,
        });
        Canvas.toast("镜头"+shotId+" 执行完成（"+(processing==="reuse_original"?"复用原片":"生成成功")+"）","ok");
        return {ok:true};
      } else {
        const vstage = job.video_stage || (job.result && job.result.submission_state) || "";
        const isSubmissionUnknown = (vstage === "submission_unknown");
        const errMsg = job.error || (job.result && job.result.error) || job.message || "执行失败";
        // submission_unknown 单独标记：提交结果未知（可能已扣费），不得误读为普通失败或完成
        const failStatus = isSubmissionUnknown ? "提交未知" : "执行失败";
        Canvas.store.updateNode(node.id, {
          status: failStatus, error: errMsg, video_stage: vstage,
          task_id: (job.result && job.result.task_id) || job.task_id || "",
          job_id: jobId,
          actual_provider: (job.result && job.result.actual_provider) || job.actual_provider || "",
          actual_model: (job.result && job.result.actual_model) || job.actual_model || "",
          submission_state: vstage,
          processing: job.processing || d.processing,
        });
        Canvas.toast("镜头"+shotId+" "+failStatus+"："+errMsg, "error", isSubmissionUnknown?7000:5000);
        return {ok:false, reason:errMsg};
      }
    }catch(e){
      Canvas.store.updateNode(node.id, {status:"执行异常", error:e.message});
      Canvas.toast("镜头执行异常："+e.message,"error");
      return {ok:false, reason:e.message};
    }
  }

  // compose 节点自动化执行：前置条件校验 + 调用后端真实合成 API
  async function runComposeAuto(node){
    const d = node.data||{};
    // 收集上游所有 shot 节点
    const s = Canvas.store.state;
    const shotEdges = s.edges.filter(e=>e.target===node.id && e.targetHandle==="shot" && e.kind!=="automation");
    const shots = shotEdges.map(e=>{ const n=s.nodes.find(x=>x.id===e.source); return n; }).filter(n=>n&&n.type==="shot");
    if(!shots.length){ Canvas.toast("合成节点未连接任何镜头","warn"); return {ok:false,reason:"未连接镜头"}; }
    // 前置条件：所有 generate_replace 镜头必须有受控资产（status 校验由后端 compose 裁定）
    const shotData = shots.map(n=>({
      shot_id:n.data.shot_id, shotId:n.data.shotId,
      start_time:n.data.start_time, end_time:n.data.end_time, duration:n.data.duration,
      processing:n.data.processing, status:n.data.status,
      result_ref:n.data.result_ref||"", result_url:n.data.result_url||"",
      source_ref:n.data.source_ref||"",
      has_person:!!n.data.has_person, audio_policy:n.data.audio_policy||"keep_original",
      // 客观字段穿透（供后端 canonical 判定与统计，不再作前端人脸阻断）
      face_visible:n.data.face_visible, is_primary_visual:n.data.is_primary_visual,
      provider:n.data.provider||"", mode:n.data.mode||"",
      state_references:n.data.state_references||[],
      required_reference_states:n.data.required_reference_states||[],
    }));
    // 前置条件：所有 generate_replace 镜头必须有受控资产 AND status 为 generated/ok/succeeded
    // （后端 compose 会再校验，但前端要立即给可见错误，不凭 token 盲调合成）
    const COMPOSE_READY_STATUS = {"generated":true, "ok":true, "succeeded":true};
    const missing = shotData.filter(x=>x.processing==="generate_replace" &&
      (!_isAssetToken(x.result_ref||"") || !COMPOSE_READY_STATUS[x.status||""]));
    if(missing.length){
      Canvas.store.updateNode(node.id, {status:"前置条件不满足", error:"部分 generate_replace 镜头未就绪（缺资产或状态非 generated）"});
      return {ok:false, reason:"前置条件不满足："+missing.map(m=>m.shot_id).join(",")+" 缺少受控资产或未生成完成"};
    }
    // 处理方式由后端 canonical decide_shot_processing 裁决（按 product.present，不因人脸退回），
    // compose 只依据 processing 字段，不另写人脸阻断。
    // 获取 plan_id 和 source_video
    const pid = Canvas.store.getProjectId();
    const planEdge = s.edges.find(e=>e.target===node.id && e.targetHandle==="plan" && e.kind!=="automation");
    let planId = d.plan_id || "";
    if(!planId && planEdge){
      const pn = s.nodes.find(x=>x.id===planEdge.source);
      if(pn) planId = (pn.data&&pn.data.plan_id) || (pn.data&&pn.data.plan&&pn.data.plan.plan_id) || "";
    }
    // 查找 source_video token：兼容 asset_token/assetToken/source_ref/sourceRef/videoPath，仅接受 /asset:<32hex>
    let sourceVideo = "";
    const videoNodes = s.nodes.filter(n=>n.type==="video_source"||n.type==="video");
    for(const vn of videoNodes){
      const tok = _safeAssetToken(vn.data||{});
      if(tok){ sourceVideo = tok; break; }
    }
    Canvas.store.updateNode(node.id, {status:"合成中…", error:null});
    try{
      const r = await Canvas.api.compose(pid, {
        shots: shotData,
        audio_policy: d.audio_policy||"keep_original",
        plan_id: planId,
        source_video: sourceVideo,
      });
      if(r && r.status==="ok" && r.master){
        Canvas.store.updateNode(node.id, {
          status:"v"+r.version+" · 合成完成",
          entryId:r.entry_id, version:r.version,
          master:r.master, masterUrl:r.master_url||"",
          masterMedia:r.master_media||null,
          error:null,
        });
        Canvas.toast("合成完成 v"+r.version+"（"+(r.message||"")+"）","ok");
        return {ok:true, master:r.master};
      } else if(r && (r.status==="pending" || (r.status==="ok" && !r.master))){
        // master 为空 → 不得 succeeded，标记 pending（后端异步合成未完成）
        const cs = r.compose_status ? "（"+r.compose_status+"）" : "";
        Canvas.store.updateNode(node.id, {
          status:"合成 pending", entryId:r.entry_id, version:r.version,
          master:r.master||"", error:"合成结果 master 为空"+cs,
        });
        Canvas.toast("合成结果 pending：master 为空"+cs, "warn", 5000);
        return {ok:false, pending:true, master:r.master||"", reason:"合成结果 pending：master 为空"+cs};
      } else {
        Canvas.store.updateNode(node.id, {status:"合成失败", error:(r&&r.message)||"合成失败"});
        Canvas.toast((r&&r.message)||"合成失败","error",5000);
        return {ok:false, reason:(r&&r.message)||"合成失败"};
      }
    }catch(e){
      Canvas.store.updateNode(node.id, {status:"合成异常", error:e.message});
      Canvas.toast("合成异常："+e.message,"error");
      return {ok:false, reason:e.message};
    }
  }

  // 批量候选：为同一镜头创建多个候选生成节点
  function addShotCandidate(srcShotNode){
    const d = srcShotNode.data||{};
    const copy = Canvas.store.addNode("shot", (srcShotNode.x||0)+40, (srcShotNode.y||0)+150, {
      title:(d.title||"镜头")+" 候选",
      shotId:d.shotId, shot_id:d.shot_id,
      start_time:d.start_time, end_time:d.end_time, duration:d.duration,
      timeRange:d.timeRange, processing:d.processing, status:"candidate",
      operation:d.operation, source_ref:"", result_ref:"",
      version:d.version||1, has_person:!!d.has_person, is_material:!!d.is_material,
      audio_policy:d.audio_policy||"keep_original", _candidate:true,
    });
    Canvas.toast("已添加候选镜头节点（可批量合成时选择）","ok");
    return copy;
  }

  // ====== 剪辑工作台 ======
  function createDefaultEdl(){
    return {
      version:1, timeline_in_fps:30,
      resolution:{width:720,height:1280},
      audio:{source_token:"",offset:0,policy:"reuse_original"},
      shots:[], subtitles:[],
    };
  }

  // 从连线收集上游数据 → 构建 EDL
  function collectWorkbenchInputs(node){
    const s=Canvas.store.state;
    const result={video:"",storyboard:[],shots:[],images:[]};
    // 原视频：统一用受控 token 提取（兼容 video_source 的 videoPath 与 compose 的 master）
    const vEdge=s.edges.find(e=>e.target===node.id && e.targetHandle==="video");
    if(vEdge){ const vn=s.nodes.find(n=>n.id===vEdge.source); if(vn&&vn.data){ result.video=_safeAssetToken(vn.data); } }
    // 分镜/字幕
    const sbEdge=s.edges.find(e=>e.target===node.id && e.targetHandle==="storyboard");
    if(sbEdge){ const an=s.nodes.find(n=>n.id===sbEdge.source); if(an&&an.data&&an.data.storyboard){ result.storyboard=an.data.storyboard; } }
    // 镜头视频
    const shotEdges=s.edges.filter(e=>e.target===node.id && e.targetHandle==="shot");
    shotEdges.forEach(function(e){ const sn=s.nodes.find(n=>n.id===e.source); if(sn) result.shots.push(sn); });
    // 产品图
    const imgEdges=s.edges.filter(e=>e.target===node.id && e.targetHandle==="image");
    imgEdges.forEach(function(e){ const in_=s.nodes.find(n=>n.id===e.source); if(in_) result.images.push(in_); });
    return result;
  }

  // 从上游镜头节点自动生成 EDL（如果节点还没有 EDL）
  function _autoBuildEdl(node){
    var inputs=collectWorkbenchInputs(node);
    var edl=node.data.edl||createDefaultEdl();
    // 原音频
    if(inputs.video && _isAssetToken(inputs.video)){ edl.audio.source_token=inputs.video; }
    // 从镜头节点生成 shots
    if(inputs.shots.length && (!edl.shots || edl.shots.length===0)){
      edl.shots=inputs.shots.map(function(sn){
        var d=sn.data||{};
        var token=_safeAssetToken(d);
        return {
          shot_id:d.shot_id||d.shotId||0,
          label:d.title||"",
          source:{kind:d.processing==="generate_replace"?"generated":"original",asset_token:token},
          timeline:{start:d.start_time||0,end:d.end_time||0},
          source_offset:0,trim:{in_point:0,out_point:0},
          duration:d.duration||((d.end_time||0)-(d.start_time||0)),
          mute:d.processing==="generate_replace",  // 生成镜头默认静音
          last_frame_freeze:false,status:d.status||"pending",
        };
      });
    }
    return edl;
  }

  function openWorkbenchEditor(node){
    // 新流程：有 generationShots 时从其构建 EDL；旧项目无 generationShots 时回退 _autoBuildEdl
    if(node.data && node.data.generationShots && node.data.generationShots.length){
      _syncWorkbenchEdl(node);
    } else if(!node.data.edl || !node.data.edl.shots){
      var edl=_autoBuildEdl(node);
      Canvas.store.updateNode(node.id,{edl:edl});
    }
    Canvas.workbench.open(node);
  }

  // 渲染导出：保存 EDL → 启动渲染 → 轮询 → 更新节点
  async function runWorkbenchRender(node){
    const pid=Canvas.store.getProjectId();
    if(!pid){ Canvas.toast("无项目","error"); return {ok:false,reason:"无项目"}; }
    var d=node.data||{};
    // 检查生成替换镜头是否全部就绪：缺少则明确提示，不偷偷回退原片
    var _genShots = d.generationShots || [];
    var _missingGen = _genShots.filter(function(gs){
      return gs.processing === "generate_replace" && (!gs.result_ref || !_isAssetToken(gs.result_ref));
    });
    if(_missingGen.length){
      var _msg = "以下生成镜头未就绪，无法本地合成：" + _missingGen.map(function(gs){ return gs.shot_id; }).join(", ");
      Canvas.toast(_msg, "error", 5000);
      return {ok:false, reason:_msg};
    }
    // 确保 EDL：有 generationShots 时从其同步构建
    if(d.generationShots && d.generationShots.length){
      _syncWorkbenchEdl(node);
      d = node.data || {};
    }
    var edl=d.edl||_autoBuildEdl(node);
    Canvas.store.updateNode(node.id,{edl:edl,renderStatus:"running",renderError:null});
    Canvas.view&&Canvas.view.render&&Canvas.view.render();
    var wbId=d.workbenchId||("wb"+Date.now().toString(36)+Math.random().toString(36).slice(2,8));
    Canvas.store.updateNode(node.id,{workbenchId:wbId});
    try{
      // 保存 EDL
      var sr=await Canvas.api.saveWorkbench(pid,{workbench_id:wbId,name:d.title||"剪辑工作台",edl:edl});
      if(!sr||sr.status!=="ok"){ Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:(sr&&sr.message)||"EDL保存失败"}); Canvas.toast((sr&&sr.message)||"EDL保存失败","error"); return {ok:false,reason:"EDL保存失败"}; }
      // 启动渲染
      var rr=await Canvas.api.renderWorkbench(pid,wbId);
      if(!rr||!(rr.status==="queued")||!rr.job_id){ Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:(rr&&rr.message)||"渲染启动失败"}); Canvas.toast((rr&&rr.message)||"渲染启动失败","error"); return {ok:false,reason:"渲染启动失败"}; }
      var jobId=rr.job_id;
      Canvas.store.updateNode(node.id,{renderJobId:jobId});
      // 轮询
      var job=rr.job;
      var pollCount=0;
      var maxPolls=120; // ~10 分钟
      while(job && (job.status==="queued"||job.status==="running")){
        if(pollCount>=maxPolls){ Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:"轮询超时"}); Canvas.toast("渲染轮询超时","error"); return {ok:false,reason:"轮询超时"}; }
        var stage=job.stage||job.status||"";
        Canvas.store.updateNode(node.id,{renderStatus:"running",renderError:null});
        Canvas.view&&Canvas.view.render&&Canvas.view.render();
        await new Promise(function(res){setTimeout(res,5000);});
        pollCount++;
        var pr=await Canvas.api.getWorkbenchJob(pid,jobId);
        if(pr&&pr.status==="ok"&&pr.job){ job=pr.job; } else { break; }
      }
      if(!job){ Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:"轮询失败"}); return {ok:false,reason:"轮询失败"}; }
      if(job.status==="ok"&&job.result&&job.result.master){
        Canvas.store.updateNode(node.id,{
          renderStatus:"ok",renderError:null,
          masterToken:job.result.master,masterUrl:job.result.master_url||"",
          renderVersion:job.result.version,
        });
        Canvas.toast("剪辑工作台渲染完成","ok");
        // 创建/更新成片输出节点
        _upsertWorkbenchOutputNode(node,job.result);
        return {ok:true};
      } else {
        var errMsg=(job.result&&job.result.message)||job.message||"渲染失败";
        Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:errMsg});
        Canvas.toast("渲染失败："+errMsg,"error",5000);
        return {ok:false,reason:errMsg};
      }
    }catch(e){ Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:e.message}); Canvas.toast("渲染异常："+e.message,"error"); return {ok:false,reason:e.message}; }
  }

  // 渲染成功后创建/更新成片输出节点
  function _upsertWorkbenchOutputNode(wbNode,result){
    const s=Canvas.store.state;
    // 查找已连接的 result 节点
    const rEdge=s.edges.find(e=>e.source===wbNode.id && e.sourceHandle==="master" && e.targetHandle==="task");
    if(rEdge){
      const rn=s.nodes.find(n=>n.id===rEdge.target);
      if(rn){ Canvas.store.updateNode(rn.id,{real:{video_url:result.master_url||"",title:"剪辑工作台成片"},status:"已生成",masterToken:result.master||""}); return; }
    }
    // 无连接的 result 节点 → 新建
    const result2=Canvas.store.addNode("result",(wbNode.x||0)+260,(wbNode.y||0),{
      title:"成片结果 · 剪辑工作台",status:"已生成",real:{video_url:result.master_url||"",title:"剪辑工作台成片"},masterToken:result.master||"",
      shots:null,stateBadge:{kind:"real",text:"成片"},
    });
    Canvas.store.addEdge(wbNode.id,"master",result2.id,"task");
    Canvas.toast("已创建成片输出节点","ok");
  }

  // 服务重启后恢复：检查所有 editing_workbench 节点的 renderJobId，
  // 若状态为 queued/running 则用同一 jobId 继续 GET 轮询（绝不重新 POST render）。
  // interrupted/failed → 显示原始错误；ok → 更新工作台和成片节点。
  async function resumeCompletedShotJobs(wbNode){
    var pid = Canvas.store.getProjectId();
    if(!pid) return;
    var d = wbNode.data || {};
    var genShots = d.generationShots || [];
    for(var i=0; i<genShots.length; i++){
      var gs = genShots[i];
      if(gs.result_ref && _isAssetToken(gs.result_ref)) continue;
      if(!gs.job_id) continue;
      try{
        var pr = await Canvas.api.getShotJob(pid, gs.job_id);
        if(pr && pr.status === "ok" && pr.job){
          var job = pr.job;
          if(job.status === "ok" && job.result && job.result.result_ref){
            var result = job.result;
            gs.status = "generated";
            gs.video_status = "completed";
            gs.result_ref = result.result_ref || "";
            gs.result_url = result.result_url || "";
            gs.error = null;
            gs.actual_provider = result.actual_provider || "picospark_video";
            gs.task_id = result.task_id || job.task_id || gs.task_id;
            if(result.generation_prompt){
              gs.video_prompt_snapshot = result.generation_prompt;
            }
            _updateGenShot(wbNode, gs);
            Canvas.toast("镜头"+gs.shot_id+" 已恢复生成结果","ok",2000);
          } else if(job.status === "failed"){
            gs.status = "failed";
            gs.video_status = "failed";
            gs.error = job.error || job.message || "生成失败";
            _updateGenShot(wbNode, gs);
          }
        }
      }catch(e){ /* silent */ }
    }
  }

  async function resumeWorkbenchJobs(){
    const s=Canvas.store.state;
    const pid=Canvas.store.getProjectId();
    if(!pid) return;
    // 恢复已完成的 shot job 结果（服务重启后前端没拿到结果的情况）
    const allWb=s.nodes.filter(function(n){ return n.type==="editing_workbench"; });
    for(const wb of allWb){ try{ await resumeCompletedShotJobs(wb); }catch(e){} }
    const wbNodes=s.nodes.filter(function(n){ return n.type==="editing_workbench" && n.data && n.data.renderJobId && (n.data.renderStatus==="running"||!n.data.renderStatus); });
    for(const node of wbNodes){
      const jobId=node.data.renderJobId;
      // 只 GET 轮询，绝不重新 POST render
      try{
        const pr=await Canvas.api.getWorkbenchJob(pid,jobId);
        if(!pr||pr.status!=="ok"||!pr.job) continue;
        const job=pr.job;
        if(job.status==="ok"&&job.result&&job.result.master){
          Canvas.store.updateNode(node.id,{
            renderStatus:"ok",renderError:null,
            masterToken:job.result.master,masterUrl:job.result.master_url||"",
            renderVersion:job.result.version,
          });
          _upsertWorkbenchOutputNode(node,job.result);
        } else if(job.status==="failed"||job.status==="interrupted"){
          var errMsg=(job.result&&job.result.message)||job.message||"渲染失败（服务曾重启）";
          Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:errMsg});
        } else if(job.status==="queued"||job.status==="running"){
          // 继续轮询同一 jobId
          Canvas.store.updateNode(node.id,{renderStatus:"running",renderError:null});
          _pollWorkbenchJob(node,jobId,0);
        }
      }catch(e){ /* 静默失败，不阻塞画布加载 */ }
    }
  }

  // 有界轮询工作台渲染任务（只 GET，不 POST）
  async function _pollWorkbenchJob(node,jobId,pollCount){
    const pid=Canvas.store.getProjectId();
    if(!pid) return;
    var maxPolls=120; // ~10 分钟
    while(true){
      if(pollCount>=maxPolls){ Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:"轮询超时"}); return; }
      Canvas.view&&Canvas.view.render&&Canvas.view.render();
      await new Promise(function(res){setTimeout(res,5000);});
      pollCount++;
      var pr;
      try{ pr=await Canvas.api.getWorkbenchJob(pid,jobId); }catch(e){ break; }
      if(!pr||pr.status!=="ok"||!pr.job) break;
      var job=pr.job;
      if(job.status==="ok"&&job.result&&job.result.master){
        Canvas.store.updateNode(node.id,{
          renderStatus:"ok",renderError:null,
          masterToken:job.result.master,masterUrl:job.result.master_url||"",
          renderVersion:job.result.version,
        });
        Canvas.toast("剪辑工作台渲染完成","ok");
        _upsertWorkbenchOutputNode(node,job.result);
        return;
      } else if(job.status==="failed"||job.status==="interrupted"){
        var errMsg=(job.result&&job.result.message)||job.message||"渲染失败";
        Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:errMsg});
        Canvas.toast("渲染失败："+errMsg,"error",5000);
        return;
      }
      // queued/running → 继续轮询
    }
    Canvas.store.updateNode(node.id,{renderStatus:"failed",renderError:"轮询中断"});
  }


  // ====== 新流程：从策略节点拖线收束为一个剪辑工作台节点 ======
  // 同步已连接到 strategy 的所有 editing_workbench 的 generationShots（runPlan/applyConfirm 后调用）
  function _syncConnectedWorkbenches(stratNode){
    const s = Canvas.store.state;
    const wbEdges = s.edges.filter(function(e){
      return e.source===stratNode.id && e.sourceHandle==="plan" && e.targetHandle==="plan";
    });
    wbEdges.forEach(function(e){
      const wb = s.nodes.find(function(n){ return n.id===e.target; });
      if(wb && wb.type==="editing_workbench"){
        createOrSyncWorkbenchFromPlan(stratNode, wb);
      }
    });
  }

  // 生成签名：基于影响镜头产物的输入计算稳定签名。
  // 签名相同则即使 plan_id 改变也保留已成功 result_ref/job_id/task_id。
  function _generationSignature(shot, processing, origShot){
    var obj = {
      shot_id: shot.shot_id,
      start_time: shot.start_time || 0,
      end_time: shot.end_time || 0,
      duration: shot.duration_seconds || shot.duration || 0,
      processing: processing,
      operation: shot.operation || "keep",
      target_material: shot.target_material || "",
      target_state_label: shot.target_state_label || "",
      required_reference_states: shot.required_reference_states || [],
      visual_summary: (origShot.visual_summary || "").slice(0, 200),
      obj_product_present: (shot.objective_observation && shot.objective_observation.product) ?
        shot.objective_observation.product.present : null,
      mat_is_material: (shot.material_analysis || {}).is_material_shot || false,
    };
    try { return JSON.stringify(obj); } catch(e){ return ""; }
  }

  // ====== Terminal/non-terminal status helpers (testable, single source) ======
  function _isNonTerminalStatus(st){
    if(!st) return false;
    if(st === "执行中…") return true;
    if(/queued|running|执行中|提交未知/.test(st)) return true;
    if(st.indexOf("…") >= 0) return true;
    return false;
  }
  function _isTerminalStatus(st){ return !_isNonTerminalStatus(st); }

  // Module-level in-flight registry shared by continueQueryWorkbenchShot and resumeWorkbenchShotJobs.
  // key = workbenchId + "|" + jobId (never shot_id alone).
  var _pollInFlight = {};
  // Resume stats for testing (concurrency cap verification, dedup verification)
  var _resumeStats = { total: 0, maxConcurrent: 0, processed: 0 };
  // Single-flight: only one resume batch may run at a time. Concurrent resumeWorkbenchShotJobs
  // calls reuse/await the same in-flight batch instead of each spawning its own worker pool.
  var _resumeInFlight = null;

  // ====== 上游生成服务降级 ======
  // 检查指定能力类型是否可用（type: text_generation/image_generation/video_generation）
  function isGenerationAvailable(type){
    var caps = Canvas.store.state.capabilities;
    if(!caps || !caps.capabilities) return false; // 未加载时禁用（fail-closed）
    var cap = caps.capabilities[type];
    return cap ? cap.available !== false : false;
  }
  function getGenerationDisabledReason(type){
    var caps = Canvas.store.state.capabilities;
    if(!caps || !caps.capabilities) return "";
    var cap = caps.capabilities[type];
    if(cap && cap.available === false) return cap.reason || "生成服务暂时不可用";
    return "";
  }
  async function loadCapabilities(){
    try{
      var r = await Canvas.api.fetchCapabilities();
      if(r && r.status === "ok" && r.capabilities){
        Canvas.store.state.capabilities = r;
        Canvas.store.state.capabilitiesRevision = (Canvas.store.state.capabilitiesRevision||0)+1;
        // 清除节点渲染缓存签名，强制下次 render 重建所有节点
        if(Canvas.view && Canvas.view.invalidateNodeCache){
          Canvas.view.invalidateNodeCache();
        }
        Canvas.view && Canvas.view.render && Canvas.view.render();
        // 已打开的工作台也同步刷新
        if(Canvas.workbench && Canvas.workbench.rerender){
          Canvas.workbench.rerender();
        }
      }
    }catch(e){
      // 请求失败时保持禁用状态（fail-closed），不恢复 capabilities
    }
  }
  function isAnyGenerationDisabled(){
    return !isGenerationAvailable("text_generation") || !isGenerationAvailable("image_generation") || !isGenerationAvailable("video_generation");
  }

  // Reconstruct generation_signature from an old gs record.
  // Returns the signature string only if ALL signature-input fields are present
  // (including the new target_material/target_state_label/_mat_is_material);
  // returns null when fields are incomplete (untrustworthy old record).
  function _reconstructSignatureFromGs(gs){
    if(!gs || typeof gs !== "object") return null;
    if(!("target_material" in gs)) return null;
    if(!("target_state_label" in gs)) return null;
    if(!("_mat_is_material" in gs)) return null;
    var obj = {
      shot_id: gs.shot_id,
      start_time: gs.start_time || 0,
      end_time: gs.end_time || 0,
      duration: gs.duration || 0,
      processing: gs.processing,
      operation: gs.operation || "keep",
      target_material: gs.target_material || "",
      target_state_label: gs.target_state_label || "",
      required_reference_states: gs.required_reference_states || [],
      visual_summary: (gs.visual_summary || "").slice(0, 200),
      obj_product_present: (gs.objective_observation && gs.objective_observation.product) ?
        gs.objective_observation.product.present : null,
      mat_is_material: gs._mat_is_material || false,
    };
    try { return JSON.stringify(obj); } catch(e){ return null; }
  }

  // 实时计算工作台输入阻塞原因（只读纯函数）：每次都从当前 Canvas.store.state 的真实连线、
  // 当前 storyboard、当前受控原视频 token、当前产品图受控 token 和 generationShots 重新计算。
  // 不信任持久化 input_blockers：用户在工作台创建后补连/断开产品图/视频/分镜，应立即放行/阻止。
  function getWorkbenchInputBlockers(wbNode){
    var d = (wbNode && wbNode.data) || {};
    var genShots = d.generationShots || [];
    var inputs = collectWorkbenchInputs(wbNode);
    var blockers = [];
    if(!inputs.storyboard || !inputs.storyboard.length){
      blockers.push({ key: "storyboard", message: "缺少分镜连接或分镜为空，请连接拆解节点并执行拆解" });
    }
    if(!inputs.video || !_isAssetToken(inputs.video)){
      if(!d.is_rebuild){
        blockers.push({ key: "video", message: "缺少受控原视频，请连接已上传的视频源" });
      }
    }
    var hasGenReplace = genShots.some(function(gs){ return gs.processing === "generate_replace"; });
    var hasProductToken = (inputs.images || []).some(function(img){
      return _isAssetToken(_safeAssetToken((img && img.data) || {}));
    });
    if(hasGenReplace && !hasProductToken){
      blockers.push({ key: "product_image", message: "计划包含替换镜头但缺少产品图，请连接产品图到工作台" });
    }
    return blockers;
  }

  // 从 plan 首个 variant timeline 建立/同步工作台内部 generationShots。
  // 幂等：plan 刷新按 generation_signature 同步，签名不变则保留已成功结果（即使 plan_id 改变）。
  // 不创建 shot/compose/result 节点。缺上游节点时显示明确阻塞原因，不崩溃。
  function createOrSyncWorkbenchFromPlan(stratNode, wbNode){
    var s = Canvas.store.state;
    var plan = (stratNode.data && stratNode.data.plan) || getUpstreamPlan(stratNode);
    if(!plan || !plan.plan_id){ Canvas.toast("请先生成裂变计划","warn"); return; }
    var variants = plan.variants || [];
    if(!variants.length){ Canvas.toast("计划无 variant","warn"); return; }
    var timeline = (variants[0].timeline || []);
    if(!timeline.length){ Canvas.toast("计划无可生成镜头","warn"); return; }

    var planId = plan.plan_id || "";

    // 查找上游 analyze（取 storyboard 缩略图/visual_summary）——显式空值保护
    var analyzeNode = null;
    var sbEdge = s.edges.find(function(e){ return e.target===stratNode.id && e.targetHandle==="storyboard"; });
    if(sbEdge){ analyzeNode = s.nodes.find(function(n){ return n.id===sbEdge.source; }) || null; }
    var storyboard = (analyzeNode && analyzeNode.data && analyzeNode.data.storyboard) || [];

    // 查找上游 video_source（取原视频受控 token）——显式空值保护：analyzeNode 为 null 时不访问 .id
    var videoSource = null;
    if(analyzeNode){
      var vsEdge = s.edges.find(function(e){ return e.target===analyzeNode.id && e.targetHandle==="video"; });
      if(vsEdge){ videoSource = s.nodes.find(function(n){ return n.id===vsEdge.source; }) || null; }
    }
    var videoToken = videoSource ? _safeAssetToken(videoSource.data || {}) : "";

    // 已有 generationShots：按 shot_id 索引
    var existingShots = (wbNode.data && wbNode.data.generationShots) || [];
    var existingMap = {};
    existingShots.forEach(function(gs){ existingMap[gs.shot_id] = gs; });

    // Build new generationShots, deciding preserve vs reset per generation_signature.
    // - oldSig non-empty and strictly equal  -> same signature (trusted)
    // - oldSig non-empty and different       -> signature changed
    // - oldSig empty                         -> try reconstruct from old gs fields;
    //   only if ALL fields present and strictly equal -> same; otherwise untrustworthy.
    var newGenShots = timeline.map(function(shot, i){
      var origShot = storyboard.find(function(sb){ return sb.shot_id===shot.shot_id; }) || {};
      var processing = _shotProcessing(shot, plan);
      var old = existingMap[shot.shot_id] || {};
      var sig = _generationSignature(shot, processing, origShot);
      var oldSig = old.generation_signature || "";

      var sigSame = false;
      if(oldSig){
        sigSame = (oldSig === sig);
      } else {
        var reconstructed = _reconstructSignatureFromGs(old);
        if(reconstructed !== null && reconstructed === sig) sigSame = true;
      }

      // Preserve successful result: signature strictly same AND has valid result_ref
      var planResultRef = shot.result_ref || "";
      var preservePlanResult = _isAssetToken(planResultRef);
      var preserveResult = preservePlanResult || (sigSame && old.result_ref && _isAssetToken(old.result_ref));
      // Preserve running task: signature strictly same AND has job_id AND non-terminal status
      var preserveRunning = sigSame && old.job_id && _isNonTerminalStatus(old.status || "");

      var gs = {
        shot_id: shot.shot_id,
        start_time: shot.start_time || 0,
        end_time: shot.end_time || 0,
        duration: shot.duration_seconds || shot.duration || 0,
        time_range: _shotTimeRange(shot),
        processing: processing,
        operation: shot.operation || "keep",
        status: preserveResult ? (old.status || "generated")
             : (preserveRunning ? (old.status || "执行中…") : _shotStatusValue(processing)),
        visual_summary: (origShot.visual_summary || "").slice(0, 200),
        thumbnail_url: origShot.thumbnail_url || "",
        objective_observation: shot.objective_observation || {},
        target_material: shot.target_material || "",
        target_state_label: shot.target_state_label || "",
        _mat_is_material: ((shot.material_analysis || {}).is_material_shot) || false,
        needs_confirmation: !!shot.needs_confirmation,
        needs_analysis: processing === "needs_analysis",
        required_reference_states: shot.required_reference_states || [],
        reason: shot.reason || "",
        plan_id: planId,
        generation_signature: sig,
        // 提示词：保存完整基础提示词，优先级 image_prompt_cn → prompt → prompt_cn → replication.prompt_cn
        image_prompt_cn: shot.image_prompt_cn || shot.prompt || shot.prompt_cn || (shot.replication||{}).prompt_cn || "",
        prompt: shot.prompt || shot.prompt_cn || (shot.replication||{}).prompt_cn || "",
        prompt_cn: shot.prompt_cn || (shot.replication||{}).prompt_cn || "",
        prompt_en: shot.prompt_en || (shot.replication||{}).prompt_en || "",
        negative_prompt: shot.negative_prompt || (shot.replication||{}).negative_prompt || "",
        shot_description: shot.description || (shot.objective_observation||{}).summary || "",
        // 产品分析结果（通用结构，不写死具体品类）
        product_analysis: (shot.objective_observation||{}).product || (shot.material_analysis||{}).product || null,
        objective_observation: shot.objective_observation || null,
        // rebuild（一键复刻）专有字段
        generation_mode: shot.generation_mode || "",
        video_prompt: shot.video_prompt || "",
        dialogue: shot.dialogue || "",
        subtitle: shot.subtitle || "",
        new_scene_description: shot.new_scene_description || shot.description || "",
        shot_size: shot.shot_size || "",
        camera_movement: shot.camera_movement || "",
        composition: shot.composition || "",
        subject_action: shot.subject_action || "",
        product_state: shot.product_state || "",
        transition: shot.transition || "cut",
        visual_change: shot.visual_change || "",
        selected_product_asset_id: shot.selected_product_asset_id || "",
        full_video_split: !!shot.full_video_split,
        planned_shot_id: shot.planned_shot_id || shot.shot_id,
      };

      if(preserveResult){
        // Signature same: preserve successful result (result_ref/job_id/task_id/provider/model)
        gs.result_ref = preservePlanResult ? planResultRef : old.result_ref;
        gs.result_url = preservePlanResult ? (shot.result_url || "") : (old.result_url || "");
        gs.job_id = preservePlanResult ? ((plan.full_video_generation||{}).job_id || "") : (old.job_id || "");
        gs.task_id = preservePlanResult ? (shot.task_id || (plan.full_video_generation||{}).task_id || "") : (old.task_id || "");
        gs.actual_provider = preservePlanResult ? (shot.actual_provider || "picospark_video") : (old.actual_provider || "");
        gs.actual_model = preservePlanResult ? (shot.actual_model || "picospark_video") : (old.actual_model || "");
        gs.active_video_asset_id = gs.result_ref;
        gs.active_video_url = gs.result_url;
        gs.video_status = "completed";
        gs.error = null;
      } else if(preserveRunning){
        // Signature same, status non-terminal: preserve job_id/task_id/status/provider/model for resume
        gs.result_ref = old.result_ref || "";
        gs.result_url = old.result_url || "";
        gs.job_id = old.job_id || "";
        gs.task_id = old.task_id || "";
        gs.actual_provider = old.actual_provider || "";
        gs.actual_model = old.actual_model || "";
        gs.status = old.status || "执行中…";
        gs.error = old.error || null;
      } else {
        // Signature changed, new shot, or untrustworthy old record: reset result fields.
        // Save audit info for old results that can no longer be trusted.
        if(old.result_ref && _isAssetToken(old.result_ref)){
          gs.previous_result_ref = old.result_ref;
          gs.previous_result_url = old.result_url || "";
        }
        gs.result_ref = "";
        gs.result_url = "";
        gs.job_id = "";
        gs.task_id = "";
        gs.actual_provider = "";
        gs.actual_model = "";
        gs.error = null;
        if(processing === "needs_analysis" || processing === "needs_confirmation"){
          gs.status = "blocked";
        }
      }
      return gs;
    });

    // 构建/更新 EDL shots（供 FFmpeg 渲染使用）
    var edl = (wbNode.data && wbNode.data.edl) || createDefaultEdl();
    // 原音频 token
    if(videoToken){ edl.audio.source_token = videoToken; edl.audio.policy = "reuse_original"; }
    // 从 generationShots 构建 EDL shots
    edl.shots = newGenShots.map(function(gs){
      var isGenerated = gs.processing === "generate_replace" && _isAssetToken(gs.result_ref);
      var token = isGenerated ? gs.result_ref : videoToken;
      var kind = isGenerated ? "generated" : "original";
      // P0-2: 生成片段从 result_ref 源（独立视频，起始 0）截取 → source_offset=0；
      //       复用原片从原视频 start_time 处截取 → source_offset=start_time。
      var source_offset = isGenerated ? 0 : gs.start_time;
      return {
        shot_id: gs.shot_id,
        label: "镜头" + gs.shot_id,
        source: { kind: kind, asset_token: token },
        timeline: { start: gs.start_time, end: gs.end_time },
        source_offset: source_offset,
        trim: { in_point: 0, out_point: 0 },
        duration: gs.duration || ((gs.end_time || 0) - (gs.start_time || 0)),
        mute: gs.processing === "generate_replace",
        last_frame_freeze: false,
        status: gs.status,
      };
    });

    // Default generationSettings: merge defaults with existing (existing values win, fill missing).
    var genSettings = Object.assign({
      model: "picospark_video",
      aspect_ratio: "9:16",
      failure_strategy: "continue_on_error",
    }, (wbNode.data && wbNode.data.generationSettings) || {});
    var audioMode = (wbNode.data && wbNode.data.audioMode) || "reuse_original";
    var subtitleMode = (wbNode.data && wbNode.data.subtitleMode) || "preserve_original";
    // rebuild（一键复刻）：初次 EDL 建立就使用正确默认值 — 默认静音，字幕从新脚本生成
    var isRebuild = (plan.strategy === "rebuild");
    if(isRebuild){
      if(!wbNode.data || !wbNode.data.audioMode) audioMode = "mute";
      if(!wbNode.data || !wbNode.data.subtitleMode) subtitleMode = "regenerate";
    }

    Canvas.store.updateNode(wbNode.id, {
      plan_id: planId,
      generationShots: newGenShots,
      generationSettings: genSettings,
      audioMode: audioMode,
      subtitleMode: subtitleMode,
      edl: edl,
      is_rebuild: isRebuild,
      rebuild_pipeline: isRebuild ? (plan.rebuild_pipeline || "") : "",
      full_video_prompt: isRebuild ? (plan.full_video_prompt || "") : "",
      full_video_generation: isRebuild ? (plan.full_video_generation || {}) : {},
      full_video_status: isRebuild ? ((plan.full_video_generation||{}).status || "pending") : "",
      full_video_job_id: isRebuild ? ((plan.full_video_generation||{}).job_id || (wbNode.data&&wbNode.data.full_video_job_id) || "") : "",
      full_video_url: isRebuild ? ((plan.full_video_generation||{}).asset_url || "") : "",
      full_video_ref: isRebuild ? ((plan.full_video_generation||{}).asset_ref || "") : "",
      rewritten_script: isRebuild ? (plan.rewritten_script || {}) : (wbNode.data && wbNode.data.rewritten_script) || {},
      product_brief: isRebuild ? (plan.product_brief || {}) : (wbNode.data && wbNode.data.product_brief) || {},
      confirmation_status: isRebuild ? (plan.confirmation_status || "pending") : (wbNode.data && wbNode.data.confirmation_status) || "",
      audio_policy: isRebuild ? (plan.audio_policy || null) : (wbNode.data && wbNode.data.audio_policy) || null,
    });
    // 实时计算持久化 input_blockers：基于刚写入的 generationShots 与当前画布连线。
    var freshWb = Canvas.store.state.nodes.find(function(n){ return n.id === wbNode.id; }) || wbNode;
    var blockers = getWorkbenchInputBlockers(freshWb);
    Canvas.store.updateNode(wbNode.id, { input_blockers: blockers });
    Canvas.view && Canvas.view.render && Canvas.view.render();
  }

  // 从策略节点拖线到空白处：创建或选中一个剪辑工作台节点
  // 幂等：同一策略已有工作台时只选中并同步，不重复创建
  function createOrSyncWorkbenchAtPosition(stratNode, wx, wy){
    var s = Canvas.store.state;
    // 查找已连接到本策略 plan 端口的工作台
    var existingWb = null;
    for(var i=0; i<s.edges.length; i++){
      var e = s.edges[i];
      if(e.source===stratNode.id && e.sourceHandle==="plan" && e.targetHandle==="plan"){
        var n = s.nodes.find(function(x){ return x.id===e.target; });
        if(n && n.type==="editing_workbench"){ existingWb = n; break; }
      }
    }
    if(existingWb){
      // 已有工作台：只选中并同步
      Canvas.store.select(existingWb.id);
      createOrSyncWorkbenchFromPlan(stratNode, existingWb);
      Canvas.toast("已有剪辑工作台，已选中并同步","ok");
      return;
    }
    // 新建工作台节点
    var wbNode = Canvas.store.addNode("editing_workbench", wx-90, wy-60, {
      title:"剪辑工作台",
      plan_id:"",
      generationShots:[],
      generationSettings:{ model:"picospark_video", aspect_ratio:"9:16", failure_strategy:"stop_on_error" },
      audioMode:"reuse_original",
      subtitleMode:"preserve_original",
      edl:createDefaultEdl(),
    });
    // 连接 strategy.plan → workbench.plan
    Canvas.store.addEdge(stratNode.id, "plan", wbNode.id, "plan");
    // 自动连接上游 video_source.video → workbench.video
    var sbEdge = s.edges.find(function(e){ return e.target===stratNode.id && e.targetHandle==="storyboard"; });
    if(sbEdge){
      var analyzeNode = s.nodes.find(function(n){ return n.id===sbEdge.source; });
      if(analyzeNode){
        Canvas.store.addEdge(analyzeNode.id, "storyboard", wbNode.id, "storyboard");
        // 连接原视频 video_source.video → workbench.video
        var vsEdge = s.edges.find(function(e){ return e.target===analyzeNode.id && e.targetHandle==="video"; });
        if(vsEdge){
          var vsNode = s.nodes.find(function(n){ return n.id===vsEdge.source; });
          if(vsNode){ Canvas.store.addEdge(vsNode.id, "video", wbNode.id, "video"); }
        }
      }
    }
    // 连接已上传的产品图 → workbench.image
    s.nodes.forEach(function(n){
      if(n.type==="image_ref" && n.data && (n.data.url || n.data.assetId)){
        var exists = s.edges.some(function(e){ return e.source===n.id && e.sourceHandle==="image" && e.target===wbNode.id && e.targetHandle==="image"; });
        if(!exists){ Canvas.store.addEdge(n.id, "image", wbNode.id, "image"); }
      }
    });
    // 同步 generationShots（addEdge 的 plan 副作用也会触发，但这里确保即使副作用未执行也同步）
    createOrSyncWorkbenchFromPlan(stratNode, wbNode);
    Canvas.toast("已创建剪辑工作台","ok",3000);
  }

  // ====== 幂等入口：生成计划后自动创建或同步唯一的剪辑工作台 ======
  function ensureWorkbenchForPlan(stratNode){
    var s = Canvas.store.state;
    var plan = (stratNode.data && stratNode.data.plan) || getUpstreamPlan(stratNode);
    if(!plan || !plan.plan_id){ Canvas.toast("请先生成裂变计划","warn"); return; }
    var variants = plan.variants || [];
    if(!variants.length){ Canvas.toast("计划无 variant","warn"); return; }
    var timeline = (variants[0].timeline || []);
    if(!timeline.length){ Canvas.toast("计划无可生成镜头","warn"); return; }

    // 查找已连接到本策略 plan 端口的工作台（幂等）
    var existingWb = null;
    for(var i=0; i<s.edges.length; i++){
      var e = s.edges[i];
      if(e.source===stratNode.id && e.sourceHandle==="plan" && e.targetHandle==="plan"){
        var n = s.nodes.find(function(x){ return x.id===e.target; });
        if(n && n.type==="editing_workbench"){ existingWb = n; break; }
      }
    }

    if(existingWb){
      // 已有工作台：同步最新计划，保留签名一致的已生成结果
      createOrSyncWorkbenchFromPlan(stratNode, existingWb);
      Canvas.store.select(existingWb.id);
      if(Canvas.view && Canvas.view.fitToNode){ Canvas.view.fitToNode(existingWb.id); }
      return;
    }

    // 无工作台：创建一个，然后同步
    var baseX = (stratNode.x||0) + 280;
    var baseY = (stratNode.y||0);
    var wbNode = Canvas.store.addNode("editing_workbench", baseX, baseY, {
      title:"剪辑工作台",
      plan_id:"",
      generationShots:[],
      generationSettings:{ model:"picospark_video", aspect_ratio:"9:16", failure_strategy:"stop_on_error" },
      audioMode:"reuse_original",
      subtitleMode:"preserve_original",
      edl:createDefaultEdl(),
    });
    // 连接 strategy.plan → workbench.plan
    Canvas.store.addEdge(stratNode.id, "plan", wbNode.id, "plan");
    // 自动连接上游 analyze.storyboard → workbench.storyboard
    var sbEdge = s.edges.find(function(e){ return e.target===stratNode.id && e.targetHandle==="storyboard"; });
    if(sbEdge){
      var analyzeNode = s.nodes.find(function(n){ return n.id===sbEdge.source; });
      if(analyzeNode){
        Canvas.store.addEdge(analyzeNode.id, "storyboard", wbNode.id, "storyboard");
        // 连接 video_source.video → workbench.video
        var vsEdge = s.edges.find(function(e){ return e.target===analyzeNode.id && e.targetHandle==="video"; });
        if(vsEdge){
          var vsNode = s.nodes.find(function(n){ return n.id===vsEdge.source; });
          if(vsNode){ Canvas.store.addEdge(vsNode.id, "video", wbNode.id, "video"); }
        }
      }
    }
    // 连接所有有效产品图
    s.nodes.forEach(function(n){
      if(n.type==="image_ref" && n.data && (n.data.url || n.data.assetId)){
        var exists = s.edges.some(function(e){ return e.source===n.id && e.sourceHandle==="image" && e.target===wbNode.id && e.targetHandle==="image"; });
        if(!exists){ Canvas.store.addEdge(n.id, "image", wbNode.id, "image"); }
      }
    });
    // 同步 generationShots
    createOrSyncWorkbenchFromPlan(stratNode, wbNode);
    // 自动选中和定位到工作台
    Canvas.store.select(wbNode.id);
    if(Canvas.view && Canvas.view.fitToNode){ Canvas.view.fitToNode(wbNode.id); }
  }


  // ====== 兼容入口：旧调用方仍可调用 autoCreateDownstreamChain ======
  // P0-1: 不再创建 shot/compose/result 散落节点，只创建/同步一个 editing_workbench。
  // 旧项目已保存的旧节点仍可读取/渲染；新操作不自动生成散落镜头节点。
  function autoCreateDownstreamChain(stratNode){
    var s = Canvas.store.state;
    var plan = (stratNode.data && stratNode.data.plan) || getUpstreamPlan(stratNode);
    if(!plan || !plan.plan_id){ Canvas.toast("请先生成裂变计划","warn"); return; }
    var variants = plan.variants || [];
    if(!variants.length){ Canvas.toast("计划无 variant","warn"); return; }
    var timeline = (variants[0].timeline || []);
    if(!timeline.length){ Canvas.toast("计划无可生成镜头","warn"); return; }

    // 查找已连接到本策略 plan 端口的工作台
    var existingWb = null;
    for(var i=0; i<s.edges.length; i++){
      var e = s.edges[i];
      if(e.source===stratNode.id && e.sourceHandle==="plan" && e.targetHandle==="plan"){
        var n = s.nodes.find(function(x){ return x.id===e.target; });
        if(n && n.type==="editing_workbench"){ existingWb = n; break; }
      }
    }

    if(existingWb){
      // 已有工作台：只同步
      createOrSyncWorkbenchFromPlan(stratNode, existingWb);
      Canvas.toast("已同步剪辑工作台","ok",2500);
      return;
    }

    // 无工作台：创建一个，然后同步
    var baseX = (stratNode.x||0) + 280;
    var baseY = (stratNode.y||0);
    var wbNode = Canvas.store.addNode("editing_workbench", baseX, baseY, {
      title:"剪辑工作台",
      plan_id:"",
      generationShots:[],
      generationSettings:{ model:"picospark_video", aspect_ratio:"9:16", failure_strategy:"stop_on_error" },
      audioMode:"reuse_original",
      subtitleMode:"preserve_original",
      edl:createDefaultEdl(),
    });
    // 连接 strategy.plan → workbench.plan
    Canvas.store.addEdge(stratNode.id, "plan", wbNode.id, "plan");
    // 自动连接上游 video_source.video → workbench.video
    var sbEdge = s.edges.find(function(e){ return e.target===stratNode.id && e.targetHandle==="storyboard"; });
    if(sbEdge){
      var analyzeNode = s.nodes.find(function(n){ return n.id===sbEdge.source; });
      if(analyzeNode){
        Canvas.store.addEdge(analyzeNode.id, "storyboard", wbNode.id, "storyboard");
        var vsEdge = s.edges.find(function(e){ return e.target===analyzeNode.id && e.targetHandle==="video"; });
        if(vsEdge){
          var vsNode = s.nodes.find(function(n){ return n.id===vsEdge.source; });
          if(vsNode){ Canvas.store.addEdge(vsNode.id, "video", wbNode.id, "video"); }
        }
      }
    }
    // 连接产品图
    s.nodes.forEach(function(n){
      if(n.type==="image_ref" && n.data && (n.data.url || n.data.assetId)){
        var exists = s.edges.some(function(e){ return e.source===n.id && e.sourceHandle==="image" && e.target===wbNode.id && e.targetHandle==="image"; });
        if(!exists){ Canvas.store.addEdge(n.id, "image", wbNode.id, "image"); }
      }
    });
    // 同步 generationShots
    createOrSyncWorkbenchFromPlan(stratNode, wbNode);
    Canvas.toast("已创建剪辑工作台","ok",3000);
  }


  // 继续查询单个镜头任务（只 GET 轮询，不重新 POST executeShot）
  function continueQueryShot(node){
    const jobId = (node.data && (node.data.job_id || node.data.jobId)) || "";
    if(node.data && node.data.jobId && !node.data.job_id){ node.data.job_id = node.data.jobId; delete node.data.jobId; }
    if(!jobId){ Canvas.toast("无 job_id，无法继续查询","warn"); return; }
    Canvas.store.updateNode(node.id, {status:"执行中… · 继续查询", error:null});
    _pollShotJob(node, jobId, 0);
  }

  // 服务重启后恢复：检查所有 shot 节点的 job_id，若状态为 queued/running/执行中/提交未知
  // 则用同一 job_id 继续 GET 轮询（绝不重新 POST executeShot）。
  async function resumeShotJobs(){
    const s=Canvas.store.state;
    const pid=Canvas.store.getProjectId();
    if(!pid) return;
    const shotNodes=s.nodes.filter(function(n){
      return n.type==="shot" && n.data && (n.data.job_id || n.data.jobId);
    });
    for(const node of shotNodes){
      const jobId=node.data.job_id || node.data.jobId || "";
      // 规范化 jobId → job_id
      if(node.data.jobId && !node.data.job_id){ node.data.job_id = node.data.jobId; delete node.data.jobId; }
      const st=node.data.status||"";
      // Only resume non-terminal: queued/running/执行中/提交未知
      if(!_isNonTerminalStatus(st)) continue;
      try{
        const pr=await Canvas.api.getShotJob(pid, jobId);
        if(!pr||pr.status!=="ok"||!pr.job) continue;
        const job=pr.job;
        if(job.status==="ok"||(job.result&&job.result.status==="ok")){
          const result=job.result||{};
          const proc=result.processing||job.processing||node.data.processing;
          const provider=result.provider||"";
          Canvas.store.updateNode(node.id, {
            status: proc==="reuse_original"?"reuse":"generated",
            result_ref: result.result_ref||"", result_url: result.result_url||"",
            processing: proc, provider: provider, mode: result.mode||"",
            actual_provider: result.actual_provider||job.actual_provider||provider,
            actual_model: result.actual_model||job.actual_model||"",
            task_id: result.task_id||job.task_id||"", job_id: jobId,
            submission_state: result.submission_state||job.video_stage||"",
            error: null,
          });
        } else if(job.status==="failed"||job.status==="error"){
          var vstage=job.video_stage||(job.result&&job.result.submission_state)||"";
          var isUnk=(vstage==="submission_unknown");
          Canvas.store.updateNode(node.id, {
            status: isUnk?"提交未知":"执行失败",
            error: job.error||(job.result&&job.result.error)||job.message||"执行失败（服务曾重启）",
            task_id: (job.result&&job.result.task_id)||job.task_id||"",
            job_id: jobId, submission_state: vstage,
            actual_provider: (job.result&&job.result.actual_provider)||job.actual_provider||"",
          });
        } else if(job.status==="queued"||job.status==="running"){
          // 继续轮询同一 job_id（只 GET，不 POST）
          _pollShotJob(node, jobId, 0);
        }
      }catch(e){ /* 静默失败，不阻塞画布加载 */ }
    }
  }
  // 有界轮询镜头任务（只 GET，不 POST）
  async function _pollShotJob(node, jobId, pollCount){
    const pid=Canvas.store.getProjectId();
    if(!pid) return;
    var maxPolls=240; // ~20 分钟
    while(true){
      if(pollCount>=maxPolls){ Canvas.store.updateNode(node.id,{status:"执行失败",error:"轮询超时"}); return; }
      Canvas.view&&Canvas.view.render&&Canvas.view.render();
      await new Promise(function(res){setTimeout(res,5000);});
      pollCount++;
      var pr;
      try{ pr=await Canvas.api.getShotJob(pid,jobId); }catch(e){ break; }
      if(!pr||pr.status!=="ok"||!pr.job) break;
      var job=pr.job;
      if(job.status==="ok"||(job.result&&job.result.status==="ok")){
        var result=job.result||{};
        var proc=result.processing||job.processing||node.data.processing;
        var provider=result.provider||"";
        Canvas.store.updateNode(node.id, {
          status: proc==="reuse_original"?"reuse":"generated",
          result_ref: result.result_ref||"", result_url: result.result_url||"",
          processing: proc, provider: provider, mode: result.mode||"",
          actual_provider: result.actual_provider||job.actual_provider||provider,
          actual_model: result.actual_model||job.actual_model||"",
          task_id: result.task_id||job.task_id||"", job_id: jobId,
          submission_state: result.submission_state||job.video_stage||"",
          error: null,
        });
        return;
      }
      if(job.status==="failed"||job.status==="error"){
        var vs=job.video_stage||(job.result&&job.result.submission_state)||"";
        Canvas.store.updateNode(node.id, {
          status: vs==="submission_unknown"?"提交未知":"执行失败",
          error: job.error||(job.result&&job.result.error)||job.message||"执行失败",
          task_id: (job.result&&job.result.task_id)||job.task_id||"",
          job_id: jobId, submission_state: vs,
        });
        return;
      }
    }
  }

  // ====== 工作台分镜生成/批量执行 ======
  // P0-4: 共享终态校验/应用函数 — 首次轮询与继续查询/重启恢复都调用同一套逻辑。
  // 对 generate_replace 严格校验：reuse_original 失败、缺 provider 失败、缺 result_ref 失败、
  // 缺可播放 result_url 失败。失败不清空旧成功结果，保留上一版本。
  // 返回 {ok:true} 或 {ok:false, reason:msg}
  function _applyShotTerminalResult(gs, job, wbNode, shotId){
    var result = job.result || {};
    var proc = result.processing || job.processing || gs.processing;
    var provider = result.actual_provider || job.actual_provider || result.provider || "";
    var hasOldResult = _isAssetToken(gs.result_ref || "");

    if(gs.processing === "generate_replace"){
      var failReason = "";
      if(proc === "reuse_original"){
        failReason = "期望生成但返回复用原片";
      } else if(!provider){
        failReason = "缺少 provider provenance";
      } else if(!_isAssetToken(result.result_ref || "")){
        failReason = "缺少受控 result_ref";
      } else if(!result.result_url){
        failReason = "缺少可播放 result_url";
      }
      if(failReason){
        var fullMsg = "镜头"+shotId+" "+failReason;
        if(hasOldResult) fullMsg += "（本次重新生成失败，仍保留上一版本）";
        // 不清空旧 result_ref/result_url — 保留上一版本
        gs.status = "failed";
        gs.error = fullMsg;
        gs.task_id = result.task_id || job.task_id || "";
        _updateGenShot(wbNode, gs);
        return {ok:false, reason:fullMsg};
      }
    }

    // 成功：应用结果
    gs.status = proc === "reuse_original" ? "reuse" : "generated";
    gs.video_status = "completed";
    gs.result_ref = result.result_ref || "";
    gs.result_url = result.result_url || "";
    gs.processing = proc;
    gs.actual_provider = provider;
    gs.actual_model = result.actual_model || job.actual_model || "";
    gs.task_id = result.task_id || job.task_id || "";
    gs.error = null;
    // 写入真实提示词快照（生成时实际使用的）
    if(result.generation_prompt){
      gs.video_generation_prompt = result.generation_prompt;
      gs.video_prompt_snapshot = result.generation_prompt;
      gs.video_prompt_version = (gs.video_prompt_version || 0) + 1;
      gs.video_prompt_modified = false; // 生成后清除修改标记
    }
    if(result.negative_prompt){ gs.video_negative_prompt = result.negative_prompt; }
    // 写入图片提示词快照（如果 result 包含）
    if(result.image_generation_prompt){
      gs.image_prompt_snapshot = result.image_generation_prompt;
      gs.image_prompt_version = (gs.image_prompt_version || 0) + 1;
      gs.image_prompt_modified = false;
    }
    // 写入生成参数快照
    if(result.request_params){
      gs.video_gen_params = result.request_params;
    }
    _updateGenShot(wbNode, gs);
    _syncWorkbenchEdl(wbNode);
    return {ok:true};
  }

  // P0: Submit lock — prevents duplicate POST for same (project_id, plan_id, shot_id)
  // Shared between single-shot and batch generation
  var _shotSubmitLocks = {}; // key: "pid:planId:shotId" -> true
  function _shotLockKey(pid, planId, shotId){ return pid+":"+planId+":"+shotId; }
  function _tryLockShot(pid, planId, shotId){
    var key = _shotLockKey(pid, planId, shotId);
    if(_shotSubmitLocks[key]){ return false; } // already locked
    _shotSubmitLocks[key] = true;
    return true;
  }
  function _unlockShot(pid, planId, shotId){
    var key = _shotLockKey(pid, planId, shotId);
    delete _shotSubmitLocks[key];
  }
  function _isShotLocked(pid, planId, shotId){
    return !!_shotSubmitLocks[_shotLockKey(pid, planId, shotId)];
  }

  // 整片一键复刻单飞锁：同一 project+plan 前端只允许一次 POST。
  // 后端仍以确认哈希+提示词+产品图+版本做持久化幂等。
  var _rebuildFullSubmitLocks = {};
  function _rebuildFullLockKey(pid, planId){ return pid+":"+planId; }

  function _findStrategyForWorkbench(wbNode){
    var state = Canvas.store.state;
    var edge = state.edges.find(function(e){
      return e.target===wbNode.id && e.targetHandle==="plan" && e.sourceHandle==="plan";
    });
    return edge ? (state.nodes.find(function(n){ return n.id===edge.source && n.type==="strategy"; }) || null) : null;
  }

  async function _pollRebuildFullJob(wbNode, jobId){
    var pid = Canvas.store.getProjectId();
    var planId = (wbNode.data||{}).plan_id || "";
    var key = _rebuildFullLockKey(pid, planId);
    var job = null;
    var startedAt = Date.now();
    var polls = 0;
    var maxPolls = 360;
    var maxElapsedMs = 30*60*1000;
    try{
      while(polls < maxPolls && (Date.now()-startedAt) < maxElapsedMs){
        var response = await Canvas.api.getRebuildFullJob(pid, jobId);
        if(!response || response.status!=="ok" || !response.job){
          throw new Error((response&&response.message)||"整片任务查询失败");
        }
        job = response.job;
        Canvas.store.updateNode(wbNode.id, {
          full_video_job_id: jobId,
          full_video_status: job.status || "running",
          full_video_stage: job.stage || "",
          full_video_task_id: job.task_id || "",
          full_video_message: job.message || "",
          full_video_error: job.error || "",
        });
        if(job.status==="completed" || job.status==="failed" || job.status==="submission_unknown") break;
        polls++;
        await new Promise(function(resolve){ setTimeout(resolve, 5000); });
      }
      if(!job || (job.status!=="completed" && job.status!=="failed" && job.status!=="submission_unknown")){
        throw new Error("整片任务前端轮询超时；任务和 taskId 已持久化，可继续查询，不会重提")
      }
      if(job.status==="completed" && job.result && job.result.plan){
        var strategyNode = _findStrategyForWorkbench(wbNode);
        if(strategyNode){
          Canvas.store.updateNode(strategyNode.id, {plan:job.result.plan});
          var freshStrategy = Canvas.store.state.nodes.find(function(n){ return n.id===strategyNode.id; }) || strategyNode;
          var freshWorkbench = Canvas.store.state.nodes.find(function(n){ return n.id===wbNode.id; }) || wbNode;
          createOrSyncWorkbenchFromPlan(freshStrategy, freshWorkbench);
        }
        Canvas.store.updateNode(wbNode.id, {
          full_video_status:"completed", full_video_stage:"finished",
          full_video_url:job.result.video_url||"", full_video_ref:job.result.video_ref||"",
          full_video_task_id:job.result.task_id||job.task_id||"", full_video_error:"",
        });
        Canvas.toast("整片生成并回拆完成，已返回剪辑工作台","ok",5000);
        return {ok:true, job:job};
      }
      var error = (job&&job.error) || (job&&job.message) || "整片任务失败";
      Canvas.toast((job&&job.status==="submission_unknown"?"整片提交结果未知，已禁止重提：":"整片任务失败：")+error,"error",6000);
      return {ok:false, reason:error, job:job};
    }catch(error){
      Canvas.store.updateNode(wbNode.id,{full_video_error:error.message,full_video_message:error.message});
      Canvas.toast(error.message,"error",6000);
      return {ok:false,reason:error.message};
    }finally{
      delete _rebuildFullSubmitLocks[key];
      if(Canvas.workbench&&Canvas.workbench.rerender){ Canvas.workbench.rerender(); }
    }
  }

  async function generateRebuildFullVideo(wbNode){
    var pid = Canvas.store.getProjectId();
    var d = wbNode.data || {};
    var planId = d.plan_id || "";
    if(!pid || !planId){ Canvas.toast("缺少项目ID或计划ID","error"); return {ok:false}; }
    if(d.rebuild_pipeline!=="full_video_v2"){ Canvas.toast("当前计划不是整片复刻流程","warn"); return {ok:false}; }
    if(!isGenerationAvailable("video_generation")){ Canvas.toast(getGenerationDisabledReason("video_generation")||"生成服务已暂停","warn"); return {ok:false}; }
    var key = _rebuildFullLockKey(pid, planId);
    if(_rebuildFullSubmitLocks[key]){ Canvas.toast("整片任务正在执行，不会重复提交","warn"); return {ok:false}; }
    var confirmed = await new Promise(function(resolve){
      Canvas.modal({
        title:"一键复刻整片生成 — 费用确认",
        body:Canvas.h("div",{},[
          Canvas.h("div",{class:"cv-cost-warn",html:"<b>费用风险：</b>将向 PicoSpark 提交 <b>1 个</b> 9:16 整片视频任务。不生成锚点图，成片回拆与 FFmpeg 切片不产生额外生成费用。"}),
          Canvas.h("div",{style:"margin-top:8px;color:var(--muted)"},"POST 超时会标记 submission_unknown，系统不会盲目重提。"),
        ]),
        buttons:[
          {label:"取消",onClick:function(){resolve(false);}},
          {label:"确认生成整片（产生费用）",onClick:function(){resolve(true);return true;}},
        ],
      });
    });
    if(!confirmed) return {ok:false,reason:"用户取消"};
    _rebuildFullSubmitLocks[key] = true;
    Canvas.store.updateNode(wbNode.id,{full_video_status:"submitting",full_video_stage:"submitting",full_video_error:""});
    try{
      var response = await Canvas.api.generateRebuildFullVideo(pid, planId, {generation_version:1});
      if(!response || !(response.status==="queued" || response.status==="ok") || !response.job_id){
        if(response && response.job_id && (response.status==="submission_unknown" || response.status==="failed")){
          Canvas.store.updateNode(wbNode.id,{full_video_job_id:response.job_id,full_video_status:response.status});
          delete _rebuildFullSubmitLocks[key];
          return _pollRebuildFullJob(wbNode,response.job_id);
        }
        throw new Error((response&&response.message)||"整片任务启动失败");
      }
      Canvas.store.updateNode(wbNode.id,{full_video_job_id:response.job_id,full_video_status:"queued"});
      return _pollRebuildFullJob(wbNode,response.job_id);
    }catch(error){
      delete _rebuildFullSubmitLocks[key];
      Canvas.store.updateNode(wbNode.id,{full_video_status:"failed",full_video_error:error.message});
      Canvas.toast(error.message,"error",5000);
      return {ok:false,reason:error.message};
    }
  }

  async function continueRebuildFullVideo(wbNode){
    var jobId = (wbNode.data||{}).full_video_job_id || "";
    if(!jobId){ Canvas.toast("没有可继续查询的整片任务","warn"); return {ok:false}; }
    return _pollRebuildFullJob(wbNode,jobId);
  }

  // 单镜头生成：调用 executeShot API，轮询，回填 generationShots
  async function generateWorkbenchShot(wbNode, shotId, forceRegenerate, _confirmed){
    var pid = Canvas.store.getProjectId();
    if(!pid){ Canvas.toast("无项目 ID","error"); return {ok:false,reason:"无项目"}; }
    var d = wbNode.data || {};
    if(d.is_rebuild && d.rebuild_pipeline==="full_video_v2" && d.full_video_status!=="completed"){
      Canvas.toast("请先完成单次整片生成和实际成片回拆；回拆前禁止单镜付费提交","warn",5000);
      return {ok:false,reason:"full_video_not_completed"};
    }
    var genShots = d.generationShots || [];
    var gs = genShots.find(function(s){ return s.shot_id === shotId; });
    if(!gs){ Canvas.toast("未找到镜头"+shotId,"warn"); return {ok:false,reason:"未找到镜头"}; }
    if(gs.processing === "needs_analysis" || gs.processing === "needs_confirmation"){
      Canvas.toast("镜头"+shotId+" 被阻塞："+(gs.processing==="needs_analysis"?"需重新分析":"需确认参考图"),"warn");
      return {ok:false,reason:"镜头被阻塞"};
    }
    var planId = d.plan_id || gs.plan_id || "";
    if(!planId){ Canvas.toast("缺少 plan_id","warn"); return {ok:false,reason:"缺 plan_id"}; }
    // P0: Check submit lock BEFORE any POST
    if(_isShotLocked(pid, planId, shotId)){
      Canvas.toast("镜头"+shotId+" 正在生成中，请等待完成","warn",3000);
      return {ok:false,reason:"shot_locked"};
    }
    // P0-3: check input_blockers before any POST — recompute from live canvas state,
    // never trust the persisted value (user may have补连/断开 after workbench creation).
    var blockers = getWorkbenchInputBlockers(wbNode);
    if(blockers.length){
      Canvas.toast("生成被阻塞："+blockers.map(function(b){return b.message;}).join("；"),"warn",4000);
      return {ok:false, reason:"输入阻塞: "+blockers.map(function(b){return b.key;}).join(",")};
    }
    if(!isGenerationAvailable("video_generation")){ Canvas.toast(getGenerationDisabledReason("video_generation")||"生成服务已暂停","warn",4000); return {ok:false,reason:"generation_disabled"}; }
    // P0-D: Single-shot generation also requires confirmation once
    if(!_confirmed){
      var d2 = wbNode.data || {};
      var genShots2 = d2.generationShots || [];
      var genCount2 = 1;
      var stateRefCount = 0;
      var modelLabel = "PicoSpark";
      var conf2 = await new Promise(function(resolve){
        Canvas.modal({
          title: "镜头"+shotId+" 生成 — 费用确认",
          body: Canvas.h("div", {}, [
            Canvas.h("div", {class:"cv-cost-warn", html: "<b>费用风险：</b>将调用 <b>"+modelLabel+"</b> 视频模型生成 1 个新片段，9:16 竖屏，复用原声 generate_audio=false，会产生模型费用。"}),
            Canvas.h("div", {style:"margin-top:8px;color:var(--muted)"}, "点击「确认开始」后将提交 PicoSpark 任务。"),
          ]),
          buttons: [
            {label:"取消", onClick: function(){ resolve(false); }},
            {label:"确认开始（产生费用）", onClick: function(){ resolve(true); return true; }},
          ],
        });
      });
      if(!conf2){ Canvas.toast("已取消生成","warn"); return {ok:false,reason:"用户取消"}; }
    }
    // P0: Acquire lock just before POST (after all early-return checks)
    if(!_tryLockShot(pid, planId, shotId)){
      Canvas.toast("镜头"+shotId+" 正在生成中","warn",3000);
      return {ok:false,reason:"shot_locked"};
    }

    // 标记执行中
    gs.status = "执行中…";
    gs.error = null;
    _updateGenShot(wbNode, gs);

    try{
      var body = { plan_id: planId, generation_version: gs.generation_version || 1 };
      // 传已确认的锚点图资产ID，后端用作 first_frame
      if(gs.confirmed_anchor_asset_id){
        body.confirmed_anchor_asset_id = gs.confirmed_anchor_asset_id;
      }
      // P0-1: 发送 canonical 提示词（不再用 draft 拼接）
      var canonicalVp = gs.video_prompt || "";
      var canonicalIp = gs.image_prompt_cn || gs.prompt || gs.image_prompt || "";
      if(canonicalVp){ body.prompt_override = canonicalVp; }
      if(canonicalIp){ body.image_prompt_override = canonicalIp; }
      if(forceRegenerate){ body.force_regenerate = true; body.generation_version = (gs.generation_version || 1) + 1; gs.generation_version = body.generation_version; }
      var r = await Canvas.api.executeShot(pid, shotId, body);
      if(!r || !(r.status==="queued" || r.status==="submitted") || !r.job_id){
        var msg = (r&&r.message)||"镜头执行启动失败";
        gs.status = "failed"; gs.error = msg;
        _updateGenShot(wbNode, gs);
        _unlockShot(pid, planId, shotId);
        Canvas.toast("镜头"+shotId+" 执行失败："+msg,"error",5000);
        return {ok:false,reason:msg};
      }
      var jobId = r.job_id;
      var job = r.job;
      gs.job_id = jobId;
      _updateGenShot(wbNode, gs);

      // 有界轮询
      var pollCount = 0;
      var maxPolls = 240; // ~20 分钟
      while(job && (job.status==="queued" || job.status==="running")){
        if(pollCount >= maxPolls){
          gs.status = "failed"; gs.error = "轮询超时（等待 provider 响应超过时限）";
          _updateGenShot(wbNode, gs);
          _unlockShot(pid, planId, shotId);
          Canvas.toast("镜头"+shotId+" 轮询超时","error",5000);
          return {ok:false,reason:"轮询超时"};
        }
        var stage = job.stage || job.status || "";
        gs.status = stage + (job.message?(" · "+job.message):"");
        _updateGenShot(wbNode, gs);
        await new Promise(function(res){ setTimeout(res, 5000); });
        pollCount++;
        var pr = await Canvas.api.getShotJob(pid, jobId);
        if(pr && pr.status==="ok" && pr.job){ job = pr.job; }
        else {
          // 轮询中断：再试一次，可能是网络抖动
          await new Promise(function(res){ setTimeout(res, 3000); });
          var pr2 = await Canvas.api.getShotJob(pid, jobId);
          if(pr2 && pr2.status==="ok" && pr2.job){ job = pr2.job; }
          else { break; }
        }
      }

      if(!job){
        // 轮询中断：最后查一次后端，可能已生成成功
        try{
          var lastCheck = await Canvas.api.getShotJob(pid, jobId);
          if(lastCheck && lastCheck.status==="ok" && lastCheck.job && lastCheck.job.status==="ok"){
            var lastResult = _applyShotTerminalResult(gs, lastCheck.job, wbNode, shotId);
            if(lastResult.ok){
              gs.video_status = "completed";
              gs.status = "generated";
              _updateGenShot(wbNode, gs);
              _syncWorkbenchEdl(wbNode);
              _unlockShot(pid, planId, shotId);
              Canvas.toast("镜头"+shotId+" 生成成功","ok",3000);
              return {ok:true};
            }
          }
        }catch(e){}
        gs.status="failed"; gs.video_status="failed"; gs.error="轮询失败（后端可能已生成，请刷新页面恢复）"; _updateGenShot(wbNode, gs); _unlockShot(pid, planId, shotId);
        Canvas.toast("镜头"+shotId+" 轮询中断，请刷新页面恢复","warn",5000);
        return {ok:false,reason:"轮询失败"};
      }
      if(job.status==="queued" || job.status==="running"){
        var errMsg = job.error || (job.result&&job.result.error) || job.message || "轮询中断：无法获取 job 终态";
        gs.status="failed"; gs.error=errMsg; _updateGenShot(wbNode, gs);
        _unlockShot(pid, planId, shotId);
        return {ok:false,reason:errMsg};
      }

      if(job.status==="ok" || (job.result && job.result.status==="ok")){
        // P0-4: 使用共享终态校验函数
        var applyResult = _applyShotTerminalResult(gs, job, wbNode, shotId);
        if(applyResult.ok){
          gs.video_status = "completed";
          gs.status = "generated";
          _updateGenShot(wbNode, gs);
          _syncWorkbenchEdl(wbNode);
          _unlockShot(pid, planId, shotId);
          Canvas.toast("镜头"+shotId+" 生成成功","ok",3000);
          return {ok:true};
        } else {
          _unlockShot(pid, planId, shotId);
          Canvas.toast(applyResult.reason,"error",5000);
          return {ok:false, reason:applyResult.reason};
        }
      } else {
        var vstage = job.video_stage || (job.result&&job.result.submission_state) || "";
        var isUnk = (vstage === "submission_unknown");
        var fMsg = job.error || (job.result&&job.result.error) || job.message || "执行失败";
        gs.status = isUnk ? "提交未知" : "failed";
        gs.error = fMsg;
        gs.task_id = (job.result&&job.result.task_id) || job.task_id || "";
        gs.job_id = jobId;
        _updateGenShot(wbNode, gs);
        _unlockShot(pid, planId, shotId);
        Canvas.toast("镜头"+shotId+" "+(isUnk?"提交未知":"失败")+"："+fMsg,"error",5000);
        return {ok:false,reason:fMsg};
      }
    }catch(e){
      gs.status = "执行异常"; gs.error = e.message;
      _updateGenShot(wbNode, gs);
      _unlockShot(pid, planId, shotId);
      Canvas.toast("镜头执行异常："+e.message,"error");
      return {ok:false,reason:e.message};
    }
  }

  // 更新单个 generationShot 到 wbNode.data.generationShots
  function _updateGenShot(wbNode, gs){
    var d = wbNode.data || {};
    var genShots = (d.generationShots || []).map(function(s){
      return s.shot_id === gs.shot_id ? Object.assign({}, s, gs) : s;
    });
    Canvas.store.updateNode(wbNode.id, { generationShots: genShots });
    Canvas.view && Canvas.view.render && Canvas.view.render();
  }

  // 从 generationShots + audioMode + subtitleMode 构建 EDL
  function _syncWorkbenchEdl(wbNode){
    var d = wbNode.data || {};
    var genShots = d.generationShots || [];
    var edl = d.edl || createDefaultEdl();
    // 原视频 token
    var inputs = collectWorkbenchInputs(wbNode);
    var videoToken = inputs.video || edl.audio.source_token || "";
    if(videoToken && _isAssetToken(videoToken)){
      edl.audio.source_token = videoToken;
    }
    var audioMode = d.audioMode || "reuse_original";
    // 统一音频枚举：reuse_original / mute / regenerate(禁用)
    // 旧值 resynthesize 迁移到 regenerate，但 regenerate 不实际生效（无 TTS）
    if(audioMode === "resynthesize") audioMode = "regenerate";
    // rebuild 默认 mute（无 TTS，不虚假复用原声）
    if(d.is_rebuild && (!d.audioMode)){
      audioMode = "mute";
    }
    edl.audio.policy = (audioMode === "mute") ? "mute" : "reuse_original";
    // regenerate 路径未实现，不实际生效
    if(audioMode === "regenerate"){
      edl.audio.policy = "mute"; // 无真实 TTS，回退静音
    }
    // EDL shots 从 generationShots 构建
    edl.shots = genShots.map(function(gs){
      var isGenerated = gs.processing === "generate_replace" && _isAssetToken(gs.result_ref);
      var token = isGenerated ? gs.result_ref : videoToken;
      var kind = isGenerated ? "generated" : "original";
      // P0-2: 生成片段从 result_ref 源截取 → source_offset=0；复用原片 → source_offset=start_time。
      var source_offset = isGenerated ? 0 : gs.start_time;
      return {
        shot_id: gs.shot_id,
        label: "镜头" + gs.shot_id,
        source: { kind: kind, asset_token: token },
        timeline: { start: gs.start_time, end: gs.end_time },
        source_offset: source_offset,
        trim: { in_point: 0, out_point: 0 },
        duration: gs.duration || ((gs.end_time||0) - (gs.start_time||0)),
        mute: gs.processing === "generate_replace",
        last_frame_freeze: false,
        status: gs.status,
      };
    });
    // 字幕模式
    var subMode = d.subtitleMode || "preserve_original";
    if(subMode === "overlay_transcript"){
      var storyboard = inputs.storyboard || [];
      edl.subtitles = storyboard.filter(function(sb){ return sb.transcript; }).map(function(sb){
        return {
          id: String(sb.shot_id || ""),
          start: sb.start_time || 0,
          end: sb.end_time || 0,
          text: sb.transcript || "",
        };
      });
    } else if(subMode === "regenerate"){
      // 从重写脚本的 narration_segments 或 generationShots 的 subtitle 构建按镜头时间段对齐的 EDL subtitles
      var rs = d.rewritten_script || {};
      var segs = rs.narration_segments || [];
      var segMap = {};
      segs.forEach(function(seg){ segMap[seg.shot_id] = seg; });
      edl.subtitles = genShots.map(function(gs){
        var seg = segMap[gs.shot_id] || {};
        var text = gs.subtitle || seg.subtitle || seg.dialogue || "";
        return {
          id: String(gs.shot_id || ""),
          start: gs.start_time || 0,
          end: gs.end_time || 0,
          text: text,
        };
      }).filter(function(s){ return s.text; });
    } else if(subMode === "none"){
      edl.subtitles = [];
    } else {
      // preserve_original: 不额外叠字幕（保留原片已烧录的）
      edl.subtitles = [];
    }
    Canvas.store.updateNode(wbNode.id, { edl: edl });
    return edl;
  }

  // Continue query for a single workbench shot task (GET only, never POST).
  // P0-2: Shares in-flight registry with resumeWorkbenchShotJobs via key = wbId + "|" + jobId.
  // First GET is immediate; 5s wait only after queued/running. try/finally clears key.
  async function continueQueryWorkbenchShot(wbNode, shotId){
    var pid = Canvas.store.getProjectId();
    if(!pid) return;
    var genShots = (wbNode.data && wbNode.data.generationShots) || [];
    var gs = genShots.find(function(s){ return s.shot_id === shotId; });
    if(!gs || !gs.job_id){ Canvas.toast("无 job_id，无法继续查询","warn"); return; }
    var key = wbNode.id + "|" + gs.job_id;
    if(_pollInFlight[key]) return; // already polling - skip
    _pollInFlight[key] = true;
    gs.status = "执行中… · 继续查询";
    _updateGenShot(wbNode, gs);
    try{
      var maxPolls = 240;
      var pollCount = 0;
      var needWait = false;
      while(true){
        if(needWait){
          if(pollCount >= maxPolls){
            gs.status = "failed"; gs.error = "轮询超时"; _updateGenShot(wbNode, gs); return;
          }
          Canvas.view && Canvas.view.render && Canvas.view.render();
          await new Promise(function(res){ setTimeout(res, 5000); });
        }
        needWait = true;
        pollCount++;
        var pr;
        try{ pr = await Canvas.api.getShotJob(pid, gs.job_id); }catch(e){ break; }
        if(!pr || pr.status !== "ok" || !pr.job) break;
        var job = pr.job;
        if(job.status === "ok" || (job.result && job.result.status === "ok")){
          _applyShotTerminalResult(gs, job, wbNode, gs.shot_id);
          return;
        }
        // Terminal failure states stop immediately
        if(job.status === "failed" || job.status === "error" || job.status === "interrupted" || job.status === "cancelled"){
          var vs = job.video_stage || (job.result&&job.result.submission_state) || "";
          gs.status = vs==="submission_unknown" ? "提交未知" : "failed";
          gs.error = job.error || (job.result&&job.result.error) || job.message || "执行失败";
          gs.task_id = (job.result&&job.result.task_id) || job.task_id || "";
          _updateGenShot(wbNode, gs);
          return;
        }
        // queued/running -> loop continues, will wait 5s before next GET
      }
      gs.status = "failed"; gs.error = "轮询中断"; _updateGenShot(wbNode, gs);
    } finally {
      delete _pollInFlight[key];
    }
  }

  // Resume workbench shot job polling (after server restart): GET only, never POST.
  // P0-2: Resume ALL workbenches, ALL non-terminal tasks.
  // Bounded concurrency (3 workers), await all workers. Key = wbId + "|" + jobId.
  // Single-flight: concurrent resumeWorkbenchShotJobs calls reuse the SAME in-flight batch
  // (shared _resumeInFlight promise) so two calls cannot each spawn 3 workers and break
  // the global 3-way cap. The batch clears _resumeInFlight in finally when done/failed.
  async function resumeWorkbenchShotJobs(){
    if(_resumeInFlight) return _resumeInFlight;
    _resumeInFlight = _runResumeBatch().finally(function(){ _resumeInFlight = null; });
    return _resumeInFlight;
  }
  async function _runResumeBatch(){
    var s = Canvas.store.state;
    var pid = Canvas.store.getProjectId();
    if(!pid) return;
    var wbNodes = s.nodes.filter(function(n){ return n.type==="editing_workbench" && n.data && n.data.generationShots; });
    // 整片任务恢复只做 GET 查询，绝不再走生成 POST。
    for(var fi=0; fi<wbNodes.length; fi++){
      var fullData = wbNodes[fi].data || {};
      if(fullData.rebuild_pipeline==="full_video_v2" && fullData.full_video_job_id &&
          ["queued","running","submitting","submitted","polling","reanalyzing"].indexOf(fullData.full_video_status)>=0){
        try{ await continueRebuildFullVideo(wbNodes[fi]); }catch(_fullResumeError){}
      }
    }
    // Collect all non-terminal tasks across all workbenches
    var tasks = [];
    for(var wi=0; wi<wbNodes.length; wi++){
      var wb = wbNodes[wi];
      var genShots = wb.data.generationShots || [];
      for(var gi=0; gi<genShots.length; gi++){
        var gs = genShots[gi];
        if(!gs.job_id) continue;
        if(!_isNonTerminalStatus(gs.status || "")) continue;
        var taskKey = wb.id + "|" + gs.job_id;
        if(_pollInFlight[taskKey]) continue; // already polling
        tasks.push({ wb: wb, shotId: gs.shot_id, key: taskKey });
      }
    }
    if(!tasks.length) return;
    _resumeStats = { total: tasks.length, maxConcurrent: 0, processed: 0 };
    var MAX_WORKERS = 3;
    var queue = tasks.slice();
    var activeCount = 0;
    async function worker(){
      while(queue.length > 0){
        var task = queue.shift();
        if(!task) break;
        activeCount++;
        if(activeCount > _resumeStats.maxConcurrent) _resumeStats.maxConcurrent = activeCount;
        try{
          await continueQueryWorkbenchShot(task.wb, task.shotId);
        }catch(e){ /* silent fail */ }
        finally{
          activeCount--;
          _resumeStats.processed++;
        }
      }
    }
    var workers = [];
    for(var i=0; i<Math.min(MAX_WORKERS, tasks.length); i++){
      workers.push(worker());
    }
    await Promise.all(workers);
  }

  // 批量生成并合成：预检 → 费用确认 → 有界执行 → EDL保存 → 渲染
  async function batchGenerateWorkbench(wbNode){
    var pid = Canvas.store.getProjectId();
    if(!pid){ Canvas.toast("无项目 ID","error"); return {ok:false,reason:"无项目"}; }
    var d = wbNode.data || {};
    var genShots = d.generationShots || [];
    if(!genShots.length){ Canvas.toast("无分镜数据","warn"); return; }
    if(d.is_rebuild && d.rebuild_pipeline==="full_video_v2"){
      if(d.full_video_status!=="completed"){
        return generateRebuildFullVideo(wbNode);
      }
      _syncWorkbenchEdl(wbNode);
      Canvas.toast("整片已生成并回拆，直接进入本地 FFmpeg 渲染","ok");
      return runWorkbenchRender(wbNode);
    }

    // P0-3: check input_blockers before any POST/cost confirmation — recompute from live
    // canvas state; persisted value may be stale after user补连/断开 inputs.
    var blockers = getWorkbenchInputBlockers(wbNode);
    if(blockers.length){
      Canvas.toast("批量生成被阻塞："+blockers.map(function(b){return b.message;}).join("；"),"warn",4000);
      return {ok:false, reason:"输入阻塞: "+blockers.map(function(b){return b.key;}).join(",")};
    }
    if(!isGenerationAvailable("video_generation")){ Canvas.toast(getGenerationDisabledReason("video_generation")||"生成服务已暂停","warn",4000); return {ok:false,reason:"generation_disabled"}; }

    // 预检
    var genReplaceShots = genShots.filter(function(gs){ return gs.processing === "generate_replace"; });
    var blockedShots = genShots.filter(function(gs){ return gs.processing === "needs_analysis" || gs.processing === "needs_confirmation"; });
    if(blockedShots.length){
      Canvas.toast("预检失败："+blockedShots.length+" 个镜头被阻塞（"+blockedShots.map(function(s){return s.shot_id;}).join(",")+"）","warn",4000);
      return {ok:false,reason:"有镜头被阻塞"};
    }

    var inputs = collectWorkbenchInputs(wbNode);
    if(!inputs.video || !_isAssetToken(inputs.video)){
      if(!d.is_rebuild){
        Canvas.toast("预检失败：缺少原视频受控 token","warn");
        return {ok:false,reason:"缺原视频 token"};
      }
    }

    // 检查需产品图的镜头是否有产品图
    var needsImage = genReplaceShots.length > 0;
    if(needsImage && (!inputs.images || !inputs.images.length)){
      Canvas.toast("预检失败：生成替换镜头需要产品图","warn");
      return {ok:false,reason:"缺产品图"};
    }

    // P0-1: 多产品图时，每个 generate_replace 镜头必须已选择产品图
    var normalizedImgs = (inputs.images||[]).map(function(node){
      var nd = node.data || {};
      var token = _safeAssetToken(nd);
      if(!token) return null;
      return { token: token, name: nd.name || nd.title || "" };
    }).filter(function(img){ return img && img.token; });
    if(normalizedImgs.length > 1){
      for(var i=0; i<pendingGenShots.length; i++){
        var gs0 = pendingGenShots[i];
        if(!gs0.selected_product_asset_id || !_isAssetToken(gs0.selected_product_asset_id)){
          Canvas.toast("请为镜头"+gs0.shot_id+"选择产品图","warn",4000);
          return {ok:false,reason:"镜头"+gs0.shot_id+"未选择产品图"};
        }
      }
    }

    // 音频模式检查：resynthesize 和 regenerate 在无真实 Provider 时阻止
    var audioMode = d.audioMode || "reuse_original";
    if(audioMode === "resynthesize") audioMode = "regenerate";
    if(audioMode === "regenerate"){
      Canvas.toast("预检失败：尚未配置真实配音服务，无法重新合成声音","warn",4000);
      return {ok:false,reason:"TTS 未配置"};
    }

    // 需要生成的镜头数（已有成功结果的不重复）
    var pendingGenShots = genReplaceShots.filter(function(gs){
      return !gs.result_ref || !_isAssetToken(gs.result_ref);
    });
    var genCount = pendingGenShots.length;
    var modelLabel = "PicoSpark";
    // P0-D: count needed state reference images (PicoSpark) and video tasks (PicoSpark)
    var stateRefCount = 0;
    var blockedByStateRef = 0;
    genReplaceShots.forEach(function(gs){
      var reqStates = gs.required_reference_states || [];
      var missStates = gs.missing_reference_states || [];
      if(missStates.length){ blockedByStateRef++; stateRefCount += missStates.length; }
    });

    // 费用确认已移除，直接生成

    // 有界执行所有 generate_replace 镜头
    var failStrategy = (d.generationSettings && d.generationSettings.failure_strategy) || "continue_on_error";
    var errors = [];
    for(var i=0; i<pendingGenShots.length; i++){
      var gs = pendingGenShots[i];
      Canvas.toast("正在生成镜头"+gs.shot_id+"（"+(i+1)+"/"+pendingGenShots.length+"）…","info",3000);
      // P0: Check if already locked by single-shot generation
      var batchPlanId = d.plan_id || gs.plan_id || "";
      if(_isShotLocked(pid, batchPlanId, gs.shot_id)){
        Canvas.toast("镜头"+gs.shot_id+" 已在生成中，跳过","warn");
        continue;
      }
      var result = await generateWorkbenchShot(wbNode, gs.shot_id, false, true);
      if(!result.ok){
        if(failStrategy === "stop_on_error"){
          Canvas.toast("镜头"+gs.shot_id+" 失败，已停止（遇错停止策略）","error",5000);
          return {ok:false,reason:"镜头"+gs.shot_id+" 失败："+(result.reason||"")};
        } else {
          Canvas.toast("镜头"+gs.shot_id+" 生成失败，继续下一个","error",3000);
          errors.push({shot_id: gs.shot_id, error: result.reason || "失败"});
          // 继续处理其他镜头
        }
      } else {
        Canvas.toast("镜头"+gs.shot_id+" 生成完成（"+(i+1)+"/"+pendingGenShots.length+"）","ok",2000);
      }
    }

    // 检查所有必需镜头是否就绪
    var stillMissing = genReplaceShots.filter(function(gs){
      return !gs.result_ref || !_isAssetToken(gs.result_ref);
    });
    // 刷新 genShots 引用
    var freshNode = Canvas.store.state.nodes.find(function(n){ return n.id === wbNode.id; });
    if(freshNode){
      var freshShots = (freshNode.data && freshNode.data.generationShots) || [];
      stillMissing = genReplaceShots.filter(function(gs){
        var fresh = freshShots.find(function(s){ return s.shot_id === gs.shot_id; });
        return !fresh || !fresh.result_ref || !_isAssetToken(fresh.result_ref);
      });
    }

    if(stillMissing.length){
      var msg = stillMissing.length+" 个生成镜头未就绪，无法合成";
      if(errors.length){ msg += "（失败："+errors.map(function(e){return e.shot_id;}).join(",")+"）"; }
      Canvas.toast(msg,"error",5000);
      return {ok:false,reason:msg};
    }

    // 所有所需镜头就绪 → 构建 EDL → 保存 → 渲染
    _syncWorkbenchEdl(freshNode || wbNode);
    Canvas.toast("所有镜头就绪，开始渲染…","ok");
    return await runWorkbenchRender(freshNode || wbNode);
  }


  async function retryVisualAnalysis(node){
    // 重新反推画面：只重试 visual_status=failed 的镜头（重新调用 /api/analyze）
    if(!node||node.type!=="analyze"){ return {ok:false,reason:"非拆解节点"}; }
    var d=node.data||{};
    var videoPath=d.videoPath||"";
    if(!videoPath){ Canvas.toast("缺少视频路径，请重新执行拆解","warn"); return {ok:false,reason:"缺视频"}; }
    Canvas.store.updateNode(node.id,{running:true,error:null});
    try{
      var r=await Canvas.api.analyze(videoPath);
      if(r&&r.status==="ok"){
        var _sb=r.storyboard||[];
        var _report=r.report||{};
        var _vFailed=(_report.visual_failed_count!=null)?_report.visual_failed_count:_sb.filter(function(s){return s.visual_status==="failed";}).length;
        Canvas.store.updateNode(node.id,{running:false,storyboard:_sb,report:_report,error:null});
        if(_vFailed>0){ Canvas.toast("重新反推完成，仍有"+_vFailed+"镜失败","warn",4000); }
        else { Canvas.toast("画面反推全部成功："+_sb.length+" 镜","ok"); }
        return {ok:true};
      } else {
        Canvas.store.updateNode(node.id,{running:false,error:(r&&r.message)||"反推失败"});
        Canvas.toast((r&&r.message)||"重新反推失败","error");
        return {ok:false,reason:(r&&r.message)||"反推失败"};
      }
    }catch(e){
      Canvas.store.updateNode(node.id,{running:false,error:e.message});
      Canvas.toast("重新反推异常："+e.message,"error");
      return {ok:false,reason:e.message};
    }
  }


  // === 锚点图管理 ===

  // 上传替换锚点图
  async function uploadAnchorImage(wbNode, shotId){
    if(!wbNode){ return; }
    var inp=document.createElement("input");
    inp.type="file"; inp.accept="image/*"; inp.style.display="none";
    document.body.appendChild(inp);
    inp.onchange=async function(){
      var f=inp.files[0]; if(!f){ inp.remove(); return; }
      var pid=Canvas.store.getProjectId();
      if(!pid){ Canvas.toast("无项目 ID","error"); inp.remove(); return; }
      try{
        var r=await Canvas.api.uploadAsset(f,pid);
        if(r&&r.status==="ok"){
          _addAnchorVersion(wbNode, shotId, {
            asset_id: r.asset_id||"",
            url: r.url||"",
            source: "user_upload",
          });
          Canvas.toast("锚点图已替换","ok");
          _rerenderWorkbench();
        } else { Canvas.toast((r&&r.message)||"上传失败","error"); }
      }catch(e){ Canvas.toast("上传异常："+e.message,"error"); }
      inp.remove();
    };
    inp.click();
  }

  // 确认锚点图
  function confirmAnchorImage(wbNode, shotId){
    if(!wbNode){ return; }
    var d=wbNode.data||{};
    var genShots=d.generationShots||[];
    var gs=genShots.find(function(s){return s.shot_id===shotId;});
    if(!gs){ return; }
    // 必须有有效受控资产和可预览URL才能确认
    if(!gs.active_anchor_asset_id||!_isAssetToken("/asset:"+gs.active_anchor_asset_id)){
      Canvas.toast("无有效锚点图资产，无法确认","warn"); return;
    }
    if(!gs.active_anchor_url){
      Canvas.toast("锚点图不可预览，无法确认","warn"); return;
    }
    var genShotsNew=genShots.map(function(s){
      if(s.shot_id===shotId){
        s=Object.assign({},s);
        s.confirmed_anchor_asset_id=s.active_anchor_asset_id||"";
        s.anchor_status="confirmed";
        return s;
      }
      return s;
    });
    Canvas.store.updateNode(wbNode.id,{generationShots:genShotsNew});
    Canvas.toast("锚点图已确认，可以生成视频","ok");
    _rerenderWorkbench();
  }

  // 批量确认全部待确认锚点图（只确认已有真实图片的，不含缺失/失败/生成中）
  function confirmAllAnchors(wbNode){
    if(!wbNode){ return; }
    var d=wbNode.data||{};
    var genShots=d.generationShots||[];
    var confirmedCount=0;
    var genShotsNew=genShots.map(function(gs){
      if(gs.anchor_status==="needs_confirmation" && gs.active_anchor_asset_id && gs.active_anchor_url
         && _isAssetToken("/asset:"+gs.active_anchor_asset_id)){
        gs=Object.assign({},gs);
        gs.confirmed_anchor_asset_id=gs.active_anchor_asset_id||"";
        gs.anchor_status="confirmed";
        confirmedCount++;
        return gs;
      }
      return gs;
    });
    if(confirmedCount===0){
      Canvas.toast("没有待确认的锚点图（需先生成图片）","warn");
      return;
    }
    Canvas.store.updateNode(wbNode.id,{generationShots:genShotsNew});
    Canvas.toast("已确认 "+confirmedCount+" 张锚点图","ok");
    _rerenderWorkbench();
  }

  // 打开图片编辑器（基础编辑：裁剪/旋转/翻转/亮度/对比度）
  function openImageEditor(wbNode, shotId){
    if(!wbNode){ return; }
    var d=wbNode.data||{};
    var gs=(d.generationShots||[]).find(function(s){return s.shot_id===shotId;});
    if(!gs||!gs.active_anchor_url){ Canvas.toast("无锚点图可编辑","warn"); return; }
    // 弹窗编辑器
    var bg=Canvas.h("div",{class:"cv-modal-bg"});
    bg.style.cssText="position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.8);z-index:99999;display:flex;align-items:center;justify-content:center";
    var box=Canvas.h("div",{class:"cv-modal"});
    box.style.cssText="max-width:680px;width:90%";
    box.innerHTML="<h3 style=\"margin:0 0 12px\">图片编辑</h3>";
    var canvas=document.createElement("canvas");
    canvas.width=400; canvas.height=300;
    canvas.style.cssText="max-width:100%;border-radius:8px;background:#000;display:block;margin-bottom:12px";
    var ctx=canvas.getContext("2d");
    var img=new Image();
    img.crossOrigin="anonymous";
    var state={rotate:0,flipH:false,flipV:false,brightness:100,contrast:100,scale:1,offsetX:0,offsetY:0,cropX:0,cropY:0,cropW:400,cropH:300};
    img.onload=function(){
      canvas.width=Math.min(400,img.naturalWidth);
      canvas.height=Math.min(300,img.naturalHeight);
      state.cropW=canvas.width; state.cropH=canvas.height;
      _redraw();
    };
    img.onerror=function(){ box.innerHTML="<h3>图片加载失败</h3>"; };
    img.src=gs.active_anchor_url;
    function _redraw(){
      ctx.save();
      ctx.clearRect(0,0,canvas.width,canvas.height);
      ctx.filter="brightness("+state.brightness+"%) contrast("+state.contrast+"%)";
      ctx.translate(canvas.width/2+state.offsetX,canvas.height/2+state.offsetY);
      ctx.rotate(state.rotate*Math.PI/180);
      ctx.scale(state.flipH?-1:1,state.flipV?-1:1);
      ctx.scale(state.scale,state.scale);
      var dw=canvas.width, dh=canvas.height;
      var ratio=Math.min(dw/img.naturalWidth,dh/img.naturalHeight);
      var w=img.naturalWidth*ratio, h=img.naturalHeight*ratio;
      ctx.drawImage(img,-w/2,-h/2,w,h);
      ctx.restore();
    }
    box.appendChild(canvas);
    // 控件
    var ctrls=Canvas.h("div",{style:"display:grid;gap:8px;margin-bottom:12px"});
    function _btn(label,fn){ var b=Canvas.h("button",{class:"cv-tb-btn",onclick:fn},label); return b; }
    var row1=Canvas.h("div",{style:"display:flex;gap:6px;flex-wrap:wrap"});
    row1.appendChild(_btn("旋转90°",function(){state.rotate=(state.rotate+90)%360;_redraw();}));
    row1.appendChild(_btn("水平翻转",function(){state.flipH=!state.flipH;_redraw();}));
    row1.appendChild(_btn("垂直翻转",function(){state.flipV=!state.flipV;_redraw();}));
    row1.appendChild(_btn("撤销",function(){state={rotate:0,flipH:false,flipV:false,brightness:100,contrast:100,scale:1,offsetX:0,offsetY:0,cropX:0,cropY:0,cropW:canvas.width,cropH:canvas.height};_redraw();}));
    ctrls.appendChild(row1);
    // 亮度
    var bri=document.createElement("input"); bri.type="range"; bri.min=50; bri.max=200; bri.value=100; bri.style.width="100%";
    bri.oninput=function(){state.brightness=parseInt(bri.value);_redraw();};
    ctrls.appendChild(Canvas.h("div",{},["亮度: ",bri]));
    // 对比度
    var con=document.createElement("input"); con.type="range"; con.min=50; con.max=200; con.value=100; con.style.width="100%";
    con.oninput=function(){state.contrast=parseInt(con.value);_redraw();};
    ctrls.appendChild(Canvas.h("div",{},["对比度: ",con]));
    box.appendChild(ctrls);
    // 底部按钮
    var foot=Canvas.h("div",{class:"cv-modal-foot",style:"display:flex;gap:8px;justify-content:flex-end"});
    foot.appendChild(_btn("取消",function(){bg.remove();}));
    var saveBtn=_btn("保存为新版本",function(){
      canvas.toBlob(async function(blob){
        if(!blob){ Canvas.toast("导出失败","error"); return; }
        var f=new File([blob],"edited_anchor.png",{type:"image/png"});
        var pid=Canvas.store.getProjectId();
        if(!pid){ Canvas.toast("无项目 ID","error"); return; }
        try{
          var r=await Canvas.api.uploadAsset(f,pid);
          if(r&&r.status==="ok"){
            _addAnchorVersion(wbNode,shotId,{asset_id:r.asset_id||"",url:r.url||"",source:"manual_edit"});
            Canvas.toast("编辑结果已保存为新版本","ok");
            _rerenderWorkbench();
            bg.remove();
          } else { Canvas.toast((r&&r.message)||"保存失败","error"); }
        }catch(e){ Canvas.toast("保存异常："+e.message,"error"); }
      },"image/png");
    });
    foot.appendChild(saveBtn);
    box.appendChild(foot); bg.appendChild(box);
    bg.addEventListener("mousedown",function(e){if(e.target===bg)bg.remove();});
    document.body.appendChild(bg);
  }

  // 显示锚点图历史版本
  function showAnchorHistory(wbNode, shotId){
    if(!wbNode){ return; }
    var d=wbNode.data||{};
    var gs=(d.generationShots||[]).find(function(s){return s.shot_id===shotId;});
    if(!gs||!gs.anchor_versions||!gs.anchor_versions.length){ Canvas.toast("无历史版本","warn"); return; }
    var list=Canvas.h("div",{class:"cv-tpl-list"});
    gs.anchor_versions.forEach(function(v,idx){
      var card=Canvas.h("div",{class:"cv-tpl-card"});
      var info=Canvas.h("div",{},[
        Canvas.h("strong",{},"v"+v.version+" · "+(v.source||"")),
        Canvas.h("div",{class:"cv-hint",style:"color:var(--muted);font-size:10px"},
          (v.status||"")+(v.created_at?(" · "+new Date(v.created_at*1000).toLocaleString("zh-CN")):""))
      ]);
      if(v.url){
        var img=Canvas.h("img",{src:v.url,style:"width:100%;height:80px;object-fit:cover;border-radius:5px;margin:6px 0"});
        img.onerror=function(){img.style.display="none";};
        card.appendChild(img);
      }
      card.appendChild(info);
      // 回退到此版本
      if(v.status!=="active"){
        card.appendChild(Canvas.h("button",{class:"cv-tb-btn",style:"margin-top:6px;font-size:11px",onclick:function(){
          _rollbackAnchor(wbNode,shotId,v.version);
          Canvas.modal&&Canvas.modal.prototype&&Canvas.modal.close;
          var modals=document.querySelectorAll(".cv-modal-bg");
          if(modals.length) modals[modals.length-1].remove();
        }},"回退到此版本"));
      }
      list.appendChild(card);
    });
    Canvas.modal({title:"锚点图历史 · 镜"+shotId,body:list,buttons:[{label:"关闭",onClick:function(){}}]});
  }

  // 内部：添加锚点图版本
  function _addAnchorVersion(wbNode, shotId, opts){
    var d=wbNode.data||{};
    var genShots=(d.generationShots||[]).map(function(gs){
      if(gs.shot_id===shotId){
        gs=Object.assign({},gs);
        gs.anchor_versions=gs.anchor_versions||[];
        // 归档当前 active
        gs.anchor_versions=gs.anchor_versions.map(function(v){return Object.assign({},v,{status:"archived"});});
        // 添加新版本
        var newVer=(gs.anchor_versions.reduce(function(mx,v){return Math.max(mx,v.version||0);},0))+1;
        gs.anchor_versions.push({
          version:newVer,
          asset_id:opts.asset_id||"",
          url:opts.url||"",
          source:opts.source||"user_upload",
          created_at:Math.floor(Date.now()/1000),
          status:"active",
          edit_params:opts.edit_params||{},
          generation_prompt:opts.generation_prompt||""
        });
        gs.active_anchor_asset_id=opts.asset_id||"";
        gs.active_anchor_url=opts.url||"";
        gs.anchor_status="needs_confirmation";
        // 如果视频已生成，标记为 outdated
        if(gs.active_video_asset_id||gs.result_ref){
          gs.video_status="outdated";
          if(gs.video_versions&&gs.video_versions.length){
            gs.video_versions=gs.video_versions.map(function(v){return Object.assign({},v,{status:v.status==="completed"?"outdated":v.status});});
          }
          // 清除确认状态，需要重新确认
          gs.confirmed_anchor_asset_id=""; // 强制重新确认
        }
        return gs;
      }
      return gs;
    });
    Canvas.store.updateNode(wbNode.id,{generationShots:genShots});
  }

  // 内部：回退锚点图版本
  function _rollbackAnchor(wbNode, shotId, version){
    var d=wbNode.data||{};
    var genShots=(d.generationShots||[]).map(function(gs){
      if(gs.shot_id===shotId){
        gs=Object.assign({},gs);
        gs.anchor_versions=gs.anchor_versions||[];
        var target=null;
        gs.anchor_versions=gs.anchor_versions.map(function(v){
          var nv=Object.assign({},v);
          if(v.version===version){ nv.status="active"; target=nv; }
          else if(v.status==="active"){ nv.status="archived"; }
          return nv;
        });
        if(target){
          gs.active_anchor_asset_id=target.asset_id||"";
          gs.active_anchor_url=target.url||"";
          gs.anchor_status="needs_confirmation";
          gs.confirmed_anchor_asset_id="";
          // 检查是否有由该锚点图生成的视频
          if(gs.video_versions&&gs.video_versions.length){
            var matchVid=gs.video_versions.find(function(v){return v.anchor_asset_id===target.asset_id && v.status==="completed";});
            if(matchVid){
              // 恢复旧视频
              gs.video_versions=gs.video_versions.map(function(v){
                return Object.assign({},v,{status:v.version===matchVid.version?"completed":"outdated"});
              });
              gs.active_video_asset_id=matchVid.asset_id||"";
              gs.active_video_url=matchVid.url||"";
              gs.video_status="completed";
              gs.result_ref=matchVid.asset_id||"";
              gs.result_url=matchVid.url||"";
              gs.anchor_status="confirmed"; // 旧锚点图+旧视频=已确认
              gs.confirmed_anchor_asset_id=target.asset_id||"";
              Canvas.toast("已回退到旧版图片，并恢复对应视频","ok");
            } else {
              gs.video_status="outdated";
              Canvas.toast("已回退到旧版图片，请确认后生成视频","ok");
            }
          }
        }
        return gs;
      }
      return gs;
    });
    Canvas.store.updateNode(wbNode.id,{generationShots:genShots});
    _rerenderWorkbench();
  }

  // 内部：刷新工作台编辑器
  function _rerenderWorkbench(){
    if(Canvas.view&&Canvas.view._workbenchEditor&&Canvas.view._workbenchEditor.rerender){
      Canvas.view._workbenchEditor.rerender();
    }
  }


  // 重新生成锚点图（通过 PicoSpark 图编辑或参考图生成）
  var _anchorGenInFlight={}; // pending lock per shot_id

  async function regenerateAnchorImage(wbNode, shotId){
    if(!wbNode){ return; }
    var pid=Canvas.store.getProjectId();
    if(!pid){ Canvas.toast("无项目 ID","error"); return; }
    var d=wbNode.data||{};
    var gs=(d.generationShots||[]).find(function(s){return s.shot_id===shotId;});
    if(!gs){ Canvas.toast("镜头不存在","warn"); return; }
    if(gs.processing!=="generate_replace"&&gs.processing!=="needs_confirmation"){
      Canvas.toast("此镜头不需要生成替换图","warn"); return;
    }
    if(_anchorGenInFlight[shotId]){ Canvas.toast("锚点图正在生成中，请等待","warn",2000); return; }
    var planId=d.plan_id||gs.plan_id||"";
    if(!planId){ Canvas.toast("缺少 plan_id","warn"); return; }
    // 收集产品图 — P0-1: 多产品图必须显式选择，禁止回退 inputs.images[0]
    var inputs=collectWorkbenchInputs(wbNode);
    var productAssetId="";
    // 规范化产品图数据
    var normalizedImages = (inputs.images||[]).map(function(node){
      var nd = node.data || {};
      var token = _safeAssetToken(nd);
      if(!token) return null;
      return { token: token, name: nd.name || nd.title || "", preview_url: nd.url || nd.previewUrl || "" };
    }).filter(function(img){ return img && img.token; });

    if(gs.selected_product_asset_id && _isAssetToken(gs.selected_product_asset_id)){
      productAssetId=gs.selected_product_asset_id;
    } else if(normalizedImages.length === 1){
      // P0-1: 只有 1 张产品图时才自动选中
      productAssetId = normalizedImages[0].token;
      gs.selected_product_asset_id = productAssetId;
    } else if(normalizedImages.length > 1){
      // P0-1: 多张产品图且未选择 → 阻断，不取 images[0]
      Canvas.toast("请为镜头"+shotId+"选择产品图","warn",4000);
      return;
    }
    if(!productAssetId||!_isAssetToken(productAssetId)){
      Canvas.toast("缺少受控产品图，无法生成锚点图","warn",3000); return;
    }
    // P0-1: 发送已确认的 canonical image_prompt（不再拼接旧 base+user）
    var basePrompt = gs.image_prompt_cn || gs.prompt || gs.image_prompt || "";
    var userPrompt = "";  // 不再拼 user_prompt，canonical prompt 就是最终值
    var genVersion=(gs.image_prompt_version||0)+1;

    _anchorGenInFlight[shotId]=true;
    Canvas.toast("正在生成锚点替换图…","ok",2000);
    // 更新状态为生成中
    var genShotsUpdating=(wbNode.data.generationShots||[]).map(function(s){
      if(s.shot_id===shotId){ s=Object.assign({},s); s.anchor_status="generating"; return s; }
      return s;
    });
    Canvas.store.updateNode(wbNode.id,{generationShots:genShotsUpdating});
    _rerenderWorkbench();

    try{
      var r=await Canvas.api.generateShotAnchor(pid, shotId, {
        plan_id: planId,
        product_asset_id: productAssetId,
        base_prompt: basePrompt,
        user_prompt: userPrompt,
        product_analysis: gs.product_analysis || null,
        objective_observation: gs.objective_observation || null,
        generation_version: genVersion,
      });
      if(!r||r.status!=="ok"||!r.asset_id){
        var errMsg=(r&&r.message)||"锚点图生成失败";
        // 更新状态为失败
        var genShotsFail=(wbNode.data.generationShots||[]).map(function(s){
          if(s.shot_id===shotId){ s=Object.assign({},s); s.anchor_status="failed"; return s; }
          return s;
        });
        Canvas.store.updateNode(wbNode.id,{generationShots:genShotsFail});
        _rerenderWorkbench();
        Canvas.toast("锚点图生成失败："+errMsg,"error",5000);
        return;
      }
      // 登记真实锚点图
      _addAnchorVersion(wbNode, shotId, {
        asset_id: r.asset_id,
        url: r.url,
        source: "picospark",
        generation_prompt: r.prompt_snapshot||basePrompt,
      });
      // 保存图片提示词快照和版本
      var genShotsDone=(wbNode.data.generationShots||[]).map(function(s){
        if(s.shot_id===shotId){
          s=Object.assign({},s);
          s.image_prompt_snapshot=r.prompt_snapshot||"";
          s.user_prompt=userPrompt;
          s.image_prompt_version=genVersion;
          s.image_prompt_modified=false;
          s.scene_frame_url=r.scene_frame_url||"";
          // 用后端返回的真实场景帧更新原参考图展示
          if(r.scene_frame_url){ s.source_frame_url=r.scene_frame_url; }
          return s;
        }
        return s;
      });
      Canvas.store.updateNode(wbNode.id,{generationShots:genShotsDone});
      Canvas.toast("锚点替换图已生成，请确认","ok");
      _rerenderWorkbench();
    }catch(e){
      // 更新状态为失败
      var genShotsErr=(wbNode.data.generationShots||[]).map(function(s){
        if(s.shot_id===shotId){ s=Object.assign({},s); s.anchor_status="failed"; return s; }
        return s;
      });
      Canvas.store.updateNode(wbNode.id,{generationShots:genShotsErr});
      _rerenderWorkbench();
      Canvas.toast("锚点图生成异常："+e.message,"error");
    }finally{
      delete _anchorGenInFlight[shotId];
    }
  }

  return { runAnalyze, retryVisualAnalysis, runPlan, applyConfirm, runTask, runTaskAuto, dryRun, offerUpload, findConnected, uploadAnchorImage, confirmAnchorImage, openImageEditor, showAnchorHistory, regenerateAnchorImage,
    isGenerationAvailable, getGenerationDisabledReason, loadCapabilities, isAnyGenerationDisabled, collectProductImages, autoCreateDownstreamChain, ensureWorkbenchForPlan, createOrSyncWorkbenchFromPlan, createOrSyncWorkbenchAtPosition, _syncConnectedWorkbenches,
    resumeCompletedShotJobs, generateWorkbenchShot, batchGenerateWorkbench, continueQueryWorkbenchShot, resumeWorkbenchShotJobs, _syncWorkbenchEdl,
    generateRebuildFullVideo, continueRebuildFullVideo,
    getUpstreamPlan, syncPlanDownstream, collectStateReferenceAssets,
    getPendingShots, getConfirmDecisions, setConfirmDecision, validateConfirm, REPLACE_STATES,
    STATE_REF_PORTS, STATE_LABELS,
    shotTimeRange, shotMissingStates, aiFillStateStatus, aiFillState, upsertStateImageNode, stateLabel,
    openImportMenu, closeImportMenu, importLocal, importLink, importQianchuan, applyQianchuanToNode,
    buildShotNodes, runShotAuto, runComposeAuto, addShotCandidate, _shotProcessing, _shotTimeRange,
    _resolvePlan,
    reconcileShotNodesFromPlan, findUpstreamStrategy, resumeShotJobs, continueQueryShot,
    _fetchPlanIfNeeded, _getCachedPlan,
    createDefaultEdl, openWorkbenchEditor, runWorkbenchRender, collectWorkbenchInputs, resumeWorkbenchJobs,
    getWorkbenchInputBlockers,
    confirmAllAnchors,
    // Unified read-only controlled token/preview URL helpers (for view reuse)
    _safeAssetToken, _isAssetToken, _safePreviewUrl,
    _generationSignature, _applyShotTerminalResult,
    _isNonTerminalStatus, _isTerminalStatus, _reconstructSignatureFromGs,
    _getPollInFlight: function(){ return _pollInFlight; },
    _getResumeStats: function(){ return _resumeStats; } };
})();


/* ====== canvas.automation.js ====== */
/* 画布自动化执行器：拓扑排序 + 状态机 + 失败停止下游 + 重试/继续。
 * 橙色 automation 边定义执行依赖；与紫色数据边完全分离。
 * 复用现有 actions（runAnalyze/runPlan/applyConfirm/runTaskAuto），不重复业务逻辑。
 * 不支持的节点类型明确返回 unsupported/failed，不伪成功。
 */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

Canvas.automation = (function(){
  // 可执行节点类型：有对应 action 的节点。其余节点（video_source/image_ref/result）标 skipped（不停止下游）。
  const EXECUTABLE = { analyze:true, strategy:true, confirm:true, task:true, shot:true, compose:true, editing_workbench:true };

  // 拓扑排序：基于 automation 边（Kahn 算法）。拒绝有向环。
  function topoSort(){
    const nodes = Canvas.store.state.nodes;
    const autoEdges = Canvas.store.automationEdges();
    const inDeg = {}; const adj = {};
    nodes.forEach(n=>{ inDeg[n.id]=0; adj[n.id]=[]; });
    autoEdges.forEach(e=>{
      if(adj[e.source] && inDeg[e.target] != null){
        adj[e.source].push(e.target);
        inDeg[e.target] = (inDeg[e.target]||0)+1;
      }
    });
    // 入度为 0 的节点入队（保持节点数组顺序，稳定可预测）
    const queue = nodes.filter(n=>(inDeg[n.id]||0)===0).map(n=>n.id);
    const order = [];
    while(queue.length){
      const id = queue.shift();
      order.push(id);
      (adj[id]||[]).forEach(nb=>{ inDeg[nb]--; if(inDeg[nb]===0) queue.push(nb); });
    }
    if(order.length !== nodes.length){
      return {ok:false, reason:"automation 图存在有向环，无法拓扑排序", order:[]};
    }
    return {ok:true, order};
  }

  // 计算从 startId 开始的下游子图（含 startId），沿 automation 边正向传播
  function downstreamSet(startId){
    const adj = {};
    Canvas.store.automationEdges().forEach(e=>{
      if(!adj[e.source]) adj[e.source]=[];
      adj[e.source].push(e.target);
    });
    const set = new Set([startId]);
    const stack = [startId];
    while(stack.length){
      const n = stack.pop();
      (adj[n]||[]).forEach(nb=>{ if(!set.has(nb)){ set.add(nb); stack.push(nb); } });
    }
    return set;
  }

  // 执行单个节点：复用现有 actions，返回 {ok, reason, unsupported?}
  async function executeNode(node){
    if(!EXECUTABLE[node.type]){
      // 非可执行节点：跳过（不停止下游）
      return {ok:true, skipped:true, reason:"非可执行节点，跳过"};
    }
    try{
      if(node.type==="analyze") return await Canvas.actions.runAnalyze(node);
      if(node.type==="strategy") return await Canvas.actions.runPlan(node);
      if(node.type==="confirm") return await Canvas.actions.applyConfirm(node);
      if(node.type==="task") return await Canvas.actions.runTaskAuto(node);
      if(node.type==="shot" && Canvas.actions.runShotAuto) return await Canvas.actions.runShotAuto(node);
      if(node.type==="compose" && Canvas.actions.runComposeAuto) return await Canvas.actions.runComposeAuto(node);
      if(node.type==="editing_workbench" && Canvas.actions.runWorkbenchRender) return await Canvas.actions.runWorkbenchRender(node);
      // 有 automation 端口但无对应执行器：明确 unsupported/failed，不伪成功
      return {ok:false, reason:"该节点类型尚无后端 execute 能力（unsupported）", unsupported:true};
    }catch(e){
      return {ok:false, reason:"执行异常："+e.message};
    }
  }

  // 运行自动流程：按拓扑执行，失败停止下游（标记 skipped）。
  // startNodeId 可选：只执行从该节点开始的下游子图。
  // skipSucceeded：为 true 时跳过已 succeeded 的非起点节点（continueFrom 场景）。
  async function runAutomation(startNodeId, skipSucceeded){
    const {ok, order, reason} = topoSort();
    if(!ok){ Canvas.toast&&Canvas.toast(reason,"error"); return {ok:false, reason}; }
    let execOrder = order;
    if(startNodeId){
      const execSet = downstreamSet(startNodeId);
      execOrder = order.filter(id=>execSet.has(id));
    }
    // 初始化待执行节点为 queued（已 succeeded 且 skipSucceeded 时保留）
    execOrder.forEach(id=>{
      const st = Canvas.store.getAutoState(id);
      if(skipSucceeded && st === Canvas.AUTO_STATE.SUCCEEDED && id !== startNodeId) return;
      Canvas.store.setAutoState(id, Canvas.AUTO_STATE.QUEUED);
    });
    const blocked = new Set(); // failed 节点，用于停止下游
    for(const id of execOrder){
      const node = Canvas.store.state.nodes.find(n=>n.id===id);
      if(!node) continue;
      // continueFrom 场景：跳过已 succeeded 的非起点节点
      if(skipSucceeded && Canvas.store.getAutoState(id) === Canvas.AUTO_STATE.SUCCEEDED && id !== startNodeId){
        continue;
      }
      // 上游有 failed → 标记 skipped（失败停止下游）
      const upstreamBlocked = Canvas.store.automationEdges().some(e=>e.target===id && blocked.has(e.source));
      if(upstreamBlocked){
        Canvas.store.setAutoState(id, Canvas.AUTO_STATE.SKIPPED);
        continue;
      }
      Canvas.store.setAutoState(id, Canvas.AUTO_STATE.RUNNING);
      Canvas.view&&Canvas.view.render&&Canvas.view.render();
      const result = await executeNode(node);
      if(result.skipped){
        Canvas.store.setAutoState(id, Canvas.AUTO_STATE.SKIPPED);
        // skipped 不加入 blocked（非可执行节点不停止下游）
      } else if(result.ok){
        Canvas.store.setAutoState(id, Canvas.AUTO_STATE.SUCCEEDED);
      } else {
        Canvas.store.setAutoState(id, Canvas.AUTO_STATE.FAILED);
        Canvas.store.updateNode(id, {autoError: result.reason, autoUnsupported: !!result.unsupported});
        blocked.add(id);
      }
      Canvas.store.saveNow&&Canvas.store.saveNow(); // 持久化 auto 状态
    }
    const failedIds = Array.from(blocked).filter(id=>Canvas.store.getAutoState(id)===Canvas.AUTO_STATE.FAILED);
    if(failedIds.length>0) Canvas.toast&&Canvas.toast("自动流程完成，"+failedIds.length+" 个节点失败（下游已停止）","warn",3600);
    else Canvas.toast&&Canvas.toast("自动流程执行完成","ok");
    return {ok: failedIds.length===0, failed: failedIds};
  }

  // 单节点重试：重置该节点及其下游为 idle，重新执行
  async function retryNode(nodeId){
    const ds = downstreamSet(nodeId);
    ds.forEach(id=>{ Canvas.store.setAutoState(id, Canvas.AUTO_STATE.IDLE); });
    Canvas.store.updateNode(nodeId, {autoError: null, autoUnsupported: false});
    return runAutomation(nodeId, false);
  }

  // 从此节点继续：保留已 succeeded 的上游和该节点之前已成功的下游，从该节点开始执行
  async function continueFrom(nodeId){
    Canvas.store.setAutoState(nodeId, Canvas.AUTO_STATE.IDLE);
    Canvas.store.updateNode(nodeId, {autoError: null, autoUnsupported: false});
    return runAutomation(nodeId, true);
  }

  // 重置所有 automation 状态为 idle
  function resetAll(){
    Canvas.store.state.nodes.forEach(n=>{
      if(n.data && n.data.auto && n.data.auto !== Canvas.AUTO_STATE.IDLE){
        Canvas.store.setAutoState(n.id, Canvas.AUTO_STATE.IDLE);
      }
    });
  }

  return { topoSort, runAutomation, retryNode, continueFrom, resetAll, executeNode, EXECUTABLE };
})();


/* ====== canvas.view.js ====== */
/* 画布视图：DOM 结构、节点/边渲染、平移缩放、缩略图、Toast、Modal */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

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


/* ====== canvas.interact.js ====== */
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
            // 需要产品图的策略：自动连接已上传的产品图节点
            if(meta.needs_image){
              autoConnectProductImages(stratNode);
              // 检查是否有已上传的产品图
              const s2=Canvas.store.state;
              const hasUploadedImages = s2.nodes.some(n=>n.type==="image_ref" && n.data && (n.data.url || n.data.assetId));
              if(!hasUploadedImages){
                Canvas.toast("已创建策略节点，但请先上传产品图","warn",3000);
              } else {
                Canvas.toast("已创建"+meta.name+"策略并自动连接产品图","ok");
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
            if(!hasUploadedImages){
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


/* ====== canvas.panel.js ====== */
/* 画布面板：顶部工具栏、左侧千川抽屉、右侧属性面板、添加节点菜单 */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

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
    // 项目切换
    const sel=Canvas.h("select",{title:"切换画布项目",onchange:e=>Canvas.store.switchProject(e.target.value)});
    sel.id="cv-project-sel";
    toolbar.appendChild(Canvas.h("span",{class:"cv-save-dot saved"}));
    toolbar.appendChild(Canvas.h("span",{class:"cv-save-label"},"已保存"));
    // 生成服务状态标签（紧凑，不撑高工具栏）
    var genStatus=Canvas.h("span",{class:"cv-gen-status-label available",style:"display:none",onclick:function(ev){
      ev.stopPropagation();
      if(Canvas.view&&Canvas.view.showStatusPopover){ Canvas.view.showStatusPopover(this); }
    }});
    genStatus.title="点击查看生成服务状态详情";
    toolbar.appendChild(genStatus);
    toolbar.appendChild(sel);
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>{ const n=prompt("新画布项目名称：","fission studio 画布"); if(n) Canvas.store.newProject(n).then(()=>Canvas.store.refreshProjectList().then(rebuildProjectSelect)); }},"＋ 新建"));
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn danger",onclick:()=>openDeleteProjectDialog(),title:"删除当前画布项目"},"🗑 删除"));
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>Canvas.store.saveNow().then(()=>Canvas.view.render())},"保存"));
    const undoBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:()=>{Canvas.store.undo();Canvas.view.render();},title:"撤销 Ctrl+Z"},"↶ 撤销");
    const redoBtn=Canvas.h("button",{class:"cv-tb-btn",onclick:()=>{Canvas.store.redo();Canvas.view.render();},title:"重做 Ctrl+Y"},"↷ 重做");
    toolbar.appendChild(undoBtn); toolbar.appendChild(redoBtn);
    const sp=Canvas.h("div",{class:"cv-tb-spacer"}); toolbar.appendChild(sp);
    // 自动化流程按钮
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn auto",onclick:()=>runAutomationDialog(),title:"运行橙色自动化流程"},"▶ 运行自动流程"));
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>saveToProjectManagementDialog(),title:"发布当前画布为团队工作流"},"📤 发布团队工作流"));
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>openProjectManagement(),title:"团队工作流与运行记录"},"📋 项目管理"));
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>openLibraryDialog(),title:"项目视频库"},"🎞 视频库"));
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>Canvas.store.autoLayout()},"⊾ 自动布局"));
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>Canvas.store.fitView()},"⊙ 适配视图"));
    toolbar.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:toggleFullscreen,title:"全屏"},"⛶ 全屏"));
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

  // 项目管理：跳转到侧边栏项目管理页面（团队自动化工作流）
  function openProjectManagement(){
    const navBtn = document.querySelector('.nav button[data-page="projects"]');
    if(navBtn){ navBtn.click(); }
    else { Canvas.toast("项目管理页面未找到","error"); }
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
  // 项目视频库
  async function openLibraryDialog(){
    const pid=Canvas.store.getProjectId();
    if(!pid){ Canvas.toast("请先选择项目","warn"); return; }
    let entries=[];
    try{ const r=await Canvas.api.libraryList(pid); entries=(r&&r.entries)||[]; }catch(e){}
    if(!entries.length){ Canvas.toast("该项目视频库为空（先从计划生成镜头并合成）","warn",3600); return; }
    const list=Canvas.h("div",{class:"cv-tpl-list"});
    entries.forEach(e=>{
      const card=Canvas.h("div",{class:"cv-tpl-card"});
      card.appendChild(Canvas.h("strong",{}, "v"+e.version+" · "+(e.compose_status||"")+" · "+(e.segment_count||0)+"镜头"));
      card.appendChild(Canvas.h("div",{class:"cv-hint",style:"color:var(--muted);font-size:10px"}, "音频："+(e.audio_policy||"")+" · provider："+(e.provider_status||"")));
      // 局部修改：选中 segments 放回画布
      const reviseBtn=Canvas.h("button",{class:"cv-tb-btn",style:"margin-top:6px",onclick:async()=>{ await reviseFromLibrary(pid, e.entry_id); }}, "局部修改（选中镜头放回画布）");
      card.appendChild(reviseBtn);
      list.appendChild(card);
    });
    Canvas.modal({title:"项目视频库 · "+pid.slice(0,8), body:list, buttons:[{label:"关闭",onClick:()=>{}}]});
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
    head.appendChild(Canvas.h("button",{class:"cv-tb-btn",onclick:()=>{ qcDrawerOpen=!qcDrawerOpen; drawer.classList.toggle("collapsed",!qcDrawerOpen); drawerToggle.textContent=qcDrawerOpen?"◀":"▶"; }}, qcDrawerOpen?"◀":"▶"));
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
        var sMeta = Canvas.STRATEGIES[d.strategy||"replace"] || {summary:"",needs_image:false};
        box.appendChild(Canvas.h("div",{class:"cv-hint"}, sMeta.summary + (sMeta.needs_image?"（需要产品图）":"（不需要产品图）")));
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


/* ====== canvas.main.js ====== */
/* 画布引导：挂载到 #canvasRoot，连接 store/render，构建视图与面板，按项目恢复 */
"use strict";
var Canvas = window.Canvas = window.Canvas || {};

Canvas.main = {
  async mount(rootEl){
    Canvas.dom.root = rootEl;
    Canvas.store.setRender(()=>Canvas.view.render());
    Canvas.view.build();
    Canvas.panel.build();
    await Canvas.store.init();
    // 等待策略加载完成后才允许第一次拖线/渲染策略相关面板，消除首次拖线空菜单竞态
    try { await Canvas.loadStrategies(); } catch(e){ /* 接口失败安全提示 */ }
    Canvas.store.refreshProjectList().then(list=>{ Canvas.panel.rebuildProjectSelect&&Canvas.panel.rebuildProjectSelect(); });
    Canvas.store.fitView();
    // 加载上游生成能力状态并定期轮询（自动恢复）
    if(Canvas.actions&&Canvas.actions.loadCapabilities){ Canvas.actions.loadCapabilities(); setInterval(function(){ Canvas.actions.loadCapabilities(); }, 30000); }
    // 服务重启后恢复工作台渲染任务（只查询轮询，不重新 POST render）
    if(Canvas.actions&&Canvas.actions.resumeWorkbenchJobs){ Canvas.actions.resumeWorkbenchJobs(); }
    // 服务重启后恢复镜头任务（只查询轮询，不重新 POST executeShot）
    if(Canvas.actions&&Canvas.actions.resumeShotJobs){ Canvas.actions.resumeShotJobs(); }
    // 服务重启后恢复工作台分镜生成任务（只查询轮询，不重新 POST executeShot）
    if(Canvas.actions&&Canvas.actions.resumeWorkbenchShotJobs){ Canvas.actions.resumeWorkbenchShotJobs(); }
    // 离开页面前保存
    window.addEventListener("beforeunload",()=>{ Canvas.store.saveNow(); });
  },
};

window.addEventListener("DOMContentLoaded",()=>{
  const root=document.getElementById("canvasRoot");
  if(root){ Canvas.main.mount(root).catch(e=>{ console.error("画布初始化失败",e); root.innerHTML='<div style="padding:24px;color:#fff">画布初始化失败：'+(e&&e.message||e)+'</div>'; }); }
});

})();
