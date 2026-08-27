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


def analyze_shot_three_frames(source_video_path, start_time, end_time, transcript, work_dir, shot_id):
    """对单个镜头执行首帧、中间帧、尾帧联合视觉分析。

    返回 {"status": "ok", "analysis": {...}} 或 {"status": "failed", "reason": "..."}。
    失败时返回明确失败状态，绝不伪造画面描述。
    """
    if not _gemini_available():
        return {"status": "failed", "reason": "Gemini 未配置，无法进行三帧联合视觉分析"}

    if not source_video_path or not os.path.isfile(source_video_path):
        return {"status": "failed", "reason": f"源视频不存在: {source_video_path}"}

    frames = _extract_three_frames(source_video_path, start_time, end_time, work_dir, shot_id)
    if not frames:
        return {"status": "failed", "reason": f"镜头 {shot_id} 三帧提取失败（ffmpeg 错误或源视频损坏）"}

    api_key = _gemini_api_key()
    base_url = _gemini_base_url()
    model = _model()

    content_parts = []
    for label in ("first", "middle", "last"):
        path = frames[label]
        try:
            data_url = _file_to_data_url(path)
        except Exception as error:
            return {"status": "failed", "reason": f"读取{label}帧失败: {_safe_error_message(error, api_key)}"}
        content_parts.append({"type": "text", "text": f"这是{label}帧（{'首帧' if label == 'first' else '中间帧' if label == 'middle' else '尾帧'}）："})
        content_parts.append({"type": "image_url", "image_url": {"url": data_url}})

    transcript_hint = f"\n该镜头口播转写（参考）：{transcript}" if transcript else ""
    content_parts.append({"type": "text", "text": _THREE_FRAME_ANALYSIS_PROMPT + transcript_hint})

    messages = [{"role": "user", "content": content_parts}]

    try:
        response = _chat_completions_post_with_retry(
            f"{base_url}/chat/completions",
            json={
                "model": model,
                "messages": messages,
                "max_tokens": 2000,
                "temperature": 0.2,
            },
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            timeout=(15, 120),
            request_desc="三帧联合视觉分析",
        )
        response.raise_for_status()
        payload = response.json()
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not choices:
            return {"status": "failed", "reason": "Gemini 响应缺少 choices"}
        content = choices[0].get("message", {}).get("content", "")
        if not content or not content.strip():
            return {"status": "failed", "reason": "Gemini 响应缺少正文"}

        analysis = _parse_json_content(content)
        if not analysis:
            return {"status": "failed", "reason": "Gemini 响应 JSON 解析失败"}

        analysis["duration"] = round(end_time - start_time, 2)
        analysis["time_range"] = f"{start_time:.2f}-{end_time:.2f}s"
        if transcript and not analysis.get("transcript"):
            analysis["transcript"] = transcript

        return {"status": "ok", "analysis": analysis}

    except Exception as error:
        return {"status": "failed", "reason": f"三帧联合分析请求失败: {_safe_error_message(error, api_key)}"}


def analyze_reference_three_frames(storyboard, source_video_path, work_dir):
    """对参考视频所有分镜执行三帧联合分析。

    返回 {"status": "ok", "shots": [...]} 或 {"status": "failed", "reason": "...", "failed_shot_id": "..."}。
    任何一帧分析失败即整体失败，不伪造成功。
    """
    if not storyboard:
        return {"status": "failed", "reason": "分镜数据为空，无法执行三帧分析"}

    if not _gemini_available():
        return {"status": "failed", "reason": "Gemini 未配置，无法进行参考视频反推"}

    os.makedirs(work_dir, exist_ok=True)
    results = []
    for raw_shot in storyboard:
        shot = raw_shot if isinstance(raw_shot, dict) else {}
        shot_id = shot.get("shot_id", "")
        start_time = float(shot.get("start_time", 0))
        end_time = float(shot.get("end_time", 0))
        transcript = shot.get("transcript", "") or ""

        outcome = analyze_shot_three_frames(
            source_video_path, start_time, end_time, transcript, work_dir, shot_id
        )
        if outcome["status"] != "ok":
            return {
                "status": "failed",
                "reason": f"参考视频反推失败：镜头 {shot_id} — {outcome['reason']}",
                "failed_shot_id": shot_id,
            }
        analysis = outcome["analysis"]
        analysis["shot_id"] = shot_id
        analysis["start_time"] = start_time
        analysis["end_time"] = end_time
        results.append(analysis)

    return {"status": "ok", "shots": results}


