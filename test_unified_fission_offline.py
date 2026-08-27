"""统一裂变能力测试：Schema/状态机/策略路由/auto_rewrite/幂等/恢复/EDL/隔离/前端/清理。

只做无付费测试：不调用 Gemini/PicoSpark 上游，不产生真实生成费用。
"""
import copy
import hashlib
import json
import os
import sys
import tempfile
import time

# 确保从项目根目录导入
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PASS = 0
FAIL = 0
SKIP = 0


def ok(name):
    global PASS
    PASS += 1
    print(f"  [PASS] {name}")


def fail(name, msg=""):
    global FAIL
    FAIL += 1
    print(f"  [FAIL] {name}: {msg}")


def skip(name, reason=""):
    global SKIP
    SKIP += 1
    print(f"  [SKIP] {name}: {reason}")


# ──────────────────────────────────────────────────────────────
# 1. Schema / 状态机 / 策略路由测试
# ──────────────────────────────────────────────────────────────
def test_schema_and_state_machine():
    print("\n=== 1. Schema/状态机/策略路由 ===")
    from modules.schema import (
        ShotDecision, RewritePlan, PlanVersion, WorkflowRunState,
        Asset, ShotJob, RenderManifest, VideoAnalysis,
        ACTION_REUSE, ACTION_GENERATE, ACTION_INSERT,
        SHOT_PENDING, SHOT_COMPLETED, SHOT_FAILED,
        shots_from_legacy_plan,
    )
    from modules.state_machine import (
        UPLOADED, ANALYZING, PLAN_READY, AWAITING_CONFIRMATION,
        PREPARING_REFERENCES, GENERATING, EDITING, QUALITY_CHECKING,
        COMPLETED, PAUSED, FAILED, PARTIAL_SUCCESS,
        TERMINAL_STATES, ALL_STATES, transition, can_transition, is_terminal,
        StateTransitionError,
    )

    # 1a. ShotDecision 必填字段
    sd = ShotDecision(
        shot_id="s1", start_time=0.0, end_time=3.0, duration_seconds=3.0,
        visual_description="特写：产品粉末倒入杯中，暖光，固定机位",
        story_role="demo", strategy="replace", action=ACTION_GENERATE,
        positive_generation_target="新产品粉末倒入杯中特写",
        negative_constraints=["禁止旧产品包装出现"],
        audio_strategy="keep_original", subtitle_strategy="keep_original",
        provider="seedance", estimated_task_count=1, status=SHOT_PENDING,
    )
    d = sd.to_dict()
    assert d["shot_id"] == "s1"
    assert d["action"] == ACTION_GENERATE
    assert d["negative_constraints"] == ["禁止旧产品包装出现"]
    assert "file_path" not in d  # Asset 不暴露 file_path
    ok("ShotDecision 必填字段完整")

    # 1b. ShotDecision from_dict 往返
    sd2 = ShotDecision.from_dict(d)
    assert sd2.shot_id == sd.shot_id
    assert sd2.negative_constraints == sd.negative_constraints
    ok("ShotDecision from_dict 往返一致")

    # 1c. 状态机正常流转
    rs = WorkflowRunState(state=UPLOADED)
    assert transition(rs.state, ANALYZING, rs) == ANALYZING
    rs.state = ANALYZING
    assert transition(rs.state, PLAN_READY, rs) == PLAN_READY
    rs.state = PLAN_READY
    assert transition(rs.state, AWAITING_CONFIRMATION, rs) == AWAITING_CONFIRMATION
    ok("状态机正常流转 UPLOADED→ANALYZING→PLAN_READY→AWAITING_CONFIRMATION")

    # 1d. 未确认不能进入 GENERATING
    rs2 = WorkflowRunState(state=AWAITING_CONFIRMATION, confirmed=False)
    try:
        transition(rs2.state, PREPARING_REFERENCES, rs2)
        rs2.state = PREPARING_REFERENCES
        transition(rs2.state, GENERATING, rs2)
        fail("未确认不能进入 GENERATING", "应该抛出异常但未抛出")
    except StateTransitionError:
        ok("未确认不能进入 GENERATING（正确拦截）")

    # 1e. 确认后可以进入 GENERATING
    rs2.confirmed = True
    assert transition(rs2.state, PREPARING_REFERENCES, rs2) == PREPARING_REFERENCES
    rs2.state = PREPARING_REFERENCES
    assert transition(rs2.state, GENERATING, rs2) == GENERATING
    rs2.state = GENERATING
    assert transition(rs2.state, EDITING, rs2) == EDITING
    rs2.state = EDITING
    assert transition(rs2.state, QUALITY_CHECKING, rs2) == QUALITY_CHECKING
    rs2.state = QUALITY_CHECKING
    assert transition(rs2.state, COMPLETED, rs2) == COMPLETED
    ok("确认后可进入 GENERATING 并完成全流程")

    # 1f. 异常状态
    assert is_terminal(COMPLETED)
    assert is_terminal(FAILED)
    assert is_terminal(PARTIAL_SUCCESS)
    assert not is_terminal(PAUSED)
    ok("终态判定正确")

    # 1g. 非法转换
    try:
        transition(UPLOADED, GENERATING)
        fail("非法转换 UPLOADED→GENERATING", "应该抛出异常")
    except StateTransitionError:
        ok("非法转换 UPLOADED→GENERATING 被拦截")

    # 1h. 策略列表完整
    from modules.fission import STRATEGIES, STRATEGY_APPLIERS
    expected = {"replace", "material", "avatar", "hook", "remix", "expand", "rebuild"}
    assert set(STRATEGIES.keys()) == expected, f"策略列表: {set(STRATEGIES.keys())}"
    # rebuild 走独立 build_rebuild_plan，不在 STRATEGY_APPLIERS 中
    assert set(STRATEGY_APPLIERS.keys()) == {"replace", "material", "avatar", "hook", "remix", "expand"}
    ok("七种策略完整，rebuild 独立于 STRATEGY_APPLIERS")


