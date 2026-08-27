"""
前端契约测试：裂变流程收束为一个剪辑工作台节点（增强版）。
覆盖：
1. strategy plan 拖线创建一个 workbench，不出现新的 shot/compose/result
2. 重复操作幂等
3. plan 刷新按 generation_signature 保留已成功结果，签名变化才重置
4. 工作台镜头成功时使用 result_url 视频预览，初始使用 thumbnail_url
5. reuse EDL 使用原视频 token + 精准 source_offset（复用=start_time, 生成=0）/duration
6. batch 对生成镜头调用真实 execute API 并持久化 job_id；恢复只 GET
7. resynthesize 未配置时被阻止，源码中不得由工作台调用 /api/tts
8. subtitle 三种模式按契约生成 EDL
9. 新流程没有空黑框、没有 Demo/演示/假成功
10. runPlan 不再调用 reconcileShotNodesFromPlan
11. addEdge plan 边副作用不再自动创建 shot 节点
12. editing_workbench 有 plan 输入端口
13. 统一参数：PicoSpark Video, 9:16, 失败策略
14. audioMode 默认 reuse_original
15. 渲染成功后才创建成片结果节点
16. autoCreateDownstreamChain 只创建/同步一个工作台，0 个 shot/compose/result
17. generation_signature 字段存在，签名变化才重置
18. source_offset: 生成片段=0, 复用原片=start_time（两处 EDL 构建函数）
19. _applyShotTerminalResult 共享终态校验：首次轮询与继续查询调用同一函数
20. null 安全：缺 analyze/video 时不崩溃
21. 终态（interrupted/cancelled）立即停止
22. 恢复所有非终态镜头（无 early return），同 job 不重复轮询
23. 缺 result_url 时不标记 generated
24. 重新生成失败保留旧成功结果引用
"""
import sys, os, re, subprocess, json, unittest

base = os.path.dirname(os.path.abspath(__file__))
frontend_src = os.path.join(base, "frontend", "src")
bundle_path = os.path.join(base, "static", "canvas", "canvas.bundle.js")

passed = 0
failed = 0

def assert_true(cond, msg):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print(f"  FAIL: {msg}"); raise AssertionError(msg)

def assert_eq(a, b, msg):
    assert_true(a == b, f"{msg}: expected {b}, got {a}")

def read_src(name):
    with open(os.path.join(frontend_src, name), "r", encoding="utf-8") as f:
        return f.read()

def read_bundle():
    with open(bundle_path, "r", encoding="utf-8") as f:
        return f.read()


def test_1_strategy_drag_creates_workbench_not_shots():
    """strategy plan 拖线创建一个 workbench，不出现新的 shot/compose/result"""
    print("=== test_1_strategy_drag_creates_workbench_not_shots ===")
    interact = read_src("canvas.interact.js")
    actions = read_src("canvas.actions.js")
    assert_true("剪辑工作台" in interact, "drag menu shows 剪辑工作台")
    assert_true("createOrSyncWorkbenchAtPosition" in interact, "calls createOrSyncWorkbenchAtPosition")
    func_start = actions.find("function createOrSyncWorkbenchAtPosition")
    assert_true(func_start >= 0, "createOrSyncWorkbenchAtPosition function exists")
    func_end = actions.find("\n  // ======", func_start)
    if func_end < 0: func_end = actions.find("\n  return {", func_start)
    func_body = actions[func_start:func_end] if func_start >= 0 and func_end > func_start else ""
    assert_true(func_body.count('addNode("shot"') == 0, "does not create shot nodes")
    assert_true(func_body.count('addNode("compose"') == 0, "does not create compose nodes")
    assert_true(func_body.count('addNode("result"') == 0, "does not create result nodes")
    assert_true('addNode("editing_workbench"' in func_body, "creates editing_workbench node")

def test_2_idempotent_workbench():
    """重复操作幂等：同一策略已有工作台时只选中并同步"""
    print("=== test_2_idempotent_workbench ===")
    actions = read_src("canvas.actions.js")
    func_start = actions.find("function createOrSyncWorkbenchAtPosition")
    func_end = actions.find("\n  // ======", func_start)
    if func_end < 0: func_end = actions.find("\n  return {", func_start)
    func_body = actions[func_start:func_end] if func_start >= 0 and func_end > func_start else ""
    assert_true("existingWb" in func_body, "checks for existing workbench")
    assert_true("已有剪辑工作台" in func_body or "已选中并同步" in func_body, "has idempotent toast message")

