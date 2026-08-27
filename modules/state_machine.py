"""工作流状态机：显式状态定义与转换规则。

状态流转：
  UPLOADED → ANALYZING → PLAN_READY → AWAITING_CONFIRMATION →
  PREPARING_REFERENCES → GENERATING → EDITING → QUALITY_CHECKING → COMPLETED

异常状态：PAUSED / FAILED / PARTIAL_SUCCESS

关键约束：
  - 只有用户确认后的有效计划才能进入 GENERATING 阶段。
  - 分析失败（ANALYZING → FAILED）不会回退成复用原片并标记成功。
  - 任何非 COMPLETED 的终止状态都不允许伪装成功。
"""

from __future__ import annotations

import json
import os
import time

# ── 正常流转状态 ──────────────────────────────────────────────
UPLOADED = "UPLOADED"
ANALYZING = "ANALYZING"
PLAN_READY = "PLAN_READY"
AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
PREPARING_REFERENCES = "PREPARING_REFERENCES"
GENERATING = "GENERATING"
EDITING = "EDITING"
QUALITY_CHECKING = "QUALITY_CHECKING"
COMPLETED = "COMPLETED"

# ── 异常状态 ──────────────────────────────────────────────────
PAUSED = "PAUSED"
FAILED = "FAILED"
PARTIAL_SUCCESS = "PARTIAL_SUCCESS"

# ── 终态集合 ──────────────────────────────────────────────────
TERMINAL_STATES = {COMPLETED, FAILED, PARTIAL_SUCCESS}

# ── 全部状态 ──────────────────────────────────────────────────
ALL_STATES = {
    UPLOADED, ANALYZING, PLAN_READY, AWAITING_CONFIRMATION,
    PREPARING_REFERENCES, GENERATING, EDITING, QUALITY_CHECKING,
    COMPLETED, PAUSED, FAILED, PARTIAL_SUCCESS,
}

# ── 合法转换表（from → set of allowed targets）──────────────
TRANSITIONS: dict[str, set[str]] = {
    UPLOADED: {ANALYZING, FAILED, PAUSED},
    ANALYZING: {PLAN_READY, FAILED, PAUSED, UPLOADED},
    PLAN_READY: {AWAITING_CONFIRMATION, FAILED, PAUSED, PLAN_READY},
    AWAITING_CONFIRMATION: {PREPARING_REFERENCES, PLAN_READY, FAILED, PAUSED},
    PREPARING_REFERENCES: {GENERATING, AWAITING_CONFIRMATION, FAILED, PAUSED},
    GENERATING: {EDITING, FAILED, PARTIAL_SUCCESS, PAUSED},
    EDITING: {QUALITY_CHECKING, FAILED, PARTIAL_SUCCESS, PAUSED, EDITING},
    QUALITY_CHECKING: {COMPLETED, EDITING, FAILED, PARTIAL_SUCCESS, PAUSED},
    COMPLETED: set(),   # 终态
    PAUSED: {UPLOADED, ANALYZING, PLAN_READY, AWAITING_CONFIRMATION,
             PREPARING_REFERENCES, GENERATING, EDITING, QUALITY_CHECKING, FAILED},
    FAILED: set(),      # 终态
    PARTIAL_SUCCESS: {EDITING, QUALITY_CHECKING, COMPLETED, FAILED, PAUSED},
}

# ── rebuild（一键复刻）状态机 ─────────────────────────────────
# draft → analyzing → script_ready → awaiting_confirmation →
# image_generating → video_generating → rendering → completed/failed
RB_DRAFT = "draft"
RB_ANALYZING = "analyzing"
RB_SCRIPT_READY = "script_ready"
RB_AWAITING_CONFIRMATION = "awaiting_confirmation"
RB_IMAGE_GENERATING = "image_generating"
RB_VIDEO_GENERATING = "video_generating"
RB_RENDERING = "rendering"
RB_COMPLETED = "completed"
RB_FAILED = "failed"

RB_TERMINAL_STATES = {RB_COMPLETED, RB_FAILED}
RB_ALL_STATES = {
    RB_DRAFT, RB_ANALYZING, RB_SCRIPT_READY, RB_AWAITING_CONFIRMATION,
    RB_IMAGE_GENERATING, RB_VIDEO_GENERATING, RB_RENDERING,
    RB_COMPLETED, RB_FAILED,
}
RB_TRANSITIONS: dict[str, set[str]] = {
    RB_DRAFT: {RB_ANALYZING, RB_FAILED},
    RB_ANALYZING: {RB_SCRIPT_READY, RB_FAILED, RB_DRAFT},
    RB_SCRIPT_READY: {RB_AWAITING_CONFIRMATION, RB_FAILED, RB_ANALYZING},
    RB_AWAITING_CONFIRMATION: {RB_IMAGE_GENERATING, RB_SCRIPT_READY, RB_FAILED},
    RB_IMAGE_GENERATING: {RB_VIDEO_GENERATING, RB_FAILED, RB_AWAITING_CONFIRMATION},
    RB_VIDEO_GENERATING: {RB_RENDERING, RB_FAILED, RB_IMAGE_GENERATING},
    RB_RENDERING: {RB_COMPLETED, RB_FAILED, RB_VIDEO_GENERATING},
    RB_COMPLETED: set(),
    RB_FAILED: set(),
}