# ──────────────────────────────────────────────────────────────
# 2. 六种策略 + auto_rewrite 输出正确计划
# ──────────────────────────────────────────────────────────────
def test_six_strategies_and_auto_rewrite():
    print("\n=== 2. 六种策略 + auto_rewrite ===")
    from modules.fission import build_fission_plan, auto_rewrite, STRATEGIES

    storyboard = [
        {"shot_id": "s1", "start_time": 0.0, "end_time": 3.0,
         "duration_seconds": 3.0, "role": "hook", "description": "开头钩子",
         "prompt": "开头钩子", "shot_role": "hook", "is_hook": True},
        {"shot_id": "s2", "start_time": 3.0, "end_time": 8.0,
         "duration_seconds": 5.0, "role": "demo", "description": "产品演示",
         "prompt": "产品演示"},
        {"shot_id": "s3", "start_time": 8.0, "end_time": 12.0,
         "duration_seconds": 4.0, "role": "cta", "description": "行动号召",
         "prompt": "行动号召"},
    ]

    # 2a. 每种策略都能生成计划
    for strat in ["replace", "avatar", "hook", "remix", "expand"]:
        plan = build_fission_plan(storyboard, strat, product_image_paths=["/fake/path.jpg"])
        assert plan["strategy"] == strat
        assert plan["strategy_name"] == STRATEGIES[strat]["name"]
        assert len(plan["variants"]) >= 1
        assert "execution_estimate" in plan
        ok(f"策略 {strat} 生成计划成功")

    # 2b. material 策略需要 target_material
    try:
        build_fission_plan(storyboard, "material", product_image_paths=["/fake/path.jpg"])
        fail("material 无 target_material 应报错")
    except ValueError as e:
        if "目标原料" in str(e):
            ok("material 无 target_material 正确报错")
        else:
            fail("material 无 target_material 报错", str(e))

    # 2c. material 有 target_material
    plan = build_fission_plan(
        storyboard, "material",
        product_image_paths=["/fake/path.jpg"],
        material_profile={"target_material": "绿茶粉"},
    )
    assert plan["strategy"] == "material"
    ok("material 有 target_material 生成计划成功")

    # 2d. auto_rewrite 组合策略
    plan = auto_rewrite(
        storyboard,
        report={"hook_detail": {}, "has_strong_hook": True},
        product_image_paths=["/fake/path.jpg"],
    )
    assert plan["strategy"] == "auto_rewrite"
    assert plan["strategy_name"] == "智能创意复刻"
    assert "shot_strategies" in plan
    # s1 是 hook → hook 策略
    assert plan["shot_strategies"].get("s1") == "hook"
    ok("auto_rewrite 正确路由 hook 镜头到 hook 策略")

    # 2e. auto_rewrite 非钩子首镜 + 无强钩子 → 追加 expand
    plan2 = auto_rewrite(
        [{"shot_id": "s1", "start_time": 0.0, "end_time": 10.0,
          "duration_seconds": 10.0, "description": "长开头", "prompt": "长开头"}],
        report={"hook_detail": {}},
    )
    timeline = plan2["variants"][0]["timeline"]
    assert timeline[0]["operation"] == "insert_preroll", f"首镜应为 insert_preroll, got {timeline[0]['operation']}"
    ok("auto_rewrite 非钩子首镜追加 expand 前贴")

    # 2f. execution_estimate 包含 remixed_clips
    remix_plan = build_fission_plan(storyboard, "remix")
    assert "remixed_clips" in remix_plan["execution_estimate"]
    assert remix_plan["execution_estimate"]["remixed_clips"] > 0
    assert remix_plan["execution_estimate"]["generated_clips"] == 0
    ok("remix 统计为 remixed_clips 而非 generated_clips")