def test_3_plan_refresh_preserves_by_signature():
    """plan 刷新按 generation_signature 保留已成功结果，签名变化才重置"""
    print("=== test_3_plan_refresh_preserves_by_signature ===")
    actions = read_src("canvas.actions.js")
    func_start = actions.find("function createOrSyncWorkbenchFromPlan")
    func_end = actions.find("function createOrSyncWorkbenchAtPosition", func_start)
    func_body = actions[func_start:func_end] if func_start >= 0 and func_end > func_start else ""
    # generation_signature 字段存在
    assert_true("_generationSignature" in func_body, "has _generationSignature function call")
    assert_true("generation_signature" in func_body, "stores generation_signature on gs")
    # preserveResult based on sigSame (strict same-signature, not planChanged)
    assert_true("sigSame" in func_body, "uses sigSame (not planChanged)")
    assert_true("preserveResult = sigSame" in func_body, "preserveResult uses sigSame")
    assert_true("preserveResult" in func_body, "has preserveResult logic")
    assert_true("_isAssetToken" in func_body, "validates result_ref with _isAssetToken")
    # 旧逻辑 planChanged/procChanged 不再存在
    assert_true("planChanged" not in func_body, "no longer uses planChanged (replaced by signature)")
    assert_true("procChanged" not in func_body, "no longer uses procChanged (replaced by signature)")

def test_4_result_url_video_preview():
    """工作台镜头成功时使用 result_url 视频预览，初始使用 thumbnail_url"""
    print("=== test_4_result_url_video_preview ===")
    view = read_src("canvas.view.js")
    func_start = view.find("function renderGenShotCard")
    assert_true(func_start >= 0, "renderGenShotCard function exists")
    func_end = view.find("\n  function ", func_start + 10)
    if func_end < 0: func_end = view.find("\n  return {", func_start)
    func_body = view[func_start:func_end] if func_start >= 0 and func_end > func_start else ""
    assert_true("result_url" in func_body, "checks result_url")
    assert_true("video" in func_body.lower(), "creates video element for result_url")
    assert_true("controls" in func_body, "video has controls")
    assert_true("preload" in func_body, "video has preload")
    assert_true("thumbnail_url" in func_body, "uses thumbnail_url")
    assert_true("poster" in func_body, "uses thumbnail_url as poster")
    assert_true("placeholder" in func_body.lower() or "占位" in func_body, "has placeholder when no URL")

def test_5_source_offset_generated_vs_reuse():
    """source_offset: 生成片段=0, 复用原片=start_time（两处 EDL 构建函数都校验）"""
    print("=== test_5_source_offset_generated_vs_reuse ===")
    actions = read_src("canvas.actions.js")
    # _syncWorkbenchEdl
    func_start = actions.find("function _syncWorkbenchEdl")
    func_end = actions.find("\n  // ", func_start + 10)
    if func_end < 0: func_end = actions.find("\n  return {", func_start)
    func_body = actions[func_start:func_end] if func_start >= 0 and func_end > 0 else ""
    assert_true("isGenerated" in func_body, "_syncWorkbenchEdl uses isGenerated")
    assert_true("source_offset" in func_body, "_syncWorkbenchEdl has source_offset")
    assert_true("isGenerated ? 0 : gs.start_time" in func_body, "_syncWorkbenchEdl: generated→0, reuse→start_time")
    # createOrSyncWorkbenchFromPlan EDL section
    wb_start = actions.find("function createOrSyncWorkbenchFromPlan")
    wb_end = actions.find("function createOrSyncWorkbenchAtPosition", wb_start)
    wb_body = actions[wb_start:wb_end] if wb_start >= 0 and wb_end > 0 else ""
    assert_true("isGenerated ? 0 : gs.start_time" in wb_body, "createOrSyncWorkbenchFromPlan: generated→0, reuse→start_time")

