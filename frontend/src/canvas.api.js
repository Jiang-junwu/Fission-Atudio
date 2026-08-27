/* 画布 API 客户端：复用现有后端接口 + 新增画布持久化/资产接口 */
"use strict";
const Canvas = window.Canvas = window.Canvas || {};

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
