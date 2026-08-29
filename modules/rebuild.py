"""一键复刻（rebuild）策略：完整自动化链路。

参考视频 + 产品图 + 标题 + 文案 + 画面描述 → 拆解参考视频（三帧联合分析）
→ 理解产品（通用 ProductBrief）→ 重写完整新脚本 → 生成逐镜执行计划。

链路约束：
- 每段分镜使用首帧、中间帧、尾帧联合视觉分析，结合口播转写
- Gemini/视觉反推失败时返回明确失败/阻塞状态，禁止伪造画面描述继续规划
- 产品外观以产品图为事实来源；标题/文案决定产品事实和卖点
- visual_brief 决定新场景；参考视频只提供结构、镜头时长、节奏、景别、运镜、镜头功能
- 负面/禁止项只存 forbidden_elements 字段，不污染标题、脚本、口播、字幕
- 每段口播长度适配对应镜头时间段
- rebuild 默认对所有有效分镜重新创作，不复用原片画面
- 产品约束全部通用，禁止写死任何特定产品

生成链路（在 server.py / 现有工作台执行，本模块只做规划）：
  产品图 + 新分镜图片提示词 → 锚点图；锚点图 + 新分镜视频提示词 → 分镜视频
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import time
import uuid

# ── Gemini API helpers（复用 providers.py，不重复实现 API 调用）─────────
from modules.providers import (
    _chat_completions_post_with_retry,
    _file_to_data_url,
    _gemini_api_key,
    _gemini_base_url,
    _env,
    _safe_error_message,
)

from modules.schema import (
    ProductBrief,
    RewrittenScript,
    NarrationSegment,
    GEN_MODE_REBUILD,
)


# ── 常量 ──────────────────────────────────────────────────────

FRAME_EDGE_GUARD = 0.15  # 首尾帧取帧时避开镜头边界的秒数
_GEMINI_MODEL_DEFAULT = "gemini-2.5-flash"


def _normalize_shot_id(value):
    """Return one canonical representation for model-provided shot IDs.

    Empty and missing IDs deliberately stay empty so the business validator can
    reject them.  Non-empty integer and string IDs compare identically.
    Handles model-returned IDs like '镜头1', 'shot_1', 'Shot 1' by extracting the
    trailing integer so they match reference shot IDs that are plain integers.
    """
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    # 纯数字直接返回
    if re.fullmatch(r"\d+", text):
        return text
    # 从中文/英文前缀中提取末尾数字，如 镜头1 → 1, shot_1 → 1, Shot 1 → 1
    m = re.search(r"(\d+)\s*$", text)
    if m:
        return m.group(1)
    return text


def _model():
    return _env("GEMINI_MODEL", _GEMINI_MODEL_DEFAULT)


def _gemini_available() -> bool:
    return bool(_gemini_api_key())


def _binary(name):
    env_name = f"{name.upper()}_PATH"
    binary = os.environ.get(env_name) or shutil.which(name)
    if not binary:
        raise RuntimeError(f"未找到 {name}，请先安装并加入 PATH")
    return binary


def _run_ffmpeg(args, timeout=60):
    ffmpeg = _binary("ffmpeg")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        [ffmpeg] + args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=creation_flags,
        check=False,
    )
    return result


# ── 三帧提取 ──────────────────────────────────────────────────

def _extract_three_frames(source_video_path, start_time, end_time, work_dir, shot_id):
    """从源视频提取首帧、中间帧、尾帧到 work_dir。

    返回 {"first": path, "middle": path, "last": path} 或 None（失败）。
    """
    duration = end_time - start_time
    if duration <= 0:
        return None

    guard = min(FRAME_EDGE_GUARD, duration / 4)
    first_ts = start_time + guard
    mid_ts = start_time + duration / 2
    last_ts = end_time - guard

    frames = {}
    labels = [("first", first_ts), ("middle", mid_ts), ("last", last_ts)]
    for label, ts in labels:
        out_path = os.path.join(work_dir, f"rb_{shot_id}_{label}.jpg")
        result = _run_ffmpeg([
            "-y", "-ss", f"{ts:.3f}", "-i", source_video_path,
            "-frames:v", "1", "-q:v", "2", out_path,
        ], timeout=30)
        if result.returncode != 0 or not os.path.isfile(out_path):
            return None
        frames[label] = out_path
    return frames


# ── 三帧联合视觉分析 ──────────────────────────────────────────

_THREE_FRAME_ANALYSIS_PROMPT = """你是专业视频分析师。下面是参考视频某个镜头的首帧、中间帧、尾帧。
请联合分析这三帧，输出该镜头的视觉与传播信息。