def rb_can_enter_generation(run_state) -> bool:
    """rebuild 流程进入生成阶段的前置条件：必须已确认。"""
    return getattr(run_state, "confirmed", False) is True


def rb_transition(current: str, target: str, run_state=None) -> str:
    """rebuild 状态机转换校验。"""
    if target not in RB_ALL_STATES:
        raise StateTransitionError(f"rebuild 未知状态: {target}")
    if current not in RB_ALL_STATES:
        raise StateTransitionError(f"rebuild 未知当前状态: {current}")
    if current == target:
        return target
    allowed = RB_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise StateTransitionError(
            f"rebuild 非法转换: {current} → {target}（允许: {sorted(allowed) or '终态'}）"
        )
    if target in (RB_IMAGE_GENERATING, RB_VIDEO_GENERATING) and run_state is not None:
        if not rb_can_enter_generation(run_state):
            raise StateTransitionError(
                "进入生成阶段需要用户确认（confirmed=True），不允许跳过确认直接生成"
            )
    return target


def rb_can_transition(current: str, target: str) -> bool:
    if current == target:
        return True
    return target in RB_TRANSITIONS.get(current, set())

# ── 进入 GENERATING 的前置条件 ───────────────────────────────
# 只有 confirmed=True 的有效计划才能进入 GENERATING
def _can_enter_generating(run_state) -> bool:
    """检查是否满足进入 GENERATING 的前置条件。"""
    return getattr(run_state, "confirmed", False) is True


class StateTransitionError(Exception):
    """非法状态转换。"""


def transition(current: str, target: str, run_state=None) -> str:
    """尝试从 current 转换到 target。

    返回 target 状态字符串。
    如果转换非法，抛出 StateTransitionError。
    如果 target == GENERATING 且 run_state 未确认，抛出 StateTransitionError。
    """
    if target not in ALL_STATES:
        raise StateTransitionError(f"未知状态: {target}")
    if current not in ALL_STATES:
        raise StateTransitionError(f"未知当前状态: {current}")
    if current == target:
        return target
    allowed = TRANSITIONS.get(current, set())
    if target not in allowed:
        raise StateTransitionError(
            f"非法转换: {current} → {target}（允许: {sorted(allowed) or '终态'}）"
        )
    # GENERATING 前置条件：必须已确认
    if target == GENERATING and run_state is not None:
        if not _can_enter_generating(run_state):
            raise StateTransitionError(
                "进入 GENERATING 需要用户确认后的有效计划（confirmed=True），"
                "不允许跳过确认直接生成"
            )
    return target


def can_transition(current: str, target: str) -> bool:
    """检查转换是否合法（不含前置条件检查）。"""
    if current == target:
        return True
    return target in TRANSITIONS.get(current, set())


def is_terminal(state: str) -> bool:
    return state in TERMINAL_STATES


def is_failure_state(state: str) -> bool:
    return state in (FAILED,)


def is_partial(state: str) -> bool:
    return state in (PARTIAL_SUCCESS,)


# ── 持久化 ────────────────────────────────────────────────────

def save_run_state(run_state, record_path: str) -> None:
    """原子写入 run_state 到 JSON 文件，服务重启后可恢复。"""
    os.makedirs(os.path.dirname(record_path) or ".", exist_ok=True)
    data = run_state.to_dict()
    data["updated_at"] = int(time.time())
    tmp = record_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    # 验证写入完整后替换
    with open(tmp, "r", encoding="utf-8") as f:
        json.load(f)  # 验证可读
    os.replace(tmp, record_path)


def load_run_state(record_path: str):
    """从 JSON 文件恢复 run_state。返回 WorkflowRunState 或 None。"""
    if not os.path.exists(record_path):
        return None
    try:
        with open(record_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        from modules.schema import WorkflowRunState
        return WorkflowRunState.from_dict(data)
    except (json.JSONDecodeError, OSError, KeyError):
        return None


def advance(run_state, target: str, record_path: str = "") -> str:
    """安全推进状态并持久化。返回新状态。"""
    new_state = transition(run_state.state, target, run_state)
    run_state.previous_state = run_state.state
    run_state.state = new_state
    run_state.updated_at = int(time.time())
    if record_path:
        run_state.record_path = record_path
        save_run_state(run_state, record_path)
    return new_state