# ── 产品理解 ──────────────────────────────────────────────────

_PRODUCT_UNDERSTANDING_PROMPT = """你是产品分析专家。根据提供的产品图片、产品标题和产品文案/卖点，生成通用的产品理解。

约束：
- 产品外观以图片为事实来源
- 产品标题/文案决定产品事实和卖点
- 不得虚构用户未提供的功效、认证、价格和促销信息
- 禁止项只放入 forbidden_elements，不混入其他字段
- 所有字段必须通用，不得写死任何特定产品

输出严格 JSON：
{
  "category": "产品品类",
  "identity": "产品身份/名称",
  "appearance": "外观描述（颜色/形状/材质/包装，以图为据）",
  "selling_points": ["卖点1", "卖点2"],
  "usage": "使用场景/方式",
  "target_audience": "目标受众",
  "required_elements": ["必须包含的视觉元素"],
  "forbidden_elements": ["禁止出现的元素"],
  "visual_direction": "视觉方向指引"
}"""


def understand_product(product_image_paths, product_title, product_copy, visual_brief=""):
    """通用产品理解：产品图 + 标题 + 文案 → ProductBrief。

    返回 {"status": "ok", "product_brief": ProductBrief} 或 {"status": "failed", "reason": "..."}。
    """
    if not _gemini_available():
        return {"status": "failed", "reason": "Gemini 未配置，无法进行产品理解"}

    api_key = _gemini_api_key()
    base_url = _gemini_base_url()
    model = _model()

    content_parts = []
    for img_path in (product_image_paths or []):
        if img_path and os.path.isfile(img_path):
            try:
                data_url = _file_to_data_url(img_path)
                content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
            except Exception:
                pass

    context_lines = []
    if product_title:
        context_lines.append(f"产品标题：{product_title}")
    if product_copy:
        context_lines.append(f"产品文案/卖点：{product_copy}")
    if visual_brief:
        context_lines.append(f"画面描述/视觉指引：{visual_brief}")
    context_text = "\n".join(context_lines) if context_lines else "无额外文本信息，以产品图为准。"

    content_parts.append({"type": "text", "text": _PRODUCT_UNDERSTANDING_PROMPT + "\n\n" + context_text})

    messages = [{"role": "user", "content": content_parts}]

    try:
        response = _chat_completions_post_with_retry(
            f"{base_url}/chat/completions",
            json={
                "model": model,
                "messages": messages,
                "max_tokens": 2000,
                "temperature": 0.2,
            },
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            timeout=(15, 120),
            request_desc="产品理解",
        )
        response.raise_for_status()
        payload = response.json()
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not choices:
            return {"status": "failed", "reason": "Gemini 响应缺少 choices"}
        content = choices[0].get("message", {}).get("content", "")
        if not content or not content.strip():
            return {"status": "failed", "reason": "Gemini 响应缺少正文"}

        brief_data = _parse_json_content(content)
        if not brief_data:
            return {"status": "failed", "reason": "产品理解 JSON 解析失败"}

        brief = ProductBrief.from_dict(brief_data)
        return {"status": "ok", "product_brief": brief}

    except Exception as error:
        return {"status": "failed", "reason": f"产品理解请求失败: {_safe_error_message(error, api_key)}"}


# ── 脚本重写 ──────────────────────────────────────────────────