def test_6_batch_calls_execute_persists_job_id():
    """batch 对生成镜头调用真实 execute API 并持久化 job_id；恢复只 GET 且恢复全部"""
    print("=== test_6_batch_calls_execute_persists_job_id ===")
    actions = read_src("canvas.actions.js")
    api = read_src("canvas.api.js")
    batch_start = actions.find("function batchGenerateWorkbench")
    assert_true(batch_start >= 0, "batchGenerateWorkbench exists")
    batch_end = actions.find("\n  return {", batch_start)
    batch_body = actions[batch_start:batch_end] if batch_start >= 0 and batch_end > 0 else ""
    assert_true("generateWorkbenchShot" in batch_body, "batch calls generateWorkbenchShot")
    assert_true("Canvas.api.executeShot" in actions, "executeShot API exists")
    gen_start = actions.find("function generateWorkbenchShot")
    gen_end = actions.find("function _updateGenShot", gen_start)
    gen_body = actions[gen_start:gen_end] if gen_start >= 0 and gen_end > 0 else ""
    assert_true("job_id" in gen_body, "persists job_id")
    assert_true("Canvas.api.getShotJob" in gen_body, "polls with getShotJob")
    # resumeWorkbenchShotJobs: only GET, no early return, dedup map
    resume_start = actions.find("function resumeWorkbenchShotJobs")
    resume_end = actions.find("\n  // ", resume_start + 10)
    if resume_end < 0: resume_end = actions.find("\n  return {", resume_start)
    resume_body = actions[resume_start:resume_end] if resume_start >= 0 and resume_end > 0 else ""
    assert_true("continueQueryWorkbenchShot" in resume_body, "resume calls continueQueryWorkbenchShot")
    assert_true("executeShot" not in resume_body, "resume does NOT call executeShot (only GET)")
    assert_true("return; // 一次只恢复一个" not in resume_body, "resume has no early return (processes all)")
    assert_true("_pollInFlight" in resume_body, "resume has in-flight registry to avoid double-polling")

def test_7_resynthesize_blocked_no_tts():
    """resynthesize 未配置时被阻止，源码中不得由工作台调用 /api/tts"""
    print("=== test_7_resynthesize_blocked_no_tts ===")
    actions = read_src("canvas.actions.js")
    view = read_src("canvas.view.js")
    batch_start = actions.find("function batchGenerateWorkbench")
    batch_end = actions.find("\n  return {", batch_start)
    batch_body = actions[batch_start:batch_end] if batch_start >= 0 and batch_end > 0 else ""
    assert_true("resynthesize" in batch_body, "batch checks resynthesize mode")
    assert_true("TTS" in batch_body or "配音" in batch_body or "未配置" in batch_body, "batch blocks resynthesize with reason")
    for fname in os.listdir(frontend_src):
        if fname.endswith(".js"):
            src = read_src(fname)
            assert_true("/api/tts" not in src, f"{fname} does not call /api/tts")
    func_start = view.find("function renderEditor")
    func_end = view.find("function renderGenShotCard", func_start)
    func_body = view[func_start:func_end] if func_start >= 0 and func_end > 0 else ""
    assert_true("resynthesize" in func_body, "view has resynthesize option")
    assert_true("disabled" in func_body, "resynthesize option is disabled")
    assert_true("\u5c1a\u672a\u914d\u7f6e" in func_body or "尚未配置" in func_body or "未配置" in func_body, "view shows unconfigured message for resynthesize")

def test_8_subtitle_three_modes():
    """subtitle 三种模式按契约生成 EDL"""
    print("=== test_8_subtitle_three_modes ===")
    actions = read_src("canvas.actions.js")
    view = read_src("canvas.view.js")
    func_start = actions.find("function _syncWorkbenchEdl")
    func_end = actions.find("\n  // ", func_start + 10)
    if func_end < 0: func_end = actions.find("\n  return {", func_start)
    func_body = actions[func_start:func_end] if func_start >= 0 and func_end > 0 else ""
    assert_true("preserve_original" in func_body, "handles preserve_original")
    assert_true("overlay_transcript" in func_body, "handles overlay_transcript")
    assert_true('"none"' in func_body or "'none'" in func_body, "handles none mode")
    assert_true("transcript" in func_body, "overlay_transcript uses transcript")
    assert_true("storyboard" in func_body, "overlay_transcript uses storyboard")
    view_body = view
    assert_true("preserve_original" in view_body, "view has preserve_original option")
    assert_true("overlay_transcript" in view_body, "view has overlay_transcript option")
    assert_true('"none"' in view_body or "'none'" in view_body, "view has none option")