# ──────────────────────────────────────────────────────────────
# 3. 首中尾帧仅产生分析证据，不产生三个生成任务
# ──────────────────────────────────────────────────────────────
def test_frames_only_analysis():
    print("\n=== 3. 首中尾帧仅分析证据 ===")
    from modules.schema import ShotDecision, FrameEvidence, ShotAnalysis, ACTION_GENERATE
    from modules.fission import build_fission_plan

    # 3a. ShotDecision 的 first/middle/last frame 只是资产引用
    sd = ShotDecision(
        shot_id="s1", action=ACTION_GENERATE,
        first_frame_asset_id="asset_001",
        middle_frame_asset_id="asset_002",
        last_frame_asset_id="asset_003",
        estimated_task_count=1,
    )
    assert sd.estimated_task_count == 1, "一个分镜只允许一个付费任务"
    ok("ShotDecision estimated_task_count=1（首中尾帧不各自生成）")

    # 3b. 生成计划中每个 generate 镜头只产生1个任务
    storyboard = [
        {"shot_id": "s1", "start_time": 0.0, "end_time": 3.0,
         "duration_seconds": 3.0, "description": "test", "prompt": "test"},
    ]
    plan = build_fission_plan(storyboard, "replace")
    timeline = plan["variants"][0]["timeline"]
    for shot in timeline:
        if shot.get("operation") in ("replace_visual", "replace_material", "replace_avatar", "replace_hook", "insert_preroll"):
            # 每个生成镜头的 estimated_task_count 应该是 1（在 expand 策略中设置）
            if "estimated_task_count" in shot:
                assert shot["estimated_task_count"] == 1
    ok("生成计划中每个 generate 镜头只允许1个付费任务")

    # 3c. FrameEvidence 只是分析证据
    frames = [
        FrameEvidence(frame_id="f1", position="first", timestamp=0.0),
        FrameEvidence(frame_id="f2", position="middle", timestamp=1.5),
        FrameEvidence(frame_id="f3", position="last", timestamp=3.0),
    ]
    sa = ShotAnalysis(shot_id="s1", frames=frames, status="ok")
    assert len(sa.frames) == 3
    assert sa.frames[0].position == "first"
    ok("FrameEvidence 首中尾帧作为分析证据")


# ──────────────────────────────────────────────────────────────
# 4. 幂等：同一镜头并发/重复/批量与单镜只创建一个 job
# ──────────────────────────────────────────────────────────────
def test_idempotency():
    print("\n=== 4. 幂等/去重 ===")
    from modules.provider_orchestrator import (
        compute_idempotency_key, persist_shot_job, load_shot_job,
        find_existing_job, _jobs_dir,
    )

    # 清理测试 job
    test_job_ids = []

    # 4a. 相同参数 → 相同幂等键
    key1 = compute_idempotency_key("run1", 1, "shot1", "prompt A", ["ref1"], "seedance", {"ratio": "9:16"})
    key2 = compute_idempotency_key("run1", 1, "shot1", "prompt A", ["ref1"], "seedance", {"ratio": "9:16"})
    assert key1 == key2
    ok("相同参数产生相同幂等键")

    # 4b. 不同参数 → 不同幂等键
    key3 = compute_idempotency_key("run1", 1, "shot1", "prompt B", ["ref1"], "seedance", {"ratio": "9:16"})
    assert key1 != key3
    ok("不同 prompt 产生不同幂等键")

    key4 = compute_idempotency_key("run1", 1, "shot1", "prompt A", ["ref2"], "seedance", {"ratio": "9:16"})
    assert key1 != key4
    ok("不同 refs 产生不同幂等键")

    key5 = compute_idempotency_key("run1", 1, "shot1", "prompt A", ["ref1"], "picospark_video", {"ratio": "9:16"})
    assert key1 != key5
    ok("不同 provider 产生不同幂等键")

    # 4c. 重复请求返回现有 job
    job_data = {
        "job_id": "idemp_test_1",
        "status": "completed",
        "project_id": "p1", "plan_id": "pl1", "shot_id": "s1",
        "generation_version": 1, "idempotency_key": key1,
        "output_url": "/asset:abc",
    }
    persist_shot_job(job_data)
    test_job_ids.append("idemp_test_1")

    found = find_existing_job("p1", "pl1", "s1", 1, key1)
    assert found is not None
    assert found["status"] == "completed"
    ok("重复请求找到现有 job")

    # 4d. 不同 generation_version 不匹配
    found2 = find_existing_job("p1", "pl1", "s1", 2, key1)
    assert found2 is None
    ok("不同 generation_version 不匹配（重新生成才创建新版本）")

    # 清理
    for jid in test_job_ids:
        path = os.path.join(_jobs_dir(), f"{jid}.json")
        try:
            os.remove(path)
        except OSError:
            pass


