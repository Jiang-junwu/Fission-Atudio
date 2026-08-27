#!/usr/bin/env python3
"""Schema 校验工具：验证 ShotDecision 和 RewritePlan 的必填字段完整性。

用法：python scripts/validate_schema.py <plan_json_file>
退出码：0 = 通过，1 = 校验失败
"""
import json
import sys
import os

# 脚本位于 skills/viral-video-fission/scripts/，项目根在往上三级
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))

from modules.schema import (
    ShotDecision, RewritePlan, PlanVersion,
    ACTION_REUSE, ACTION_GENERATE, ACTION_INSERT,
    VALID_ACTIONS, VALID_SHOT_STATUSES,
)

# Skill 契约中定义但 schema.py 尚未收录的额外状态
SKILL_EXTRA_STATUSES = {"submission_unknown", "needs_analysis", "needs_input"}
ALL_VALID_STATUSES = VALID_SHOT_STATUSES | SKILL_EXTRA_STATUSES

# 阻断状态：不得被标记为 reuse_original 成功，也不得用 reuse 掩盖
BLOCKING_STATUSES = {
    "needs_input", "needs_analysis", "analysis_failed", "needs_retry",
    "submission_unknown", "failed",
}

REQUIRED_SHOT_FIELDS = [
    "shot_id", "start_time", "end_time",
    "visual_description", "story_role", "strategy", "action",
    "audio_strategy", "subtitle_strategy",
    "estimated_task_count", "status",
]

# 仅 generate/insert 镜头要求非空
GENERATION_REQUIRED_FIELDS = ["positive_generation_target", "provider"]

OPTIONAL_FIELDS = {"failure_reason", "task_id", "output_asset_id", "model"}

# generate/insert 视频生成唯一合法 provider
VIDEO_PROVIDER = "picospark_video"

# ShotDecision.strategy（primary_strategy）只允许七种原子策略。
# auto_rewrite 是主控自动化能力（PlanVersion.workflow_mode），不是原子策略，
# 不得作为 ShotDecision.strategy。
VALID_PRIMARY_STRATEGIES = {
    "replace", "material", "avatar", "hook", "remix", "expand", "rebuild",
}


