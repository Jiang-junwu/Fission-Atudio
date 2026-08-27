"""统一数据协议：视频裂变平台的单一权威 Schema。

所有核心实体以 dataclass 定义，提供 to_dict / from_dict 双向转换，
与现有 dict-based 代码无缝互操作。前端只消费 public_plan() 后的 dict
视图，不直接暴露底层实现字段（OpenCV/Whisper/Provider 内部字段/置信度调试信息）。
"""

from __future__ import annotations

import dataclasses
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

# ── ShotDecision.action 取值 ─────────────────────────────────
ACTION_REUSE = "reuse"
ACTION_GENERATE = "generate"
ACTION_INSERT = "insert"
VALID_ACTIONS = {ACTION_REUSE, ACTION_GENERATE, ACTION_INSERT}

# ── ShotDecision.status 取值 ──────────────────────────────────
SHOT_PENDING = "pending"
SHOT_QUEUED = "queued"
SHOT_SUBMITTING = "submitting"
SHOT_SUBMITTED = "submitted"
SHOT_POLLING = "polling"
SHOT_COMPLETED = "completed"
SHOT_FAILED = "failed"
SHOT_NEEDS_RETRY = "needs_retry"
SHOT_ANALYSIS_FAILED = "analysis_failed"
SHOT_REUSE_ORIGINAL = "reuse_original"
VALID_SHOT_STATUSES = {
    SHOT_PENDING, SHOT_QUEUED, SHOT_SUBMITTING, SHOT_SUBMITTED,
    SHOT_POLLING, SHOT_COMPLETED, SHOT_FAILED, SHOT_NEEDS_RETRY,
    SHOT_ANALYSIS_FAILED, SHOT_REUSE_ORIGINAL,
}

# ── Asset.asset_type 取值 ────────────────────────────────────
ASSET_UPLOAD_VIDEO = "upload_video"
ASSET_UPLOAD_IMAGE = "upload_image"
ASSET_SOURCE_CLIP = "source_clip"
ASSET_STATE_REFERENCE = "state_reference"
ASSET_GENERATED_IMAGE = "generated_image"
ASSET_GENERATED_SHOT = "generated_shot"
ASSET_FINAL_OUTPUT = "final_output"
ASSET_FAILED_VERSION = "failed_version"
VALID_ASSET_TYPES = {
    ASSET_UPLOAD_VIDEO, ASSET_UPLOAD_IMAGE, ASSET_SOURCE_CLIP,
    ASSET_STATE_REFERENCE, ASSET_GENERATED_IMAGE, ASSET_GENERATED_SHOT,
    ASSET_FINAL_OUTPUT, ASSET_FAILED_VERSION,
}

# ── ShotDecision.generation_mode 取值 ──────────────────────────
# rebuild = 逐镜全部重新创作（不复用原片画面）；auto_rewrite = 自动组合策略可复用部分原片
GEN_MODE_REBUILD = "rebuild"
GEN_MODE_AUTO_REWRITE = "auto_rewrite"
GEN_MODE_REPLACE = "replace"


def _new_id() -> str:
    return uuid.uuid4().hex


def _now() -> int:
    return int(time.time())


# ──────────────────────────────────────────────────────────────
#  1. Asset — 素材库受控资产引用
# ──────────────────────────────────────────────────────────────

@dataclass
class Asset:
    asset_id: str = ""
    asset_type: str = ""
    project_id: str = ""
    run_id: str = ""
    shot_id: str = ""
    version: int = 1
    source_asset_id: str = ""
    controlled_url: str = ""   # /asset:<32hex> 受控引用
    file_path: str = ""         # 后端内部使用，不暴露给前端
    mime_type: str = ""
    duration_seconds: float = 0.0
    width: int = 0
    height: int = 0
    created_at: int = 0

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        # 前端不暴露本地路径
        d.pop("file_path", None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Asset:
        f = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in f})


# ──────────────────────────────────────────────────────────────
#  2. ProductStateGraph — 产品状态图
# ──────────────────────────────────────────────────────────────