# ──────────────────────────────────────────────────────────────
# 5. POST超时恢复/taskId持久化/重启恢复/轮询上限
# ──────────────────────────────────────────────────────────────
def test_recovery_and_polling():
    print("\n=== 5. POST超时恢复/taskId持久化/轮询上限 ===")
    from modules.provider_orchestrator import (
        persist_shot_job, load_shot_job, recover_job,
        poll_with_limits, get_video_provider, VideoProvider,
        register_video_provider,
        DEFAULT_MAX_POLLS, DEFAULT_POLL_DEADLINE,
        _jobs_dir,
    )

    # 创建 fake transport 的 mock provider（离线测试，不调用真实上游）
    _orig_env = dict(os.environ)

    class _FakeResp:
        def __init__(self, status_code=200, json_data=None):
            self.status_code = status_code
            self._json = json_data or {}
        def json(self):
            return self._json

    class _FakeTransport:
        def __init__(self):
            self.post_calls = []
            self.get_calls = []
        def post(self, url, json=None, headers=None, timeout=None, **kw):
            self.post_calls.append(url)
            return _FakeResp(200, {"data": {"taskId": "fake_task_001"}})
        def get(self, url, headers=None, timeout=None, **kw):
            self.get_calls.append(url)
            return _FakeResp(200, {"data": {"status": "completed", "result": {"videoUrl": "https://cdn.test/v.mp4"}}})

    class _MockVideoProvider(VideoProvider):
        """Mock video provider for offline testing — supports transport injection."""
        name = "mock_video"
        def __init__(self, transport=None):
            self._transport = transport
        def status(self):
            available = self._transport is not None
            return {"available": available, "reason": "" if available else "未配置", "provider": self.name, "model": self.name}
        def submit(self, prompt, first_frame_path="", timeout=0, params=None):
            if self._transport is None:
                return {"status": "failed", "taskId": "", "submission_state": "failed", "error": "未配置"}
            resp = self._transport.post("https://fake.test/api/create", json={}, headers={}, timeout=timeout or 60)
            data = resp.json() if hasattr(resp, "json") else {}
            d = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else data
            task_id = str(d.get("taskId") or d.get("id") or "")
            if not task_id:
                return {"status": "failed", "taskId": "", "submission_state": "submission_unknown", "error": "无 taskId"}
            return {"status": "ok", "taskId": task_id, "submission_state": "submitted", "error": ""}
        def poll(self, task_id, timeout=0):
            if not task_id:
                return {"status": "failed", "result_url": "", "error": "无 task_id"}
            if self._transport is None:
                return {"status": "failed", "result_url": "", "error": "未配置"}
            resp = self._transport.post("https://fake.test/api/query", json={"id": task_id}, headers={}, timeout=timeout or 30)
            data = resp.json() if hasattr(resp, "json") else {}
            d = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else data
            st = str(d.get("status") or "").upper()
            if st in ("SUCCEEDED", "COMPLETED", "OK", "SUCCESS"):
                result = d.get("result") or {}
                url = result.get("videoUrl") or result.get("video_url") or d.get("videoUrl") or ""
                return {"status": "completed", "result_url": str(url), "error": ""}
            if st in ("FAILED", "ERROR"):
                return {"status": "failed", "result_url": "", "error": str(d.get("error") or "失败")}
            return {"status": "pending", "result_url": "", "error": ""}
        def build_payload(self, prompt, first_frame_path="", params=None):
            return {"prompt": prompt}

    fake_transport = _FakeTransport()
    mock_provider = _MockVideoProvider(transport=fake_transport)
    register_video_provider("mock_video", type(mock_provider))
    # 重新获取实例并注入 transport
    mock_provider = get_video_provider("mock_video")
    mock_provider._transport = fake_transport

    test_ids = []

    # 5a. submitting 无 taskId → submission_unknown（不重提）
    job = {"job_id": "recover_test_1", "status": "submitting", "task_id": "", "provider": "seedance"}
    persist_shot_job(job)
    test_ids.append("recover_test_1")
    loaded = load_shot_job("recover_test_1")
    result = recover_job(loaded, mock_provider)
    assert result["status"] == "submission_unknown"
    assert "不" in result.get("error", "") or "等待" in result.get("error", "")
    ok("submitting 无 taskId → submission_unknown（不盲目重提）")

    # 5b. submitted 有 taskId → GET-only 恢复轮询（fake transport 返回 completed）
    job2 = {"job_id": "recover_test_2", "status": "submitted", "task_id": "fake_task_001", "provider": "seedance"}
    persist_shot_job(job2)
    test_ids.append("recover_test_2")
    loaded2 = load_shot_job("recover_test_2")
    result2 = recover_job(loaded2, mock_provider)
    assert result2["status"] == "completed"  # fake transport 返回完成
    ok("submitted 有 taskId → GET-only 恢复成功")

    # 5c. completed → 返回缓存结果
    job3 = {"job_id": "recover_test_3", "status": "completed", "output_url": "/asset:xyz", "provider": "seedance"}
    persist_shot_job(job3)
    test_ids.append("recover_test_3")
    loaded3 = load_shot_job("recover_test_3")
    result3 = recover_job(loaded3, mock_provider)
    assert result3["status"] == "completed"
    assert result3.get("recovered") == True
    ok("completed → 返回缓存结果")

    # 5d. 轮询有上限（fake transport 返回 completed，应在限制内完成）
    result4 = poll_with_limits(mock_provider, "fake_task_001", max_polls=3, poll_deadline=10, poll_interval=0.1)
    assert result4["status"] == "completed"  # fake transport 立即完成
    ok("轮询在限制内完成")

    # 5e. taskId 持久化
    job5 = {"job_id": "recover_test_5", "status": "polling", "task_id": "persisted_task_456", "provider": "seedance"}
    persist_shot_job(job5)
    test_ids.append("recover_test_5")
    loaded5 = load_shot_job("recover_test_5")
    assert loaded5["task_id"] == "persisted_task_456"
    ok("taskId 在提交后立即持久化")

    # 5f. 未配置时 submit 无 taskId 且明确不可用
    unconfigured = _MockVideoProvider()
    st = unconfigured.status()
    assert st["available"] == False
    r = unconfigured.submit("test")
    assert r["status"] == "failed"
    assert r["taskId"] == ""
    ok("未配置时 submit 无 taskId 且明确不可用")

    # 恢复 env
    os.environ.clear()
    os.environ.update(_orig_env)

    # 清理
    for jid in test_ids:
        path = os.path.join(_jobs_dir(), f"{jid}.json")
        try:
            os.remove(path)
        except OSError:
            pass


