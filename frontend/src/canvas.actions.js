/* 画布节点动作：调用现有后端接口（拆解/计划/确认/干跑），未上传本地文件时如实提示，不伪装生成 */
"use strict";
const Canvas = window.Canvas = window.Canvas || {};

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