@dataclass
class ProductStateNode:
    state: str = "unknown"       # raw / feeding / grinding / powder / liquid
    label: str = ""              # 用户可读标签，如"研磨粉末"
    required_reference_keys: list = field(default_factory=list)
    has_reference: bool = False
    reference_asset_id: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> ProductStateNode:
        f = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in f})


@dataclass
class ProductProfile:
    source_material: str = ""
    target_material: str = ""
    target_visual_traits: str = ""
    replacement_subject_mode: str = ""
    state_graph: list = field(default_factory=list)  # list[ProductStateNode]

    def to_dict(self) -> dict:
        return {
            "source_material": self.source_material,
            "target_material": self.target_material,
            "target_visual_traits": self.target_visual_traits,
            "replacement_subject_mode": self.replacement_subject_mode,
            "state_graph": [s.to_dict() if isinstance(s, ProductStateNode) else s for s in self.state_graph],
        }

    @classmethod
    def from_dict(cls, d: dict) -> ProductProfile:
        sg = d.get("state_graph", [])
        nodes = []
        for s in sg:
            if isinstance(s, dict):
                nodes.append(ProductStateNode.from_dict(s))
            elif isinstance(s, ProductStateNode):
                nodes.append(s)
        return cls(
            source_material=d.get("source_material", ""),
            target_material=d.get("target_material", ""),
            target_visual_traits=d.get("target_visual_traits", ""),
            replacement_subject_mode=d.get("replacement_subject_mode", ""),
            state_graph=nodes,
        )


@dataclass
class ProductStateGraph:
    """ProductStateGraph 的别名，与 ProductProfile.state_graph 对应的完整图结构。"""
    nodes: list = field(default_factory=list)  # list[ProductStateNode]
    transitions: list = field(default_factory=list)  # [{from, to, shot_ids: []}]

    def to_dict(self) -> dict:
        return {
            "nodes": [n.to_dict() if isinstance(n, ProductStateNode) else n for n in self.nodes],
            "transitions": self.transitions,
        }

    @classmethod
    def from_dict(cls, d: dict) -> ProductStateGraph:
        raw_nodes = d.get("nodes", [])
        nodes = []
        for n in raw_nodes:
            if isinstance(n, dict):
                nodes.append(ProductStateNode.from_dict(n))
            elif isinstance(n, ProductStateNode):
                nodes.append(n)
        return cls(nodes=nodes, transitions=d.get("transitions", []))


# ──────────────────────────────────────────────────────────────
#  3. VideoAnalysis — 视频理解结果
# ──────────────────────────────────────────────────────────────

@dataclass
class FrameEvidence:
    frame_id: str = ""
    position: str = ""     # first / middle / last / extra
    timestamp: float = 0.0
    asset_id: str = ""
    controlled_url: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> FrameEvidence:
        f = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in f})


@dataclass
class ShotAnalysis:
    shot_id: str = ""
    start_time: float = 0.0
    end_time: float = 0.0
    duration_seconds: float = 0.0
    frames: list = field(default_factory=list)  # list[FrameEvidence]
    visual_description: str = ""     # 用户可读详细画面描述
    person_description: str = ""
    action_description: str = ""
    shot_size: str = ""              # close / medium / wide / etc.
    camera_movement: str = ""       # static / pan / tilt / zoom / etc.
    product_visible: bool = False
    product_state: str = "none"
    story_role: str = ""            # hook / pain_point / demo / proof / cta / etc.
    transcript: str = ""
    screen_text: str = ""
    bgm: str = ""
    status: str = "ok"              # ok / failed / needs_retry
    failure_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "shot_id": self.shot_id,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_seconds": self.duration_seconds,
            "frames": [f.to_dict() if isinstance(f, FrameEvidence) else f for f in self.frames],
            "visual_description": self.visual_description,
            "person_description": self.person_description,
            "action_description": self.action_description,
            "shot_size": self.shot_size,
            "camera_movement": self.camera_movement,
            "product_visible": self.product_visible,
            "product_state": self.product_state,
            "story_role": self.story_role,
            "transcript": self.transcript,
            "screen_text": self.screen_text,
            "bgm": self.bgm,
            "status": self.status,
            "failure_reason": self.failure_reason,
        }

    @classmethod
    def from_dict(cls, d: dict) -> ShotAnalysis:
        raw_frames = d.get("frames", [])
        frames = []
        for fr in raw_frames:
            if isinstance(fr, dict):
                frames.append(FrameEvidence.from_dict(fr))
            elif isinstance(fr, FrameEvidence):
                frames.append(fr)
        return cls(
            shot_id=d.get("shot_id", ""),
            start_time=d.get("start_time", d.get("start", 0.0)),
            end_time=d.get("end_time", d.get("end", 0.0)),
            duration_seconds=d.get("duration_seconds", d.get("duration", 0.0)),
            frames=frames,
            visual_description=d.get("visual_description", d.get("description", "")),
            person_description=d.get("person_description", ""),
            action_description=d.get("action_description", ""),
            shot_size=d.get("shot_size", ""),
            camera_movement=d.get("camera_movement", ""),
            product_visible=d.get("product_visible", d.get("is_primary_visual", False)),
            product_state=d.get("product_state", "none"),
            story_role=d.get("story_role", d.get("role", "")),
            transcript=d.get("transcript", ""),
            screen_text=d.get("screen_text", ""),
            bgm=d.get("bgm", ""),
            status=d.get("status", d.get("visual_status", "ok")),
            failure_reason=d.get("failure_reason", ""),
        )