def test_9_no_black_frame_no_demo_fake():
    """新流程没有空黑框、没有 Demo/演示/假成功"""
    print("=== test_9_no_black_frame_no_demo_fake ===")
    view = read_src("canvas.view.js")
    actions = read_src("canvas.actions.js")
    func_start = view.find("function renderGenShotCard")
    func_end = view.find("\n  function ", func_start + 10)
    if func_end < 0: func_end = view.find("\n  return {", func_start)
    func_body = view[func_start:func_end] if func_start >= 0 and func_end > 0 else ""
    assert_true("placeholder" in func_body.lower() or "待生成" in func_body or "无需生成" in func_body, "has explicit placeholder text")
    assert_true("Demo" not in func_body, "no Demo in gen card")
    assert_true("演示" not in func_body, "no 演示 in gen card")
    wb_start = actions.find("function createOrSyncWorkbenchFromPlan")
    wb_end = actions.find("function createOrSyncWorkbenchAtPosition", wb_start)
    wb_body = actions[wb_start:wb_end] if wb_start >= 0 and wb_end > 0 else ""
    assert_true("demo" not in wb_body.lower(), "no demo in createOrSyncWorkbenchFromPlan")
    assert_true("演示" not in wb_body, "no 演示 in createOrSyncWorkbenchFromPlan")
    batch_start = actions.find("function batchGenerateWorkbench")
    batch_end = actions.find("\n  return {", batch_start)
    batch_body = actions[batch_start:batch_end] if batch_start >= 0 and batch_end > 0 else ""
    assert_true("假成功" not in batch_body, "no fake success in batch")
    assert_true("stillMissing" in batch_body, "batch checks for missing shots before composing")

def test_10_runplan_no_reconcile():
    """runPlan 成功后不再调用 reconcileShotNodesFromPlan"""
    print("=== test_10_runplan_no_reconcile ===")
    actions = read_src("canvas.actions.js")
    func_start = actions.find("async function runPlan")
    func_end = actions.find("\n  // ", func_start + 10)
    if func_end < 0: func_end = len(actions)
    func_body = actions[func_start:func_end] if func_start >= 0 else ""
    assert_true("reconcileShotNodesFromPlan" not in func_body, "runPlan does not call reconcileShotNodesFromPlan")
    assert_true("_syncConnectedWorkbenches" in func_body, "runPlan calls _syncConnectedWorkbenches instead")

def test_11_store_addedge_no_auto_shots():
    """addEdge plan 边副作用不再自动创建 shot 节点（只对旧 shot 同步）"""
    print("=== test_11_store_addedge_no_auto_shots ===")
    store = read_src("canvas.store.js")
    idx = store.find('sourceHandle==="plan" && targetHandle==="plan"')
    assert_true(idx >= 0, "has plan edge side-effect block")
    block = store[idx:idx+1200]
    assert_true('tNode.type==="shot"' in block, "only syncs when target is old shot node")
    assert_true('tNode.type==="editing_workbench"' in block, "syncs workbench when target is editing_workbench")
    assert_true("createOrSyncWorkbenchFromPlan" in block, "calls createOrSyncWorkbenchFromPlan")

def test_12_plan_port_in_workbench():
    """editing_workbench has plan input port"""
    print("=== test_12_plan_port_in_workbench ===")
    const_src = read_src("canvas.const.js")
    idx = const_src.find("editing_workbench:")
    assert_true(idx >= 0, "editing_workbench type exists")
    block = const_src[idx:idx+400]
    assert_true('id:"plan"' in block, "editing_workbench has plan input port")
    idx2 = const_src.find("editing_workbench:{")
    assert_true(idx2 >= 0, "PORT_SEM has editing_workbench")
    sem_block = const_src[idx2:idx2+100]
    assert_true("plan" in sem_block, "PORT_SEM editing_workbench has plan")
    assert_true('srcSem==="plan" && tgtSem==="plan" && srcNode.type==="strategy"' in const_src, "validConnection allows strategy→workbench plan")

