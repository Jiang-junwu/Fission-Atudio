"""
视频拆解引擎。

处理流程：
1. Whisper 生成带时间戳的口播；
2. OpenCV 检测镜头边界，并为每个镜头按时长自适应采样 2/3/4/5 帧；
3. 将同一镜头的采样帧合成一张联系表，连同已对齐的口播交给多模态模型；
4. 模型输出逐采样帧的详细事实，后端做确定性 product.present 三态汇总；
5. 规范化为兼容旧接口的完整拆解报告。

模型不可用时会返回明确标记的降级结果，不能伪装成完整 AI 分析。
"""

import base64
import json
import math
import os
import re
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

# chat/completions 共用请求路径的瞬时故障重试（Gemini）。
# providers 仅在函数内部惰性 import engine，此处顶层 import providers 不会形成循环。
from modules.providers import _chat_completions_post_with_retry


# ============================================================
# 配置
# ============================================================
GEMINI_BASE_URL = os.getenv("GEMINI_API_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("OPENLUX_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")

_app_data = os.environ.get("APP_DATA_DIR", "").strip()
BASE_DIR = _app_data if _app_data else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMP_DIR = os.path.join(BASE_DIR, "temp")
FRAMES_DIR = os.path.join(TEMP_DIR, "frames")
os.makedirs(FRAMES_DIR, exist_ok=True)

SCENE_SAMPLE_RATE = 6  # 每秒最多比较多少帧
SCENE_CORRELATION_THRESHOLD = 0.55
MIN_SHOT_SECONDS = 0.35
MODEL_FRAME_WIDTH = 512
ANALYSIS_VERSION = "2.0"
MODEL_SHOT_BATCH_SIZE = 2
MODEL_BATCH_WORKERS = 2


# ============================================================
# 通用辅助函数
# ============================================================
def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _as_list(value):
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    return [value]


def _as_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "是", "有"}:
            return True
        if normalized in {"false", "0", "no", "否", "无"}:
            return False
    return default


def _as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value, minimum=0.0, maximum=1.0):
    return max(minimum, min(maximum, _as_float(value)))


def _first_nonempty(*values, default=""):
    for value in values:
        if value not in (None, "", [], {}):
            return value
    return default


def _safe_error_message(error):
    message = str(error)
    if GEMINI_API_KEY:
        message = message.replace(GEMINI_API_KEY, "***")
    return message[:500]


def _safe_print(*args, **kwargs):
    """Best-effort diagnostics: a detached console must never abort analysis."""
    try:
        print(*args, **kwargs)
    except (OSError, ValueError):
        return


def _dynamic_max_shots(duration):
    """按时长动态限制镜头数量，同时保证短视频有足够分析容量。"""
    if duration <= 30:
        return 20
    if duration <= 60:
        return 30
    return 50


def _limit_shot_ranges(ranges, max_shots):
    """镜头过多时合并最短区间，避免仅截取视频前半段。"""
    ranges = [list(item) for item in ranges]
    while len(ranges) > max_shots and len(ranges) > 1:
        shortest_index = min(
            range(len(ranges)), key=lambda index: ranges[index][1] - ranges[index][0]
        )
        if shortest_index == 0:
            ranges[1][0] = ranges[0][0]
            ranges.pop(0)
        elif shortest_index == len(ranges) - 1:
            ranges[-2][1] = ranges[-1][1]
            ranges.pop()
        else:
            left_size = ranges[shortest_index - 1][1] - ranges[shortest_index - 1][0]
            right_size = ranges[shortest_index + 1][1] - ranges[shortest_index + 1][0]
            if left_size <= right_size:
                ranges[shortest_index - 1][1] = ranges[shortest_index][1]
            else:
                ranges[shortest_index + 1][0] = ranges[shortest_index][0]
            ranges.pop(shortest_index)
    return [tuple(item) for item in ranges]


def _parse_json_content(content):
    """兼容代码块、前后说明文字以及纯 JSON 返回。"""
    if not isinstance(content, str):
        raise ValueError("模型返回内容不是字符串")
    cleaned = content.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise
        return json.loads(cleaned[start : end + 1])


# ============================================================
# 第1步：Whisper 语音识别
# ============================================================
_whisper_model = None


def get_whisper_model():
    """懒加载 Whisper，避免启动服务器时立即占用大量内存。"""
    global _whisper_model
    if _whisper_model is None:
        import whisper

        print(f"[拆解] 正在加载 Whisper {WHISPER_MODEL} 模型...")
        _whisper_model = whisper.load_model(WHISPER_MODEL)
        print("[拆解] Whisper 模型加载完成")
    return _whisper_model