@dataclass
class VideoAnalysis:
    analysis_id: str = ""
    video_asset_id: str = ""
    source_video_path: str = ""
    duration_seconds: float = 0.0
    aspect_ratio: str = ""          # "9:16" / "16:9" / "1:1"
    shots: list = field(default_factory=list)  # list[ShotAnalysis]
    structure: str = ""             # hook→痛点→展示→证明→CTA
    rhythm: str = ""
    hook_detail: dict = field(default_factory=dict)
    report: dict = field(default_factory=dict)
    degraded: bool = False
    degraded_reason: str = ""
    version: str = "2.0"
    created_at: int = 0

    def to_dict(self) -> dict:
        return {
            "analysis_id": self.analysis_id,
            "video_asset_id": self.video_asset_id,
            "source_video_path": "",  # 不暴露路径
            "duration_seconds": self.duration_seconds,
            "aspect_ratio": self.aspect_ratio,
            "shots": [s.to_dict() if isinstance(s, ShotAnalysis) else s for s in self.shots],
            "structure": self.structure,
            "rhythm": self.rhythm,
            "hook_detail": self.hook_detail,
            "report": self.report,
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
            "version": self.version,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> VideoAnalysis:
        raw_shots = d.get("shots", [])
        shots = []
        for s in raw_shots:
            if isinstance(s, dict):
                shots.append(ShotAnalysis.from_dict(s))
            elif isinstance(s, ShotAnalysis):
                shots.append(s)
        return cls(
            analysis_id=d.get("analysis_id", _new_id()),
            video_asset_id=d.get("video_asset_id", ""),
            source_video_path=d.get("source_video_path", ""),
            duration_seconds=d.get("duration_seconds", 0.0),
            aspect_ratio=d.get("aspect_ratio", ""),
            shots=shots,
            structure=d.get("structure", ""),
            rhythm=d.get("rhythm", ""),
            hook_detail=d.get("hook_detail", {}),
            report=d.get("report", {}),
            degraded=d.get("degraded", False),
            degraded_reason=d.get("degraded_reason", ""),
            version=d.get("version", "2.0"),
            created_at=d.get("created_at", _now()),
        )

    @property
    def has_failed_shots(self) -> bool:
        return any(s.status in ("failed", "needs_retry", "analysis_failed") for s in self.shots)


# ──────────────────────────────────────────────────────────────
#  4. ShotDecision — 逐镜头决策（核心实体）
# ──────────────────────────────────────────────────────────────

@dataclass
class ShotDecision:
    shot_id: str = ""
    start_time: float = 0.0
    end_time: float = 0.0
    duration_seconds: float = 0.0

    # 首中尾帧资产引用（联合分析证据，不各自生成视频）
    first_frame_asset_id: str = ""
    middle_frame_asset_id: str = ""
    last_frame_asset_id: str = ""

    # 用户可读详细画面描述
    visual_description: str = ""

    # 分析元数据
    person_description: str = ""
    action_description: str = ""
    shot_size: str = ""
    camera_movement: str = ""
    product_visible: bool = False
    product_state: str = "none"
    story_role: str = ""

    # 策略与动作
    strategy: str = ""              # replace / material / avatar / hook / remix / expand / auto_rewrite / rebuild
    action: str = ACTION_REUSE     # reuse / generate / insert
    generation_mode: str = ""      # rebuild / auto_rewrite / replace — 生成模式

    # 保留项与替换项
    keep_items: list = field(default_factory=list)
    replace_items: list = field(default_factory=list)

    # 正向生成目标（主提示）
    positive_generation_target: str = ""
    # 禁止项（独立结构化字段，不混入正向提示）
    negative_constraints: list = field(default_factory=list)

    # 参考图
    reference_asset_ids: list = field(default_factory=list)

    # 音频策略
    audio_strategy: str = "keep_original"  # keep_original / regenerate / mute / hook_audio
    # 字幕策略
    subtitle_strategy: str = "keep_original"  # keep_original / regenerate / none

    # Provider 与任务
    provider: str = ""              # picospark / picospark_video / gemini (旧 seedance 兼容映射到 picospark_video)
    model: str = ""
    estimated_task_count: int = 0   # 通常 0（reuse）或 1（generate）
    status: str = SHOT_PENDING
    task_id: str = ""
    output_asset_id: str = ""
    failure_reason: str = ""

    # 额外选项
    options: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> ShotDecision:
        f = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in f})

    @property
    def is_generating(self) -> bool:
        return self.action == ACTION_GENERATE and self.status in (
            SHOT_QUEUED, SHOT_SUBMITTING, SHOT_SUBMITTED, SHOT_POLLING,
        )


