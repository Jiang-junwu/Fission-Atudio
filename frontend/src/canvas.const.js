/* 画布常量：节点类型、端口规格、连线有效性规则、策略元数据 */
"use strict";
const Canvas = window.Canvas = window.Canvas || {};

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