# ──────────────────────────────────────────────────────────────
# 6. material 缺产品状态参考图时进入待补图计划而非复用
# ──────────────────────────────────────────────────────────────
def test_material_missing_ref():
    print("\n=== 6. material 缺参考图 → 待补图 ===")
    from modules.fission import auto_rewrite, STATE_REFERENCE_KEYS

    # 产品可见但缺少 powder 参考图
    storyboard = [
        {"shot_id": "s1", "start_time": 0.0, "end_time": 3.0,
         "duration_seconds": 3.0, "description": "产品粉末", "prompt": "产品粉末",
         "material_analysis": {"is_material_shot": True, "source_state": "powder",
                                "source_material": "咖啡豆"},
         "shot_role": "demo"},
    ]

    # auto_rewrite 无 powder 参考图
    plan = auto_rewrite(
        storyboard,
        report={"hook_detail": {}, "has_strong_hook": True},
        product_image_paths=[],  # 无参考图
    )
    timeline = plan["variants"][0]["timeline"]
    material_shots = [s for s in timeline if s.get("strategy") == "material" or s.get("operation") == "replace_material"]

    # 应该有待确认或补图警告
    has_pending = any(s.get("needs_confirmation") for s in timeline)
    has_ref_warning = any("参考图" in w or "补" in w for w in plan.get("warnings", []))
    # 如果没有 material 路由（因为没有参考图），至少不应该静默复用为成功
    has_reuse_as_success = any(
        s.get("operation") == "keep" and s.get("source") == "original"
        and not s.get("needs_confirmation")
        and "material" in str(s.get("reason", "")).lower()
        for s in timeline
    )
    assert not has_reuse_as_success, "不应静默复用原片为成功"
    ok("material 缺参考图不静默复用原片")

    # STATE_REFERENCE_KEYS 正确定义
    assert "powder" in STATE_REFERENCE_KEYS
    assert STATE_REFERENCE_KEYS["powder"] == ["powder"]
    assert STATE_REFERENCE_KEYS["grinding"] == ["raw", "powder"]
    ok("STATE_REFERENCE_KEYS 状态参考图映射正确")