# ──────────────────────────────────────────────────────────────
#  5. ShotJob — 异步生成任务
# ──────────────────────────────────────────────────────────────

@dataclass
class ShotJob:
    job_id: str = ""
    run_id: str = ""
    plan_id: str = ""
    plan_version: int = 1
    shot_id: str = ""
    strategy: str = ""
    provider: str = ""
    model: str = ""

    # 幂等键（完整：run_id + plan_version + shot_id + prompt_hash + refs_hash + provider + params_hash）
    idempotency_key: str = ""
    prompt_hash: str = ""
    refs_hash: str = ""
    params_hash: str = ""

    # 提交状态
    client_request_id: str = ""
    task_id: str = ""               # 上游 Provider 返回的 taskId
    status: str = SHOT_PENDING
    failure_reason: str = ""
    failure_stage: str = ""

    # 轮询
    poll_count: int = 0
    max_polls: int = 120
    poll_deadline: float = 0.0

    # 结果
    output_asset_id: str = ""
    output_url: str = ""
    output_path: str = ""

    created_at: int = 0
    updated_at: int = 0

    # 持久化路径
    record_path: str = ""

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d.pop("output_path", None)  # 不暴露本地路径
        d.pop("record_path", None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> ShotJob:
        f = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in f})


# ──────────────────────────────────────────────────────────────
#  6. RewritePlan / PlanVersion — 裂变计划
# ──────────────────────────────────────────────────────────────

@dataclass
class PlanVersion:
    version: int = 1
    strategy: str = ""              # replace / material / avatar / hook / remix / expand / auto_rewrite
    shots: list = field(default_factory=list)  # list[ShotDecision]
    full_prompt: str = ""
    style: str = ""
    status: str = "planned"
    created_at: int = 0

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "strategy": self.strategy,
            "shots": [s.to_dict() if isinstance(s, ShotDecision) else s for s in self.shots],
            "full_prompt": self.full_prompt,
            "style": self.style,
            "status": self.status,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> PlanVersion:
        raw_shots = d.get("shots", [])
        shots = []
        for s in raw_shots:
            if isinstance(s, dict):
                shots.append(ShotDecision.from_dict(s))
            elif isinstance(s, ShotDecision):
                shots.append(s)
        return cls(
            version=d.get("version", 1),
            strategy=d.get("strategy", ""),
            shots=shots,
            full_prompt=d.get("full_prompt", ""),
            style=d.get("style", ""),
            status=d.get("status", "planned"),
            created_at=d.get("created_at", _now()),
        )

    @property
    def generated_count(self) -> int:
        return sum(1 for s in self.shots if s.action == ACTION_GENERATE)

    @property
    def reused_count(self) -> int:
        return sum(1 for s in self.shots if s.action == ACTION_REUSE)

    @property
    def inserted_count(self) -> int:
        return sum(1 for s in self.shots if s.action == ACTION_INSERT)

    @property
    def failed_count(self) -> int:
        return sum(1 for s in self.shots if s.status in (SHOT_FAILED, SHOT_ANALYSIS_FAILED))

    @property
    def total_shots(self) -> int:
        return len(self.shots)