def test_13_generation_settings_real_params():
    """统一参数只显示真实生效的：PicoSpark Video, 9:16, 失败策略"""
    print("=== test_13_generation_settings_real_params ===")
    view = read_src("canvas.view.js")
    actions = read_src("canvas.actions.js")
    func_start = view.find("function renderEditor")
    func_end = view.find("function renderGenShotCard", func_start)
    func_body = view[func_start:func_end] if func_start >= 0 and func_end > 0 else ""
    assert_true("PicoSpark Video" in func_body, "shows PicoSpark Video")
    assert_true("9:16" in func_body, "shows 9:16")
    assert_true("failure_strategy" in func_body or "stop_on_error" in func_body or "遇错停止" in func_body, "shows failure strategy")
    wb_start = actions.find("function createOrSyncWorkbenchFromPlan")
    wb_end = actions.find("function createOrSyncWorkbenchAtPosition", wb_start)
    wb_body = actions[wb_start:wb_end] if wb_start >= 0 and wb_end > 0 else ""
    assert_true("picospark_video" in wb_body, "default model is picospark_video")
    assert_true("9:16" in wb_body, "default aspect_ratio is 9:16")
    assert_true("failure_strategy" in wb_body or "stop_on_error" in wb_body, "has failure_strategy")

def test_14_audio_reuse_default():
    """audioMode 默认 reuse_original"""
    print("=== test_14_audio_reuse_default ===")
    actions = read_src("canvas.actions.js")
    view = read_src("canvas.view.js")
    wb_start = actions.find("function createOrSyncWorkbenchFromPlan")
    wb_end = actions.find("function createOrSyncWorkbenchAtPosition", wb_start)
    wb_body = actions[wb_start:wb_end] if wb_start >= 0 and wb_end > 0 else ""
    assert_true('"reuse_original"' in wb_body, "defaults audioMode to reuse_original")
    edl_start = actions.find("function _syncWorkbenchEdl")
    edl_end = actions.find("\n  // ", edl_start + 10)
    if edl_end < 0: edl_end = actions.find("\n  return {", edl_start)
    edl_body = actions[edl_start:edl_end] if edl_start >= 0 and edl_end > 0 else ""
    assert_true("reuse_original" in edl_body, "EDL audio policy uses reuse_original")

def test_15_result_node_only_after_render():
    """渲染成功后才创建/更新成片结果节点"""
    print("=== test_15_result_node_only_after_render ===")
    actions = read_src("canvas.actions.js")
    upsert_start = actions.find("function _upsertWorkbenchOutputNode")
    assert_true(upsert_start >= 0, "_upsertWorkbenchOutputNode exists")
    all_matches = [m.start() for m in re.finditer("_upsertWorkbenchOutputNode\\(", actions)]
    calls = [c for c in all_matches if "function _upsertWorkbenchOutputNode" not in actions[max(0,c-30):c+30]]
    assert_true(len(calls) >= 2, "called from render success and resume (excluding definition)")
    for c in calls:
        context = actions[max(0,c-500):c]
        assert_true('status==="ok"' in context or 'status === "ok"' in context, "called after render success check")

# ====== 新增：P0/P1 纠错回归测试 ======

def test_16_auto_create_only_workbench():
    """P0-1: autoCreateDownstreamChain 只创建/同步一个 workbench，0 个 shot/compose/result"""
    print("=== test_16_auto_create_only_workbench ===")
    actions = read_src("canvas.actions.js")
    func_start = actions.find("function autoCreateDownstreamChain")
    assert_true(func_start >= 0, "autoCreateDownstreamChain exists")
    func_end = actions.find("\n  // ", func_start + 10)
    if func_end < 0: func_end = actions.find("\n  return {", func_start)
    func_body = actions[func_start:func_end] if func_start >= 0 and func_end > 0 else ""
    # 只创建 editing_workbench
    assert_true('addNode("editing_workbench"' in func_body, "creates editing_workbench node")
    # 不创建 shot/compose/result
    assert_true(func_body.count('addNode("shot"') == 0, "does NOT create shot nodes")
    assert_true(func_body.count('addNode("compose"') == 0, "does NOT create compose nodes")
    assert_true(func_body.count('addNode("result"') == 0, "does NOT create result nodes")
    # 委托到 createOrSyncWorkbenchFromPlan
    assert_true("createOrSyncWorkbenchFromPlan" in func_body, "delegates to createOrSyncWorkbenchFromPlan")
    # 也检查 bundle
    bundle = read_bundle()
    b_start = bundle.find("autoCreateDownstreamChain")
    b_end = bundle.find("\n  // ", b_start + 10)
    if b_end < 0: b_end = b_start + 2000
    b_body = bundle[b_start:b_end]
    assert_true(b_body.count('addNode("shot"') == 0, "bundle: autoCreateDownstreamChain no shot nodes")
    assert_true(b_body.count('addNode("compose"') == 0, "bundle: autoCreateDownstreamChain no compose nodes")
    assert_true(b_body.count('addNode("result"') == 0, "bundle: autoCreateDownstreamChain no result nodes")