_SCRIPT_REWRITE_PROMPT = """你是爆款短视频编剧。根据参考视频的AI拆解画面分析和产品信息，为新产品完全重写脚本。

核心约束：
- 保留参考视频的镜头数量、精确时间段、高层传播结构（钩子→正文→CTA）和节奏
- 新产品的场景、动作、产品状态、构图、运镜与画面变化由产品信息和AI拆解画面描述重新设计
- 不得把原产品/原场景内容照抄进新提示词
- 产品事实和卖点只能来自提供的产品信息
- 不得虚构用户未提供的功效、认证、价格和促销
- 每段口播长度必须适配对应镜头时间段（中文约 4 字/秒）
- 负面/禁止项不写入口播、字幕和画面描述
- 所有字段必须通用，不得写死任何特定产品品类

每个逐镜段必须包含以下视觉字段（基于AI拆解画面描述和产品信息重新设计，不得照抄参考镜头旧描述）：
- new_scene_description: 新画面场景描述（结合AI拆解画面描述，描述产品在新场景中的呈现方式）
- subject_action: 画面中主体/人物的动作（必须是可拍摄的具体动作，如"人物右手拿起产品展示""镜头从远推近产品"）
- product_state: 产品在画面中的状态（说明数量、位置、展示/使用状态及外观保持要求）
- shot_size: 景别（特写/近景/中景/全景/远景）
- composition: 构图方式
- camera_movement: 运镜（固定/推/拉/摇/移/跟）
- transition: 与下一镜头的转场方式（cut/dissolve/wipe等）
- visual_change: 该镜头内首→尾的画面变化描述（如"产品从包装中取出到手持展示"）

重要：subject_action、product_state、visual_change 必须为每个镜头填写，不得留空。
不得把台词/口播复制到视觉字段。

输出严格 JSON：
{
  "title": "新视频标题",
  "hook": "钩子文案（前3-5秒吸引注意）",
  "body": "正文整体描述",
  "cta": "行动号召",
  "narration_segments": [
    {
      "shot_id": "与参考镜头一致的ID",
      "start": 0.0,
      "end": 0.0,
      "dialogue": "该镜头口播（适配时长）",
      "subtitle": "该镜头字幕",
      "new_scene_description": "新画面场景描述",
      "subject_action": "主体动作",
      "product_state": "产品状态",
      "shot_size": "景别",
      "composition": "构图",
      "camera_movement": "运镜",
      "transition": "转场",
      "visual_change": "画面变化描述"
    }
  ]
}"""


def _validate_script_response(script_data, reference_shots):
    """对 Gemini 返回的脚本 JSON 执行完整严格校验。

    返回 (ok: bool, error_reason: str)。
    ok=True 时 script_data 已就地规范化（shot_id 标准化、start/end 填充）。
    不修改任何全局状态，不调用外部服务。
    """
    segments = script_data.get("narration_segments", [])
    if not isinstance(segments, list):
        return False, "narration_segments 必须是数组"

    for seg in segments:
        if not isinstance(seg, dict):
            return False, "narration_segments 中存在非对象段落"
        seg["shot_id"] = _normalize_shot_id(seg.get("shot_id"))

    ref_ids = [_normalize_shot_id(s.get("shot_id")) for s in reference_shots]
    seg_ids = [seg["shot_id"] for seg in segments]

    empty_indexes = [index for index, sid in enumerate(seg_ids) if not sid]
    if empty_indexes:
        return False, f"脚本重写存在空镜头ID，段落索引：{empty_indexes}"

    seen = set()
    duplicates = []
    for sid in seg_ids:
        if sid in seen and sid not in duplicates:
            duplicates.append(sid)
        seen.add(sid)
    if duplicates:
        return False, f"脚本重写存在重复镜头段落：{duplicates}（不能重复）"

    extra = [sid for sid in seg_ids if sid not in ref_ids]
    if extra:
        return False, f"脚本重写包含不存在的镜头ID：{extra}（不能新增）"

    missing = [sid for sid in ref_ids if sid not in seg_ids]
    if missing:
        return False, f"脚本重写缺少镜头段落：{missing}（不能缺失）"

    shot_map = {_normalize_shot_id(s.get("shot_id")): s for s in reference_shots}
    for seg in segments:
        sid = seg["shot_id"]
        ref = shot_map.get(sid, {})
        ref_start = float(ref.get("start_time", 0))
        ref_end = float(ref.get("end_time", 0))
        seg_start = float(seg.get("start", ref_start))
        seg_end = float(seg.get("end", ref_end))
        if abs(seg_start - ref_start) > 0.01 or abs(seg_end - ref_end) > 0.01:
            return False, f"镜头{sid}时间段与参考不一致：{seg_start}-{seg_end} vs {ref_start}-{ref_end}"
        seg["start"] = ref_start
        seg["end"] = ref_end

    _required_visual = ["new_scene_description", "subject_action", "product_state",
                        "shot_size", "composition", "camera_movement", "visual_change"]
    missing_details = []
    for seg in segments:
        sid = seg.get("shot_id", "")
        missing_fields = [f for f in _required_visual if not str(seg.get(f, "")).strip()]
        if missing_fields:
            missing_details.append(f"镜头{sid}缺少必需视觉字段：{missing_fields}（不能用台词代替画面描述）")
    if missing_details:
        return False, "；".join(missing_details)

    return True, ""