@dataclass
class RewritePlan:
    plan_id: str = ""
    created_at: int = 0
    strategy: str = ""
    strategy_name: str = ""
    strategy_summary: str = ""
    render_mode: str = ""
    model: str = ""
    count: int = 1
    source_video_path: str = ""
    reference_image_path: str = ""
    product_image_paths: list = field(default_factory=list)
    product_context: str = ""
    options: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    execution_estimate: dict = field(default_factory=dict)
    versions: list = field(default_factory=list)  # list[PlanVersion]
    confirmed: bool = False
    product_profile: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "plan_id": self.plan_id,
            "created_at": self.created_at,
            "strategy": self.strategy,
            "strategy_name": self.strategy_name,
            "strategy_summary": self.strategy_summary,
            "render_mode": self.render_mode,
            "model": self.model,
            "count": self.count,
            "source_video_path": "",  # 不暴露路径
            "reference_image_path": "",
            "product_image_paths": [],
            "product_image_count": len(self.product_image_paths),
            "product_context": self.product_context,
            "options": self.options,
            "warnings": self.warnings,
            "execution_estimate": self.execution_estimate,
            "versions": [v.to_dict() if isinstance(v, PlanVersion) else v for v in self.versions],
            "confirmed": self.confirmed,
            "product_profile": self.product_profile,
        }

    @classmethod
    def from_dict(cls, d: dict) -> RewritePlan:
        raw_versions = d.get("versions", [])
        # If no versions, try to build from variants (legacy format)
        if not raw_versions and d.get("variants"):
            raw_versions = d.get("variants", [])
        versions = []
        for v in raw_versions:
            if isinstance(v, dict):
                versions.append(PlanVersion.from_dict(v))
            elif isinstance(v, PlanVersion):
                versions.append(v)
        return cls(
            plan_id=d.get("plan_id", _new_id()),
            created_at=d.get("created_at", _now()),
            strategy=d.get("strategy", ""),
            strategy_name=d.get("strategy_name", ""),
            strategy_summary=d.get("strategy_summary", ""),
            render_mode=d.get("render_mode", ""),
            model=d.get("model", ""),
            count=d.get("count", 1),
            source_video_path=d.get("source_video_path", ""),
            reference_image_path=d.get("reference_image_path", ""),
            product_image_paths=d.get("product_image_paths", []),
            product_context=d.get("product_context", ""),
            options=d.get("options", {}),
            warnings=d.get("warnings", []),
            execution_estimate=d.get("execution_estimate", {}),
            versions=versions,
            confirmed=d.get("confirmed", False),
            product_profile=d.get("product_profile", d.get("material_profile", {})),
        )

    @property
    def latest_version(self) -> PlanVersion | None:
        if not self.versions:
            return None
        return max(self.versions, key=lambda v: v.version)


# ──────────────────────────────────────────────────────────────
#  7. RenderManifest — 渲染清单
# ──────────────────────────────────────────────────────────────

@dataclass
class RenderManifestItem:
    shot_id: str = ""
    source_asset_id: str = ""
    source_path: str = ""          # 后端内部使用
    start_time: float = 0.0
    end_time: float = 0.0
    duration_seconds: float = 0.0
    action: str = ACTION_REUSE     # reuse / generate / insert
    trim_in: float = 0.0
    trim_out: float = 0.0
    audio_policy: str = "keep_original"
    subtitle_text: str = ""
    subtitle_start: float = 0.0
    subtitle_end: float = 0.0

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d.pop("source_path", None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> RenderManifestItem:
        f = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in f})