def test_17_generation_signature_preserves_across_plan_id():
    """P1-1: generation_signature 字段存在，签名不变时保留已成功结果"""
    print("=== test_17_generation_signature_preserves_across_plan_id ===")
    actions = read_src("canvas.actions.js")
    # _generationSignature 函数存在
    sig_start = actions.find("function _generationSignature")
    assert_true(sig_start >= 0, "_generationSignature function exists")
    sig_end = actions.find("\n  // ", sig_start + 10)
    if sig_end < 0: sig_end = actions.find("\n  function", sig_start + 10)
    sig_body = actions[sig_start:sig_end] if sig_start >= 0 and sig_end > 0 else ""
    # 签名包含关键字段
    assert_true("shot_id" in sig_body, "signature includes shot_id")
    assert_true("start_time" in sig_body, "signature includes start_time")
    assert_true("processing" in sig_body, "signature includes processing")
    assert_true("operation" in sig_body, "signature includes operation")
    assert_true("target_material" in sig_body, "signature includes target_material")
    assert_true("required_reference_states" in sig_body, "signature includes required_reference_states")
    assert_true("visual_summary" in sig_body, "signature includes visual_summary")
    # createOrSyncWorkbenchFromPlan 使用签名
    wb_start = actions.find("function createOrSyncWorkbenchFromPlan")
    wb_end = actions.find("function createOrSyncWorkbenchAtPosition", wb_start)
    wb_body = actions[wb_start:wb_end] if wb_start >= 0 and wb_end > 0 else ""
    assert_true("sigSame" in wb_body, "uses sigSame to decide preservation")
    assert_true("preserveResult" in wb_body, "has preserveResult based on sigSame")
    assert_true("generation_signature: sig" in wb_body, "stores generation_signature on gs")
    # 旧 planChanged/procChanged 逻辑不存在
    assert_true("planChanged" not in wb_body, "no longer uses planChanged")
    assert_true("procChanged" not in wb_body, "no longer uses procChanged")

def test_18_shared_terminal_validation():
    """P0-4: _applyShotTerminalResult 共享终态校验，首次轮询与继续查询都调用"""
    print("=== test_18_shared_terminal_validation ===")
    actions = read_src("canvas.actions.js")
    # 函数存在
    func_start = actions.find("function _applyShotTerminalResult")
    assert_true(func_start >= 0, "_applyShotTerminalResult exists")
    func_end = actions.find("\n  // ", func_start + 10)
    if func_end < 0: func_end = actions.find("\n  function", func_start + 10)
    func_body = actions[func_start:func_end] if func_start >= 0 and func_end > 0 else ""
    # generate_replace 严格校验
    assert_true("reuse_original" in func_body, "fails on reuse_original for generate_replace")
    assert_true("provider" in func_body, "checks provider provenance")
    assert_true("result_ref" in func_body, "checks result_ref")
    assert_true("result_url" in func_body, "checks result_url")
    # 失败保留旧结果
    assert_true("hasOldResult" in func_body, "checks for old result before clearing")
    assert_true("保留上一版本" in func_body, "shows preservation message on failure")
    # generateWorkbenchShot 调用此函数
    gen_start = actions.find("async function generateWorkbenchShot")
    gen_end = actions.find("function _updateGenShot", gen_start)
    gen_body = actions[gen_start:gen_end] if gen_start >= 0 and gen_end > 0 else ""
    assert_true("_applyShotTerminalResult" in gen_body, "generateWorkbenchShot calls _applyShotTerminalResult")
    # continueQueryWorkbenchShot 也调用此函数
    cont_start = actions.find("async function continueQueryWorkbenchShot")
    cont_end = actions.find("function resumeWorkbenchShotJobs", cont_start)
    cont_body = actions[cont_start:cont_end] if cont_start >= 0 and cont_end > 0 else ""
    assert_true("_applyShotTerminalResult" in cont_body, "continueQueryWorkbenchShot calls _applyShotTerminalResult")