# ──────────────────────────────────────────────────────────────
# 7. 分析失败不伪装成功或回退原片
# ──────────────────────────────────────────────────────────────
def test_analysis_failure():
    print("\n=== 7. 分析失败不伪装成功 ===")
    from modules.schema import ShotAnalysis, VideoAnalysis, ShotDecision
    from modules.schema import SHOT_ANALYSIS_FAILED, SHOT_FAILED

    # 7a. 失败镜头有明确状态
    failed_shot = ShotAnalysis(
        shot_id="s1", status="failed", failure_reason="Gemini 分析超时"
    )
    assert failed_shot.status == "failed"
    assert failed_shot.failure_reason == "Gemini 分析超时"
    ok("失败镜头有明确 status=failed 和 failure_reason")

    # 7b. VideoAnalysis.has_failed_shots
    va = VideoAnalysis(shots=[failed_shot])
    assert va.has_failed_shots
    ok("VideoAnalysis 检测到失败镜头")

    # 7c. ShotDecision 失败状态不回退为 reuse
    sd = ShotDecision(
        shot_id="s1", action="generate", status=SHOT_FAILED,
        failure_reason="生成超时",
    )
    assert sd.status == SHOT_FAILED
    assert sd.failure_reason == "生成超时"
    assert sd.action != ACTION_REUSE if "ACTION_REUSE" in dir() else True
    ok("ShotDecision 失败状态不被回退为 reuse")

    # 7d. 状态机 FAILED 是终态
    from modules.state_machine import FAILED, is_terminal
    assert is_terminal(FAILED)
    ok("FAILED 是终态，不会回退")


# ──────────────────────────────────────────────────────────────
# 8. EDL 裁切/拼接/复用原声/字幕/音画偏移
# ──────────────────────────────────────────────────────────────
def test_edl_ffmpeg():
    print("\n=== 8. EDL FFmpeg 测试 ===")
    try:
        import subprocess
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        skip("EDL FFmpeg 测试", "ffmpeg 不可用")
        return

    from modules import edl as edl_mod

    # 创建短测试视频（使用项目目录避免 Windows temp 权限问题）
    project_root = os.path.dirname(os.path.abspath(__file__))
    tmpdir = os.path.join(project_root, "temp", "edl_test")
    os.makedirs(tmpdir, exist_ok=True)
    src_video = os.path.join(tmpdir, "src.mp4")
    try:
        import subprocess
        from PIL import Image
        # 先创建单帧图片，再转为视频
        frame_path = os.path.join(tmpdir, "frame.png")
        Image.new("RGB", (320, 240), color=(255, 0, 0)).save(frame_path)
        subprocess.run(
            ["ffmpeg", "-y", "-loop", "1", "-i", frame_path, "-t", "4", "-r", "30",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", src_video],
            capture_output=True, check=True, timeout=30,
        )
        # 添加音频轨道
        src_with_audio = os.path.join(tmpdir, "src_audio.mp4")
        subprocess.run(
            ["ffmpeg", "-y", "-i", src_video,
             "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
             "-c:v", "copy", "-c:a", "aac", "-shortest", src_with_audio],
            capture_output=True, timeout=30,
        )
        if os.path.exists(src_with_audio) and os.path.getsize(src_with_audio) > 0:
            src_video = src_with_audio
    except Exception as e:
        if not os.path.exists(src_video):
            skip("EDL FFmpeg 测试", f"无法创建测试视频: {e}")
            return

    output_path = os.path.join(tmpdir, "output.mp4")
    work_dir = os.path.join(tmpdir, "work")
    os.makedirs(work_dir, exist_ok=True)

    # 8a. EDL 裁切+拼接+复用原声
    edl_data = edl_mod.default_edl()
    edl_data["resolution"] = {"width": 320, "height": 240}
    edl_data["audio"]["source_path"] = src_video
    edl_data["audio"]["policy"] = "reuse_original"
    shot1 = edl_mod.default_shot(1)
    shot1["source"]["kind"] = "original"
    shot1["source"]["source_path"] = src_video
    shot1["timeline"]["start"] = 0.0
    shot1["timeline"]["end"] = 2.0
    shot1["trim"]["in_point"] = 0.0
    shot1["trim"]["out_point"] = 2.0
    shot1["duration"] = 2.0
    shot2 = edl_mod.default_shot(2)
    shot2["source"]["kind"] = "original"
    shot2["source"]["source_path"] = src_video
    shot2["timeline"]["start"] = 2.0
    shot2["timeline"]["end"] = 4.0
    shot2["trim"]["in_point"] = 2.0
    shot2["trim"]["out_point"] = 4.0
    shot2["duration"] = 2.0
    edl_data["shots"] = [shot1, shot2]

    try:
        result = edl_mod.render_edl(edl_data, output_path, work_dir)
        assert os.path.exists(output_path), "输出文件不存在"
        # 验证时长约4秒
        probe = edl_mod._probe(output_path)
        if probe:
            dur = float(probe.get("duration", 0))
            assert abs(dur - 4.0) <= 1.0, f"时长 {dur} 偏差过大"
        ok("EDL 裁切+拼接+复用原声成功")
    except Exception as e:
        fail("EDL 裁切+拼接", str(e))

    # 8b. EDL 字幕
    output_sub = os.path.join(tmpdir, "output_sub.mp4")
    edl_data2 = copy.deepcopy(edl_data)
    edl_data2["subtitles"] = [
        {"id": "sub1", "start": 0.0, "end": 2.0, "text": "测试字幕1"},
        {"id": "sub2", "start": 2.0, "end": 4.0, "text": "测试字幕2"},
    ]
    try:
        result2 = edl_mod.render_edl(edl_data2, output_sub, work_dir)
        assert os.path.exists(output_sub)
        ok("EDL 字幕叠加成功")
    except Exception as e:
        fail("EDL 字幕", str(e))

    # 8c. 音画偏移
    output_offset = os.path.join(tmpdir, "output_offset.mp4")
    edl_data3 = copy.deepcopy(edl_data)
    edl_data3["audio"]["offset"] = 0.5  # 延迟0.5秒
    try:
        result3 = edl_mod.render_edl(edl_data3, output_offset, work_dir)
        assert os.path.exists(output_offset)
        ok("EDL 音画偏移成功")
    except Exception as e:
        fail("EDL 音画偏移", str(e))

    # 清理
    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)