def validate_shot(shot: ShotDecision) -> list:
    errors = []
    for field_name in REQUIRED_SHOT_FIELDS:
        val = getattr(shot, field_name, None)
        if val is None or val == "":
            if field_name not in OPTIONAL_FIELDS:
                errors.append(f"  shot {shot.shot_id}: 缺少必填字段 {field_name}")

    # generate/insert 镜头需要正向目标和 provider
    if shot.action in (ACTION_GENERATE, ACTION_INSERT):
        for field_name in GENERATION_REQUIRED_FIELDS:
            val = getattr(shot, field_name, None)
            if val is None or val == "":
                errors.append(f"  shot {shot.shot_id}: {shot.action} 镜头缺少必填字段 {field_name}")

    # action 有效性
    if shot.action not in VALID_ACTIONS:
        errors.append(f"  shot {shot.shot_id}: action '{shot.action}' 不在 {VALID_ACTIONS}")

    # strategy（primary_strategy）有效性：只允许七种原子策略，拒绝 auto_rewrite 和未知 strategy
    if shot.strategy not in VALID_PRIMARY_STRATEGIES:
        errors.append(
            f"  shot {shot.shot_id}: strategy '{shot.strategy}' 不在七种原子策略中 "
            f"{sorted(VALID_PRIMARY_STRATEGIES)}（auto_rewrite 不得作为 primary_strategy）"
        )

    # rebuild 策略约束：必须 action=generate、provider=picospark_video、estimated_task_count=1
    if shot.strategy == "rebuild":
        if shot.action != ACTION_GENERATE:
            errors.append(
                f"  shot {shot.shot_id}: rebuild 策略必须 action=generate，"
                f"当前 {shot.action}"
            )
        if not shot.provider or shot.provider != VIDEO_PROVIDER:
            errors.append(
                f"  shot {shot.shot_id}: rebuild 策略 provider 必须为 "
                f"{VIDEO_PROVIDER}，当前 {shot.provider}"
            )
        if shot.estimated_task_count != 1:
            errors.append(
                f"  shot {shot.shot_id}: rebuild 策略 estimated_task_count 必须为 1，"
                f"当前 {shot.estimated_task_count}"
            )
        # rebuild 不得伪装 reuse_original：分析/输入阻断应保持阻断状态
        if shot.status == "reuse_original":
            errors.append(
                f"  shot {shot.shot_id}: rebuild 不得标记为 reuse_original，"
                f"应重新生成或保持阻断状态"
            )

    # status 有效性（含 Skill 契约额外状态，不得接受文档未定义的状态）
    if shot.status not in ALL_VALID_STATUSES:
        errors.append(f"  shot {shot.shot_id}: status '{shot.status}' 不在有效状态集合")

    # action=generate 只允许 1 个付费任务
    if shot.action == ACTION_GENERATE and shot.estimated_task_count != 1:
        errors.append(
            f"  shot {shot.shot_id}: generate 镜头 estimated_task_count 必须为 1，"
            f"当前 {shot.estimated_task_count}"
        )

    # action=reuse 不得产生视频任务
    if shot.action == ACTION_REUSE and shot.estimated_task_count != 0:
        errors.append(
            f"  shot {shot.shot_id}: reuse 镜头不得产生视频任务，"
            f"estimated_task_count 当前 {shot.estimated_task_count}"
        )

    # action=insert 只允许 1 个任务
    if shot.action == ACTION_INSERT and shot.estimated_task_count != 1:
        errors.append(
            f"  shot {shot.shot_id}: insert 镜头 estimated_task_count 必须为 1，"
            f"当前 {shot.estimated_task_count}"
        )

    # strategy=remix 不得产生视频任务（remix 用 FFmpeg 重剪）
    if shot.strategy == "remix" and shot.estimated_task_count != 0:
        errors.append(
            f"  shot {shot.shot_id}: remix 策略不得产生视频任务，"
            f"estimated_task_count 当前 {shot.estimated_task_count}"
        )

    # action=reuse 且处于阻断状态时必须报错，不能借 reuse 掩盖阻断状态
    if shot.action == ACTION_REUSE and shot.status in BLOCKING_STATUSES:
        errors.append(
            f"  shot {shot.shot_id}: reuse 不得掩盖阻断状态 "
            f"({shot.status})，应先解决阻断原因"
        )

    # status=reuse_original 且 failure_reason 非空时必须报错
    if shot.status == "reuse_original" and shot.failure_reason and shot.failure_reason.strip():
        errors.append(
            f"  shot {shot.shot_id}: 有 failure_reason 但标记为 reuse_original 成功"
        )

    # generate/insert 视频生成 provider 只能是 picospark_video
    if shot.action in (ACTION_GENERATE, ACTION_INSERT):
        if shot.provider and shot.provider != VIDEO_PROVIDER:
            errors.append(
                f"  shot {shot.shot_id}: {shot.action} 视频生成 provider 只能是 "
                f"{VIDEO_PROVIDER}，当前 {shot.provider}"
            )

    return errors


def validate_plan(plan_dict: dict) -> list:
    errors = []
    plan = RewritePlan.from_dict(plan_dict)
    if not plan.versions:
        errors.append("计划缺少 versions")
        return errors
    for version in plan.versions:
        for shot in version.shots:
            errors.extend(validate_shot(shot))
    return errors


def main():
    if len(sys.argv) < 2:
        print("用法: python scripts/validate_schema.py <plan_json_file>")
        sys.exit(1)
    path = sys.argv[1]
    with open(path, "r", encoding="utf-8") as f:
        plan_dict = json.load(f)
    errors = validate_plan(plan_dict)
    if errors:
        print("校验失败：")
        for e in errors:
            print(e)
        sys.exit(1)
    print("校验通过：所有 ShotDecision 字段完整")
    sys.exit(0)


if __name__ == "__main__":
    main()