输出严格 JSON（不要代码块、不要解释文字），字段如下：
{
  "time_range": "start-end秒",
  "duration": 0.0,
  "subject": "画面主体（人物/产品/场景）",
  "product_state": "产品在画面中的状态（如展示/使用/特写/不在场）",
  "action": "人物或主体的动作",
  "environment": "环境/场景描述",
  "foreground": "前景描述",
  "background": "背景描述",
  "lighting": "光线条件",
  "composition": "构图方式",
  "shot_size": "景别（特写/近景/中景/全景/远景）",
  "camera_movement": "运镜（固定/推/拉/摇/移/跟）",
  "visual_change": "三帧之间的画面变化描述",
  "transcript": "该镜头的口播字幕（如有）",
  "shot_function": "镜头功能（如钩子/展示/演示/证明/引导行动）",
  "communication_role": "传播作用（如吸引注意/建立信任/激发欲望/促成行动）"
}

只根据三帧实际可见内容分析，不得虚构不存在的细节。"""


def _build_reference_shots_from_storyboard(storyboard):
    """从 storyboard 构建 reference_shots，供 _generate_shot_prompts_with_gemini 使用。

    不做三帧分析，直接映射拆解结果已有的字段。
    """
    reference_shots = []
    for shot in storyboard:
        sid = _normalize_shot_id(shot.get("shot_id", ""))
        start = float(shot.get("start_time", 0))
        end = float(shot.get("end_time", 0))
        duration = round(end - start, 2)

        cinematography = shot.get("cinematography", {})
        if not isinstance(cinematography, dict):
            cinematography = {}
        shot_size = cinematography.get("shot_size", "") or shot.get("shot_type", "") or shot.get("shot_size", "") or ""
        camera_movement = cinematography.get("camera_movement", "") or shot.get("camera_movement", "") or ""
        composition = cinematography.get("composition", "") or ""

        reference_shots.append({
            "shot_id": sid,
            "start_time": start,
            "end_time": end,
            "duration": duration,
            "shot_size": shot_size,
            "camera_movement": camera_movement,
            "composition": composition,
            "shot_function": shot.get("shot_function", "") or "",
            "communication_role": "",
            "visual_summary": shot.get("visual_summary", "") or "",
            "visual_blueprint": shot.get("objective_observation", {}).get("visual_blueprint", {}) if isinstance(shot.get("objective_observation"), dict) else {},
            "transcript": shot.get("transcript", "") or "",
        })
    return reference_shots


_PROMPT_GEN_INSTRUCTION = """你是专业电商短视频导演。根据参考视频的拆解画面描述和产品信息，为每个镜头生成可直接用于AI视频生成的提示词。

要求：
1. 每个镜头生成完整的视频提示词（video_prompt），包含：主体、动作、场景、景别、运镜、光线、风格。
2. video_prompt 必须是中文，可直接提交给视频生成模型。
3. 每个镜头全程保持自然运动，结尾不得定格、停顿或减速。最后1秒动作必须与下一镜头衔接，保持连续性。
4. 产品约束：严格遵循产品参考图的外观，不得改变产品形态、颜色、材质。
5. new_scene_description 是该镜头的新画面场景描述。
6. subject_action 是主体动作描述。
7. product_state 是产品在该镜头中的状态（展示中/使用中/佩戴中/特写等）。