@dataclass
class RenderManifest:
    manifest_id: str = ""
    plan_id: str = ""
    run_id: str = ""
    project_id: str = ""
    resolution: dict = field(default_factory=lambda: {"width": 720, "height": 1280})
    aspect_ratio: str = "9:16"
    fps: int = 30
    audio_source_path: str = ""     # 后端内部使用
    audio_policy: str = "reuse_original"
    audio_offset: float = 0.0
    items: list = field(default_factory=list)  # list[RenderManifestItem]
    status: str = "pending"
    output_asset_id: str = ""
    output_path: str = ""           # 后端内部使用
    created_at: int = 0

    def to_dict(self) -> dict:
        d = {
            "manifest_id": self.manifest_id,
            "plan_id": self.plan_id,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "resolution": self.resolution,
            "aspect_ratio": self.aspect_ratio,
            "fps": self.fps,
            "audio_policy": self.audio_policy,
            "audio_offset": self.audio_offset,
            "items": [i.to_dict() if isinstance(i, RenderManifestItem) else i for i in self.items],
            "status": self.status,
            "output_asset_id": self.output_asset_id,
            "created_at": self.created_at,
        }
        return d

    @classmethod
    def from_dict(cls, d: dict) -> RenderManifest:
        raw_items = d.get("items", [])
        items = []
        for i in raw_items:
            if isinstance(i, dict):
                items.append(RenderManifestItem.from_dict(i))
            elif isinstance(i, RenderManifestItem):
                items.append(i)
        return cls(
            manifest_id=d.get("manifest_id", _new_id()),
            plan_id=d.get("plan_id", ""),
            run_id=d.get("run_id", ""),
            project_id=d.get("project_id", ""),
            resolution=d.get("resolution", {"width": 720, "height": 1280}),
            aspect_ratio=d.get("aspect_ratio", "9:16"),
            fps=d.get("fps", 30),
            audio_source_path=d.get("audio_source_path", ""),
            audio_policy=d.get("audio_policy", "reuse_original"),
            audio_offset=d.get("audio_offset", 0.0),
            items=items,
            status=d.get("status", "pending"),
            output_asset_id=d.get("output_asset_id", ""),
            output_path=d.get("output_path", ""),
            created_at=d.get("created_at", _now()),
        )


# ──────────────────────────────────────────────────────────────
#  8. WorkflowRunState — 工作流运行状态
# ──────────────────────────────────────────────────────────────

@dataclass
class WorkflowRunState:
    run_id: str = ""
    project_id: str = ""
    plan_id: str = ""
    state: str = "UPLOADED"
    previous_state: str = ""
    confirmed: bool = False
    analysis_id: str = ""
    manifest_id: str = ""
    shot_jobs: list = field(default_factory=list)  # list[ShotJob]
    error_message: str = ""
    error_shot_id: str = ""
    created_at: int = 0
    updated_at: int = 0
    record_path: str = ""

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d.pop("record_path", None)
        d["shot_jobs"] = [j.to_dict() if isinstance(j, ShotJob) else j for j in self.shot_jobs]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> WorkflowRunState:
        raw_jobs = d.get("shot_jobs", [])
        jobs = []
        for j in raw_jobs:
            if isinstance(j, dict):
                jobs.append(ShotJob.from_dict(j))
            elif isinstance(j, ShotJob):
                jobs.append(j)
        return cls(
            run_id=d.get("run_id", _new_id()),
            project_id=d.get("project_id", ""),
            plan_id=d.get("plan_id", ""),
            state=d.get("state", "UPLOADED"),
            previous_state=d.get("previous_state", ""),
            confirmed=d.get("confirmed", False),
            analysis_id=d.get("analysis_id", ""),
            manifest_id=d.get("manifest_id", ""),
            shot_jobs=jobs,
            error_message=d.get("error_message", ""),
            error_shot_id=d.get("error_shot_id", ""),
            created_at=d.get("created_at", _now()),
            updated_at=d.get("updated_at", _now()),
            record_path=d.get("record_path", ""),
        )