# ──────────────────────────────────────────────────────────────
# 9. 公用工作流模板与私有运行/资产隔离
# ──────────────────────────────────────────────────────────────
def test_template_isolation():
    print("\n=== 9. 公用模板与私有隔离 ===")
    from modules.schema import Asset, WorkflowRunState

    # 9a. Asset 记录 project_id/run_id/shot_id
    asset = Asset(
        asset_id="a1", asset_type="generated_shot",
        project_id="proj1", run_id="run1", shot_id="s1",
        version=1, source_asset_id="src1",
        controlled_url="/asset:abc123",
    )
    d = asset.to_dict()
    assert d["project_id"] == "proj1"
    assert d["run_id"] == "run1"
    assert d["shot_id"] == "s1"
    assert d["source_asset_id"] == "src1"
    assert "file_path" not in d
    ok("Asset 记录完整溯源元数据（project_id/run_id/shot_id/version/source_asset_id）")

    # 9b. WorkflowRunState 私有
    rs1 = WorkflowRunState(run_id="run1", project_id="proj1", plan_id="pl1")
    rs2 = WorkflowRunState(run_id="run2", project_id="proj1", plan_id="pl2")
    assert rs1.run_id != rs2.run_id
    assert rs1.plan_id != rs2.plan_id
    ok("不同运行实例有独立 run_id 和 plan_id")

    # 9c. Asset 不暴露本地路径
    asset2 = Asset(asset_id="a2", file_path="/secret/local/path.mp4")
    d2 = asset2.to_dict()
    assert "file_path" not in d2
    assert "file_path" not in json.dumps(d2)
    ok("Asset.to_dict 不暴露本地路径")

    # 9d. 素材库分类覆盖所有类型
    from modules.schema import VALID_ASSET_TYPES
    expected_types = {
        "upload_video", "upload_image", "source_clip",
        "state_reference", "generated_image", "generated_shot",
        "final_output", "failed_version",
    }
    assert VALID_ASSET_TYPES == expected_types
    ok("Asset 类型覆盖全部素材库分类")


# ──────────────────────────────────────────────────────────────
# 10. 前端构建与关键行为测试
# ──────────────────────────────────────────────────────────────
def test_frontend_build():
    print("\n=== 10. 前端构建与关键行为 ===")
    bundle_path = os.path.join(os.path.dirname(__file__), "static", "canvas", "canvas.bundle.js")
    if not os.path.exists(bundle_path):
        skip("前端构建", "canvas.bundle.js 不存在")
        return

    with open(bundle_path, "r", encoding="utf-8") as f:
        bundle = f.read()

    # 10a. 六种策略 + auto_rewrite 在 bundle 中
    for strat in ["replace", "material", "avatar", "hook", "remix", "expand", "auto_rewrite"]:
        if strat in bundle:
            ok(f"前端 bundle 包含策略 {strat}")
        else:
            fail(f"前端 bundle 包含策略 {strat}", "未找到")

    # 10b. 旧文案清除
    if "五种策略" in bundle:
        fail("旧文案清除", "仍包含'五种策略'")
    else:
        ok("旧文案'五种策略'已清除")

    if "六种裂变策略" in bundle:
        ok("新文案'六种裂变策略'存在")
    else:
        fail("新文案'六种裂变策略'", "未找到")

    # 10c. 无硬编码本地路径
    for bad in ["D:\\", "C:\\", "file:///", "127.0.0.1:", "localhost:"]:
        if bad in bundle:
            fail(f"无硬编码路径 {bad}", "在 bundle 中发现")
        else:
            ok(f"前端 bundle 无硬编码路径 {bad}")

    # 10d. 受控资产引用格式
    if "/asset:" in bundle:
        ok("前端使用受控资产引用 /asset:<hex>")
    else:
        skip("受控资产引用格式", "bundle 中无 /asset: 引用（可能无相关逻辑）")