def _call_gemini_script(messages, api_key, base_url, model, request_desc="脚本重写"):
    """发一次 Gemini chat/completions 请求，返回 (script_data, error_reason)。

    成功时 script_data 是解析后的 dict；失败时 script_data=None, error_reason 非空。
    """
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
            request_desc=request_desc,
        )
        response.raise_for_status()
        payload = response.json()
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not choices:
            return None, "Gemini 响应缺少 choices"
        content = choices[0].get("message", {}).get("content", "")
        if not content or not content.strip():
            return None, "Gemini 响应缺少正文"
        script_data = _parse_json_content(content)
        if not script_data:
            return None, f"{request_desc} JSON 解析失败"
        return script_data, ""
    except Exception as error:
        return None, f"{request_desc}请求失败: {_safe_error_message(error, api_key)}"


def _build_repair_prompt(first_response_json, reference_shots, error_reason):
    """构建纠正请求的补充指令，携带第一次返回的JSON、参考镜头ID和时间、每镜缺失字段。"""
    ref_lines = []
    for shot in reference_shots:
        sid = _normalize_shot_id(shot.get("shot_id", ""))
        ref_lines.append(f"镜头{sid}｜{shot.get('start_time', 0):.2f}-{shot.get('end_time', 0):.2f}s")

    repair_instruction = f"""你上次的响应存在结构问题，需要纠正。问题：{error_reason}

纠正要求：
1. 保留已有 title/hook/body/cta 及已正确填写的字段，只补齐或修正结构问题。
2. 每个参考镜头恰好一条 narration_segment，不能多也不能少。
3. 输出完整 JSON，不输出解释或 Markdown。
4. subject_action 必须是可拍摄的具体动作（如"人物右手拿起产品展示""镜头从远推近产品"）。
5. product_state 必须说明目标产品在画面中的数量、位置、展示/使用状态及外观保持要求。
6. visual_change 必须描述镜头开始到结束的可见变化（如"产品从包装中取出到手持展示"）。
7. 不得把台词/口播复制到视觉字段。
8. 不得虚构用户未提供的产品事实。

参考镜头ID和时间段：
{chr(10).join(ref_lines)}

第一次返回的JSON（在此基础上补齐缺失字段）：
{json.dumps(first_response_json, ensure_ascii=False, indent=2)}

输出完整 JSON，包含 title、hook、body、cta 和 narration_segments（每镜一条，含全部字段）。"""

    return repair_instruction