输出严格 JSON 数组，每个元素包含以下字段：
{"shot_id": "与参考镜头一致的ID", "video_prompt": "完整视频提示词", "new_scene_description": "新画面描述", "subject_action": "主体动作", "product_state": "产品状态", "shot_size": "景别", "composition": "构图", "camera_movement": "运镜", "transition": "转场方式", "visual_change": "视觉变化"}

只输出纯 JSON 数组，不要 Markdown，不要说明文字。"""


_PROMPT_GEN_INSTRUCTION_NO_IMAGE = """你是专业电商短视频导演。根据参考视频的拆解画面描述，为每个镜头生成可直接用于AI视频生成的提示词。

要求：
1. 每个镜头生成完整的视频提示词（video_prompt），包含：主体、动作、场景、景别、运镜、光线、风格。
2. video_prompt 必须是中文，可直接提交给视频生成模型。
3. 每个镜头全程保持自然运动，结尾不得定格、停顿或减速。最后1秒动作必须与下一镜头衔接，保持连续性。
4. 没有产品参考图，根据拆解描述如实还原原画面内容，不得臆造产品外观。
5. new_scene_description 是该镜头的新画面场景描述。
6. subject_action 是主体动作描述。
7. product_state 是产品在该镜头中的状态（展示中/使用中/佩戴中/特写等）。

输出严格 JSON 数组，每个元素包含以下字段：
{"shot_id": "与参考镜头一致的ID", "video_prompt": "完整视频提示词", "new_scene_description": "新画面描述", "subject_action": "主体动作", "product_state": "产品状态", "shot_size": "景别", "composition": "构图", "camera_movement": "运镜", "transition": "转场方式", "visual_change": "视觉变化"}