def transcribe_audio(video_path):
    """识别语音并保留 segment 时间戳；失败时返回可识别的状态。"""
    print(f"[拆解] 正在识别语音：{video_path}")
    started_at = time.time()
    try:
        probe = subprocess.run(
            ["ffmpeg", "-i", video_path, "-hide_banner"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except Exception as error:
        message = _safe_error_message(error)
        print(f"[拆解] 无法检查音轨：{message}")
        return {
            "full_text": "",
            "segments": [],
            "available": False,
            "status": "error",
            "error": message,
        }

    if "Audio:" not in probe.stderr:
        print("[拆解] 视频无音轨，跳过语音识别")
        return {
            "full_text": "",
            "segments": [],
            "available": False,
            "status": "no_audio",
            "error": "",
        }

    try:
        model = get_whisper_model()
        result = model.transcribe(video_path)
        segments = []
        for segment in result.get("segments", []):
            text = str(segment.get("text", "")).strip()
            if not text:
                continue
            segments.append(
                {
                    "start": round(_as_float(segment.get("start")), 2),
                    "end": round(_as_float(segment.get("end")), 2),
                    "text": text,
                }
            )
        print(f"[拆解] 语音识别完成，耗时 {time.time() - started_at:.1f}s")
        return {
            "full_text": str(result.get("text", "")).strip(),
            "segments": segments,
            "available": True,
            "status": "ok",
            "error": "",
        }
    except Exception as error:
        message = _safe_error_message(error)
        print(f"[拆解] 语音识别失败：{message}")
        return {
            "full_text": "",
            "segments": [],
            "available": False,
            "status": "error",
            "error": message,
        }


def _segments_for_range(segments, start_time, end_time):
    """返回与镜头时间范围有交集的 ASR 片段。"""
    matched = []
    for segment in segments:
        segment_start = _as_float(segment.get("start"))
        segment_end = _as_float(segment.get("end"), segment_start)
        overlaps = max(start_time, segment_start) < min(end_time, segment_end)
        if overlaps or (segment_start == segment_end and start_time <= segment_start < end_time):
            matched.append(segment)
    return matched


def align_transcript_to_shots(shots, segments):
    """把口播按时间交集精确附加到对应镜头。"""
    aligned = []
    for shot in shots:
        item = dict(shot)
        matched = _segments_for_range(
            segments, _as_float(item.get("start_time")), _as_float(item.get("end_time"))
        )
        item["transcript_segments"] = matched
        item["transcript"] = " ".join(
            str(segment.get("text", "")).strip() for segment in matched
        ).strip()
        aligned.append(item)
    return aligned


# ============================================================
# 第2步：镜头检测与自适应帧采样
# ============================================================
def _shot_frame_count(duration_seconds):
    """按时长自适应决定采样帧数。

    - <= 4.0s：2 帧
    - > 4.0s 且 <= 8.0s：3 帧
    - > 8.0s 且 <= 15.0s：4 帧
    - > 15.0s：最多 5 帧
    """
    if duration_seconds <= 4.0:
        return 2
    if duration_seconds <= 8.0:
        return 3
    if duration_seconds <= 15.0:
        return 4
    return 5


def _compute_sample_positions(start_frame, end_frame, fps, frame_count):
    """计算自适应采样帧位置。

    正常镜头首采样避开开头约 0.2s，尾采样避开结尾约 0.2s；
    极短镜头按比例安全夹取。确保时间递增、均在 [start, end) 内且不重复。
    """
    span = max(1, end_frame - start_frame)
    if fps <= 0:
        fps = 1.0
    edge_margin = max(1, int(round(fps * 0.2)))

    # 只有当可用空间足够大时才避让精确边界
    if span > edge_margin * 2 * (frame_count + 1):
        usable_start = start_frame + edge_margin
        usable_end = end_frame - edge_margin
    else:
        # 极短镜头：按比例安全夹取
        inset = max(1, span // (frame_count + 2))
        usable_start = start_frame + inset
        usable_end = end_frame - inset

    usable_span = usable_end - usable_start
    if usable_span <= 0:
        usable_start = start_frame
        usable_end = max(start_frame + frame_count, end_frame)
        usable_span = usable_end - usable_start

    if frame_count <= 1:
        pos = usable_start + usable_span // 2
        return [min(max(start_frame, pos), end_frame - 1)]

    # 均匀分布
    step = usable_span / (frame_count - 1)
    positions = [
        usable_start + int(round(step * i)) for i in range(frame_count)
    ]
    # clamp 到 [start_frame, end_frame - 1]
    positions = [min(max(start_frame, p), end_frame - 1) for p in positions]

    # 确保严格递增且不重复
    result = []
    for p in positions:
        clamped = max(p, (result[-1] + 1) if result else start_frame)
        clamped = min(clamped, end_frame - 1)
        if not result or clamped > result[-1]:
            result.append(clamped)
    return result


def _write_jpeg(cv2, frame, path, quality=84):
    height, width = frame.shape[:2]
    if width > MODEL_FRAME_WIDTH:
        scale = MODEL_FRAME_WIDTH / width
        frame = cv2.resize(frame, (MODEL_FRAME_WIDTH, max(1, int(height * scale))))
    ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError(f"无法编码关键帧：{os.path.basename(path)}")
    with open(path, "wb") as handle:
        handle.write(buffer.tobytes())


def _build_contact_sheet(cv2, frames, labels, path):
    """把同一镜头的若干采样帧合成一张联系表。

    支持可变格数：2/3 帧横向排列；4/5 帧使用紧凑网格，避免无限横向拉宽。
    每格显示采样序号和精确秒数。
    """
    count = len(frames)
    if count == 0:
        raise RuntimeError("没有可用的采样帧用于生成联系表")
    target_height = 288
    panels = []
    for frame, label in zip(frames, labels):
        height, width = frame.shape[:2]
        scale = target_height / max(1, height)
        panel = cv2.resize(frame, (max(1, int(width * scale)), target_height))
        overlay = panel.copy()
        cv2.rectangle(overlay, (0, 0), (panel.shape[1], 34), (0, 0, 0), -1)
        panel = cv2.addWeighted(overlay, 0.62, panel, 0.38, 0)
        cv2.putText(
            panel,
            label,
            (10, 23),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
        panels.append(panel)

    # 网格布局：4/5 帧使用紧凑网格
    if count <= 3:
        contact_sheet = cv2.hconcat(panels)
    else:
        cols = 3 if count == 5 else 2
        rows = 2
        max_width = max(panel.shape[1] for panel in panels)
        normalized = []
        for panel in panels:
            if panel.shape[1] < max_width:
                pad = cv2.copyMakeBorder(
                    panel, 0, 0, 0, max_width - panel.shape[1],
                    cv2.BORDER_CONSTANT, value=(0, 0, 0),
                )
                normalized.append(pad)
            else:
                normalized.append(panel)
        blank = normalized[0].copy()
        blank[:] = 0
        while len(normalized) < cols * rows:
            normalized.append(blank.copy())
        grid_rows = []
        for r in range(rows):
            row_panels = normalized[r * cols : (r + 1) * cols]
            grid_rows.append(cv2.hconcat(row_panels))
        contact_sheet = cv2.vconcat(grid_rows)

    ok, buffer = cv2.imencode(
        ".jpg", contact_sheet, [cv2.IMWRITE_JPEG_QUALITY, 82]
    )
    if not ok:
        raise RuntimeError("无法生成镜头联系表")
    with open(path, "wb") as handle:
        handle.write(buffer.tobytes())


def extract_keyframes(video_path, max_frames=None):
    """
    检测镜头边界，并为每个镜头按时长自适应采样 2/3/4/5 帧。

    `max_frames` 为兼容旧调用保留，实际含义是最大镜头数。
    """
    print(f"[拆解] 正在检测镜头并提取关键帧：{video_path}")
    started_at = time.time()
    import cv2

    capture = cv2.VideoCapture(video_path)
    if not capture.isOpened():
        raise ValueError("无法打开视频文件")

    fps = _as_float(capture.get(cv2.CAP_PROP_FPS))
    total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if not math.isfinite(fps) or fps <= 0:
        fps = 0.0
    duration = total_frames / fps if fps > 0 else 0.0
    if total_frames <= 0 or fps <= 0:
        capture.release()
        raise ValueError("无法读取视频帧数或 FPS")

    max_shots = int(max_frames or _dynamic_max_shots(duration))
    sample_step = max(1, int(round(fps / SCENE_SAMPLE_RATE)))
    minimum_gap = max(1, int(round(fps * MIN_SHOT_SECONDS)))
    boundaries = [0]
    previous_histogram = None
    frame_index = 0

    while True:
        success, frame = capture.read()
        if not success:
            break
        if frame_index % sample_step == 0:
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            histogram = cv2.calcHist([hsv], [0, 1], None, [40, 48], [0, 180, 0, 256])
            cv2.normalize(histogram, histogram, 0, 1, cv2.NORM_MINMAX)
            if previous_histogram is not None:
                correlation = cv2.compareHist(
                    previous_histogram, histogram, cv2.HISTCMP_CORREL
                )
                if (
                    correlation < SCENE_CORRELATION_THRESHOLD
                    and frame_index - boundaries[-1] >= minimum_gap
                    and total_frames - frame_index >= minimum_gap
                ):
                    boundaries.append(frame_index)
            previous_histogram = histogram
        frame_index += 1

    if boundaries[-1] != total_frames:
        boundaries.append(total_frames)
    ranges = [
        (boundaries[index], boundaries[index + 1])
        for index in range(len(boundaries) - 1)
        if boundaries[index + 1] > boundaries[index]
    ]
    ranges = _limit_shot_ranges(ranges, max_shots)

    job_id = f"job_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    job_dir = os.path.join(FRAMES_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
    shots = []

    for shot_index, (start_frame, end_frame) in enumerate(ranges, start=1):
        shot_duration = round((end_frame - start_frame) / fps, 2) if fps > 0 else 0.0
        frame_count = _shot_frame_count(shot_duration)
        sample_positions = _compute_sample_positions(
            start_frame, end_frame, fps, frame_count
        )
        extracted_frames = []
        frame_metadata = []

        for sample_index, position in enumerate(sample_positions, start=1):
            capture.set(cv2.CAP_PROP_POS_FRAMES, position)
            success, frame = capture.read()
            if not success:
                continue
            label = f"f{sample_index}"
            frame_path = os.path.join(
                job_dir, f"shot_{shot_index:03d}_{label}.jpg"
            )
            _write_jpeg(cv2, frame, frame_path)
            extracted_frames.append(frame)
            frame_metadata.append(
                {
                    "position": label,
                    "sample_index": sample_index,
                    "time": round(position / fps, 2),
                    "frame_path": frame_path,
                    "frame_index": position,
                }
            )

        if not extracted_frames:
            continue

        contact_sheet_path = os.path.join(job_dir, f"shot_{shot_index:03d}_contact.jpg")
        contact_labels = [
            f"#{fm['sample_index']} {fm['time']:.2f}s" for fm in frame_metadata
        ]
        _build_contact_sheet(
            cv2, extracted_frames, contact_labels, contact_sheet_path
        )
        start_time = round(start_frame / fps, 2)
        end_time = round(end_frame / fps, 2)
        mid_index = len(frame_metadata) // 2
        shots.append(
            {
                "shot_id": shot_index,
                "shot_index": shot_index - 1,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "start_time": start_time,
                "end_time": end_time,
                "duration_seconds": round(end_time - start_time, 2),
                "frame_path": frame_metadata[mid_index]["frame_path"],
                "frames": frame_metadata,
                "contact_sheet_path": contact_sheet_path,
            }
        )

    capture.release()
    total_sampled = sum(len(shot["frames"]) for shot in shots)
    print(
        f"[拆解] 镜头检测完成：{len(shots)} 个镜头、{total_sampled} 张采样帧，"
        f"耗时 {time.time() - started_at:.1f}s"
    )
    return shots, round(duration, 2), round(fps, 3)


# ============================================================
# 第3步：多模态综合分析
# ============================================================
def _analysis_schema_example():
    return {
        "content_summary": "视频内容摘要",
        "content_type": "测评/教程/剧情/口播/展示/混合",
        "platform_style": "平台与内容风格",
        "target_audience": ["目标受众"],
        "core_product": "核心产品或主题；无法确定则为null",
        "core_selling_points": ["核心卖点"],
        "storyboard": [
            {
                "shot_id": 1,
                "objective_observation": {
                    "summary": "5-8句详细画面描述，必须覆盖：1.主体（谁/外观/服装/发型）；2.场景（具体地点/环境/背景建筑/自然元素）；3.动作（人物做什么/动作节奏和速度）；4.产品（如何出现/位置/展示方式/可见程度）；5.光线（自然光或人工光/方向/色温/明暗）；6.构图（画面布局/主体位置/前景背景关系）；7.运镜（镜头运动方式和带来的画面变化）；8.氛围（整体情绪/季节感/时间感）。描述要具体充分，后续将用于生成视频提示词。",
                    "frame_observations": [
                        {
                            "sample_label": "#1",
                            "time_seconds": 0.20,
                            "main_subject": "画面主体",
                            "person_appearance": "人物外观",
                            "person_action": "人物动作",
                            "product_present": True,
                            "product_position": "产品在画面中的位置",
                            "product_appearance": "产品外观/状态",
                            "scene_background": "场景与背景",
                            "composition_lighting": "构图与光线",
                            "change_from_previous": "相对上一帧的变化",
                            "judgment_basis": "判断依据",
                        }
                    ],
                    "subjects": [],
                    "person": {
                        "present": False,
                        "count": 0,
                        "appearance": None,
                        "action": None,
                        "expression": None,
                        "face_visible": None,
                        "speaking": None,
                    },
                    "product": {
                        "present": False,
                        "category": None,
                        "appearance": None,
                        "action": None,
                        "exposure_type": None,
                        "is_primary_visual": None,
                    },
                    "scene": "",
                    "background": "",
                    "screen_text": [],
                    "visual_changes": "开始帧到结束帧的变化",
                },
                "cinematography": {
                    "shot_size": "特写/近景/中景/全景/远景",
                    "camera_angle": "平视/俯拍/仰拍/顶视/主观视角",
                    "composition": "构图方式",
                    "camera_movement": "固定/推进/拉远/横移/环绕/摇镜/手持",
                    "subject_movement": "主体运动",
                    "focus": "视觉焦点",
                    "lighting": "光线",
                    "color_palette": [],
                    "visual_style": "视觉风格",
                    "transition_in": "转入方式",
                    "transition_out": "转出方式",
                },
                "audio_and_copy": {
                    "transcript": "使用提供的对应口播，不得改写",
                    "copy_function": "钩子/痛点/卖点/证明/过渡/CTA/无口播",
                    "keywords": [],
                    "tone": "文案语气",
                },
                "creative_analysis": {
                    "shot_role": "该镜头在视频中的功能",
                    "attention_device": "注意力装置",
                    "emotion": "情绪",
                    "information_density": "低/中/高",
                    "is_hook": False,
                    "hook_type": None,
                    "product_selling_point": None,
                    "conversion_function": None,
                },
                "material_analysis": {
                    "is_material_shot": False,
                    "source_material": "该镜头出现的核心原料名称，无法判断则为 null",
                    "state": "raw/feeding/grinding/powder/liquid/none/unknown",
                    "action": "原料相关的动作描述，无则为 null",
                    "evidence": ["判断依据"],
                    "confidence": 0.0,
                },
                "replication": {
                    "must_keep": [],
                    "replaceable_elements": [],
                    "required_assets": [],
                    "difficulty": "低/中/高",
                    "prompt_cn": "可执行的中文镜头生成提示词",
                    "prompt_en": "Executable English generation prompt",
                    "negative_prompt": "需要避免的元素",
                },
                "confidence": 0.0,
                "uncertain_fields": [],
                "evidence": ["判断依据"],
            }
        ],
        "hook_analysis": {
            "summary": "黄金3秒综合结论",
            "hook_types": [],
            "visual_hook": "",
            "copy_hook": "",
            "curiosity_or_conflict": "",
            "effectiveness": "",
            "improvements": [],
        },
        "structure": "一句话结构，例如：钩子→痛点→展示→证明→CTA",
        "narrative_structure": [
            {
                "stage": "钩子/痛点/解决方案/展示/证明/CTA",
                "start_time": 0.0,
                "end_time": 0.0,
                "description": "",
                "related_shots": [],
            }
        ],
        "rhythm": "一句话节奏结论",
        "pacing_analysis": {
            "summary": "",
            "average_shot_duration": 0.0,
            "shots_per_10_seconds": 0.0,
            "rhythm_curve": [],
            "fast_sections": [],
            "slow_sections": [],
            "information_density": "",
            "editing_characteristics": [],
        },
        "visual_style": {
            "dominant_shot_sizes": [],
            "dominant_colors": [],
            "lighting_style": "",
            "composition_patterns": [],
            "transition_patterns": [],
            "subtitle_style": "",
            "product_exposure_pattern": "",
        },
        "copywriting_analysis": {
            "opening_pattern": "",
            "pain_points": [],
            "selling_points": [],
            "trust_building": [],
            "cta": "",
            "language_style": "",
            "sentence_rhythm": "",
        },
        "emotional_curve": [],
        "conversion_path": [],
        "viral_reasons": [],
        "weaknesses": [],
        "replication_strategy": {
            "reusable_structure": [],
            "must_keep": [],
            "replaceable_elements": [],
            "required_assets": [],
            "recommended_duration": "",
            "production_steps": [],
            "risks": [],
        },
        "overall_confidence": 0.0,
        "unknown_information": [],
    }


def _build_analysis_prompt(shots, asr_result, video_duration):
    manifest_lines = []
    for shot in shots:
        transcript = shot.get("transcript") or "（无识别口播）"
        frames_info = shot.get("frames", [])
        frame_desc = ", ".join(
            f"#{f.get('sample_index', i + 1)} {f.get('time', 0):.2f}s"
            for i, f in enumerate(frames_info)
        ) or "（无采样帧信息）"
        manifest_lines.append(
            f"镜头{shot['shot_id']} | {shot['start_time']:.2f}-{shot['end_time']:.2f}s | "
            f"时长{shot['duration_seconds']:.2f}s | 采样{len(frames_info)}帧：{frame_desc} | 对应口播：{transcript}"
        )
    schema_text = json.dumps(_analysis_schema_example(), ensure_ascii=False, indent=2)
    return f"""你是一名专业短视频导演、剪辑师、广告创意分析师和 AI 视频生成提示词工程师。

你将收到一条视频的逐镜头联系表。每张联系表是同一镜头按时长自适应采样的 2/3/4/5 帧，每格标注了采样序号和精确秒数。镜头时间和已经对齐的 Whisper 口播如下：

## 视频信息
- 总时长：{video_duration:.2f} 秒
- 检测镜头数：{len(shots)}
- 是否识别到语音：{'是' if asr_result.get('available') else '否'}

## 镜头清单
{chr(10).join(manifest_lines)}

## 分析原则
1. 先逐镜头做客观观察，再做全局创意、营销和复刻分析。
2. 只能依据联系表、时间戳和已提供口播判断；看不到或无法确定的内容填写 null、空数组或“无法判断”。
3. 不得虚构品牌、商品参数、人物身份、拍摄设备、背景音乐、音效或视频中没有出现的文字。
4. 逐镜头 transcript 必须使用镜头清单中的对应口播，不得自行改写或挪到其他镜头。
5. storyboard 必须覆盖镜头1到镜头{len(shots)}，顺序、数量和 shot_id 必须与镜头清单一致。
6. objective_observation 只写事实；creative_analysis 与 replication 才允许专业推断。
7. evidence 写明判断来自哪个采样帧（#序号/秒数）还是口播。
8. prompt_cn/prompt_en 必须包含主体、动作、场景、景别、机位、运镜、光线、风格和时长，能够直接用于视频生成。
9. 全局结论需要引用镜头编号或时间段，避免空泛描述。
10. 只输出一个合法 JSON 对象，不要输出 Markdown、解释或代码块。
11. material_analysis.is_material_shot：该镜头是否以原料、食材、成分、制作过程为核心。产品特写、容器外观等没有原料的镜头必须为 false。
12. material_analysis.source_material：原料名称，非原料镜头填 null。
13. material_analysis.state：原料所处状态，取值 raw（原始形态）、feeding（倒入/投料）、grinding（研磨）、powder（粉末）、liquid（液体/萃取液）、none（非原料）、unknown（不确定）。
14. material_analysis.action：原料相关动作，如“倒入”“研磨成粉”，无则填 null。
15. material_analysis.evidence 与 confidence：写明依据和置信度（0-1）。低置信度（<0.5）的镜头不自动替换，将进入人工确认。
16. objective_observation.person.face_visible：该镜头中是否可以清晰看到人脸（true/false/null=无法判断）。只在人脸出现在画面中且可辨认时为 true。手腕特写、产品特写即使有人也应为 false 或 null。
17. objective_observation.person.speaking：该镜头中人物是否在说话（true/false/null=无法判断）。只有可见人脸且有说话证据（嘴部动作/对齐口播）时为 true。旁白覆盖手腕特写不是 speaking。
18. objective_observation.product.present：该镜头中产品是否清晰可见（true/false/null=无法判断）。只要产品在画面中清晰可辨即为 true，无论产品是否为画面主视觉。手持产品特写、手腕佩戴产品展示等均为 true。产品不可见、被完全遮挡或无法确定时为 false 或 null。
19. objective_observation.product.is_primary_visual：该镜头中产品是否是画面的主视觉主体（true/false/null=无法判断）。仅影响生成提示词的产品强调程度，不影响是否替换。产品占据画面主要位置、是视觉焦点时为 true；产品清晰可见但非主视觉（如手持特写、手腕展示）时为 false。
20. 以上字段缺失或不确定时填 null，不得默认为 false。
21. objective_observation.frame_observations：必须为每个实际采样帧提供一项，逐格观察联系表中的每一格。每项包含 sample_label（#序号）、time_seconds（秒数）、main_subject（画面主体）、person_appearance/person_action（人物外观与动作）、product_present（该帧产品/原料是否清晰可见）、product_position（位置）、product_appearance（外观/状态）、scene_background（场景与背景）、composition_lighting（构图/光线）、change_from_previous（相对上一帧的变化）、judgment_basis（判断依据）。
22. 逐格观察，不得只看中间帧。即使产品不是主视觉、面积较小、戴在手腕/拿在手中/位于边缘，只要任一采样帧中清晰可辨，必须判 product_present=true。
23. objective_observation.summary 必须是 5-8 句详细画面描述，必须覆盖以下8个维度：（1）主体：谁/什么在画面中，外观特征（服装/发型/体型/肤色）；（2）场景：具体地点/环境/背景建筑/自然元素（如"北京天坛古建筑""秋季银杏林荫道"）；（3）动作：人物在做什么，动作节奏和速度（如"缓步走向镜头""快速转身"）；（4）产品：产品如何出现，在画面中的位置/展示方式/可见程度；（5）光线：自然光/人造光/方向/色温/明暗对比；（6）构图：画面布局/主体位置/前景背景关系；（7）运镜：镜头运动带来的画面变化；（8）氛围：整体情绪/季节感/时间感。不得出现 OpenCV、HSV、Whisper、模型、算法、置信度、字段名等底层术语。描述越详细越好，后续会用于生成视频提示词。
24. is_primary_visual 只表示是否主视觉，绝不能覆盖或否决 product.present=true。人物与产品可同时存在，不得因有人脸而忽略产品。证据必须指出具体采样帧/时间点及产品所在位置。

## 必须输出的 JSON 结构
{schema_text}
"""


def _image_content(path):
    with open(path, "rb") as handle:
        encoded = base64.b64encode(handle.read()).decode("ascii")
    return {
        "type": "image_url",
        "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
    }


def _call_chat_completions(messages, max_tokens=12000):
    """调用 chat/completions，返回 content 字符串。

    瞬时故障（429/5xx/超时/连接错误）经 _chat_completions_post_with_retry 有界重试
    （最多 4 次尝试，指数退避 1/2/4s，尊重数值 Retry-After 上限 8s）；401/403 等
    不可重试 4xx 立即失败。重试耗尽时抛出 _ChatCompletionsRetryExhausted（含 attempts/
    最后状态），由上层 _analyze_shot_batch_resilient 的批次拆分兜底——瞬时 503 不再
    立即触发昂贵的批次拆分，仅在真正耗尽后才拆分。
    """
    response = _chat_completions_post_with_retry(
        f"{GEMINI_BASE_URL}/chat/completions",
        json={
            "model": GEMINI_MODEL,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.2,
        },
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {GEMINI_API_KEY}",
        },
        timeout=(15, 240),
        request_desc="分镜分析 chat/completions",
    )
    response.raise_for_status()
    payload = response.json()
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not choices:
        raise ValueError("模型响应缺少 choices")
    choice = _as_dict(choices[0])
    content = _as_dict(choice.get("message")).get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("模型响应缺少正文")
    if choice.get("finish_reason") == "length":
        raise ValueError("模型输出被长度限制截断")
    return content


def _repair_json_once(content):
    """模型只在 JSON 格式损坏时额外修复一次，不重新分析视频。"""
    repair_instruction = (
        "把下面内容修复为一个合法 JSON 对象。不得新增事实，不得删减已有字段，"
        "只输出纯 JSON，不要代码块或说明。\n\n" + content
    )
    repaired = _call_chat_completions(
        [{"role": "user", "content": repair_instruction}], max_tokens=12000
    )
    return _parse_json_content(repaired)


def _parse_or_repair_json(content):
    try:
        return _parse_json_content(content)
    except (json.JSONDecodeError, ValueError):
        print("[拆解] 模型 JSON 格式异常，正在修复一次...")
        return _repair_json_once(content)


def _build_shot_batch_prompt(shots):
    manifest_lines = []
    for shot in shots:
        transcript = shot.get("transcript") or "（无识别口播）"
        frames_info = shot.get("frames", [])
        frame_desc = ", ".join(
            f"#{f.get('sample_index', i + 1)} {f.get('time', 0):.2f}s"
            for i, f in enumerate(frames_info)
        ) or "（无采样帧信息）"
        manifest_lines.append(
            f"镜头{shot['shot_id']} | {shot['start_time']:.2f}-{shot['end_time']:.2f}s | "
            f"时长{shot['duration_seconds']:.2f}s | 采样{len(frames_info)}帧：{frame_desc} | 对应口播：{transcript}"
        )
    schema = {"storyboard": [_analysis_schema_example()["storyboard"][0]]}
    return f"""你是一名专业短视频导演、剪辑师、广告创意分析师和 AI 视频生成提示词工程师。

请只分析本批次的 {len(shots)} 个镜头联系表。每张联系表是同一镜头按自适应采样得到的 2/3/4/5 帧，每格标注了采样序号和精确秒数。

## 镜头清单
{chr(10).join(manifest_lines)}

## 强制要求
1. storyboard 必须严格返回 {len(shots)} 项，shot_id 依次为：{', '.join(str(shot['shot_id']) for shot in shots)}。
2. objective_observation 只写能从画面或口播直接确认的事实，无法确定时使用 null、空数组或“无法判断”。
3. transcript 必须逐字使用镜头清单中的对应口播，不得改写。
4. creative_analysis 和 replication 可以做专业推断，但必须在 evidence 中注明依据。
5. prompt_cn/prompt_en 必须完整写出主体、动作、场景、景别、机位、运镜、光线、风格和该镜头时长。
6. 不要输出全局总结，不要输出 Markdown，只输出一个合法 JSON 对象。
7. material_analysis.is_material_shot：只有原料、食材、成分、制作过程镜头为 true。产品特写、容器外观等没有原料的镜头必须为 false。
8. material_analysis.source_material：原料名称，非原料镜头填 null。
9. material_analysis.state：raw（原始形态）、feeding（倒入/投料）、grinding（研磨）、powder（粉末）、liquid（液体/萃取液）、none（非原料）、unknown（不确定）。
10. material_analysis.confidence < 0.5 的镜头将被标记为低置信度，进入人工确认而非自动替换。
11. objective_observation.frame_observations：必须为每个实际采样帧提供一项，逐格观察联系表中的每一格。每项包含 sample_label（#序号）、time_seconds（秒数）、main_subject（画面主体）、person_appearance/person_action（人物外观与动作）、product_present（该帧产品/原料是否清晰可见）、product_position（位置）、product_appearance（外观/状态）、scene_background（场景与背景）、composition_lighting（构图/光线）、change_from_previous（相对上一帧的变化）、judgment_basis（判断依据）。
12. 逐格观察，不得只看中间帧。即使产品不是主视觉、面积较小、戴在手腕/拿在手中/位于边缘，只要任一采样帧中清晰可辨，必须判 product_present=true。
13. objective_observation.summary 必须是 5-8 句详细画面描述，必须覆盖以下8个维度：（1）主体：谁/什么在画面中，外观特征（服装/发型/体型/肤色）；（2）场景：具体地点/环境/背景建筑/自然元素（如"北京天坛古建筑""秋季银杏林荫道"）；（3）动作：人物在做什么，动作节奏和速度（如"缓步走向镜头""快速转身"）；（4）产品：产品如何出现，在画面中的位置/展示方式/可见程度；（5）光线：自然光/人造光/方向/色温/明暗对比；（6）构图：画面布局/主体位置/前景背景关系；（7）运镜：镜头运动带来的画面变化；（8）氛围：整体情绪/季节感/时间感。不得出现 OpenCV、HSV、Whisper、模型、算法、置信度等底层术语。描述越详细越好，后续会用于生成视频提示词。
14. is_primary_visual 只表示是否主视觉，绝不能覆盖或否决 product.present=true。人物与产品可同时存在，不得因有人脸而忽略产品。

## 输出结构
{json.dumps(schema, ensure_ascii=False, indent=2)}
"""


def _analyze_shot_batch(shots):
    content_parts = [{"type": "text", "text": _build_shot_batch_prompt(shots)}]
    for shot in shots:
        content_parts.append({
            "type": "text",
            "text": (
                f"下面是镜头{shot['shot_id']}的联系表（{shot['start_time']:.2f}-{shot['end_time']:.2f}s，{len(shot.get('frames', []))}帧）："
                f"{shot['start_time']:.2f}-{shot['end_time']:.2f}s。"
            ),
        })
        content_parts.append(_image_content(shot["contact_sheet_path"]))
    content = _call_chat_completions(
        [{"role": "user", "content": content_parts}], max_tokens=12000
    )
    raw_result = _parse_or_repair_json(content)
    items = _as_list(_as_dict(raw_result).get("storyboard"))
    if len(items) != len(shots):
        raise ValueError(f"模型返回 {len(items)} 个镜头，预期 {len(shots)} 个")
    normalized_ids = []
    for index, item in enumerate(items):
        item = _as_dict(item)
        item["shot_id"] = shots[index]["shot_id"]
        normalized_ids.append(item)
    return normalized_ids


def _analyze_shot_batch_resilient(shots):
    try:
        return _analyze_shot_batch(shots), []
    except Exception as error:
        if len(shots) == 1:
            message = f"镜头{shots[0]['shot_id']}分析失败：{_safe_error_message(error)}"
            return [], [message]
        middle = max(1, len(shots) // 2)
        print(
            f"[拆解] 镜头{shots[0]['shot_id']}-{shots[-1]['shot_id']}批次失败，"
            "正在拆小重试..."
        )
        left_items, left_errors = _analyze_shot_batch_resilient(shots[:middle])
        right_items, right_errors = _analyze_shot_batch_resilient(shots[middle:])
        return left_items + right_items, left_errors + right_errors


def _storyboard_digest(raw_storyboard, shots):
    by_id = {_as_dict(item).get("shot_id"): _as_dict(item) for item in raw_storyboard}
    digest = []
    for shot in shots:
        raw = by_id.get(shot["shot_id"], {})
        objective = _as_dict(raw.get("objective_observation"))
        cinematography = _as_dict(raw.get("cinematography"))
        audio = _as_dict(raw.get("audio_and_copy"))
        creative = _as_dict(raw.get("creative_analysis"))
        product = _as_dict(objective.get("product"))
        digest.append({
            "shot_id": shot["shot_id"],
            "time_range": f"{shot['start_time']:.2f}-{shot['end_time']:.2f}s",
            "objective_summary": objective.get("summary", ""),
            "screen_text": objective.get("screen_text", []),
            "product": product,
            "shot_size": cinematography.get("shot_size", ""),
            "camera_movement": cinematography.get("camera_movement", ""),
            "transcript": audio.get("transcript", shot.get("transcript", "")),
            "copy_function": audio.get("copy_function", ""),
            "shot_role": creative.get("shot_role", ""),
            "emotion": creative.get("emotion", ""),
            "is_hook": creative.get("is_hook", False),
            "product_selling_point": creative.get("product_selling_point"),
            "conversion_function": creative.get("conversion_function"),
        })
    return digest


def _storyboard_digest_text(raw_storyboard, shots):
    lines = []
    for item in _storyboard_digest(raw_storyboard, shots):
        product = _as_dict(item.get("product"))
        screen_text = "、".join(str(value) for value in _as_list(item.get("screen_text")))
        lines.append(
            " | ".join([
                f"镜头{item['shot_id']} {item['time_range']}",
                f"画面:{item.get('objective_summary') or '无法判断'}",
                f"屏显:{screen_text or '无'}",
                f"产品:{product.get('category') or '无法判断'}",
                f"景别/运镜:{item.get('shot_size') or '无法判断'}/{item.get('camera_movement') or '无法判断'}",
                f"口播:{item.get('transcript') or '无'}",
                f"功能:{item.get('shot_role') or item.get('copy_function') or '无法判断'}",
                f"情绪:{item.get('emotion') or '无法判断'}",
                f"钩子:{'是' if item.get('is_hook') else '否'}",
                f"卖点:{item.get('product_selling_point') or '无法判断'}",
                f"转化:{item.get('conversion_function') or '无法判断'}",
            ])
        )
    return "\n".join(lines)


def _build_global_prompt(
    raw_storyboard, shots, asr_result, video_duration, schema, focus
):
    return f"""你是一名资深短视频广告策略师。下面是已经完成客观视觉分析的逐镜头摘要。
请完成以下专项报告：{focus}。不要重新编造画面事实。

视频时长：{video_duration:.2f} 秒
镜头数量：{len(shots)}
完整识别口播：{asr_result.get('full_text') or '（无可用口播）'}

逐镜头摘要：
{_storyboard_digest_text(raw_storyboard, shots)}

要求：
1. 每个结论尽量引用镜头编号或时间段。
2. 输出结构中的每个字段都必须填写，列表字段至少给出 3 个有效结论。
3. 无法确认的内容明确写“无法判断”，不得虚构品牌或商品参数。
4. 只输出一个合法 JSON 对象，不要包含 storyboard，不要输出 Markdown。

输出结构：
{json.dumps(schema, ensure_ascii=False, indent=2)}
"""


def _analyze_global_section(
    raw_storyboard, shots, asr_result, video_duration, schema, focus
):
    content = _call_chat_completions(
        [{
            "role": "user",
            "content": _build_global_prompt(
                raw_storyboard,
                shots,
                asr_result,
                video_duration,
                schema,
                focus,
            ),
        }],
        max_tokens=5000,
    )
    return _as_dict(_parse_or_repair_json(content))


def _analyze_global(raw_storyboard, shots, asr_result, video_duration):
    full_schema = _analysis_schema_example()
    narrative_keys = [
        "content_summary",
        "content_type",
        "platform_style",
        "target_audience",
        "core_product",
        "core_selling_points",
        "hook_analysis",
        "structure",
        "narrative_structure",
    ]
    pacing_visual_keys = [
        "rhythm",
        "pacing_analysis",
        "visual_style",
    ]
    copy_emotion_keys = [
        "copywriting_analysis",
        "emotional_curve",
    ]
    strategy_keys = [
        "conversion_path",
        "viral_reasons",
        "weaknesses",
        "replication_strategy",
        "overall_confidence",
        "unknown_information",
    ]
    sections = [
        (
            {key: full_schema[key] for key in narrative_keys},
            "内容定位、目标受众、核心卖点、黄金3秒和叙事结构",
        ),
        (
            {key: full_schema[key] for key in pacing_visual_keys},
            "剪辑节奏和视觉风格",
        ),
        (
            {key: full_schema[key] for key in copy_emotion_keys},
            "文案结构和情绪曲线",
        ),
        (
            {key: full_schema[key] for key in strategy_keys},
            "转化路径、爆款原因、内容弱点和可执行复刻策略",
        ),
    ]
    merged = {}
    errors = []
    with ThreadPoolExecutor(max_workers=3) as executor:
        future_to_focus = {
            executor.submit(
                _analyze_global_section,
                raw_storyboard,
                shots,
                asr_result,
                video_duration,
                schema,
                focus,
            ): focus
            for schema, focus in sections
        }
        for future in as_completed(future_to_focus):
            focus = future_to_focus[future]
            try:
                merged.update(future.result())
            except Exception as error:
                errors.append(f"{focus}失败：{_safe_error_message(error)}")
    return merged, errors


MATERIAL_STATES = {"raw", "feeding", "grinding", "powder", "liquid", "none", "unknown"}


def _normalize_material_analysis(raw_material, description_text=""):
    """标准化 material_analysis，兼容缺失或格式异常的输入。"""
    material = _as_dict(raw_material)
    if not material and description_text:
        # 兼容旧拆解数据：做保守关键词推断，但不使用 has_product
        lowered = description_text.lower()
        keyword_map = [
            (["粉末", "powder", "粉"], "powder", None),
            (["颗粒", "原始形态", "raw"], "raw", None),
            (["倒入", "投料", "feeding", "pour"], "feeding", None),
            (["研磨", "grind", "grinding", "粉碎"], "grinding", None),
            (["液体", "萃取", "liquid", "汁"], "liquid", None),
        ]
        for keywords, state, source in keyword_map:
            if any(keyword in lowered for keyword in keywords):
                return {
                    "is_material_shot": True,
                    "source_material": source,
                    "state": state,
                    "action": None,
                    "evidence": ["兼容旧拆解数据的关键词推断，未经 Gemini material_analysis 确认"],
                    "confidence": 0.35,
                }
        return {
            "is_material_shot": False,
            "source_material": None,
            "state": "none",
            "action": None,
            "evidence": [],
            "confidence": 0.0,
        }
    raw_state = str(material.get("state") or "unknown").strip().lower()
    if raw_state not in MATERIAL_STATES:
        raw_state = "unknown"
    is_material = _as_bool(material.get("is_material_shot"), default=False)
    source = material.get("source_material")
    if source in ("", "null"):
        source = None
    action = material.get("action")
    if action in ("", "null"):
        action = None
    return {
        "is_material_shot": bool(is_material),
        "source_material": source,
        "state": raw_state,
        "action": action,
        "evidence": _as_list(material.get("evidence")),
        "confidence": _clamp(material.get("confidence")),
    }


# ============================================================
# 确定性本地推测：当 Gemini 字段缺失或返回"无法判断"时，基于
# OpenCV 关键帧边界、镜头时长、镜头前后位置、Whisper 口播文本
# 给出"最佳推测值 + 置信度 + 依据"。仅用于补缺，不伪装 Gemini 成功。
# ============================================================
_MISSING_TOKENS = {
    "", "无法判断", "不可用", "分析失败", "AI 视觉分析不可用",
    "AI 综合分析不可用", "null", "none", "未知", "暂无",
}

_ROLE_KEYWORDS = [
    ("痛点", ["痛点", "问题", "为什么", "怎么办", "你是不是", "别再", "还在"]),
    ("CTA", ["买", "下单", "链接", "优惠", "点击", "入手", "抢", "购物车", "赶紧", "数量有限"]),
    ("证明", ["实测", "对比", "证明", "真的", "数据", "测评", "亲测", "亲身体验"]),
    ("展示", ["展示", "看看", "这样", "长这样", "给大家", "一起看"]),
    ("过渡", ["然后", "接下来", "但是", "不过", "首先", "其次", "所以"]),
]

_EMOTION_KEYWORDS = [
    ("惊讶", ["天哪", "震惊", "没想到", "居然", "竟然", "哇", "不会吧"]),
    ("紧迫", ["马上", "赶紧", "快", "限时", "最后", "错过", "只剩"]),
    ("积极", ["喜欢", "爱", "开心", "好用", "棒", "推荐", "满意"]),
    ("好奇", ["为什么", "怎么", "揭秘", "到底", "？", "?"]),
]


def _is_missing(value):
    """判断字段是否视为缺失（None/空/无法判断类占位）。"""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() in _MISSING_TOKENS
    if isinstance(value, (list, dict)):
        return len(value) == 0
    return False


def _infer_shot_size(duration, shot_id, total_shots):
    if duration <= 1.2:
        value = "特写/近景"
    elif duration >= 4.0:
        value = "全景/中景"
    else:
        value = "中景"
    return value, 0.4, [
        f"镜头时长{duration:.2f}s，按短视频常见规律推测景别（短镜偏特写、长镜偏全景）"
    ]


def _infer_camera_movement(duration, shot_id, total_shots):
    if shot_id == 1 and duration <= 2.0:
        value, conf = "推进", 0.35
    elif duration >= 3.5:
        value, conf = "固定", 0.4
    else:
        value, conf = "固定", 0.45
    return value, conf, [
        "无运镜像素数据，按镜头位置与时长保守推测（首镜常推进，长镜常固定）"
    ]


def _infer_shot_role(shot_id, total_shots, transcript, start_time, duration):
    if shot_id == 1 and start_time < 3.0:
        return "钩子", 0.5, ["位于视频前3秒，按规律推测为钩子镜"]
    if total_shots > 1 and shot_id == total_shots:
        return "CTA/结尾", 0.45, ["末镜，按规律推测为结尾/CTA"]
    text = transcript or ""
    for role, keywords in _ROLE_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return role, 0.45, [f"口播含关键词，推测为{role}镜"]
    return "展示", 0.3, ["无明确口播线索，按默认推测为展示镜"]


def _infer_is_hook(shot_id, start_time, duration):
    if shot_id == 1 and start_time < 3.0:
        return True, 0.5, ["首镜且起始于前3秒，推测为黄金3秒钩子"]
    return False, 0.6, ["非首镜或不在前3秒，推测非钩子"]


def _infer_emotion(transcript):
    text = transcript or ""
    if not text:
        return "中性", 0.4, ["无口播，情绪推测为中性"]
    for emotion, keywords in _EMOTION_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return emotion, 0.4, [f"口播含关键词，推测情绪为{emotion}"]
    return "中性", 0.45, ["口播无明显情绪词，推测为中性"]


def _infer_local_description(shot_id, detected_shot):
    """Gemini 画面反推失败时不生成伪画面描述，只返回空描述和失败标记。"""
    return "", 0.0, ["画面反推失败：Gemini 暂时不可用"]


def _infer_hook_type(shot_id, start_time, transcript, duration):
    if shot_id == 1 and start_time < 3.0:
        if duration <= 1.5:
            return "视觉冲击型", 0.4
        if transcript:
            return "利益/悬念前置型", 0.45
        return "待定（本地推测）", 0.3
    return "", 0.0


# ============================================================
# 确定性 product.present 三态汇总与单次窄范围复核
# ============================================================
def _canonical_product_present(frame_observations, expected_count):
    """根据 frame_observations 做确定性 product.present 三态汇总。

    不再使用模型 product.present 作为 fallback：只要有采样帧，逐帧证据必须完整。

    - 任一有效帧记录明确为布尔 True -> 立即返回 True（优先于一切，与数量无关）
    - 仅当记录数量等于 expected_count、每一项均为有效字典、且每一项
      product_present is False -> False
    - 数量不足/过多、空记录、非字典、缺字段、null/unknown、字符串真假值，
      且没有任何明确 True -> None
    - expected_count <= 0（无采样帧的旧调用）-> None，不用汇总值伪造逐帧证据
    """
    if not isinstance(expected_count, int) or expected_count <= 0:
        return None
    if not isinstance(frame_observations, list):
        return None

    # 任一有效帧记录明确 True -> 立即 True（优先于一切，与数量无关）
    for obs in frame_observations:
        if isinstance(obs, dict) and obs.get("product_present") is True:
            return True

    # 仅当数量等于 expected_count 且每项均为有效字典、product_present is False -> False
    if len(frame_observations) == expected_count:
        all_valid_false = True
        for obs in frame_observations:
            if not isinstance(obs, dict):
                all_valid_false = False
                break
            if obs.get("product_present") is not False:
                all_valid_false = False
                break
        if all_valid_false:
            return False

    # 其余情况（数量不足/过多、空记录、非字典、缺字段、null/unknown、
    # 字符串真假值，且无任何明确 True）-> None
    return None


def _needs_product_visibility_recheck(raw_shot, detected_shot):
    """检查是否需要对镜头做单次产品可见性窄范围复核。

    触发条件：缺少 frame_observations、数量与采样帧不一致、
    存在 null/unknown 且无 true、汇总值与逐帧 true 冲突。
    """
    objective = _as_dict(raw_shot.get("objective_observation"))
    frame_observations = _as_list(objective.get("frame_observations"))
    sampled_frames = _as_list(detected_shot.get("frames"))
    expected_count = len(sampled_frames)

    if not frame_observations:
        return True
    if len(frame_observations) != expected_count:
        return True

    has_true = False
    has_unknown = False
    for obs in frame_observations:
        obs = _as_dict(obs)
        present = obs.get("product_present")
        if present is True:
            has_true = True
        elif present is not False:
            has_unknown = True

    if has_unknown and not has_true:
        return True

    product = _as_dict(objective.get("product"))
    summary_present = product.get("present")
    if has_true and summary_present is not True:
        return True

    return False


def _build_product_visibility_recheck_prompt(shot):
    """窄范围复核提示词：只确认逐帧产品可见性/位置/证据。"""
    frames_info = shot.get("frames", [])
    frame_desc = ", ".join(
        f"#{f.get('sample_index', i + 1)} {f.get('time', 0):.2f}s"
        for i, f in enumerate(frames_info)
    )
    return f"""请只针对镜头{shot['shot_id']}的联系表，逐格确认产品/原料是否清晰可见。

该镜头采样了 {len(frames_info)} 帧：{frame_desc}。
对每一格采样帧，返回该帧中产品是否清晰可见，以及位置/外观/证据。
即使产品不是主视觉、面积较小、戴在手腕/拿在手中/位于边缘，只要清晰可辨即为可见。
人物与产品可同时存在，不得因有人脸而忽略产品。

只输出一个合法 JSON 对象，不要 Markdown：
{{
  "frame_observations": [
    {{
      "sample_label": "#1",
      "product_present": true,
      "product_position": "产品在画面中的位置",
      "product_appearance": "产品外观",
      "judgment_basis": "判断依据"
    }}
  ]
}}
"""


def _frame_sample_index(obs, fallback=None):
    """从 frame observation 提取 1-based 采样序号：优先 sample_index，
    其次解析 sample_label（如 "#1" -> 1）。无法确定时返回 fallback。"""
    obs = _as_dict(obs)
    idx = obs.get("sample_index")
    if idx is None:
        label = str(obs.get("sample_label", "")).strip()
        match = re.match(r"#?(\d+)", label)
        if match:
            idx = int(match.group(1))
    if idx is None:
        return fallback
    try:
        return int(idx)
    except (TypeError, ValueError):
        return fallback


def _merge_single_frame_observation(existing, recheck):
    """合并单帧观察：可见性使用单调规则，其它字段仅补齐不覆盖。

    - existing True OR recheck True -> True（已有 True 不被 False/None 覆盖）
    - existing False -> False（recheck True 升级为 True 已由上一条覆盖）
    - existing 未知（None/缺失/非布尔）-> 用 recheck 布尔值补齐，否则 None
    """
    existing = _as_dict(existing)
    recheck = _as_dict(recheck)
    existing_pp = existing.get("product_present")
    recheck_pp = recheck.get("product_present")
    existing_bool = existing_pp if isinstance(existing_pp, bool) else None
    recheck_bool = recheck_pp if isinstance(recheck_pp, bool) else None

    if existing_bool is True or recheck_bool is True:
        merged_pp = True
    elif existing_bool is False:
        merged_pp = False
    elif recheck_bool is False:
        merged_pp = False
    else:
        merged_pp = None

    merged = dict(existing)
    merged["product_present"] = merged_pp
    if not merged.get("sample_label") and recheck.get("sample_label"):
        merged["sample_label"] = recheck.get("sample_label")
    for field in ("product_position", "product_appearance", "judgment_basis"):
        if not _first_nonempty(merged.get(field)) and _first_nonempty(recheck.get(field)):
            merged[field] = recheck.get(field)
    return merged


def _merge_recheck_frame_observations(existing_frames, recheck_frames, detected_frames):
    """按 sample_label/采样序号合并首轮与复核的逐帧观察。

    不依赖返回顺序：用 sample_index/sample_label 建立索引后按 detected shot 的
    采样顺序输出。缺少的帧记录追加/补齐；最终顺序与 detected 采样顺序一致。
    """
    existing_frames = _as_list(existing_frames)
    recheck_frames = _as_list(recheck_frames)
    detected_frames = _as_list(detected_frames)

    existing_by_index = {}
    for pos, ef in enumerate(existing_frames, start=1):
        idx = _frame_sample_index(ef, fallback=pos)
        existing_by_index.setdefault(idx, _as_dict(ef))
    recheck_by_index = {}
    for pos, rf in enumerate(recheck_frames, start=1):
        idx = _frame_sample_index(rf, fallback=pos)
        recheck_by_index.setdefault(idx, _as_dict(rf))

    merged = []
    for pos, df in enumerate(detected_frames, start=1):
        idx = _frame_sample_index(df, fallback=pos)
        existing = existing_by_index.get(idx, {})
        recheck = recheck_by_index.get(idx, {})
        merged.append(_merge_single_frame_observation(existing, recheck))
    return merged


def _recheck_shot_product_visibility(shot, raw_shot):
    """对单个镜头用同一张联系表做 1 次窄范围复核并合并结果。

    合并按 sample_label/采样序号对应（不依赖返回顺序），缺失帧追加/补齐，
    输出顺序与 detected shot 采样顺序一致；已有 True 不被复核的 False/None 覆盖。
    """
    content_parts = [
        {"type": "text", "text": _build_product_visibility_recheck_prompt(shot)},
        {"type": "text", "text": f"镜头{shot['shot_id']}的联系表（{shot['start_time']:.2f}-{shot['end_time']:.2f}s）："},
        _image_content(shot["contact_sheet_path"]),
    ]
    content = _call_chat_completions(
        [{"role": "user", "content": content_parts}], max_tokens=3000
    )
    recheck = _as_dict(_parse_or_repair_json(content))
    recheck_frames = _as_list(
        _as_dict(recheck.get("objective_observation", recheck)).get("frame_observations")
    )
    if not recheck_frames:
        recheck_frames = _as_list(recheck.get("frame_observations"))

    objective = _as_dict(raw_shot.get("objective_observation"))
    existing_frames = _as_list(objective.get("frame_observations"))
    detected_frames = _as_list(shot.get("frames"))
    objective["frame_observations"] = _merge_recheck_frame_observations(
        existing_frames, recheck_frames, detected_frames
    )
    raw_shot["objective_observation"] = objective
    return raw_shot


def _normalize_visual_blueprint(value):
    """把 Gemini 画面蓝图规范为稳定结构，不用本地推测伪造视觉事实。

    缺失字段保留为空值，同时由 visual_detail_status 标记不完整；
    这样下游始终能按同一框架组装提示词，也不会把缺失当作已确认事实。
    """
    raw = _as_dict(value)
    templates = {
        "scene": ("location_type", "environment", "foreground", "midground", "background",
                  "architecture_and_materials", "weather_and_atmosphere"),
        "original_product": ("present", "count", "category", "shape", "structure", "material",
                             "color", "accessories", "wearing_or_usage_state", "screen_position",
                             "scale_in_frame", "occlusion"),
        "cinematography": ("shot_size", "camera_angle", "lens_effect", "composition",
                           "subject_screen_ratio", "focus_target", "depth_of_field",
                           "camera_movement", "camera_movement_speed", "stability"),
        "lighting_and_color": ("light_source", "light_direction", "light_quality", "shadow_pattern",
                               "exposure", "color_palette", "color_temperature", "contrast", "texture"),
        "motion_timeline": ("start_state", "middle_state", "end_state", "subject_motion",
                            "product_motion", "camera_motion", "visible_change"),
        "continuity": ("entry_from_previous", "exit_to_next", "transition", "continuity_elements"),
        "transferable_visual_grammar": ("shot_function", "reusable_scene_structure",
                                        "reusable_composition", "reusable_action_rhythm",
                                        "reusable_camera_language"),
    }
    normalized = {}
    for section, fields in templates.items():
        section_raw = _as_dict(raw.get(section))
        section_out = dict(section_raw)
        for field in fields:
            if field in ("color_palette", "continuity_elements"):
                section_out.setdefault(field, [])
            elif field == "present":
                section_out.setdefault(field, None)
            elif field == "count":
                section_out.setdefault(field, None)
            else:
                section_out.setdefault(field, "")
        normalized[section] = section_out
    normalized["subjects"] = _as_list(raw.get("subjects"))
    normalized["non_transferable_reference_content"] = _as_list(
        raw.get("non_transferable_reference_content"))
    normalized["evidence"] = _as_list(raw.get("evidence"))
    normalized["uncertain_fields"] = _as_list(raw.get("uncertain_fields"))
    return normalized


def _visual_blueprint_missing_sections(blueprint):
    critical = ("scene", "cinematography", "lighting_and_color", "motion_timeline",
                "transferable_visual_grammar")
    missing = []
    for name in critical:
        section = _as_dict(blueprint.get(name))
        meaningful = any(
            value not in (None, "", [], {})
            for value in section.values()
        )
        if not meaningful:
            missing.append(name)
    return missing


def _normalize_shot(raw_shot, detected_shot, shot_id, total_shots=None, video_duration=None):
    raw_shot = _as_dict(raw_shot)
    objective = _as_dict(raw_shot.get("objective_observation"))
    cinematography = _as_dict(raw_shot.get("cinematography"))
    audio = _as_dict(raw_shot.get("audio_and_copy"))
    creative = _as_dict(raw_shot.get("creative_analysis"))
    replication = _as_dict(raw_shot.get("replication"))
    person = _as_dict(objective.get("person"))
    product = _as_dict(objective.get("product"))
    visual_blueprint = _normalize_visual_blueprint(objective.get("visual_blueprint"))

    # visual_status: 是否有 Gemini 真实画面分析
    _degraded_markers = ["画面识别暂不可用", "画面反推失败", "Gemini不可用", "Gemini 不可用", "本地规则降级"]
    _raw_summary = str(objective.get("summary") or "")
    has_gemini_visual = bool(_raw_summary) and not any(m in _raw_summary for m in _degraded_markers)
    visual_status = "ok" if has_gemini_visual else "failed"
    visual_error = "" if has_gemini_visual else "画面反推失败：Gemini 暂时不可用"

    start_time = round(_as_float(detected_shot.get("start_time")), 2)
    end_time = round(_as_float(detected_shot.get("end_time")), 2)
    duration_seconds = round(max(0.0, end_time - start_time), 2)
    transcript = str(detected_shot.get("transcript", "")).strip()
    total = int(total_shots) if total_shots else 0
    inferred_fields = []  # (字段名, 推测置信度, 依据列表)

    # 客观画面：优先用模型客观描述，缺失时用本地检测事实（不虚构视觉内容）
    model_description = _first_nonempty(
        raw_shot.get("description"),
        objective.get("summary"),
        objective.get("visual_changes"),
    )
    if _is_missing(model_description):
        # Gemini 画面反推失败：不生成伪画面描述
        description = ""
        inferred_fields.append(("description", 0.0, ["画面反推失败：Gemini 暂时不可用"]))
    else:
        description = str(model_description)

    # 景别
    model_shot_size = _first_nonempty(raw_shot.get("shot_type"), cinematography.get("shot_size"))
    if _is_missing(model_shot_size):
        shot_type, conf, ev = _infer_shot_size(duration_seconds, shot_id, total)
        inferred_fields.append(("shot_type", conf, ev))
    else:
        shot_type = str(model_shot_size)

    # 机位/运镜
    model_movement = _first_nonempty(
        raw_shot.get("camera_movement"), cinematography.get("camera_movement")
    )
    if _is_missing(model_movement):
        movement, conf, ev = _infer_camera_movement(duration_seconds, shot_id, total)
        inferred_fields.append(("camera_movement", conf, ev))
    else:
        movement = str(model_movement)

    # 情绪
    model_emotion = _first_nonempty(raw_shot.get("emotion"), creative.get("emotion"))
    if _is_missing(model_emotion):
        emotion, conf, ev = _infer_emotion(transcript)
        inferred_fields.append(("emotion", conf, ev))
    else:
        emotion = str(model_emotion)

    # 确定性三态汇总：根据 frame_observations 与实际采样帧数量裁决，
    # 不再使用模型 product.present 作为 fallback。
    frame_observations = _as_list(objective.get("frame_observations"))
    expected_count = len(_as_list(detected_shot.get("frames")))
    canonical_present = _canonical_product_present(frame_observations, expected_count)
    product["present"] = canonical_present
    has_person = _as_bool(raw_shot.get("has_person"), _as_bool(person.get("present")))
    has_product = canonical_present is True
    # 客观人脸字段：person.face_visible（null=未知，不当 false）
    has_face = person.get("face_visible")
    is_speaking = person.get("speaking")
    is_primary_visual = product.get("is_primary_visual")
    # canonical 三态别名（与 has_face/is_speaking 同源，显式暴露供 product_object 安全门）
    face_visible = has_face
    speaking = is_speaking
    # is_talking_head：仅当 face_visible 明确为 True 且 speaking 明确为 True 才为 True；
    # 任一为 None/False 一律 False（不把 null 当 false，但口播人物需双证据）
    is_talking_head = (face_visible is True) and (speaking is True)
    # 客观视觉字段的置信度/证据（可选，来自模型；缺失则为 None/[]）
    objective_confidence = _as_dict(raw_shot.get("objective_confidence"))
    face_visible_confidence = objective_confidence.get("face_visible")
    speaking_confidence = objective_confidence.get("speaking")
    is_primary_visual_confidence = objective_confidence.get("is_primary_visual")
    visual_evidence = _as_list(raw_shot.get("visual_evidence")) or _as_list(objective.get("evidence"))

    # 是否钩子
    model_is_hook = raw_shot.get("is_hook")
    if _is_missing(model_is_hook):
        model_is_hook = creative.get("is_hook")
    if _is_missing(model_is_hook):
        is_hook, conf, ev = _infer_is_hook(shot_id, start_time, duration_seconds)
        inferred_fields.append(("is_hook", conf, ev))
    else:
        is_hook = _as_bool(model_is_hook)

    # 镜头功能/脚本角色
    model_role = _first_nonempty(raw_shot.get("shot_role"), creative.get("shot_role"))
    if _is_missing(model_role):
        shot_role, conf, ev = _infer_shot_role(
            shot_id, total, transcript, start_time, duration_seconds
        )
        inferred_fields.append(("shot_role", conf, ev))
    else:
        shot_role = str(model_role)

    objective.setdefault("summary", description)
    objective.setdefault("frame_observations", [])
    objective.setdefault("subjects", [])
    objective.setdefault("person", person)
    objective.setdefault("product", product)
    objective.setdefault("scene", "")
    objective.setdefault("background", "")
    objective.setdefault("screen_text", [])
    objective.setdefault("visual_changes", "")
    objective["visual_blueprint"] = visual_blueprint
    cinematography.setdefault("shot_size", shot_type)
    cinematography.setdefault("camera_movement", movement)
    audio["transcript"] = transcript
    # 文案功能：口播为空标"无口播"，否则优先用模型值，缺失时按角色推测
    model_copy_function = audio.get("copy_function")
    if _is_missing(model_copy_function):
        audio["copy_function"] = "无口播" if not transcript else shot_role
    audio.setdefault("keywords", [])
    audio.setdefault("tone", "")
    creative["shot_role"] = shot_role
    creative.setdefault("emotion", emotion)
    creative["is_hook"] = is_hook
    if is_hook and _is_missing(creative.get("hook_type")):
        hook_type_value, _ = _infer_hook_type(shot_id, start_time, transcript, duration_seconds)
        if hook_type_value:
            creative["hook_type"] = hook_type_value
    creative.setdefault("attention_device", "")
    creative.setdefault("information_density", "")
    creative.setdefault("product_selling_point", None)
    creative.setdefault("conversion_function", None)
    replication.setdefault("must_keep", [])
    replication.setdefault("replaceable_elements", [])
    replication.setdefault("required_assets", [])
    # 复刻难度：缺失时按时长/位置保守推测（短镜低难度、末镜CTA低难度）
    if _is_missing(replication.get("difficulty")):
        replication["difficulty"] = "低" if duration_seconds <= 1.5 or (total > 1 and shot_id == total) else "中"
    replication.setdefault("prompt_cn", "")
    replication.setdefault("prompt_en", "")
    replication.setdefault("negative_prompt", "")

    material_analysis = _normalize_material_analysis(
        raw_shot.get("material_analysis"), description_text=description
    )

    # 置信度：模型给出则保留；否则按推测字段平均
    model_confidence = _clamp(raw_shot.get("confidence"))
    if model_confidence <= 0.0 and inferred_fields:
        model_confidence = round(sum(item[1] for item in inferred_fields) / len(inferred_fields), 2)

    inferred_field_names = [item[0] for item in inferred_fields]
    evidence = _as_list(raw_shot.get("evidence"))
    for _, _, ev in inferred_fields:
        evidence = evidence + ev
    uncertain = _as_list(raw_shot.get("uncertain_fields")) + inferred_field_names
    uncertain = list(dict.fromkeys(uncertain))

    blueprint_missing = _visual_blueprint_missing_sections(visual_blueprint)
    summary_is_detailed = len(_raw_summary.strip()) >= 60

    return {
        "shot_id": shot_id,
        "start_time": start_time,
        "end_time": end_time,
        "time_range": f"{start_time:.2f}-{end_time:.2f}s",
        "duration_seconds": duration_seconds,
        "duration": f"{duration_seconds:.2f}s",
        "shot_type": shot_type,
        "camera_movement": movement,
        "description": description,
        "transcript": transcript,
        "has_person": has_person,
        "has_product": has_product,
        "has_face": has_face,
        "is_speaking": is_speaking,
        "is_primary_visual": is_primary_visual,
        # 显式三态字段（canonical 名称）：face_visible/speaking/is_primary_visual
        # 为 True/False/None，前端/后端均不得把 null 当 false。
        "face_visible": face_visible,
        "speaking": speaking,
        "is_talking_head": is_talking_head,
        # 客观视觉置信度/证据（可选，缺失为 None/[]）
        "visual_provenance": {
            "face_visible_confidence": face_visible_confidence,
            "speaking_confidence": speaking_confidence,
            "is_primary_visual_confidence": is_primary_visual_confidence,
            "evidence": visual_evidence,
        },
        "is_hook": is_hook,
        "emotion": emotion,
        "shot_role": creative.get("shot_role", "无法判断"),
        "objective_observation": objective,
        "cinematography": cinematography,
        "audio_and_copy": audio,
        "creative_analysis": creative,
        "replication": replication,
        "material_analysis": material_analysis,
        "prompt_cn": replication.get("prompt_cn", ""),
        "prompt_en": replication.get("prompt_en", ""),
        "negative_prompt": replication.get("negative_prompt", ""),
        "confidence": model_confidence,
        "uncertain_fields": uncertain,
        "evidence": evidence,
        "inferred_fields": inferred_field_names,
        "transcript_segments": detected_shot.get("transcript_segments", []),
        "keyframes": [
            {"position": frame.get("position"), "time": frame.get("time")}
            for frame in detected_shot.get("frames", [])
        ],
        "visual_status": visual_status,
        "visual_detail_status": "complete" if has_gemini_visual and summary_is_detailed and not blueprint_missing else "incomplete",
        "visual_detail_missing": blueprint_missing + ([] if summary_is_detailed else ["summary_detail"]),
        "visual_summary": _raw_summary if has_gemini_visual else "",
        "visual_error": visual_error,
    }


def _summary_from_detail(value, default="无法判断"):
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        return str(_first_nonempty(value.get("summary"), value.get("description"), default=default))
    return default


def _normalize_hook_detail(raw_hook, storyboard, video_duration, degraded=False, reason=""):
    """标准化钩子综合分析，始终补齐验收要求的7个字段：
    钩子类型 / 出现时间 / 视觉证据 / 文案证据 / 吸引机制 / 可复刻公式 / 强度评分。
    保留 Gemini 原有字段（summary/hook_types/visual_hook/copy_hook/curiosity_or_conflict/
    effectiveness/improvements）以兼容旧数据；缺失字段由本地规则推测补齐。
    degraded=True 时标记 source 为本地降级分析，不伪装 Gemini 成功。
    """
    raw = _as_dict(raw_hook)
    hook_shots = [shot for shot in storyboard if shot.get("is_hook")]
    if not hook_shots and storyboard:
        hook_shots = [storyboard[0]]
    first = hook_shots[0] if hook_shots else {}

    appear_time = str(first.get("time_range", ""))
    visual_evidence = []
    for shot in hook_shots:
        summary = _as_dict(shot.get("objective_observation")).get("summary") or shot.get("description")
        if summary:
            visual_evidence.append(str(summary))
    copy_evidence = []
    for shot in hook_shots:
        transcript = shot.get("transcript")
        if transcript:
            copy_evidence.append(str(transcript))

    hook_types = _as_list(raw.get("hook_types"))
    if not hook_types:
        for shot in hook_shots:
            hook_type = _as_dict(shot.get("creative_analysis")).get("hook_type")
            if hook_type:
                hook_types.append(str(hook_type))
    if not hook_types and first:
        inferred_type, _ = _infer_hook_type(
            1, _as_float(first.get("start_time")),
            first.get("transcript", ""), _as_float(first.get("duration_seconds")),
        )
        if inferred_type:
            hook_types = [inferred_type]
    if not hook_types:
        hook_types = ["待定（本地推测）"]

    # 吸引机制
    attraction = str(raw.get("curiosity_or_conflict") or raw.get("effectiveness") or "")
    if not attraction:
        if first and _as_float(first.get("duration_seconds")) <= 1.5:
            attraction = "首镜强视觉冲击，3秒内抓住注意力"
        elif copy_evidence:
            attraction = "首镜口播前置核心利益/悬念，激发好奇与冲突"
        else:
            attraction = "黄金3秒前置（本地推测），具体机制待视觉确认"

    # 可复刻公式
    formula_parts = []
    if first:
        formula_parts.append(f"首镜{first.get('shot_type', '中景')}")
        formula_parts.append(f"{first.get('duration', '短')}内抛出核心信息")
    if copy_evidence:
        formula_parts.append("强情绪/利益点口播")
    else:
        formula_parts.append("视觉冲击替代口播")
    formula_parts.append("后续按脚本功能推进")
    replicable_formula = " + ".join(formula_parts)

    # 强度评分（0-1）
    score = 0.0
    if hook_shots:
        score += 0.3
    if first and _as_float(first.get("start_time")) < 3.0:
        score += 0.3
    if copy_evidence:
        score += 0.2
    if first and 0 < _as_float(first.get("duration_seconds")) <= 2.0:
        score += 0.2
    score = round(min(1.0, score), 2)

    source = "local_rules(降级)" if degraded else ("gemini" if raw else "local_rules")

    detail = {
        "summary": str(raw.get("summary") or ""),
        "hook_types": hook_types,
        "appear_time": appear_time,
        "visual_evidence": visual_evidence,
        "copy_evidence": copy_evidence,
        "attraction_mechanism": attraction,
        "replicable_formula": replicable_formula,
        "strength_score": score,
        # 兼容旧字段
        "visual_hook": str(raw.get("visual_hook") or ""),
        "copy_hook": str(raw.get("copy_hook") or ""),
        "curiosity_or_conflict": str(raw.get("curiosity_or_conflict") or ""),
        "effectiveness": str(raw.get("effectiveness") or ""),
        "improvements": _as_list(raw.get("improvements")),
        "source": source,
    }
    if not detail["summary"]:
        detail["summary"] = (
            f"钩子出现在{appear_time or '首镜'}，类型{'/'.join(hook_types)}，"
            f"强度评分{score}（{'降级分析' if degraded else '综合分析'}）"
        )
    return detail


def _infer_structure(storyboard):
    """基于镜头脚本角色推测一句话结构。"""
    roles = [str(shot.get("shot_role") or "") for shot in storyboard]
    if not roles:
        return "结构待定（本地推测）"
    # 去重保序
    seen = []
    for role in roles:
        if role and role not in seen:
            seen.append(role)
    return "→".join(seen) if seen else "结构待定（本地推测）"


def _infer_rhythm(storyboard, video_duration):
    if not storyboard:
        return "节奏待定（本地推测）"
    durations = [shot.get("duration_seconds", 0) for shot in storyboard]
    avg = sum(durations) / len(durations) if durations else 0
    if avg <= 1.5:
        return f"快节奏（平均镜头{avg:.2f}s，本地推测）"
    if avg >= 4.0:
        return f"慢节奏（平均镜头{avg:.2f}s，本地推测）"
    return f"中节奏（平均镜头{avg:.2f}s，本地推测）"


def _normalize_analysis(raw_result, shots, video_duration, model_name=GEMINI_MODEL):
    """校正模型输出，保留旧字段并补全详细报告；缺失字段由本地规则推测补齐。"""
    raw_result = _as_dict(raw_result)
    raw_storyboard = _as_list(raw_result.get("storyboard"))
    by_id = {}
    for index, item in enumerate(raw_storyboard, start=1):
        item = _as_dict(item)
        try:
            item_id = int(item.get("shot_id", index))
        except (TypeError, ValueError):
            item_id = index
        by_id[item_id] = item

    total_shots = len(shots)
    storyboard = [
        _normalize_shot(by_id.get(index, {}), shot, index, total_shots=total_shots, video_duration=video_duration)
        for index, shot in enumerate(shots, start=1)
    ]
    hook_detail = _normalize_hook_detail(
        raw_result.get("hook_analysis"), storyboard, video_duration, degraded=False
    )
    hook_summary = hook_detail["summary"]
    pacing = _as_dict(raw_result.get("pacing_analysis"))
    average_duration = round(
        sum(item["duration_seconds"] for item in storyboard) / max(1, len(storyboard)), 2
    )
    pacing.setdefault("average_shot_duration", average_duration)
    pacing.setdefault(
        "shots_per_10_seconds",
        round(len(storyboard) / video_duration * 10, 2) if video_duration > 0 else 0,
    )
    pacing.setdefault("summary", _summary_from_detail(raw_result.get("rhythm")))
    warnings = []
    if len(raw_storyboard) != len(shots):
        warnings.append(
            f"模型返回 {len(raw_storyboard)} 个镜头，已按检测到的 {len(shots)} 个镜头补齐或校正。"
        )
    inferred_count = sum(len(item.get("inferred_fields", [])) for item in storyboard)
    if inferred_count:
        warnings.append(
            f"共 {inferred_count} 个字段因 Gemini 缺失或返回“无法判断”，已由本地规则推测补齐（见各镜 evidence）。"
        )

    structure_value = str(raw_result.get("structure") or "")
    if _is_missing(structure_value):
        structure_value = _infer_structure(storyboard)
    rhythm_value = _summary_from_detail(raw_result.get("rhythm"))
    if _is_missing(rhythm_value):
        rhythm_value = _infer_rhythm(storyboard, video_duration)

    return {
        "analysis_version": ANALYSIS_VERSION,
        "degraded": False,
        "degraded_reason": "",
        "content_summary": str(raw_result.get("content_summary", "")),
        "content_type": str(raw_result.get("content_type", "")),
        "platform_style": str(raw_result.get("platform_style", "")),
        "target_audience": _as_list(raw_result.get("target_audience")),
        "core_product": raw_result.get("core_product"),
        "core_selling_points": _as_list(raw_result.get("core_selling_points")),
        "storyboard": storyboard,
        "hook_analysis": hook_summary,
        "hook_detail": hook_detail,
        "structure": structure_value,
        "narrative_structure": _as_list(raw_result.get("narrative_structure")),
        "rhythm": rhythm_value,
        "pacing_analysis": pacing,
        "visual_style": _as_dict(raw_result.get("visual_style")),
        "copywriting_analysis": _as_dict(raw_result.get("copywriting_analysis")),
        "emotional_curve": _as_list(raw_result.get("emotional_curve")),
        "conversion_path": _as_list(raw_result.get("conversion_path")),
        "viral_reasons": _as_list(raw_result.get("viral_reasons")),
        "weaknesses": _as_list(raw_result.get("weaknesses")),
        "replication_strategy": _as_dict(raw_result.get("replication_strategy")),
        "overall_confidence": _clamp(raw_result.get("overall_confidence")),
        "unknown_information": _as_list(raw_result.get("unknown_information")),
        "total_shots": len(storyboard),
        "warnings": warnings,
        "analysis_meta": {
            "model": model_name,
            "provider": "gemini",
            "degraded": False,
            "degraded_reason": "",
            "inferred_field_count": inferred_count,
            "detected_shots": len(shots),
            "sampled_frames": sum(len(shot.get("frames", [])) for shot in shots),
        },
    }


def _build_degraded_result(shots, reason, video_duration=0.0):
    """Gemini 全局失败时返回分镜切分+口播+时间+缩略图，画面反推标记为失败。"""
    total_shots = len(shots)
    storyboard = []
    for index, shot in enumerate(shots, start=1):
        normalized = _normalize_shot(
            {}, shot, index, total_shots=total_shots, video_duration=video_duration
        )
        # 不写伪画面描述到 summary
        normalized["objective_observation"]["summary"] = ""
        normalized["visual_status"] = "failed"
        normalized["visual_summary"] = ""
        normalized["visual_error"] = f"画面反推失败：{reason}"
        normalized["description"] = ""
        # 降级时无视觉信息：产品可见性必须为 null（needs_analysis），不能伪造 false
        normalized["objective_observation"]["product"]["present"] = None
        # 降级时无视觉信息：原料状态诚实标记为 unknown
        normalized["material_analysis"] = {
            "is_material_shot": False,
            "source_material": None,
            "state": "unknown",
            "action": None,
            "evidence": ["画面反推失败，原料状态未知"],
            "confidence": 0.0,
        }
        normalized["uncertain_fields"] = list(dict.fromkeys(
            normalized.get("uncertain_fields", []) + [
                "shot_type", "camera_movement", "emotion",
                "creative_analysis", "replication", "material_analysis",
            ]
        ))
        storyboard.append(normalized)

    hook_detail = _normalize_hook_detail(
        None, storyboard, video_duration, degraded=True, reason=reason
    )
    hook_summary = hook_detail["summary"]
    structure_value = _infer_structure(storyboard)
    rhythm_value = _infer_rhythm(storyboard, video_duration)
    pacing = {
        "average_shot_duration": round(
            sum(item["duration_seconds"] for item in storyboard) / max(1, len(storyboard)), 2
        ),
        "shots_per_10_seconds": round(
            len(storyboard) / video_duration * 10, 2 if video_duration > 0 else 0
        ) if video_duration > 0 else 0,
        "summary": rhythm_value,
    }

    return {
        "analysis_version": ANALYSIS_VERSION,
        "degraded": True,
        "degraded_reason": reason,
        "content_summary": "",
        "content_type": "",
        "platform_style": "",
        "target_audience": [],
        "core_product": None,
        "core_selling_points": [],
        "storyboard": storyboard,
        "hook_analysis": hook_summary,
        "hook_detail": hook_detail,
        "structure": structure_value,
        "narrative_structure": [],
        "rhythm": rhythm_value,
        "pacing_analysis": pacing,
        "visual_style": {},
        "copywriting_analysis": {},
        "emotional_curve": [],
        "conversion_path": [],
        "viral_reasons": [],
        "weaknesses": [],
        "replication_strategy": {},
        "overall_confidence": 0.3,
        "unknown_information": [f"画面反推失败：{reason}"],
        "total_shots": len(storyboard),
        "warnings": [f"画面反推失败：{reason}"],
        "analysis_meta": {
            "model": GEMINI_MODEL,
            "provider": "local_rules",
            "degraded": True,
            "degraded_reason": reason,
            "note": f"画面反推失败：{reason}；已保留分镜切分、口播和时间信息",
            "detected_shots": len(shots),
            "sampled_frames": sum(len(shot.get("frames", [])) for shot in shots),
        },
    }


def analyze_with_gemini(shots, asr_result, video_duration):
    """分批分析镜头，再用精简摘要生成全局报告，避免长 JSON 被截断。"""
    if not shots:
        return _build_degraded_result([], "没有检测到可分析的镜头")
    _safe_print(f"[拆解] 正在调用 {GEMINI_MODEL} 分析 {len(shots)} 个镜头...")
    started_at = time.time()
    try:
        batches = [
            shots[start : start + MODEL_SHOT_BATCH_SIZE]
            for start in range(0, len(shots), MODEL_SHOT_BATCH_SIZE)
        ]
        batch_results = {}
        worker_count = min(MODEL_BATCH_WORKERS, len(batches))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            future_to_index = {}
            for batch_index, batch in enumerate(batches):
                _safe_print(
                    f"[拆解] 已提交镜头 {batch[0]['shot_id']}-{batch[-1]['shot_id']}...",
                    flush=True,
                )
                future = executor.submit(_analyze_shot_batch_resilient, batch)
                future_to_index[future] = batch_index
            for future in as_completed(future_to_index):
                batch_index = future_to_index[future]
                batch = batches[batch_index]
                batch_results[batch_index] = future.result()
                _safe_print(
                    f"[拆解] 镜头 {batch[0]['shot_id']}-{batch[-1]['shot_id']}分析完成",
                    flush=True,
                )

        raw_storyboard = []
        batch_errors = []
        for batch_index in range(len(batches)):
            batch_items, errors = batch_results[batch_index]
            raw_storyboard.extend(batch_items)
            batch_errors.extend(errors)
        if not raw_storyboard:
            raise RuntimeError("所有镜头的视觉分析均失败")

        # 定向重试：提取缺失的 shot_id，逐镜头重试最多2轮
        analyzed_ids = set(_as_dict(item).get("shot_id") for item in raw_storyboard)
        all_shot_ids = set(s["shot_id"] for s in shots)
        missing_ids = all_shot_ids - analyzed_ids
        retry_round = 0
        max_retry_rounds = 2
        while missing_ids and retry_round < max_retry_rounds:
            retry_round += 1
            missing_shots = [s for s in shots if s["shot_id"] in missing_ids]
            _safe_print(f"[拆解] 第{retry_round}轮定向重试：镜头 {sorted(missing_ids)}", flush=True)
            for ms in missing_shots:
                try:
                    single_items, single_errors = _analyze_shot_batch_resilient([ms])
                    raw_storyboard.extend(single_items)
                    if not single_errors:
                        missing_ids.discard(ms["shot_id"])
                    else:
                        batch_errors.extend(single_errors)
                except Exception:
                    pass
            # Re-check missing after this round
            analyzed_ids = set(_as_dict(item).get("shot_id") for item in raw_storyboard)
            missing_ids = all_shot_ids - analyzed_ids

        if missing_ids:
            _safe_print(f"[拆解] 重试后仍失败：镜头 {sorted(missing_ids)}", flush=True)
            batch_errors.append(f"镜头 {sorted(missing_ids)} 视觉分析失败")

        _safe_print("[拆解] 正在并行生成内容结构与营销复刻报告...")
        raw_result, global_errors = _analyze_global(
            raw_storyboard, shots, asr_result, video_duration
        )
        for message in global_errors:
            _safe_print(f"[拆解] 全局报告：{message}")
        # 单次窄范围复核：对 frame_observations 有问题的镜头做最多 1 次复核
        shot_by_id = {s["shot_id"]: s for s in shots}
        for item in raw_storyboard:
            item = _as_dict(item)
            sid = item.get("shot_id")
            detected = shot_by_id.get(sid)
            if detected and _needs_product_visibility_recheck(item, detected):
                try:
                    _safe_print(f"[拆解] 镜头{sid}产品可见性窄范围复核...", flush=True)
                    _recheck_shot_product_visibility(detected, item)
                except Exception as error:
                    _safe_print(f"[拆解] 镜头{sid}复核失败：{_safe_error_message(error)}")

        raw_result["storyboard"] = raw_storyboard
        result = _normalize_analysis(raw_result, shots, video_duration)
        result["warnings"].extend(batch_errors + global_errors)
        result["analysis_meta"]["elapsed_seconds"] = round(
            time.time() - started_at, 2
        )
        result["analysis_meta"]["batch_size"] = MODEL_SHOT_BATCH_SIZE
        result["analysis_meta"]["batch_workers"] = MODEL_BATCH_WORKERS
        result["analysis_meta"]["analyzed_shots"] = len(raw_storyboard)
        _safe_print(f"[拆解] 综合分析完成，耗时 {time.time() - started_at:.1f}s")
        return result
    except Exception as error:
        message = _safe_error_message(error)
        _safe_print(f"[拆解] 综合分析失败：{message}")
        return _build_degraded_result(shots, message, video_duration=video_duration)


# ============================================================
# 主函数
# ============================================================
def analyze_video(video_path):
    """一键完成语音识别、镜头检测、时间对齐和综合拆解。"""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError("视频文件不存在")
    print("\n" + "=" * 60)
    print(f"[拆解] 开始拆解视频：{video_path}")
    print("=" * 60)

    asr_result = transcribe_audio(video_path)
    shots, duration, fps = extract_keyframes(video_path)
    shots = align_transcript_to_shots(shots, asr_result.get("segments", []))
    analysis = analyze_with_gemini(shots, asr_result, duration)
    analysis["transcript"] = asr_result.get("full_text", "")
    analysis["asr_segments"] = asr_result.get("segments", [])
    analysis["asr_status"] = asr_result.get("status", "unknown")
    analysis["video_duration"] = duration
    analysis["fps"] = fps
    analysis.setdefault("warnings", [])
    if asr_result.get("status") == "error":
        analysis["warnings"].append(
            f"语音识别不可用：{asr_result.get('error', '未知错误')}"
        )

    print("\n[拆解] 拆解完成")
    print(f"  - 检测镜头：{analysis.get('total_shots', len(shots))}")
    print(f"  - 视频时长：{duration}s")
    print(f"  - 是否降级：{'是' if analysis.get('degraded') else '否'}")
    return analysis


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("用法：python engine.py <视频路径>")
        sys.exit(1)
    result = analyze_video(sys.argv[1])
    print("\n" + json.dumps(result, ensure_ascii=False, indent=2))