def rewrite_script(reference_shots, product_brief, visual_brief="", audience="", cta="", style_preferences=None,
                    product_image_paths=None):
    """完全重写新脚本，保留参考视频结构但换新产品内容。

    发给 Gemini 的上下文包含：
    - 每镜的 AI 拆解画面描述（visual_summary）+ 景别 + 运镜
    - 产品信息（标题、卖点）
    - 产品白底图（多模态，Gemini 可看到产品外观）

    允许一次有界格式纠正：第一次校验失败时，携带错误信息发送一次纠正请求，
    第二次响应重新执行原有全部严格校验。最多两次 Gemini POST。

    返回 {"status": "ok", "rewritten_script": RewrittenScript} 或
          {"status": "failed", "reason": "..."}。
    """
    if not _gemini_available():
        return {"status": "failed", "reason": "Gemini 未配置，无法进行脚本重写"}

    if not reference_shots:
        return {"status": "failed", "reason": "参考分镜为空，无法重写脚本"}

    api_key = _gemini_api_key()
    base_url = _gemini_base_url()
    model = _model()

    shot_lines = []
    for shot in reference_shots:
        visual = shot.get("visual_summary", "") or ""
        line = (
            f"镜头{shot.get('shot_id', '')}｜{shot.get('start_time', 0):.2f}-{shot.get('end_time', 0):.2f}s｜"
            f"时长{shot.get('duration', 0):.2f}s｜景别:{shot.get('shot_size', '')}｜"
            f"运镜:{shot.get('camera_movement', '')}｜功能:{shot.get('shot_function', '')}"
        )
        if visual:
            line += f"｜AI拆解画面：{visual}"
        shot_lines.append(line)
    shot_context = "\n".join(shot_lines)

    product_text = json.dumps(product_brief.to_dict() if isinstance(product_brief, ProductBrief) else product_brief,
                              ensure_ascii=False, indent=2)

    extra_lines = []
    if visual_brief:
        extra_lines.append(f"画面描述：{visual_brief}")
    if audience:
        extra_lines.append(f"目标受众：{audience}")
    if cta:
        extra_lines.append(f"CTA 要求：{cta}")
    if style_preferences:
        extra_lines.append(f"风格偏好：{json.dumps(style_preferences, ensure_ascii=False)}")
    extra_text = "\n".join(extra_lines)

    user_text = f"{_SCRIPT_REWRITE_PROMPT}\n\n参考视频镜头结构（含AI拆解画面描述）：\n{shot_context}\n\n产品信息：\n{product_text}"
    if extra_text:
        user_text += f"\n\n{extra_text}"

    # 构建多模态消息：产品白底图 + 文本提示
    content_parts = []
    for img_path in (product_image_paths or []):
        if img_path and os.path.isfile(img_path):
            try:
                data_url = _file_to_data_url(img_path)
                content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
            except Exception:
                pass
    content_parts.append({"type": "text", "text": user_text})
    messages = [{"role": "user", "content": content_parts}]

    # ── 第一次 Gemini 请求 ──
    script_data, err = _call_gemini_script(messages, api_key, base_url, model, request_desc="脚本重写")
    if not script_data:
        return {"status": "failed", "reason": err}

    ok, reason = _validate_script_response(script_data, reference_shots)

    if ok:
        script = RewrittenScript.from_dict(script_data)
        return {"status": "ok", "rewritten_script": script}

    # ── 一次有界格式纠正 ──
    repair_prompt = _build_repair_prompt(script_data, reference_shots, reason)
    messages.append({"role": "assistant", "content": json.dumps(script_data, ensure_ascii=False)})
    messages.append({"role": "user", "content": repair_prompt})

    script_data2, err2 = _call_gemini_script(messages, api_key, base_url, model, request_desc="脚本纠正")
    if not script_data2:
        return {"status": "failed", "reason": f"脚本纠正失败：{err2}"}

    ok2, reason2 = _validate_script_response(script_data2, reference_shots)

    if ok2:
        script = RewrittenScript.from_dict(script_data2)
        return {"status": "ok", "rewritten_script": script}

    return {"status": "failed", "reason": f"脚本重写两次校验均失败（最终原因：{reason2}）"}


# ── 逐镜计划构建 ──────────────────────────────────────────────