# ──────────────────────────────────────────────────────────────
#  辅助：从现有 plan dict 提取 ShotDecision 列表
# ──────────────────────────────────────────────────────────────

def shots_from_legacy_plan(plan: dict) -> list:
    """从现有 fission.py 的 plan dict 提取 ShotDecision 列表。

    兼容旧格式：plan["variants"][i]["timeline"] 中每个 shot dict。
    """
    decisions = []
    for variant in plan.get("variants", plan.get("versions", [])):
        timeline = variant.get("timeline", variant.get("shots", []))
        for shot in timeline:
            action = ACTION_REUSE
            operation = shot.get("operation", "keep")
            if operation in ("replace_visual", "replace_material", "replace_avatar", "replace_hook", "insert_preroll", "remix_visual"):
                action = ACTION_GENERATE
            elif operation == "insert_preroll":
                action = ACTION_INSERT
            elif operation == "keep":
                action = ACTION_REUSE

            decisions.append(ShotDecision(
                shot_id=shot.get("shot_id", ""),
                start_time=shot.get("start_time", shot.get("start", 0.0)),
                end_time=shot.get("end_time", shot.get("end", 0.0)),
                duration_seconds=shot.get("duration_seconds", shot.get("duration", 0.0)),
                visual_description=shot.get("prompt", shot.get("description", "")),
                story_role=shot.get("role", ""),
                strategy=plan.get("strategy", ""),
                action=action,
                keep_items=[shot.get("reason", "")] if action == ACTION_REUSE else [],
                replace_items=[operation] if action != ACTION_REUSE else [],
                positive_generation_target=shot.get("prompt", ""),
                audio_strategy=shot.get("audio_policy", "keep_original"),
                status=SHOT_PENDING if action == ACTION_GENERATE else SHOT_REUSE_ORIGINAL,
                failure_reason=shot.get("failure_reason", ""),
                generation_mode=plan.get("strategy", ""),
            ))
    return decisions


# ──────────────────────────────────────────────────────────────
#  8. ProductBrief — 一键复刻产品理解（通用，禁止写死任何产品）
# ──────────────────────────────────────────────────────────────

@dataclass
class ProductBrief:
    """通用产品理解结果，由产品图+标题+文案推导，不硬编码任何特定产品。"""
    category: str = ""
    identity: str = ""
    appearance: str = ""
    selling_points: list = field(default_factory=list)
    usage: str = ""
    target_audience: str = ""
    required_elements: list = field(default_factory=list)
    forbidden_elements: list = field(default_factory=list)
    visual_direction: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ProductBrief":
        f = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in f})


# ──────────────────────────────────────────────────────────────
#  9. RewrittenScript — 一键复刻脚本重写结果
# ──────────────────────────────────────────────────────────────

@dataclass
class NarrationSegment:
    """单镜头口播/字幕段落 + 新画面视觉字段，长度适配镜头时间段。"""
    shot_id: str = ""
    dialogue: str = ""
    subtitle: str = ""
    start: float = 0.0
    end: float = 0.0
    # 新画面视觉字段（由重写脚本重新设计，不照抄参考镜头）
    new_scene_description: str = ""
    subject_action: str = ""
    product_state: str = ""
    shot_size: str = ""
    composition: str = ""
    camera_movement: str = ""
    transition: str = ""
    visual_change: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "NarrationSegment":
        f = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in f})


@dataclass
class RewrittenScript:
    """完全重写的新脚本：标题、钩子、正文、CTA + 逐镜头口播段落。"""
    title: str = ""
    hook: str = ""
    body: str = ""
    cta: str = ""
    narration_segments: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "hook": self.hook,
            "body": self.body,
            "cta": self.cta,
            "narration_segments": [s.to_dict() if isinstance(s, NarrationSegment) else s
                                    for s in self.narration_segments],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "RewrittenScript":
        d = d or {}
        segs = []
        for s in d.get("narration_segments", []):
            segs.append(NarrationSegment.from_dict(s) if isinstance(s, dict) else s)
        return cls(
            title=d.get("title", ""),
            hook=d.get("hook", ""),
            body=d.get("body", ""),
            cta=d.get("cta", ""),
            narration_segments=segs,
        )