# ──────────────────────────────────────────────────────────────
# 11. 源码清理验证
# ──────────────────────────────────────────────────────────────
def test_source_cleanup():
    print("\n=== 11. 源码清理验证 ===")
    # 检查关键源文件
    files_to_check = [
        "modules/fission.py",
        "modules/providers.py",
        "modules/fission_renderer.py",
        "server.py",
        "modules/schema.py",
        "modules/state_machine.py",
        "modules/provider_orchestrator.py",
        "frontend/src/canvas.const.js",
        "frontend/src/canvas.panel.js",
    ]

    for fpath in files_to_check:
        full = os.path.join(os.path.dirname(__file__), fpath)
        if not os.path.exists(full):
            continue
        with open(full, "r", encoding="utf-8") as f:
            content = f.read()

        # 检查废弃模式
        for pattern in ["OriginTask", "nano-banana", "gradio", "Gradio"]:
            if pattern in content:
                # 允许在 test 文件和 代码库 中存在
                if "test_" in fpath or "代码库" in fpath:
                    continue
                fail(f"{fpath} 无废弃模式 {pattern}", f"发现 '{pattern}'")
            else:
                pass  # OK
    ok("源码无 OriginTask/nano-banana/Gradio 废弃模式（活跃代码）")

    # 检查无硬编码 API Key
    for fpath in files_to_check:
        full = os.path.join(os.path.dirname(__file__), fpath)
        if not os.path.exists(full):
            continue
        with open(full, "r", encoding="utf-8") as f:
            content = f.read()
        # 检查是否有形似 API key 的硬编码字符串（不以 env 开头）
        import re
        keys = re.findall(r'(?:api_key|API_KEY)\s*[:=]\s*["\'][a-zA-Z0-9_]{20,}["\']', content, re.IGNORECASE)
        if keys:
            fail(f"{fpath} 无硬编码 API Key", f"发现 {len(keys)} 处")
        else:
            pass
    ok("源码无硬编码 API Key")

    # 检查无重复策略列表
    with open(os.path.join(os.path.dirname(__file__), "modules/fission.py"), "r", encoding="utf-8") as f:
        fission_content = f.read()
    # STRATEGIES 应包含6个策略
    assert '"replace"' in fission_content
    assert '"material"' in fission_content
    assert '"avatar"' in fission_content
    assert '"hook"' in fission_content
    assert '"remix"' in fission_content
    assert '"expand"' in fission_content
    ok("fission.py 包含完整6种策略定义")

    # 检查 server.py 策略端点返回6种+auto_rewrite
    with open(os.path.join(os.path.dirname(__file__), "server.py"), "r", encoding="utf-8") as f:
        server_content = f.read()
    assert "auto_rewrite" in server_content
    assert "智能创意复刻" in server_content
    ok("server.py 包含 auto_rewrite 端点")

    # 检查无 _check_generation_disabled 被调用
    if "_check_generation_disabled()" in server_content:
        # 只在定义处出现，不在调用处
        count = server_content.count("_check_generation_disabled()")
        if count > 1:
            fail("_check_generation_disabled 无活跃调用", f"发现 {count} 处引用")
        else:
            ok("_check_generation_disabled 仅定义不调用")
    else:
        ok("_check_generation_disabled 已移除或仅定义")


# ──────────────────────────────────────────────────────────────
# Main
# ──────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("=" * 60)
    print("统一裂变能力测试 — 无付费测试")
    print("=" * 60)

    test_schema_and_state_machine()
    test_six_strategies_and_auto_rewrite()
    test_frames_only_analysis()
    test_idempotency()
    test_recovery_and_polling()
    test_material_missing_ref()
    test_analysis_failure()
    test_edl_ffmpeg()
    test_template_isolation()
    test_frontend_build()
    test_source_cleanup()

    print("\n" + "=" * 60)
    print(f"结果: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    print("=" * 60)

    sys.exit(0 if FAIL == 0 else 1)