def build_shot_plans(reference_shots, rewritten_script, product_brief):
    """从参考分析 + 重写脚本 + 产品理解，构建逐镜执行计划。

    每个 shot_plan 包含全部必填字段，generation_mode=rebuild。
    视觉字段（new_scene_description, subject_action, product_state, shot_size, composition,
    camera_movement, transition, visual_change）来自重写脚本的 narration_segments，
    不照抄参考镜头旧字段。参考镜头仅提供时间、结构角色和节奏信息。
    """
    # seg_map 用 str(id) 规范化键，兼容参考镜头 int ID 与 Gemini 返回 str ID
    seg_map = {}
    if isinstance(rewritten_script, RewrittenScript):
        for seg in rewritten_script.narration_segments:
            seg_map[str(seg.shot_id)] = seg
    elif isinstance(rewritten_script, dict):
        for seg in rewritten_script.get("narration_segments", []):
            seg_map[str(seg.get("shot_id", ""))] = seg

    brief = product_brief.to_dict() if isinstance(product_brief, ProductBrief) else (product_brief or {})
    required_elements = brief.get("required_elements", [])
    forbidden_elements = brief.get("forbidden_elements", [])

    shot_plans = []
    for shot in reference_shots:
        sid = shot.get("shot_id", "")
        start = shot.get("start_time", 0)
        end = shot.get("end_time", 0)
        duration = shot.get("duration", round(end - start, 2))

        seg = seg_map.get(str(sid))
        if isinstance(seg, NarrationSegment):
            dialogue = seg.dialogue
            subtitle = seg.subtitle
            new_scene = seg.new_scene_description
            subject_action = seg.subject_action
            product_state = seg.product_state
            shot_size = seg.shot_size
            composition = seg.composition
            camera_movement = seg.camera_movement
            transition = seg.transition or "cut"
            visual_change = seg.visual_change
        elif isinstance(seg, dict):
            dialogue = seg.get("dialogue", "")
            subtitle = seg.get("subtitle", "")
            new_scene = seg.get("new_scene_description", "")
            subject_action = seg.get("subject_action", "")
            product_state = seg.get("product_state", "")
            shot_size = seg.get("shot_size", "")
            composition = seg.get("composition", "")
            camera_movement = seg.get("camera_movement", "")
            transition = seg.get("transition", "cut")
            visual_change = seg.get("visual_change", "")
        else:
            dialogue = ""
            subtitle = ""
            new_scene = ""
            subject_action = ""
            product_state = ""
            shot_size = ""
            composition = ""
            camera_movement = ""
            transition = "cut"
            visual_change = ""

        # 构建图片提示词：新产品场景 + 产品外观 + 必须元素（不含运镜）
        image_prompt_parts = [
            "9:16竖屏电商短视频画面",
            f"景别：{shot_size or '中景'}",
            f"构图：{composition or '居中'}",
        ]
        if new_scene:
            image_prompt_parts.append(f"画面内容：{new_scene}")
        if brief.get("appearance"):
            image_prompt_parts.append(f"产品外观：{brief['appearance']}")
        if required_elements:
            image_prompt_parts.append(f"必须包含：{', '.join(required_elements)}")
        image_prompt = "；".join(image_prompt_parts)

        # 构建视频提示词：锚点图 + 首态→动作变化→尾态 + 主体动作 + 产品状态 + 运镜 + 稳定性
        video_prompt_parts = [
            "基于锚点图生成 5 秒 9:16 竖屏视频",
        ]
        if visual_change:
            video_prompt_parts.append(f"画面变化：{visual_change}")
        if subject_action:
            video_prompt_parts.append(f"主体动作：{subject_action}")
        if product_state:
            video_prompt_parts.append(f"产品状态：{product_state}")
        if camera_movement:
            video_prompt_parts.append(f"运镜：{camera_movement}")
        video_prompt_parts.append("保持产品外观一致性，画面稳定无闪烁")
        video_prompt = "；".join(video_prompt_parts)

        plan = {
            "shot_id": sid,
            "start": round(start, 2),
            "end": round(end, 2),
            "duration": round(duration, 2),
            "shot_role": shot.get("shot_function", ""),
            "new_scene_description": new_scene,
            "dialogue": dialogue,
            "subtitle": subtitle,
            "subject_action": subject_action,
            "product_state": product_state,
            "shot_size": shot_size,
            "composition": composition,
            "camera_movement": camera_movement,
            "transition": transition,
            "visual_change": visual_change,
            "image_prompt": image_prompt,
            "video_prompt": video_prompt,
            "image_negative": ", ".join(forbidden_elements) if forbidden_elements else "",
            "video_negative": ", ".join(forbidden_elements) if forbidden_elements else "",
            "generation_mode": GEN_MODE_REBUILD,
            "status": "pending",
            "selected_product_asset_id": "",  # 多产品图时由前端选择，单图自动选中
            "anchor_asset_id": "",
            "anchor_version": 0,
            "video_asset_id": "",
            "video_version": 0,
            "task_id": "",
            "reference_frames": {
                "first": shot.get("first_frame_url", ""),
                "middle": shot.get("middle_frame_url", ""),
                "last": shot.get("last_frame_url", ""),
            },
        }
        shot_plans.append(plan)

    return shot_plans