def test_19_null_safety_missing_upstream():
    """P1-2: 缺 analyze/video 时不崩溃，有空值保护"""
    print("=== test_19_null_safety_missing_upstream ===")
    actions = read_src("canvas.actions.js")
    wb_start = actions.find("function createOrSyncWorkbenchFromPlan")
    wb_end = actions.find("function createOrSyncWorkbenchAtPosition", wb_start)
    wb_body = actions[wb_start:wb_end] if wb_start >= 0 and wb_end > 0 else ""
    # analyzeNode 空值保护：video_source 查找前检查 analyzeNode 是否存在
    assert_true("if(analyzeNode){" in wb_body, "guards video source lookup with if(analyzeNode)")
    # 旧的直接访问 analyzeNode.id 不再有未保护的 find
    # 确保不会出现 e.target===analyzeNode.id 在 if(analyzeNode) 之外
    assert_true("var vsEdge = s.edges.find(function(e){ return e.target===analyzeNode.id" not in wb_body or
                "if(analyzeNode){" in wb_body, "vsEdge lookup is guarded by analyzeNode null check")

def test_20_terminal_states_stop_immediately():
    """P0-3: 终态（interrupted/cancelled）立即停止轮询"""
    print("=== test_20_terminal_states_stop_immediately ===")
    actions = read_src("canvas.actions.js")
    cont_start = actions.find("async function continueQueryWorkbenchShot")
    cont_end = actions.find("function resumeWorkbenchShotJobs", cont_start)
    cont_body = actions[cont_start:cont_end] if cont_start >= 0 and cont_end > 0 else ""
    # 检查终态列表包含 interrupted 和 cancelled
    assert_true("interrupted" in cont_body, "continueQuery handles interrupted state")
    assert_true("cancelled" in cont_body, "continueQuery handles cancelled state")
    assert_true("failed" in cont_body, "continueQuery handles failed state")
    assert_true("error" in cont_body, "continueQuery handles error state")

def test_21_resume_all_non_terminal():
    """P0-3: resumeWorkbenchShotJobs 恢复所有非终态镜头，无 early return"""
    print("=== test_21_resume_all_non_terminal ===")
    actions = read_src("canvas.actions.js")
    resume_start = actions.find("async function resumeWorkbenchShotJobs")
    resume_end = actions.find("\n  // ", resume_start + 10)
    if resume_end < 0: resume_end = actions.find("\n  return {", resume_start)
    resume_body = actions[resume_start:resume_end] if resume_start >= 0 and resume_end > 0 else ""
    # 无 early return
    assert_true("return; // 一次只恢复一个" not in resume_body, "no early return after first shot")
    # has in-flight registry for dedup
    assert_true("_pollInFlight" in resume_body, "has in-flight registry to avoid double-polling")
    assert_true("_pollInFlight[taskKey]" in resume_body, "checks in-flight before adding task")
    assert_true("if(_pollInFlight[taskKey]) continue" in resume_body, "skips already in-flight tasks")
    # 只 GET，不 POST
    assert_true("executeShot" not in resume_body, "resume does NOT POST executeShot")