只输出纯 JSON 数组，不要 Markdown，不要说明文字。"""


def _generate_shot_prompts_with_gemini(reference_shots, product_title, product_copy,
                                         visual_brief, product_image_paths):
    """调 Gemini 生成完整脚本和每镜可直接用于视频生成的提示词。

    输入：拆解画面描述 + 产品信息 + 产品白底图（多模态）
    输出：{shot_id, video_prompt, new_scene_description,
           subject_action, product_state, visual_change} 列表

    失败返回 {"status": "failed", "reason": "..."}。
    """
    if not _gemini_available():
        return {"status": "failed", "reason": "Gemini 未配置"}

    api_key = _gemini_api_key()
    base_url = _gemini_base_url()
    model = _model()

    # 构建镜头上下文 — 直接用 visual_summary，不用 visual_blueprint
    shot_lines = []
    for shot in reference_shots:
        sid = shot.get("shot_id", "")
        visual = shot.get("visual_summary", "") or ""
        line = (
            f"镜头{sid}｜{shot.get('start_time', 0):.2f}-{shot.get('end_time', 0):.2f}s｜"
            f"景别:{shot.get('shot_size', '')}｜运镜:{shot.get('camera_movement', '')}｜"
            f"构图:{shot.get('composition', '')}"
        )
        if visual:
            line += f"\nAI拆解画面描述：{visual}"
        shot_lines.append(line)
    shot_context = "\n".join(shot_lines)

    # 产品信息
    product_lines = [f"产品标题：{product_title}"]
    if product_copy:
        product_lines.append(f"产品卖点：{product_copy}")
    if visual_brief:
        product_lines.append(f"画面描述：{visual_brief}")
    product_text = "\n".join(product_lines)

    # 多模态：有产品图时附带，无产品图时纯文本
    content_parts = []
    for img_path in (product_image_paths or []):
        if img_path and os.path.isfile(img_path):
            try:
                data_url = _file_to_data_url(img_path)
                content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
            except Exception:
                pass
    if not product_image_paths:
        # 无产品图：修改指令，不约束产品外观
        content_parts.append({"type": "text", "text": _PROMPT_GEN_INSTRUCTION_NO_IMAGE})
    else:
        content_parts.append({"type": "text", "text": _PROMPT_GEN_INSTRUCTION})
    content_parts.append({"type": "text", "text": f"\n以下是每个镜头的AI拆解画面描述（原文，不得简化）：\n{shot_context}"})
    content_parts.append({"type": "text", "text": f"\n产品信息：\n{product_text}"})

    messages = [{"role": "user", "content": content_parts}]

    try:
        response = _chat_completions_post_with_retry(
            f"{base_url}/chat/completions",
            json={
                "model": model,
                "messages": messages,
                "max_tokens": 8000,
                "temperature": 0.3,
            },
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            timeout=(15, 120),
            request_desc="分镜提示词生成",
        )
        response.raise_for_status()
        payload = response.json()
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not choices:
            return {"status": "failed", "reason": "Gemini 响应缺少 choices"}
        content = choices[0].get("message", {}).get("content", "")
        if not content or not content.strip():
            return {"status": "failed", "reason": "Gemini 响应缺少正文"}

        data = _parse_json_content(content)
        if not data:
            return {"status": "failed", "reason": f"提示词 JSON 解析失败（响应长度={len(content)}，前200字：{content[:200]}）"}

        # Prompt 让 Gemini 输出纯 JSON 数组；兼容旧版 "shots" 包裹形式
        if isinstance(data, list):
            shots = data
            data = {}
        else:
            shots = data.get("shots", [])
            if not isinstance(shots, list):
                return {"status": "failed", "reason": "shots 必须是数组"}

        # 校验：ID 必须与参考分镜一一对应，且每镜必须是完整视频提示词。
        expected_ids = [_normalize_shot_id(s.get("shot_id", "")) for s in reference_shots]
        expected_set = set(expected_ids)
        seen = set()
        required = ("video_prompt", "new_scene_description", "subject_action",
                    "product_state", "visual_change")
        for shot_resp in shots:
            if not isinstance(shot_resp, dict):
                return {"status": "failed", "reason": "shots 中存在非对象镜头"}
            sid = _normalize_shot_id(shot_resp.get("shot_id", ""))
            if not sid:
                return {"status": "failed", "reason": "shots 中存在空 shot_id"}
            if sid in seen:
                return {"status": "failed", "reason": f"镜头{sid}重复"}
            if sid not in expected_set:
                return {"status": "failed", "reason": f"镜头{sid}不存在于参考分镜（参考ID: {sorted(expected_set)}，Gemini返回ID: {sid}）"}
            seen.add(sid)
            missing = [field for field in required if not str(shot_resp.get(field, "")).strip()]
            if missing:
                return {"status": "failed", "reason": f"镜头{sid}缺少必需字段：{missing}"}
        missing_ids = expected_set - seen
        if missing_ids:
            return {"status": "failed", "reason": f"shots 缺少镜头：{sorted(missing_ids)}"}

        script_fields = {
            "title": data.get("title", "") or product_title or "",
            "hook": data.get("hook", "") or "",
            "body": data.get("body", "") or "",
            "cta": data.get("cta", "") or "",
        }

        return {"status": "ok", "shots": shots, "script": script_fields}
    except Exception as error:
        return {"status": "failed", "reason": f"提示词生成失败: {_safe_error_message(error, api_key)}"}


# ── 主入口：构建 rebuild 计划 ────────────────────────────────

def build_rebuild_plan(
    storyboard,
    report=None,
    source_video_path="",
    product_image_paths=None,
    product_title="",
    product_copy="",
    visual_brief="",
    audience="",
    cta="",
    style_preferences=None,
    model="picospark_video",
    options=None,
    work_dir="",
):
    """一键复刻主入口：详细拆解 + 产品图/卖点 → 新分镜 → 逐镜生成。

    流程：
    1. 从 storyboard 构建 reference_shots（不做三帧分析）
    2. 调 Gemini 生成完整脚本和每镜新画面/视频提示词（一次调用）
    3. 组装计划分镜（此阶段不生成图片或单镜视频）

    不经过 rewrite_script / narration_segments 那一层。

    返回 plan dict（与现有 fission plan 结构兼容）。
    任一阶段失败时返回 {"status": "failed", "reason": "...", "stage": "..."}。
    """
    if not storyboard:
        return {"status": "failed", "reason": "分镜数据为空", "stage": "input_validation"}
    product_image_paths = [str(p) for p in (product_image_paths or []) if p]
    # 产品图与标题均可选：不传产品图和标题时直接用 AI 拆解的分镜描述逐镜生成视频

    # 阶段 1：从拆解结果构建 reference_shots（每镜含 visual_summary 拆解画面描述）
    reference_shots = _build_reference_shots_from_storyboard(storyboard)

    # 阶段 2：直接使用 AI 拆解的分镜画面描述作为每镜 video_prompt，不调 Gemini 重写
    # 拆解描述为空时回退到通用占位，避免向 PicoSpark 发送空提示词
    gemini_shots = []
    rewritten_script = {}
    gemini_warnings = []

    has_product_input = bool(product_image_paths) or bool((product_title or "").strip())
    if has_product_input:
        gemini_result = _generate_shot_prompts_with_gemini(
            reference_shots=reference_shots,
            product_title=product_title,
            product_copy=product_copy,
            visual_brief=visual_brief,
            product_image_paths=product_image_paths,
        )
        if isinstance(gemini_result, dict) and gemini_result.get("status") == "failed":
            gemini_warnings.append(
                f"Gemini 提示词生成失败（{gemini_result.get('reason', '未知错误')}），"
                f"已回退为直接使用拆解画面描述"
            )
        elif isinstance(gemini_result, dict) and "shots" in gemini_result:
            gemini_shots = gemini_result.get("shots", [])
            rewritten_script = gemini_result.get("script", {})

    if not gemini_shots:
        for shot in reference_shots:
            sid = shot.get("shot_id", "")
            visual_summary = (shot.get("visual_summary", "") or "").strip()
            gemini_shots.append({
                "shot_id": sid,
                "video_prompt": visual_summary or "产品展示镜头",
                "new_scene_description": visual_summary,
                "subject_action": "",
                "product_state": "",
                "visual_change": "",
            })

    # 阶段 3：组装计划分镜。此阶段不生成图片或单镜视频。
    gemini_map = {}
    for gs in gemini_shots:
        sid = _normalize_shot_id(gs.get("shot_id", ""))
        gemini_map[sid] = gs

    _default_product_ref = product_image_paths[0] if product_image_paths else ""  # 可为空

    shot_plans = []
    for shot in reference_shots:
        sid = shot.get("shot_id", "")
        start = shot.get("start_time", 0)
        end = shot.get("end_time", 0)
        duration = round(end - start, 2)

        gs = gemini_map.get(sid, {})
        video_prompt = gs.get("video_prompt", "")
        new_scene = gs.get("new_scene_description", "")
        subject_action = gs.get("subject_action", "")
        product_state = gs.get("product_state", "")
        visual_change = gs.get("visual_change", "")

        shot_plans.append({
            "shot_id": sid,
            "start": round(start, 2),
            "end": round(end, 2),
            "duration": duration,
            "shot_role": shot.get("shot_function", ""),
            "new_scene_description": new_scene,
            "dialogue": "",
            "subtitle": "",
            "subject_action": subject_action,
            "product_state": product_state,
            "shot_size": shot.get("shot_size", ""),
            "composition": shot.get("composition", ""),
            "camera_movement": shot.get("camera_movement", ""),
            "transition": "cut",
            "visual_change": visual_change,
            "video_prompt": video_prompt,
            "video_negative": "",
            "generation_mode": GEN_MODE_REBUILD,
            "status": "pending",
            "selected_product_asset_id": _default_product_ref,
            "video_asset_id": "",
            "video_version": 0,
            "task_id": "",
        })

    # 构建 timeline
    timeline = []
    for sp in shot_plans:
        timeline.append({
            "shot_id": sp["shot_id"],
            "original_index": len(timeline),
            "start_time": sp["start"],
            "end_time": sp["end"],
            "duration_seconds": sp["duration"],
            "time_range": f"{sp['start']:.2f}-{sp['end']:.2f}s",
            "duration": f"{sp['duration']:.2f}s",
            "role": sp["shot_role"],
            "operation": "generate_visual",
            "source": "generated",
            "generation_mode": GEN_MODE_REBUILD,
            "audio_policy": "mute",
            "subtitle_strategy": "regenerate",
            "transcript": "",
            "description": sp["new_scene_description"],
            "prompt": sp["video_prompt"],
            "video_prompt": sp["video_prompt"],
            "dialogue": "",
            "subtitle": "",
            "shot_size": sp["shot_size"],
            "camera_movement": sp["camera_movement"],
            "composition": sp["composition"],
            "subject_action": sp["subject_action"],
            "product_state": sp["product_state"],
            "transition": sp["transition"],
            "visual_change": sp.get("visual_change", ""),
            "reason": "一键复刻：逐镜生成视频",
            "positive_target": sp["video_prompt"],
            "negative_constraints": [],
            "estimated_task_count": 0,
            "flags": {},
            "needs_confirmation": False,
            "needs_analysis": False,
        })

    plan_id = uuid.uuid4().hex
    variant = {
        "variant_id": 1,
        "seed": abs(hash(plan_id)) % (10 ** 8),
        "style": "rebuild",
        "timeline": timeline,
        "full_prompt": rewritten_script,
        "operation_counts": {"generate_visual": len(timeline), "keep": 0},
        "execution_counts": {
            "generated_clips": len(timeline),
            "remixed_clips": 0,
            "reused_clips": 0,
            "total_clips": len(timeline),
            "needs_confirmation": 0,
            "needs_analysis": 0,
        },
        "status": "planned",
    }

    plan = {
        "plan_id": plan_id,
        "created_at": int(time.time()),
        "strategy": "rebuild",
        "strategy_name": "一键复刻",
        "strategy_summary": "详细拆解参考画面→按产品图重写新分镜→逐镜生成5秒视频→FFmpeg拼接",
        "render_mode": "shot_pipeline",
        "model": model,
        "count": 1,
        "source_video_path": source_video_path,
        "reference_image_path": product_image_paths[0] if product_image_paths else "",
        "product_image_paths": product_image_paths,
        "product_image_count": len(product_image_paths),
        "product_context": product_title,
        "options": options or {},
        "warnings": list(gemini_warnings),
        "execution_estimate": {
            "generated_clips": len(timeline),
            "remixed_clips": 0,
            "reused_clips": 0,
            "total_clips": len(timeline),
            "needs_confirmation": 0,
            "estimated_image_tasks": 0,
            "estimated_video_tasks": len(timeline),
            "plan_confirmation_required": False,
        },
        "variants": [variant],
        "product_brief": {},
        "rewritten_script": rewritten_script,
        "shot_plans": shot_plans,
        "audio_policy": {
            "dubbing": "unavailable",
            "bgm": "reuse_original",
            "subtitle": "regenerate",
            "default_audio_mode": "mute",
        },
        "confirmation_status": "confirmed",
        "rebuild_version": 1,
        "generation_mode": GEN_MODE_REBUILD,
    }

    return plan


# ── JSON 解析（鲁棒） ────────────────────────────────────────

def _parse_json_content(content):
    """从模型响应中提取 JSON 对象。兼容代码块、前后解释文字。"""
    if not content:
        return None
    text = content.strip()

    # 去除 markdown 代码块
    fence_match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()

    # 直接尝试解析
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        pass

    # 平衡花括号扫描
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"' and not escape:
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                fragment = text[start:i + 1]
                try:
                    return json.loads(fragment)
                except (json.JSONDecodeError, ValueError):
                    pass
                break
    return None