# ── 从 storyboard 构建 reference_shots ──────────────────────

def _build_reference_shots_from_storyboard(storyboard):
    """从拆解结果构建 reference_shots，供 rewrite_script / build_shot_plans 使用。

    不做三帧分析，直接映射拆解节点已有的字段。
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


# ── 从用户输入构建最小 ProductBrief ──────────────────────────

def _build_product_brief_from_input(product_title, product_copy, visual_brief=""):
    """从用户填写的标题/文案构建最小 ProductBrief，不调 Gemini。"""
    selling_points = []
    if product_copy:
        selling_points = [s.strip() for s in product_copy.split("；") if s.strip()]
        if not selling_points:
            selling_points = [product_copy.strip()]
    return ProductBrief(
        category="",
        identity="",
        appearance=product_title.strip(),
        selling_points=selling_points,
        usage="",
        target_audience="",
        required_elements=[],
        forbidden_elements=[],
        visual_direction=visual_brief or "",
    )


# ── Gemini 直接生成逐镜提示词 ─────────────────────────────

_PROMPT_GEN_INSTRUCTION = """你收到每个镜头的AI拆解画面描述和用户上传的产品图及产品标题。

你的唯一任务：把每个镜头的拆解画面描述里的原产品替换为新产品，其他一切内容逐字保留。

绝对规则：
1. 把拆解描述原文复制到 video_prompt 字段
2. 在复制的内容里，找到原产品的描述（名称、材质、颜色等），替换为新产品的名称和外观
3. 新产品外观根据用户上传的产品图描述（颜色、材质、形态）
4. 场景、建筑、人物、服装、光线、构图、运镜、氛围——全部逐字保留，不许改一个字
5. 不许简化、不许压缩、不许新增任何内容
6. 原文有几句话，输出就必须有几句话

产品展示状态约束（重要）：
- 如果原画面中产品是佩戴在身上的（如手串戴在手腕上），提示词必须明确写"新产品已经自然佩戴在人物手腕上，不是在移动或飘浮"
- 如果原画面中产品是手持的，提示词必须明确写"新产品已经在人物手中，不是在飘浮或移动"
- 如果原画面中产品是放置的，提示词必须明确写"新产品已经稳定放置在原位置"
- 产品不能出现从画面外飞入、打转、飘浮等不自然运动
- 产品必须从头到尾保持在原画面中相同的位置和状态

脚本部分：
- title：产品标题
- hook：钩子文案
- body：正文文案
- cta：行动号召