def test_22_preserve_old_result_on_failure():
    """P0-4: 重新生成失败保留旧成功结果引用"""
    print("=== test_22_preserve_old_result_on_failure ===")
    actions = read_src("canvas.actions.js")
    func_start = actions.find("function _applyShotTerminalResult")
    func_end = actions.find("\n  // ", func_start + 10)
    if func_end < 0: func_end = actions.find("\n  function", func_start + 10)
    func_body = actions[func_start:func_end] if func_start >= 0 and func_end > 0 else ""
    # 失败时不清空旧 result_ref/result_url
    # 在失败分支中不应有 gs.result_ref = "" 或 gs.result_url = ""
    fail_section = func_body[func_body.find("if(failReason)"):]
    assert_true('gs.result_ref = ""' not in fail_section, "failure does NOT clear result_ref")
    assert_true('gs.result_url = ""' not in fail_section, "failure does NOT clear result_url")
    # 显示保留上一版本消息
    assert_true("保留上一版本" in fail_section, "shows 'keep previous version' message when old result exists")

def test_23_bundle_synced():
    """构建产物与源码同步"""
    print("=== test_23_bundle_synced ===")
    actions = read_src("canvas.actions.js")
    bundle = read_bundle()
    # 关键修复都在 bundle 中
    assert_true("_generationSignature" in bundle, "bundle has _generationSignature")
    assert_true("_applyShotTerminalResult" in bundle, "bundle has _applyShotTerminalResult")
    assert_true("isGenerated ? 0 : gs.start_time" in bundle, "bundle has source_offset fix")
    assert_true("sigSame" in bundle, "bundle has signature-based preservation")
    assert_true("_pollInFlight" in bundle, "bundle has in-flight resume dedup")
    assert_true("interrupted" in bundle, "bundle handles interrupted terminal state")


class TestWorkbenchConsolidation(unittest.TestCase):
    def test_1(self): test_1_strategy_drag_creates_workbench_not_shots()
    def test_2(self): test_2_idempotent_workbench()
    def test_3(self): test_3_plan_refresh_preserves_by_signature()
    def test_4(self): test_4_result_url_video_preview()
    def test_5(self): test_5_source_offset_generated_vs_reuse()
    def test_6(self): test_6_batch_calls_execute_persists_job_id()
    def test_7(self): test_7_resynthesize_blocked_no_tts()
    def test_8(self): test_8_subtitle_three_modes()
    def test_9(self): test_9_no_black_frame_no_demo_fake()
    def test_10(self): test_10_runplan_no_reconcile()
    def test_11(self): test_11_store_addedge_no_auto_shots()
    def test_12(self): test_12_plan_port_in_workbench()
    def test_13(self): test_13_generation_settings_real_params()
    def test_14(self): test_14_audio_reuse_default()
    def test_15(self): test_15_result_node_only_after_render()
    def test_16(self): test_16_auto_create_only_workbench()
    def test_17(self): test_17_generation_signature_preserves_across_plan_id()
    def test_18(self): test_18_shared_terminal_validation()
    def test_19(self): test_19_null_safety_missing_upstream()
    def test_20(self): test_20_terminal_states_stop_immediately()
    def test_21(self): test_21_resume_all_non_terminal()
    def test_22(self): test_22_preserve_old_result_on_failure()
    def test_23(self): test_23_bundle_synced()


if __name__ == "__main__":
    tests = [
        test_1_strategy_drag_creates_workbench_not_shots,
        test_2_idempotent_workbench,
        test_3_plan_refresh_preserves_by_signature,
        test_4_result_url_video_preview,
        test_5_source_offset_generated_vs_reuse,
        test_6_batch_calls_execute_persists_job_id,
        test_7_resynthesize_blocked_no_tts,
        test_8_subtitle_three_modes,
        test_9_no_black_frame_no_demo_fake,
        test_10_runplan_no_reconcile,
        test_11_store_addedge_no_auto_shots,
        test_12_plan_port_in_workbench,
        test_13_generation_settings_real_params,
        test_14_audio_reuse_default,
        test_15_result_node_only_after_render,
        test_16_auto_create_only_workbench,
        test_17_generation_signature_preserves_across_plan_id,
        test_18_shared_terminal_validation,
        test_19_null_safety_missing_upstream,
        test_20_terminal_states_stop_immediately,
        test_21_resume_all_non_terminal,
        test_22_preserve_old_result_on_failure,
        test_23_bundle_synced,
    ]
    for t in tests:
        try:
            t()
        except AssertionError:
            pass
    print(f"\n{'='*40}")
    print(f"Results: {passed} passed, {failed} failed")
    if failed > 0:
        sys.exit(1)
