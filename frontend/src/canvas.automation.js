/* 画布自动化执行器：拓扑排序 + 状态机 + 失败停止下游 + 重试/继续。
 * 橙色 automation 边定义执行依赖；与紫色数据边完全分离。
 * 复用现有 actions（runAnalyze/runPlan/applyConfirm/runTaskAuto），不重复业务逻辑。
 * 不支持的节点类型明确返回 unsupported/failed，不伪成功。
 */
"use strict";
const Canvas = window.Canvas = window.Canvas || {};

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