输出严格 JSON：
{
  "title": "产品标题",
  "hook": "钩子文案",
  "body": "正文文案",
  "cta": "行动号召文案",
  "shots": [
    {
      "shot_id": "与参考镜头一致的ID",
      "video_prompt": "拆解原文逐字复制，只把原产品替换为新产品，强调产品已稳定佩戴/手持/放置",
      "new_scene_description": "拆解原文",
      "subject_action": "原文中的人物动作",
      "product_state": "新产品外观描述+佩戴/展示状态",
      "visual_change": "原文中的画面变化"
    }
  ]
}"""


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

    # 多模态：产品白底图 + 文本
    content_parts = []
    for img_path in (product_image_paths or []):
        if img_path and os.path.isfile(img_path):
            try:
                data_url = _file_to_data_url(img_path)
                content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
            except Exception:
                pass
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


def compose_full_video_prompt(shot_plans, product_title="", product_copy="", visual_brief=""):
    """将已确认的逐镜方案合并为一个整片生成提示词。

    时间段只表示参考节奏与叙事顺序；Provider 仍按其支持的时长档位生成，
    整片生成后再以实际成片重新拆镜。
    """
    lines = [
        "生成一条连续的9:16竖屏电商短视频，所有时间段组成同一条完整成片。",
        f"目标产品：{product_title or '严格依据上传的产品参考图'}。",
        f"产品信息：{product_copy or '不添加未提供的产品事实'}。",
        f"全片视觉要求：{visual_brief or '保持参考片的节奏、构图逻辑与光影语法'}。",
        "产品的数量、结构、材质、配件、包装和外观只能依据上传产品图；不得出现原视频旧产品、旧文字、旧标识或任何残留。",
        "镜头之间保持产品外观、数量、尺寸比例、光线方向和空间关系连续，无多余肢体、畸形手部、突变或闪烁。",
        "以下是按参考节奏编排的完整分镜：",
    ]
    for index, shot in enumerate(shot_plans or [], 1):
        start = float(shot.get("start", 0) or 0)
        end = float(shot.get("end", start) or start)
        lines.extend([
            f"[{start:.2f}s-{end:.2f}s｜镜头{shot.get('shot_id', index)}]",
            f"场景：{shot.get('new_scene_description', '')}",
            f"主体动作：{shot.get('subject_action', '')}",
            f"产品状态：{shot.get('product_state', '')}",
            f"景别与构图：{shot.get('shot_size', '')}；{shot.get('composition', '')}",
            f"运镜与转场：{shot.get('camera_movement', '')}；{shot.get('transition', 'cut')}",
            f"画面变化：{shot.get('visual_change', '')}",
            f"执行提示词：{shot.get('video_prompt', '')}",
        ])
    return "\n".join(lines).strip()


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
    """一键复刻主入口：详细拆解 + 产品图/卖点 → 新分镜 → 整片提示词。

    流程：
    1. 从 storyboard 构建 reference_shots（不做三帧分析）
    2. 调 Gemini 生成完整脚本和每镜新画面/视频提示词（一次调用）
    3. 按时间段合并为单个 full_video_prompt，供一次整片生成

    不经过 rewrite_script / narration_segments 那一层。

    返回 plan dict（与现有 fission plan 结构兼容）。
    任一阶段失败时返回 {"status": "failed", "reason": "...", "stage": "..."}。
    """
    if not storyboard:
        return {"status": "failed", "reason": "分镜数据为空", "stage": "input_validation"}
    product_image_paths = [str(p) for p in (product_image_paths or []) if p]
    if not product_image_paths:
        return {"status": "failed", "reason": "必须提供至少一张产品图", "stage": "input_validation"}
    if not product_title.strip():
        return {"status": "failed", "reason": "必须填写产品标题", "stage": "input_validation"}

    # 阶段 1：从拆解结果构建 reference_shots
    reference_shots = _build_reference_shots_from_storyboard(storyboard)

    # 阶段 2：调 Gemini 直接生成每镜提示词
    prompt_result = _generate_shot_prompts_with_gemini(
        reference_shots, product_title, product_copy, visual_brief, product_image_paths
    )
    if prompt_result["status"] != "ok":
        return {"status": "failed", "reason": prompt_result["reason"], "stage": "prompt_generation"}

    gemini_shots = prompt_result["shots"]
    rewritten_script = prompt_result.get("script", {})

    # 阶段 3：组装计划分镜。此阶段不生成图片或单镜视频。
    gemini_map = {}
    for gs in gemini_shots:
        sid = _normalize_shot_id(gs.get("shot_id", ""))
        gemini_map[sid] = gs

    _default_product_ref = product_image_paths[0] if product_image_paths else ""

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
            "reason": "一键复刻：计划分镜将合并为一个整片生成任务",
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
        "warnings": [],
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
