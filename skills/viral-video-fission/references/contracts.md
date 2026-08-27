# 统一数据协议 (Schema)

本文件定义视频裂变平台的单一权威模型。所有实体以 dataclass 定义在 `modules/schema.py`，提供 `to_dict` / `from_dict` 双向转换。

## 核心实体

### 1. VideoAnalysis
视频理解结果。包含 `shots: list[ShotAnalysis]`，每个 ShotAnalysis 包含：
- `shot_id`, `start_time`, `end_time`, `duration_seconds`
- `frames: list[FrameEvidence]` — 首中尾帧资产引用（联合分析证据）
- `visual_description` — 用户可读详细画面描述（主体/动作/环境/构图/光线/景别/运镜/产品位置/状态/叙事作用）
- `person_description`, `action_description`, `shot_size`, `camera_movement`
- `product_visible: bool`, `product_state: str`
- `story_role`, `transcript`, `screen_text`, `bgm`
- `status`: ok / failed / needs_retry / analysis_failed
- `failure_reason`

### 2. ProductProfile / ProductStateGraph
产品画像和状态图。`ProductStateNode` 包含：
- `state`: raw / feeding / grinding / powder / liquid / none / unknown
- `label`, `required_reference_keys`, `has_reference`, `reference_asset_id`

### 3. RewritePlan / PlanVersion
裂变计划。`RewritePlan` 包含：
- `product_image_paths: list` — 1～N 张产品图（用户无需填写图片用途）
- `missing_reference_states: list` — 缺失的产品状态参考图列表
- `confirmed: bool` — 用户确认标记
- `warnings: list` — 计划警告（含缺状态图提醒）

`PlanVersion` 包含 `shots: list[ShotDecision]`，统计属性：
- `generated_count`, `reused_count`, `inserted_count`, `failed_count`, `total_shots`
- `estimated_image_task_count` — PicoSpark 预计生图任务数（产品状态参考图补图 / rebuild 产品参考图）
- `estimated_video_task_count` — PicoSpark 预计视频任务数（逐镜生成，不含 remix）
- `workflow_mode` — `auto_rewrite`（主控自动组合策略）/ `manual`（用户显式选择计划级策略如 rebuild/remix）；**不要把 auto_rewrite 塞入 ShotDecision.primary_strategy**

### 4. ShotDecision（核心实体）
逐镜头决策，至少包括：
- `shot_id`, `start_time`, `end_time`, `duration_seconds`
- `first_frame_asset_id`, `middle_frame_asset_id`, `last_frame_asset_id` — 首中尾证据帧
- `visual_description` — 用户可读详细画面描述
- `person_description`, `action_description`, `shot_size`, `camera_movement`
- `product_visible`, `product_state`, `story_role`
- `strategy` — 主生成策略（primary_strategy）：**只允许七种原子策略** `replace / material / avatar / hook / remix / expand / rebuild`
  - **每镜只允许一个主生成策略，不重复生成**
  - 同一镜可保留 hook 叙事作用（story_role=hook），但 primary_strategy 只有一个
  - `auto_rewrite` 是主控自动化能力（见 PlanVersion.workflow_mode），不是原子策略，**不得作为 ShotDecision.primary_strategy**
- `action` — reuse / generate / insert
- `keep_items`, `replace_items`
- `positive_generation_target` — 正向生成目标（主提示）
- `negative_constraints` — 禁止项（独立结构化字段，不混入正向提示）
- `reference_asset_ids` — 参考资产
- `audio_strategy` — keep_original / regenerate / mute / hook_audio
- `subtitle_strategy` — keep_original / regenerate / none
- `provider` — picospark_video（generate/insert 视频生成）；picospark（图像生成）；gemini 仅用于分析，不是分镜视频生成 provider（旧 seedance 兼容映射到 picospark_video）
- `estimated_task_count` — 0（reuse/remix）或 1（generate/insert/rebuild）
- `operation` — 分镜操作类型（rebuild 时为 `rebuild_shot`；其余策略沿用各自 operation）；存于 ShotDecision 扩展字段
- `anchor_frame_asset_id` — 可选。rebuild 两阶段链路选定的锚点帧资产 ID（首/中/尾帧只用于联合分析，锚点帧是唯一视频首帧参考）
- `generated_reference_image_asset_id` — 可选。rebuild 需要产品出镜时由 PicoSpark 生图得到的产品参考图资产 ID
- `status` — pending / queued / submitting / submitted / polling / completed / failed / needs_retry / analysis_failed / reuse_original / submission_unknown / needs_analysis / needs_input
- `task_id`, `output_asset_id`, `failure_reason`

### rebuild 镜头约束

- `strategy=rebuild` 时：`action=generate`、`provider=picospark_video`、`estimated_task_count=1`、`operation=rebuild_shot`
- 每个源分镜**最多一个** PicoSpark 图片任务，**严格一个** PicoSpark 视频任务
- 分析失败/缺输入时保持 `needs_analysis` / `analysis_failed` / `needs_input` 阻断，不得伪装 `reuse_original`
- rebuild 内部读取 ProductStateGraph 生成产品状态参考图，但主策略仍为 rebuild，不另建第二个付费视频任务，也不把 primary_strategy 改为 material

### 5. ShotJob
异步生成任务。幂等键包含 `run_id + plan_version + shot_id + prompt_hash + refs_hash + provider + params_hash`。
- "重新生成"需新 `generation_version`，相同幂等键返回已有 job/task/result

### 6. RenderManifest
渲染清单。`RenderManifestItem` 包含 `shot_id`, `source_asset_id`, `start_time`, `end_time`, `action`, `trim_in/out`, `audio_policy`, `subtitle_text/start/end`。

### 7. WorkflowRunState
工作流运行状态。`state` 遵循状态机定义。

### 8. Asset
素材库受控资产引用。`asset_type` 包括：upload_video / upload_image / source_clip / state_reference / generated_image / generated_shot / final_output / failed_version。

## 状态机

```
UPLOADED → ANALYZING → PLAN_READY → AWAITING_CONFIRMATION →
PREPARING_REFERENCES → GENERATING → EDITING → QUALITY_CHECKING → COMPLETED
异常：PAUSED / FAILED / PARTIAL_SUCCESS
```

只有 `confirmed=True` 的有效计划才能进入 `GENERATING`。取消时 0 POST。

## 阻断状态

以下状态不得被标记为 `reuse_original` 成功：
- `needs_input` — 缺产品图/状态图/参考资产
- `needs_analysis` — 分析无效，无法判断
- `analysis_failed` — 分析失败
- `needs_retry` — 需要重试
- `submission_unknown` — POST 超时，未获得 taskId
- `failed` — 生成失败
