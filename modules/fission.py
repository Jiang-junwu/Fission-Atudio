"""镜头级视频裂变计划器。

本模块只负责把拆解结果转换成可执行的裂变计划，不调用模型。
实际渲染由 fission_renderer.py 逐镜执行，因此计划可以离线测试、
人工确认并准确估算需要生成的片段数量。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
import uuid


STRATEGIES = {
    "replace": {
        "name": "分镜替换",
        "summary": "保留脚本顺序和镜头时长，逐镜替换视觉内容。",
        "render_mode": "shot_pipeline",
    },
    "material": {
        "name": "原料分镜替换",
        "summary": "只替换产品、原料、成分和制作过程镜头。",
        "render_mode": "shot_pipeline",
    },
    "avatar": {
        "name": "人物替换",
        "summary": "把真人口播镜头替换成数字人，商品与场景镜头保持原逻辑。",
        "render_mode": "avatar_provider",
    },
    "hook": {
        "name": "爆款结构",
        "summary": "替换前3至5秒钩子，保留后续正文和转化结构。",
        "render_mode": "shot_pipeline",
    },
    "remix": {
        "name": "重新混剪",
        "summary": "保留脚本功能顺序，重新设计画面、剪辑密度和转场。",
        "render_mode": "ffmpeg_remix",
    },
    "expand": {
        "name": "前贴新增",
        "summary": "在原片开头新增2至5秒钩子前贴，明确视觉与音频衔接。",
        "render_mode": "shot_pipeline",
    },
    "rebuild": {
        "name": "一键复刻",
        "summary": "使用参考视频的全部有效分镜和产品图，逐镜重新生成画面，最后按原时间线合成完整视频。",
        "render_mode": "shot_pipeline",
    },
}

VARIANT_STYLES = [
    "结果前置、节奏紧凑、首屏强视觉冲击",
    "真实测评感、自然手持、可信生活化表达",
    "高级商业广告感、干净布光、产品质感突出",
    "UGC种草感、近距离互动、口语化表达",
    "高信息密度、快速切镜、字幕节奏鲜明",
    "情绪氛围感、柔和运镜、细节特写丰富",
    "强对比结构、前后变化明确、证明镜头突出",
    "教程演示感、步骤清晰、动作连续可复现",
    "极简视觉、主体集中、CTA直接明确",
    "动态镜头、角度变化丰富、年轻化节奏",
]

RAW_MATERIAL_KEYWORDS = {
    "原料",
    "食材",
    "配料",
    "成分",
    "奶",
    "粉末",
    "液体",
    "膏体",
    "植物",
    "萃取",
    "冲泡",
    "倒入",
    "搅拌",
    "制作过程",
}


MATERIAL_CONFIDENCE_THRESHOLD = 0.5

# 每个源状态需要哪类参考图（列表，支持多参考：grinding 必须 raw+powder 两种）
# raw=整粒身份图; feeding 复用 raw; grinding 必须 raw+powder; powder 必须用 powder; liquid 必须用 liquid
# 禁止用 raw 近似 powder/liquid —— 缺少就保持待确认，不伪装精准替换
STATE_REFERENCE_KEYS = {
    "raw": ["raw"],
    "feeding": ["raw"],
    "grinding": ["raw", "powder"],
    "powder": ["powder"],
    "liquid": ["liquid"],
}
# 兼容旧代码的单键映射（取首个）—— 已废弃，保留空 dict 避免旧引用报错
STATE_REFERENCE_KEY = {}

VALID_STATES = {"raw", "feeding", "grinding", "powder", "liquid", "unknown", "none"}

# 允许作为受控参考视频的扩展名（与后端 ALLOWED_VIDEO_SUFFIXES 保持一致）
_SOURCE_VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv"}
# 允许作为受控参考图的扩展名（与后端 ALLOWED_IMAGE_SUFFIXES 保持一致）
_REFERENCE_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def _source_video_available(source_video_path):
    """检查真实的受控源视频/裁片是否可被多模态生成使用。

    precise_multimodal 必须同时具备：所有所需状态参考图 + 可用的源视频裁片。
    这里做真实可解码校验：用 cv2.VideoCapture 打开、确认帧数>0、FPS>0、
    可读出至少一帧，避免用“扩展名+非空假文件”冒充可用。cv2 不可用时
    降级为 False（不伪装可用）。后端 build_fission_plan 在 resolve 后传入本机
    受控路径，离线测试用真实临时文件（cv2 生成最小 MP4）。
    """
    if not source_video_path:
        return False
    try:
        p = str(source_video_path)
        if not p:
            return False
        ext = os.path.splitext(p)[1].lower()
        if ext not in _SOURCE_VIDEO_SUFFIXES:
            return False
        if not os.path.isfile(p) or os.path.getsize(p) <= 0:
            return False
    except (OSError, ValueError, TypeError):
        return False
    try:
        import cv2  # 懒导入：保持纯计划模块可被无 cv2 环境导入
    except ImportError:
        return False
    cap = None
    try:
        cap = cv2.VideoCapture(p)
        if not cap.isOpened():
            return False
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if frame_count <= 0 or fps <= 0:
            return False
        # 必须真正读出一帧，确认流可解码（避免损坏/伪造字节）
        ret, _frame = cap.read()
        return bool(ret)
    except Exception:
        return False
    finally:
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass


def _reference_image_available(reference_image_path):
    """检查受控状态参考图是否真实存在且可解码。

    用 Pillow 打开并 verify，再重新打开确认像素可读，避免用“扩展名+非空假文件”
    或损坏字节冒充可用参考图。Pillow 不可用时降级为 False（不伪装可用）。
    """
    if not reference_image_path:
        return False
    try:
        p = str(reference_image_path)
        if not p:
            return False
        ext = os.path.splitext(p)[1].lower()
        if ext not in _REFERENCE_IMAGE_SUFFIXES:
            return False
        if not os.path.isfile(p) or os.path.getsize(p) <= 0:
            return False
    except (OSError, ValueError, TypeError):
        return False
    try:
        from PIL import Image  # 懒导入
    except ImportError:
        return False
    try:
        with Image.open(p) as img:
            img.verify()  # 校验文件完整性（不解码像素）
        # verify 后必须重新打开才能读取像素；再次确认可加载
        with Image.open(p) as img:
            img.load()
        return True
    except Exception:
        return False


def _default_target_state_labels(target_material):
    """根据 target_material 动态生成默认 state labels，不硬编码任何特定原料。"""
    return {
        "raw": f"{target_material}整粒",
        "feeding": f"{target_material}倒入",
        "grinding": f"{target_material}研磨过程",
        "powder": f"{target_material}粉末",
        "liquid": f"{target_material}浆/液体",
    }


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _as_list(value):
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    return [value]


def _as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "是", "有"}
    return bool(value)


def _text(*values):
    return " ".join(str(value) for value in values if value not in (None, "", [], {}))


def _shot_transcript(shot):
    audio = _as_dict(shot.get("audio_and_copy"))
    return str(shot.get("transcript") or audio.get("transcript") or "").strip()


def _shot_description(shot):
    objective = _as_dict(shot.get("objective_observation"))
    return str(
        shot.get("description")
        or objective.get("summary")
        or objective.get("visual_changes")
        or "无法判断"
    ).strip()


def _shot_prompt(shot):
    replication = _as_dict(shot.get("replication"))
    return str(
        shot.get("prompt_cn")
        or replication.get("prompt_cn")
        or shot.get("prompt_en")
        or replication.get("prompt_en")
        or _shot_description(shot)
    ).strip()


def _shot_material_analysis(shot):
    """从拆解结果中提取 material_analysis，兼容旧数据时做保守关键词推断。"""
    material = _as_dict(shot.get("material_analysis"))
    # 有 Gemini 确认的 material_analysis 直接返回
    if material and (material.get("is_material_shot") or _as_float(material.get("confidence"), 0.0) > 0):
        return {
            "is_material_shot": _as_bool(material.get("is_material_shot")),
            "source_material": material.get("source_material"),
            "state": str(material.get("state") or "unknown").lower(),
            "action": material.get("action"),
            "evidence": _as_list(material.get("evidence")),
            "confidence": _as_float(material.get("confidence"), 0.0),
        }
    # 兼容旧拆解数据：保守关键词推断，不使用 has_product
    description = _shot_description(shot).lower()
    for keywords, state, source in [
        (["粉末", "powder", "粉"], "powder", None),
        (["整豆", "coffee bean", "beans", "颗粒"], "raw", None),
        (["倒入", "投料", "feeding", "pour"], "feeding", None),
        (["研磨", "grind", "grinding", "粉碎"], "grinding", None),
        (["液体", "萃取", "liquid", "汁"], "liquid", None),
    ]:
        if any(keyword in description for keyword in keywords):
            return {
                "is_material_shot": True,
                "source_material": source,
                "state": state,
                "action": None,
                "evidence": ["兼容旧拆解数据的关键词推断"],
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


def _shot_flags(shot):
    objective = _as_dict(shot.get("objective_observation"))
    person = _as_dict(objective.get("person"))
    product = _as_dict(objective.get("product"))
    description = _text(
        _shot_description(shot),
        product.get("category"),
        product.get("appearance"),
        product.get("action"),
    ).lower()
    has_person = _as_bool(shot.get("has_person")) or _as_bool(person.get("present"))
    has_product = _as_bool(shot.get("has_product")) or _as_bool(product.get("present"))
    has_raw_material = _as_bool(shot.get("has_raw_material")) or any(
        keyword in description for keyword in RAW_MATERIAL_KEYWORDS
    )
    material_analysis = _shot_material_analysis(shot)
    transcript = _shot_transcript(shot)
    # is_talking_head：仅当 face_visible 明确为 True 且 speaking 明确为 True 才为 True；
    # 任一为 None/未知一律 False（不把 null 当 false，但口播人物需双证据）。
    face_visible = person.get("face_visible")
    speaking = person.get("speaking")
    is_talking_head = (face_visible is True) and (speaking is True)
    return {
        "has_person": has_person,
        "has_product": has_product,
        "has_raw_material": has_raw_material,
        "has_face": face_visible,
        "is_speaking": speaking,
        "is_talking_head": is_talking_head,
        "material_analysis": material_analysis,
    }


# ============================================================
# 统一人物/人脸阻断语义（server 与 fission_renderer 共用，避免分叉）
# ============================================================
def shot_face_blocks(shot):
    """兼容旧名，委托 shot_has_visible_face。"""
    return shot_has_visible_face(shot)


def shot_has_visible_face(shot):
    """客观判定镜头是否含可见人脸（face_visible is True 或 has_face）。

    仅供提示词强调/统计参考，不作为 generate_replace 的阻断信号。
    canonical decide_shot_processing 不因人脸退回原片。
    """
    objective = _as_dict(shot.get("objective_observation"))
    person = _as_dict(objective.get("person"))
    flags = _as_dict(shot.get("flags"))
    if person.get("face_visible") is True:
        return True
    if _as_bool(shot.get("has_face")) or _as_bool(flags.get("has_face")):
        return True
    return False


def shot_has_person(shot):
    """是否含人物/人体主体信号（has_person / has_human / person.present）。

    用于未通过 product_object 精确安全门时的复用判定。
    """
    objective = _as_dict(shot.get("objective_observation"))
    person = _as_dict(objective.get("person"))
    flags = _as_dict(shot.get("flags"))
    return (
        _as_bool(shot.get("has_person")) or _as_bool(flags.get("has_person"))
        or _as_bool(shot.get("has_human")) or _as_bool(flags.get("has_human"))
        or _as_bool(person.get("present"))
    )


def shot_replacement_mode(shot, material_profile=None):
    """读取替换主体模式（canonical）：优先 shot 自身 replacement_subject_mode，
    回退 material_profile 的 replacement_subject_mode / entity_mode / product_entity_mode，
    再回退 shot 的 product_object_mode 标记。"""
    mode = shot.get("replacement_subject_mode")
    if not mode:
        mp = _as_dict(material_profile)
        mode = mp.get("replacement_subject_mode") or mp.get("entity_mode") or mp.get("product_entity_mode")
    if not mode and _as_bool(shot.get("product_object_mode")):
        mode = "product_object"
    return str(mode or "").strip()


def shot_passes_product_object_gate(shot, material_profile=None):
    """product_object 精确安全门（canonical core）：

    replacement_subject_mode==product_object 且 product.present is True 才放行。
    face_visible/has_person 不影响放行——人脸/人物只作为生成提示词的"保持人物
    不变"约束，不阻断替换。is_primary_visual 仅影响提示词强调，不是替换前提。

    通用 replace_visual 不经此门——按各自裂变方式生成。"""
    if shot_replacement_mode(shot, material_profile) != "product_object":
        return False
    objective = _as_dict(shot.get("objective_observation"))
    product = _as_dict(objective.get("product"))
    return product.get("present") is True


def shot_must_reuse_for_person(shot, material_profile=None):
    """产品在场即可替换，不再因人脸强制复用。

    与 canonical decide_shot_processing 对齐：仅当处理判定非 generate_replace
    时才复用。face_visible / has_person / has_human 不再阻断替换——生成约束
    （只改变产品/原料，人物不得改变）由提示词与 provider 保证，不由处理判定回退。
    """
    processing, _reason = decide_shot_processing(shot, material_profile)
    return processing != "generate_replace"


def decide_shot_processing(shot, material_profile=None):
    """canonical 单一判定（唯一后端来源）：镜头处理方式。

    所有执行入口统一委托本函数。产品/原料替换链路判定仅当确属该链路时应用：
    strategy 为 product_object/material，或 operation=replace_material。
    通用 replace_visual 不视为产品替换，按各自裂变方式的生成逻辑执行。

    产品/原料替换链路（product_object 模式 / 原料镜头 / replace_material 操作）：
    统一按 product.present 三态裁决，is_material 不得覆盖此三态：
    - product.present is True → generate_replace
      （保持人脸、人物、动作、背景、构图和原音频，只替换产品/原料；人物不得改变）
    - product.present is False → reuse_original
    - product.present is None/unknown/缺失 → needs_analysis（绝不能作为正常 reuse_original）
      is_material=true + present=null 同样必须 needs_analysis。
    人脸/人物只影响生成提示词中的"保持人物不变"，绝不导致复用或阻断。
    is_primary_visual 同样仅影响提示词强调，不改变三态结论。

    通用裂变形式（replace_visual/avatar/hook/remix）：按 operation 判定，
    不受产品可见性规则影响。
    needs_confirmation 仅表示参考产品图/状态参考图不足，是独立阻塞态，不由本函数
    转换为 reuse_original（由调用方在缺参考时设为 blocked/needs_confirmation）。

    返回 (processing, reason)。processing 取值：
    generate_replace / reuse_original / needs_analysis。
    """
    op = str(shot.get("operation", "keep"))
    objective = _as_dict(shot.get("objective_observation"))
    product = _as_dict(objective.get("product"))
    present = product.get("present")
    flags = _as_dict(shot.get("flags"))
    material = _as_dict(flags.get("material_analysis") or shot.get("material_analysis"))
    is_material = bool(material.get("is_material_shot"))
    is_product_object = shot_replacement_mode(shot, material_profile) == "product_object"

    # needs_analysis 优先检查：产品识别未知时阻断，不回退为 reuse_original
    if shot.get("needs_analysis"):
        return "needs_analysis", "产品识别未知，需重新识别"

    # rebuild（一键复刻）：generate_visual 是全镜重制，始终生成，不受原产品 present 三态影响
    if op == "generate_visual":
        return "generate_replace", "一键复刻全镜重制"

    # 产品/原料替换链路：product_object 模式 / 原料镜头 / replace_material 操作。
    # 通用 replace_visual 不在此链路——按各自裂变方式的生成逻辑执行。
    in_product_link = is_product_object or is_material or op == "replace_material"
    if in_product_link:
        # 统一按 product.present 三态裁决：is_material 不得覆盖此三态。
        if present is True:
            return ("generate_replace",
                    "产品/原料在场，仅替换产品/原料（保留人脸/人物/动作/背景/构图/原音频）")
        if present is False:
            return "reuse_original", "产品/原料不在场，复用原片"
        # present is None/unknown/缺失 → 绝不能作为正常 reuse_original
        return "needs_analysis", "产品/原料识别未知，需重新识别"

    # 通用裂变形式：按 operation 判定，不受产品可见性规则影响
    if op in GENERATED_OPERATIONS:
        return "generate_replace", "生成操作"
    return "reuse_original", "非生成操作，复用原片"


def _infer_role(shot, index):
    creative = _as_dict(shot.get("creative_analysis"))
    audio = _as_dict(shot.get("audio_and_copy"))
    role_text = _text(
        shot.get("shot_role"),
        creative.get("shot_role"),
        audio.get("copy_function"),
    ).lower()
    if _as_bool(shot.get("is_hook")) or _as_bool(creative.get("is_hook")) or index == 0:
        return "hook"
    role_keywords = [
        ("cta", {"cta", "行动号召", "购买", "下单", "转化"}),
        ("proof", {"证明", "证言", "效果", "背书", "信任", "对比"}),
        ("demo", {"演示", "使用", "教程", "步骤", "展示"}),
        ("selling_point", {"卖点", "利益点", "优势", "价值"}),
        ("pain", {"痛点", "问题", "困扰", "冲突"}),
        ("transition", {"过渡", "承接"}),
    ]
    for role, keywords in role_keywords:
        if any(keyword in role_text for keyword in keywords):
            return role
    return "body"


_TIME_EPS = 0.011  # 允许的浮点误差（略大于 0.01s 精度）


def _parse_time_range(text):
    """从 '0.00-2.36s' 或 '0.00–2.36s' 这类字符串解析出 (start, end)。
    失败返回 (None, None)。不编造时间。"""
    if not isinstance(text, str) or not text:
        return None, None
    import re as _re
    m = _re.search(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", text)
    if not m:
        return None, None
    try:
        return float(m.group(1)), float(m.group(2))
    except (TypeError, ValueError):
        return None, None


def normalize_shot_time(shot):
    """规范化单个镜头的时间字段，精度 0.01 秒。

    兼容旧字段：start/end、time_range、duration/duration_seconds。
    新结果必有三字段 start_time/end_time/duration_seconds。
    缺时间时不编造：全部为 0.0（由 validate_shot_timeline 判定非法）。

    返回 dict: {start_time, end_time, duration_seconds, time_range, duration}
    """
    shot = _as_dict(shot)
    start_time = _as_float(shot.get("start_time"))
    end_time = _as_float(shot.get("end_time"))
    # 兼容旧字段 start/end
    if start_time == 0.0 and shot.get("start") is not None:
        start_time = _as_float(shot.get("start"))
    if end_time == 0.0 and shot.get("end") is not None:
        end_time = _as_float(shot.get("end"))
    # 兼容 time_range 字符串
    if (start_time == 0.0 and end_time == 0.0) and shot.get("time_range"):
        tr_start, tr_end = _parse_time_range(shot.get("time_range"))
        if tr_start is not None:
            start_time = tr_start
        if tr_end is not None:
            end_time = tr_end
    duration = _as_float(shot.get("duration_seconds"))
    if duration <= 0:
        duration = _as_float(shot.get("duration"))
    # 推导缺失的第三字段（不编造，只用已有两字段算）
    if duration <= 0 and end_time > start_time:
        duration = end_time - start_time
    if end_time <= start_time and duration > 0:
        end_time = start_time + duration
    if duration <= 0 and end_time > start_time:
        duration = end_time - start_time
    start_time = round(start_time, 2)
    end_time = round(end_time, 2)
    duration = round(duration, 2)
    return {
        "start_time": start_time,
        "end_time": end_time,
        "duration_seconds": duration,
        "time_range": f"{start_time:.2f}-{end_time:.2f}s",
        "duration": f"{duration:.2f}s",
    }


def validate_shot_timeline(storyboard):
    """校验镜头时间线：end>start、duration=end-start、不重叠越界。
    允许极小浮点误差（_TIME_EPS）。不允许缺时间时编造。
    直接读取原始数值校验，不依赖 normalize 的修复（避免非法值被修复后通过）。
    返回 (ok:bool, errors:list[str])
    """
    errors = []
    items = []
    for index, raw_shot in enumerate(_as_list(storyboard)):
        shot = _as_dict(raw_shot)
        shot_id = shot.get("shot_id", index + 1)
        # 读取原始数值（兼容旧字段），不修复非法值
        start_time = _as_float(shot.get("start_time"))
        end_time = _as_float(shot.get("end_time"))
        if start_time == 0.0 and shot.get("start") is not None:
            start_time = _as_float(shot.get("start"))
        if end_time == 0.0 and shot.get("end") is not None:
            end_time = _as_float(shot.get("end"))
        if start_time == 0.0 and end_time == 0.0 and shot.get("time_range"):
            tr_start, tr_end = _parse_time_range(shot.get("time_range"))
            if tr_start is not None:
                start_time = tr_start
            if tr_end is not None:
                end_time = tr_end
        duration = _as_float(shot.get("duration_seconds"))
        if duration <= 0:
            duration = _as_float(shot.get("duration"))
        st, en, du = round(start_time, 2), round(end_time, 2), round(duration, 2)
        # 缺时间：不编造，判非法
        if st == 0.0 and en == 0.0 and du == 0.0:
            errors.append(f"镜头{shot_id} 缺少时间信息（不允许编造）")
            items.append({"shot_id": shot_id, "start": st, "end": en})
            continue
        if en <= st:
            errors.append(f"镜头{shot_id} end_time({en}) 必须大于 start_time({st})")
        if du > 0 and abs(du - (en - st)) > _TIME_EPS:
            errors.append(
                f"镜头{shot_id} duration({du}) != end-start({round(en - st, 2)})"
            )
        if du <= 0 and en > st:
            # duration 缺失但 end>start，可推导，不算错（但需补齐）
            pass
        elif du <= 0:
            errors.append(f"镜头{shot_id} duration 必须为正数")
        items.append({"shot_id": shot_id, "start": st, "end": en})
    # 不重叠越界：按 start_time 排序后，相邻镜头前一个 end 不超过后一个 start（允许误差）
    ordered = sorted(items, key=lambda x: (x["start"], x["shot_id"]))
    for i in range(1, len(ordered)):
        prev, cur = ordered[i - 1], ordered[i]
        if cur["start"] < prev["end"] - _TIME_EPS:
            errors.append(
                f"镜头{cur['shot_id']} start({cur['start']}) 与镜头{prev['shot_id']} "
                f"end({prev['end']}) 重叠越界"
            )
    return (len(errors) == 0), errors





def enforce_product_only_replacement(timeline):
    """产品/原料替换约束：只改变产品/原料，人物、脸、动作、服装、背景不得改变。

    与 canonical decide_shot_processing 对齐：产品在场即替换，人脸不阻断生成。
    生成约束（只改变产品/原料，人物不得改变）由提示词与 provider 保证，不是跳过替换的理由。
    通用 replace_visual 等非产品链路操作不被产品规则降级。

    把 canonical 判定为非 generate_replace 的产品链路已标记生成镜头降级为 keep；
    present=None 的产品链路镜头标记需重新识别（needs_analysis），不伪装为正常复用。
    返回 warnings 列表。
    """
    warnings = []
    for shot in timeline:
        op = str(shot.get("operation", "keep"))
        if op not in GENERATED_OPERATIONS:
            continue
        processing, reason = decide_shot_processing(shot)
        if processing == "generate_replace":
            continue
        shot["operation"] = "blocked"
        shot["source"] = "original"
        shot["audio_policy"] = "keep_original"
        shot.pop("precise_multimodal", None)
        if processing == "needs_analysis":
            shot["reason"] = "产品识别未知，需重新识别（needs_analysis）"
            warnings.append(f"镜头{shot.get('shot_id')} 产品识别未知，需重新识别")
        else:
            shot["reason"] = f"非可替换镜头，复用原片：{reason}"
            warnings.append(f"镜头{shot.get('shot_id')} {reason}")
    return warnings


def _base_timeline(storyboard):
    timeline = []
    for index, raw_shot in enumerate(_as_list(storyboard)):
        shot = copy.deepcopy(_as_dict(raw_shot))
        shot_id = shot.get("shot_id", index + 1)
        nt = normalize_shot_time(shot)
        start_time = nt["start_time"]
        end_time = nt["end_time"]
        duration = nt["duration_seconds"]
        # 兼容旧推导：duration<=0 但 end>start 时推导；end<=start 但 duration>0 时推导
        if duration <= 0 and end_time > start_time:
            duration = round(end_time - start_time, 2)
        if end_time <= start_time and duration > 0:
            end_time = round(start_time + duration, 2)
        # 仍无效则保持 0（不编造，validate_shot_timeline 会判非法）
        flags = _shot_flags(shot)
        objective = _as_dict(shot.get("objective_observation"))
        person = _as_dict(objective.get("person"))
        product = _as_dict(objective.get("product"))
        # 保留客观三态字段穿过 base timeline，供 product_object 精确安全门与下游渲染使用：
        # face_visible / speaking / is_primary_visual 为三态（True/False/None），
        # 不得被 _as_bool 折叠成二态（unknown 不能当 false）。
        face_visible = person.get("face_visible")
        speaking = person.get("speaking")
        is_primary_visual = product.get("is_primary_visual")
        timeline.append(
            {
                "shot_id": shot_id,
                "original_index": index,
                "start_time": round(start_time, 2),
                "end_time": round(end_time, 2),
                "duration_seconds": round(duration, 2),
                "time_range": f"{round(start_time, 2):.2f}-{round(end_time, 2):.2f}s",
                "duration": f"{round(duration, 2):.2f}s",
                "role": _infer_role(shot, index),
                "operation": "keep",
                "source": "original",
                "audio_policy": "keep_original",
                "transcript": _shot_transcript(shot),
                "description": _shot_description(shot),
                "prompt": _shot_prompt(shot),
                "flags": flags,
                "reason": "保留原镜头",
                # 客观观察穿透：product_object 模式据此判定 is_primary_visual/face_visible
                "objective_observation": objective,
                # 显式三态字段（前端/后端均不得把 null 当 false）
                "face_visible": face_visible,
                "speaking": speaking,
                "is_primary_visual": is_primary_visual,
                "has_face": face_visible,
                "is_speaking": speaking,
                "material_analysis": _shot_material_analysis(shot),
            }
        )
    return timeline


def _variant_seed(strategy, index, storyboard):
    raw = json.dumps(
        {
            "strategy": strategy,
            "index": index,
            "shots": [shot.get("shot_id") for shot in storyboard],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return int(hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8], 16)


def _mark_replace(shot, operation, reason, audio_policy="keep_original",
                  positive_target="", negative_constraints=None):
    shot["operation"] = operation
    shot["source"] = "generated"
    shot["reason"] = reason
    shot["audio_policy"] = audio_policy
    shot["estimated_task_count"] = 1
    shot["positive_target"] = positive_target or reason
    shot["negative_constraints"] = negative_constraints or []


def _apply_replace(timeline, variant_index, options):
    for shot in timeline:
        _mark_replace(
            shot,
            "replace_visual",
            "保留该镜头的表达意图、口播和时长，替换为新产品视觉",
        )
        shot["prompt"] += f"；采用{VARIANT_STYLES[variant_index % len(VARIANT_STYLES)]}"
    return []


def _apply_material_product_object(timeline, target_material, material_profile,
                                   source_video_available, warnings):
    """product_object 模式：成品物件替换（珠宝/杯/电器等）。

    规则：
    - 按 objective_observation.product.present（产品清晰可见）选择替换镜头
    - 任何清晰可见的产品出现都应替换，即使产品不是画面主视觉
    - is_primary_visual 仅影响提示词的产品强调程度，不是替换前提
    - 手腕/手持产品特写允许替换
    - 产品在场即替换（保留人脸/人物/背景/构图/原音频，只替换产品）
    - 产品不可见（present False）复用原片
    - 产品识别未知（present None）需重新识别，不伪装为正常复用
    - 背景镜头、纯模特镜头复用原片
    """
    needs_confirmation_shots = []
    state_ref_images = _as_dict(material_profile.get("state_reference_images"))
    target_visual_traits = material_profile.get("target_visual_traits") or ""

    for shot in timeline:
        flags = _as_dict(shot.get("flags"))
        objective = _as_dict(shot.get("objective_observation"))
        product = _as_dict(objective.get("product"))
        person = _as_dict(objective.get("person"))
        # 清晰可见产品驱动替换；is_primary_visual 仅影响提示词强调，不是替换前提。
        # objective_observation.product.present 是权威字段：present is True 才允许替换；
        # present 为 False 或 None 必须复用。旧 flags.has_product 不得覆盖/反转 false 或 null。
        product_present = product.get("present")
        has_product = product_present is True
        # 新规则：product.present=true 即允许替换，不检查人脸
        # product.present 为 None/未知 → 标记待重新识别，不直接复用
        if product_present is None:
            shot["operation"] = "keep"
            shot["source"] = "original"
            shot["reason"] = "产品是否在场未知，需重新拆解确认"
            continue
        if not has_product:
            shot["operation"] = "keep"
            shot["source"] = "original"
            shot["reason"] = "产品未清晰可见（present 非 true），保持原片"
            continue
        confidence = _as_float(material_profile.get("product_analysis_provenance", {}).get("confidence", 0), 0.0)

        # 产品在场 → 允许替换（保留人脸/人物/动作/背景/构图/原音频，只替换产品）
        ref_image = state_ref_images.get("raw") or ""
        has_ref = bool(ref_image and _reference_image_available(ref_image))

        if not has_ref:
            shot["operation"] = "replace_material"
            shot["source"] = "generated"
            shot["audio_policy"] = "keep_original"
            shot["needs_confirmation"] = True
            shot["target_material"] = target_material
            shot["target_state"] = "product_object"
            shot["source_state"] = "product_object"
            shot["material_confidence"] = confidence
            shot["reason"] = (
                f"产品物件镜头（{target_material}）缺参考图，进入人工确认"
            )
            needs_confirmation_shots.append(shot["shot_id"])
            warnings.append(f"镜头{shot['shot_id']} 缺少产品参考图，进入人工确认")
            continue

        _mark_replace(
            shot,
            "replace_material",
            f"替换产品物件镜头：原产品→{target_material}，保持构图/手部/背景/光线/时长",
        )
        shot["target_material"] = target_material
        shot["target_state"] = "product_object"
        shot["source_state"] = "product_object"
        shot["target_state_label"] = target_material
        shot["material_confidence"] = confidence
        shot["needs_confirmation"] = False
        shot["reference_asset"] = ref_image
        shot["reference_assets"] = [ref_image]
        # product_object 模式标记：路由到 generate_multimodal_fn 以获取 ref_clip + 关键帧预处理
        # 不标 precise_multimodal=True（那是多模态参考视频模式，语义不同）
        shot["precise_multimodal"] = False
        shot["product_object_mode"] = True
        shot["required_reference_states"] = ["raw"]
        # 初始化 prompt（_mark_replace 不设置 prompt，此处确保存在）
        if "prompt" not in shot:
            shot["prompt"] = ""
        if target_visual_traits:
            shot["prompt"] += (
                f"；保持设备、手部、背景、构图、光线、机位、运动和时长；"
                f"只替换产品为{target_material}（{target_visual_traits}）；"
                f"禁止原产品残留、手部变形、背景漂移"
            )
        else:
            shot["prompt"] += (
                f"；保持设备、手部、背景、构图、光线、机位、运动和时长；"
                f"只替换产品为{target_material}；"
                f"禁止原产品残留、手部变形、背景漂移"
            )

    if needs_confirmation_shots:
        warnings.append(
            f"以下镜头需人工确认：{', '.join(str(s) for s in needs_confirmation_shots)}"
        )
    replaced = sum(1 for s in timeline if s.get("operation") == "replace_material" and not s.get("needs_confirmation"))
    if replaced == 0:
        warnings.append("没有识别到可自动替换的产品主展示镜头，请检查 storyboard 中 product.present 或上传产品参考图后重试。")
    # 真实人脸约束
    warnings.extend(enforce_product_only_replacement(timeline))
    return warnings


def _apply_material(timeline, variant_index, options):
    """基于 material_analysis 选择替换目标，使用动态 target_material 映射。

    规则：
    - 只替换 material_analysis.is_material_shot == true 的镜头
    - 产品特写、容器外观、机器外观等没有原料的镜头不替换
    - 低置信度（<0.5）进入 needs_confirmation，不自动生成
    - liquid 状态有目标定义和参考资产时进入替换，否则 needs_confirmation
    - precise_multimodal 只有同时具备真实源视频裁片和所有所需状态参考图时才为真；
      源视频缺失时为 false 且 needs_confirmation，不伪装精准替换
    - 每个目标镜头展示 source_state→target_state、目标材料、参考素材、置信度和原因
    """
    warnings = []
    material_profile = _as_dict(options.get("material_profile"))
    state_ref_images = _as_dict(material_profile.get("state_reference_images"))
    target_state_labels = _as_dict(material_profile.get("target_state_labels"))
    target_material = material_profile.get("target_material") or ""
    source_material_profile = material_profile.get("source_material") or ""
    source_video_available = _as_bool(options.get("source_video_available"))
    needs_confirmation_shots = []

    if not target_material:
        warnings.append("未填写目标原料，无法创建原料替换计划。")
        return warnings

    # 识别替换主体模式：ingredient_state（原料加工）或 product_object（成品物件）
    replacement_mode = str(material_profile.get("replacement_subject_mode") or "").strip()
    if not replacement_mode:
        # 未显式指定时默认 ingredient_state（向后兼容）
        replacement_mode = "ingredient_state"

    if replacement_mode == "product_object":
        return _apply_material_product_object(
            timeline, target_material, material_profile, source_video_available, warnings
        )

    # ingredient_state 模式：保留现有 raw/feeding/grinding/powder/liquid 状态逻辑
    for shot in timeline:
        material = _as_dict(shot["flags"].get("material_analysis"))
        if not material.get("is_material_shot"):
            shot["reason"] = "非原料镜头，保持原片（设备产品特写/容器/机器外观等不自动替换）"
            continue
        source_state = str(material.get("state") or "unknown")
        confidence = _as_float(material.get("confidence"), 0.0)
        source_material = material.get("source_material") or source_material_profile or "原料"

        if source_state == "unknown":
            shot["reason"] = "原料状态未知，保持原片；请人工确认后重新拆解"
            shot["needs_confirmation"] = True
            needs_confirmation_shots.append(shot["shot_id"])
            continue

        ref_keys = STATE_REFERENCE_KEYS.get(source_state)
        if not ref_keys:
            shot["reason"] = f"未定义状态映射：{source_state}，保持原片"
            continue

        target_state_label = target_state_labels.get(source_state, target_material)
        # 该状态所需的所有参考图类型必须都真实存在且可解码，否则不精准
        required_reference_states = list(ref_keys)
        reference_assets = []
        missing_keys = []
        for rk in ref_keys:
            p = state_ref_images.get(rk, "")
            if p and _reference_image_available(p):
                reference_assets.append(p)
            else:
                missing_keys.append(rk)
        has_all_refs = len(missing_keys) == 0

        # liquid 状态：有 liquid 目标定义和参考资产时进入替换，否则 needs_confirmation
        if source_state == "liquid" and not has_all_refs:
            shot["operation"] = "replace_material"
            shot["source"] = "generated"
            shot["audio_policy"] = "keep_original"
            shot["needs_confirmation"] = True
            shot["source_state"] = source_state
            shot["target_state"] = source_state
            shot["target_material"] = target_material
            shot["source_material"] = source_material
            shot["material_confidence"] = confidence
            shot["required_reference_states"] = required_reference_states
            shot["reference_assets"] = reference_assets
            shot["precise_multimodal"] = False
            shot["reason"] = (
                f"liquid 状态缺少 liquid 参考图，进入人工确认；"
                f"{source_material}(liquid)→{target_material}({target_state_label})"
            )
            warnings.append(
                f"镜头{shot['shot_id']} 为 liquid 状态，缺少 liquid 参考图，已进入人工确认"
            )
            needs_confirmation_shots.append(shot["shot_id"])
            continue

        # 低置信度：进入 needs_confirmation
        if confidence < MATERIAL_CONFIDENCE_THRESHOLD:
            shot["operation"] = "replace_material"
            shot["source"] = "generated"
            shot["audio_policy"] = "keep_original"
            shot["needs_confirmation"] = True
            shot["source_state"] = source_state
            shot["target_state"] = source_state
            shot["target_material"] = target_material
            shot["source_material"] = source_material
            shot["material_confidence"] = confidence
            shot["required_reference_states"] = required_reference_states
            shot["reference_assets"] = reference_assets
            shot["reason"] = (
                f"低置信度（{confidence:.2f}）原料镜头，进入人工确认；"
                f"{source_material}({source_state})→{target_material}({target_state_label})"
            )
            if missing_keys:
                warnings.append(
                    f"镜头{shot['shot_id']} 缺少 {','.join(missing_keys)} 状态参考图"
                )
            needs_confirmation_shots.append(shot["shot_id"])
            continue

        # 正常替换
        _mark_replace(
            shot,
            "replace_material",
            f"替换原料镜头：{source_material}({source_state})→"
            f"{target_material}({target_state_label})，保持原脚本功能和镜头时长",
        )
        shot["source_state"] = source_state
        shot["target_state"] = source_state
        shot["target_material"] = target_material
        shot["source_material"] = source_material
        shot["material_confidence"] = confidence
        shot["needs_confirmation"] = False
        shot["target_state_label"] = target_state_label
        shot["material_action"] = material.get("action")
        shot["required_reference_states"] = required_reference_states
        shot["reference_assets"] = reference_assets
        # precise_multimodal 只有同时具备真实源视频裁片和所有所需状态参考图时才为真
        if has_all_refs and source_video_available:
            shot["reference_asset"] = reference_assets[0]
            shot["reference_assets"] = reference_assets
            shot["precise_multimodal"] = True
        else:
            shot["reference_asset"] = ""
            shot["reference_assets"] = reference_assets
            shot["precise_multimodal"] = False
            cause = []
            if missing_keys:
                cause.append(f"缺少 {','.join(missing_keys)} 状态参考图")
                warnings.append(
                    f"镜头{shot['shot_id']} 缺少 {','.join(missing_keys)} 状态参考图，"
                    f"无法精准多模态替换，进入人工确认"
                )
            if not source_video_available:
                cause.append("缺少可用的源视频裁片")
                warnings.append(
                    f"镜头{shot['shot_id']} 缺少可用的源视频裁片，"
                    f"无法精准多模态替换，进入人工确认"
                )
            # 缺少参考图或源视频时不静默走普通生成并当作精准替换成功
            shot["needs_confirmation"] = True
            shot["reason"] = (
                f"{source_material}({source_state})→{target_material}({target_state_label})："
                f"{'；'.join(cause)}，进入人工确认"
            )
            needs_confirmation_shots.append(shot["shot_id"])
            continue
        shot["prompt"] += (
            f"；保持设备、产品、人物、手部、背景、构图、光线、机位、运动和时长；"
            f"只替换{source_material}及状态："
            f"{source_material}→{target_material}；"
            f"{source_material}→{target_state_label}；"
            f"禁止{source_material}残留、原料残留痕迹、设备变形、手部变形、背景漂移"
        )

    if needs_confirmation_shots:
        warnings.append(
            f"以下镜头需人工确认：{', '.join(str(s) for s in needs_confirmation_shots)}"
        )
    replaced = sum(1 for s in timeline if s.get("operation") == "replace_material" and not s.get("needs_confirmation"))
    if replaced == 0:
        warnings.append("没有识别到可自动替换的高置信度原料镜头，请检查 material_analysis 或上传参考图后重试。")
    # 真实人脸约束：仅产品/原料镜头可 generate_replace，含人脸/非产品强制 reuse_original
    warnings.extend(enforce_product_only_replacement(timeline))
    return warnings


def _apply_avatar(timeline, variant_index, options):
    targets = [shot for shot in timeline if shot["flags"]["is_talking_head"]]
    warnings = []
    if not targets:
        warnings.append("没有识别到带口播的人物镜头，人物替换计划没有可执行目标。")
    for shot in targets:
        _mark_replace(
            shot,
            "replace_avatar",
            "用授权数字人重演对应口播，保持台词、时长和镜头功能",
            audio_policy="avatar_lipsync",
        )
        shot["prompt"] += "；数字人口型与台词严格同步，人物身份和服装在所有镜头保持一致"
    if not options.get("avatar_provider_configured"):
        warnings.append("尚未配置数字人口型服务；可以生成计划，但执行人物替换前必须接入数字人服务。")
    return warnings


def _apply_hook(timeline, variant_index, options):
    max_hook_seconds = _as_float(options.get("hook_seconds"), 5.0)
    targets = [
        shot
        for shot in timeline
        if shot["role"] == "hook" or shot["start_time"] < max_hook_seconds
    ]
    for shot in targets:
        _mark_replace(
            shot,
            "replace_hook",
            "替换为新的高留存开头，后续正文结构保持不变",
            audio_policy="regenerate_hook_audio",
        )
        shot["prompt"] = (
            f"{VARIANT_STYLES[variant_index % len(VARIANT_STYLES)]}；"
            "前1秒直接给结果或冲突，3秒内明确商品利益点；" + shot["prompt"]
        )
    return []




def _apply_remix(timeline, variant_index, options):
    intensity = options.get("remix_strength", "medium")
    for shot in timeline:
        shot["operation"] = "remix_visual"
        shot["source"] = "original_or_generated"
        shot["reason"] = "保持脚本功能顺序，改变景别、裁切、节奏或替代B-roll"
        shot["editing"] = {
            "strength": intensity,
            "crop": ["close", "medium", "wide"][variant_index % 3],
            "transition": ["hard_cut", "match_cut", "whip_pan"][variant_index % 3],
            "speed_range": [0.92, 1.08],
        }
        shot["prompt"] += f"；{VARIANT_STYLES[variant_index % len(VARIANT_STYLES)]}"
    return []


def _apply_expand(timeline, variant_index, options):
    """前贴新增：在原时间线开头插入 2～5 秒钩子前贴镜头。

    新增镜头的 action=insert，明确与原首镜的视觉和音频衔接。
    其余原镜头保持复用，不逐镜生成。
    """
    warnings = []
    hook_duration = options.get("expand_hook_duration", 3.0)
    hook_duration = max(2.0, min(5.0, float(hook_duration)))
    style = VARIANT_STYLES[variant_index % len(VARIANT_STYLES)]
    insert_shot = {
        "shot_id": "expand_hook_001",
        "original_index": -1,
        "start_time": 0.0,
        "end_time": hook_duration,
        "duration_seconds": hook_duration,
        "time_range": f"00:00:00.000 - 00:00:{hook_duration * 1000:.0f}.000",
        "duration": f"{hook_duration:.2f}s",
        "role": "hook",
        "operation": "insert_preroll",
        "source": "generated",
        "audio_policy": "hook_audio",
        "reason": f"新增{hook_duration:.0f}秒前贴钩子，与原首镜视觉和音频衔接",
        "transcript": "",
        "description": f"前贴钩子：{style}，首屏强视觉冲击，引导进入原片",
        "prompt": (
            f"{style}；前{hook_duration:.0f}秒钩子前贴；"
            "首屏强视觉冲击或结果前置；"
            "结尾与原首镜画面自然衔接，音频平滑过渡"
        ),
        "flags": {"is_insert": True, "hook_duration": hook_duration},
        "positive_target": f"新增{hook_duration:.0f}秒钩子前贴，{style}",
        "negative_constraints": [],
        "estimated_task_count": 1,
    }
    # 原镜头全部保持复用，不逐镜生成
    for shot in timeline:
        if shot.get("operation") in (None, "keep", ""):
            shot["operation"] = "keep"
            shot["source"] = "original"
            shot["reason"] = shot.get("reason", "前贴新增：保留原片镜头")
    timeline.insert(0, insert_shot)
    return warnings


STRATEGY_APPLIERS = {
    "replace": _apply_replace,
    "material": _apply_material,
    "avatar": _apply_avatar,
    "hook": _apply_hook,
    "remix": _apply_remix,
    "expand": _apply_expand,
}


def _build_full_prompt(strategy, timeline, variant_index, product_context):
    strategy_meta = STRATEGIES[strategy]
    lines = []
    for index, shot in enumerate(timeline, start=1):
        transcript = shot.get("transcript") or "无口播"
        lines.append(
            f"镜头{index}｜{shot['duration_seconds']:.2f}秒｜功能:{shot['role']}｜"
            f"操作:{shot['operation']}｜画面:{shot['prompt']}｜口播:{transcript}"
        )
    product_text = product_context.strip() or "以用户上传的产品参考素材为唯一产品身份依据"
    return f"""生成一条9:16竖屏电商短视频。
裂变策略：{strategy_meta['name']}。
策略目标：{strategy_meta['summary']}
产品信息：{product_text}
本版本差异化方向：{VARIANT_STYLES[variant_index % len(VARIANT_STYLES)]}

严格要求：
1. 镜头顺序、时长和功能必须遵循下方时间线，不得合并或遗漏关键阶段。
2. 产品外观、包装、颜色和Logo在所有镜头中保持一致。
3. 保留镜头的原始表达意图；替换镜头只改变指定元素。
4. 字幕位于安全区，口播自然，禁止生成无关品牌、水印和乱码。
5. 总体结构遵循：钩子→痛点/需求→产品展示→证明→CTA。

执行时间线：
{chr(10).join(lines)}
"""


def build_fission_plan(
    storyboard,
    strategy,
    count=1,
    model="picospark_video",
    source_video_path="",
    reference_image_path="",
    product_image_paths=None,
    product_context="",
    report=None,
    options=None,
    material_profile=None,
):
    if strategy not in STRATEGIES:
        raise ValueError("未知裂变策略")
    timeline_template = _base_timeline(storyboard)
    if not timeline_template:
        raise ValueError("分镜数据为空，无法创建裂变计划")
    options = _as_dict(options)
    count = min(10, max(1, int(count or 1)))
    plan_id = uuid.uuid4().hex
    variants = []
    warnings = []

    # 精确分镜时间校验：兼容旧字段，但新结果必有三字段且 end>start/duration=end-start/不重叠
    time_ok, time_errors = validate_shot_timeline(storyboard)
    if not time_ok:
        warnings.extend(time_errors)

    # 产品图（多张受控资产路径，已由后端 resolve 为本机路径，内部使用）
    product_image_paths = [str(p) for p in _as_list(product_image_paths) if p]
    # 兼容：reference_image_path 为空时回落到首个产品图
    if not reference_image_path and product_image_paths:
        reference_image_path = product_image_paths[0]

    # 原料策略：构建 material_profile
    if strategy == "material":
        material_profile = _build_material_profile(
            material_profile, reference_image_path, options, storyboard
        )
        if not material_profile.get("target_material"):
            raise ValueError("原料分镜替换必须填写目标原料")
        options = dict(options)
        options["material_profile"] = material_profile
        # precise_multimodal 必须验证真实受控源视频可用，不依赖 public_plan 已脱敏字段
        options["source_video_available"] = _source_video_available(source_video_path)

    for variant_index in range(count):
        timeline = copy.deepcopy(timeline_template)
        variant_warnings = STRATEGY_APPLIERS[strategy](timeline, variant_index, options)
        warnings.extend(variant_warnings)
        variants.append(
            {
                "variant_id": variant_index + 1,
                "seed": _variant_seed(strategy, variant_index, timeline_template),
                "style": VARIANT_STYLES[variant_index % len(VARIANT_STYLES)],
                "timeline": timeline,
                "full_prompt": _build_full_prompt(
                    strategy, timeline, variant_index, product_context
                ),
                "operation_counts": _operation_counts(timeline),
                "execution_counts": _execution_counts(timeline),
                "status": "planned",
            }
        )

    if strategy in {"replace", "material"} and not reference_image_path:
        warnings.append("未上传商品参考图（产品图），产品一致性可能不足。")
    if strategy == "hook" and not _as_dict(report).get("hook_detail"):
        warnings.append("未提供账户爆款开头库，本次将依据当前视频和通用高留存结构生成开头。")

    plan = {
        "plan_id": plan_id,
        "created_at": int(time.time()),
        "strategy": strategy,
        "strategy_name": STRATEGIES[strategy]["name"],
        "strategy_summary": STRATEGIES[strategy]["summary"],
        "render_mode": STRATEGIES[strategy]["render_mode"],
        "model": model,
        "count": count,
        "source_video_path": source_video_path,
        "reference_image_path": reference_image_path,
        "product_image_paths": product_image_paths,
        "product_image_count": len(product_image_paths),
        "product_context": product_context,
        "options": options,
        "warnings": list(dict.fromkeys(warnings)),
        "execution_estimate": {
            "generated_clips": sum(
                item["execution_counts"]["generated_clips"] for item in variants
            ),
            "remixed_clips": sum(
                item["execution_counts"]["remixed_clips"] for item in variants
            ),
            "reused_clips": sum(
                item["execution_counts"]["reused_clips"] for item in variants
            ),
            "total_clips": sum(
                item["execution_counts"]["total_clips"] for item in variants
            ),
            "needs_confirmation": sum(
                item["execution_counts"]["needs_confirmation"] for item in variants
            ),
        },
        "variants": variants,
    }

    if strategy == "material" and material_profile:
        plan["material_profile"] = material_profile

    return plan


def _infer_source_material(storyboard):
    """从 storyboard 的 material_analysis 中推断主要源原料，不硬编码任何默认值。"""
    material_shots = []
    for raw_shot in _as_list(storyboard):
        material = _shot_material_analysis(raw_shot)
        if material.get("is_material_shot") and material.get("source_material"):
            material_shots.append(material)
    if not material_shots:
        return ""
    # 取出现次数最多的 source_material
    counts = {}
    for material in material_shots:
        name = material["source_material"]
        counts[name] = counts.get(name, 0) + 1
    return max(counts, key=counts.get) if counts else ""


def _build_material_profile(material_profile, reference_image_path, options, storyboard=None):
    """构建原料策略的 material_profile，使用动态 target_material 映射。"""
    profile = _as_dict(material_profile)
    requested_provider = profile.get("requested_image_provider") or "picospark"
    target_material = profile.get("target_material") or ""
    # source_material 留空时从 storyboard 推断
    source_material = profile.get("source_material") or ""
    if not source_material and storyboard is not None:
        source_material = _infer_source_material(storyboard)
    # PicoSpark 配置状态
    pico_url = os.environ.get("PICOSPARK_API_URL", "").strip()
    pico_key = os.environ.get("PICOSPARK_API_KEY", "").strip()
    pico_available = bool(pico_url and pico_key)
    if requested_provider == "picospark" and not pico_available:
        actual_provider = "picospark"
        actual_model = "picospark"
        provider_notice = "PicoSpark未配置，无法生成图片"
    elif requested_provider == "picospark" and pico_available:
        actual_provider = "picospark"
        actual_model = "picospark"
        provider_notice = ""
    else:
        actual_provider = requested_provider
        actual_model = requested_provider
        provider_notice = ""

    # target_state_labels：可编辑，默认按 target_material 动态生成
    target_state_labels = _as_dict(profile.get("target_state_labels"))
    defaults = _default_target_state_labels(target_material)
    for key, label in defaults.items():
        target_state_labels.setdefault(key, label)

    # 动态生成 state_mapping
    state_mapping = {
        "raw": target_state_labels.get("raw", f"{target_material}整粒"),
        "feeding": target_state_labels.get("feeding", f"{target_material}倒入"),
        "grinding": target_state_labels.get("grinding", f"{target_material}研磨过程"),
        "powder": target_state_labels.get("powder", f"{target_material}粉末"),
        "liquid": target_state_labels.get("liquid", f"{target_material}浆/液体"),
    }

    state_ref_images = _as_dict(profile.get("state_reference_images"))
    # 如果传入了参考图路径，填入对应状态
    if reference_image_path and not state_ref_images.get("raw"):
        state_ref_images["raw"] = reference_image_path
    if profile.get("powder_reference_image_path") and not state_ref_images.get("powder"):
        state_ref_images["powder"] = profile["powder_reference_image_path"]
    if profile.get("liquid_reference_image_path") and not state_ref_images.get("liquid"):
        state_ref_images["liquid"] = profile["liquid_reference_image_path"]

    return {
        "source_material": source_material,
        "target_material": target_material,
        "replacement_subject_mode": profile.get("replacement_subject_mode") or "",
        "target_visual_traits": profile.get("target_visual_traits") or "",
        "product_analysis_provenance": profile.get("product_analysis_provenance") or {},
        "target_state_labels": target_state_labels,
        "state_mapping": state_mapping,
        "requested_image_provider": requested_provider,
        "actual_image_provider": actual_provider,
        "actual_image_model": actual_model,
        "provider_notice": provider_notice,
        "pico_spark_configured": pico_available,
        "state_reference_images": state_ref_images,
        "powder_reference_available": bool(state_ref_images.get("powder")),
    }


def _operation_counts(timeline):
    counts = {}
    for shot in timeline:
        operation = shot.get("operation", "keep")
        counts[operation] = counts.get(operation, 0) + 1
    return counts


# 生成操作：需要付费视频任务的镜头操作（remix_visual 除外——remix 使用 FFmpeg 重剪，不调用视频生成 Provider）
GENERATED_OPERATIONS = {
    "replace_visual",
    "replace_material",
    "replace_avatar",
    "replace_hook",
    "insert_preroll",
    "generate_visual",  # rebuild（一键复刻）：逐镜全部重新创作
}

# FFmpeg 重剪操作：不调用视频生成 Provider，但仍改变输出画面
REMIX_OPERATIONS = {"remix_visual"}


def _execution_counts(timeline):
    generated = sum(
        1 for shot in timeline
        if shot.get("operation") in GENERATED_OPERATIONS and not shot.get("needs_confirmation")
    )
    remixed = sum(
        1 for shot in timeline
        if shot.get("operation") in REMIX_OPERATIONS and not shot.get("needs_confirmation")
    )
    needs_confirmation = sum(
        1 for shot in timeline if shot.get("needs_confirmation")
    )
    needs_analysis = sum(
        1 for shot in timeline if shot.get("needs_analysis")
    )
    total = len(timeline)
    return {
        "generated_clips": generated,
        "remixed_clips": remixed,
        "reused_clips": total - generated - remixed - needs_confirmation - needs_analysis,
        "needs_confirmation": needs_confirmation,
        "needs_analysis": needs_analysis,
        "total_clips": total,
    }


def public_plan(plan):
    """返回前端可展示的计划摘要，保留时间线但不暴露本机绝对路径和密钥。"""
    result = copy.deepcopy(plan)
    result["source_video_path"] = "" if plan.get("source_video_path") else ""
    result["reference_image_path"] = "" if plan.get("reference_image_path") else ""
    # 产品图：仅保留数量，清空本地绝对路径
    result["product_image_paths"] = []
    result["product_image_count"] = len(plan.get("product_image_paths", []) or [])
    # 清理 material_profile 中的绝对路径
    profile = result.get("material_profile")
    if profile:
        state_refs = _as_dict(profile.get("state_reference_images"))
        profile["state_reference_images"] = {
            key: ("uploaded" if value else "") for key, value in state_refs.items()
        }
        profile.pop("powder_reference_image_path", None)
        profile.pop("liquid_reference_image_path", None)
    # 清理 timeline 中的参考素材绝对路径，保留 required_reference_states 和 reference_assets 数量
    for variant in result.get("variants", []):
        for shot in variant.get("timeline", []):
            if shot.get("reference_asset"):
                shot["reference_asset"] = "provided"
            # reference_assets 列表：保留数量，清空本地路径
            refs = shot.get("reference_assets")
            if isinstance(refs, list):
                shot["reference_assets_count"] = len(refs)
                shot["reference_assets"] = ["provided" if r else "" for r in refs]
            # required_reference_states 保留（非路径，供前端展示）
    return result


def collect_pending_shots(plan):
    """收集所有需人工确认的唯一 shot_id 及其信息，供前端展示。"""
    pending = {}
    for variant in plan.get("variants", []):
        for shot in variant.get("timeline", []):
            if shot.get("needs_confirmation"):
                shot_id = shot["shot_id"]
                if shot_id not in pending:
                    pending[shot_id] = {
                        "shot_id": shot_id,
                        "reason": shot.get("reason", ""),
                        "source_material": shot.get("source_material", ""),
                        "source_state": shot.get("source_state", "unknown"),
                        "confidence": shot.get("material_confidence", 0.0),
                        "target_material": shot.get("target_material", ""),
                        "target_state": shot.get("target_state", ""),
                        "target_state_label": shot.get("target_state_label", ""),
                    }
    return list(pending.values())


def _update_variant_stats(variant):
    """重新计算单个 variant 的 operation_counts 和 execution_counts。"""
    timeline = variant.get("timeline", [])
    variant["operation_counts"] = _operation_counts(timeline)
    variant["execution_counts"] = _execution_counts(timeline)


def _recompute_plan_stats(plan):
    """重新计算所有 variant 和 plan 级别的统计。"""
    for variant in plan.get("variants", []):
        _update_variant_stats(variant)
    plan["execution_estimate"] = {
        "generated_clips": sum(
            item["execution_counts"]["generated_clips"] for item in plan.get("variants", [])
        ),
        "remixed_clips": sum(
            item["execution_counts"]["remixed_clips"] for item in plan.get("variants", [])
        ),
        "reused_clips": sum(
            item["execution_counts"]["reused_clips"] for item in plan.get("variants", [])
        ),
        "total_clips": sum(
            item["execution_counts"]["total_clips"] for item in plan.get("variants", [])
        ),
        "needs_confirmation": sum(
            item["execution_counts"]["needs_confirmation"] for item in plan.get("variants", [])
        ),
        "needs_analysis": sum(
            item["execution_counts"]["needs_analysis"] for item in plan.get("variants", [])
        ),
    }


def apply_confirmations(plan, decisions, ref_paths=None):
    """应用人工确认决定到计划，返回 (success, warnings)。

    原子语义：先验证全部 decisions、refs、source，任何一个失败则 plan 完全不变
    且全部镜头仍 pending；全部通过才一次性应用。

    decisions: list of {shot_id, action: "keep"|"replace", state?, source_material?}
    ref_paths: {"raw": path, "powder": path, "liquid": path} 上传的新参考图路径
    """
    ref_paths = ref_paths or {}
    material_profile = _as_dict(plan.get("material_profile"))
    state_ref_images = _as_dict(material_profile.get("state_reference_images"))
    target_state_labels = _as_dict(material_profile.get("target_state_labels"))
    target_material = material_profile.get("target_material", "")
    warnings = []
    # 确认替换同样要求真实受控源视频可用才能标记 precise_multimodal
    source_video_available = _source_video_available(plan.get("source_video_path", ""))

    # 合并新上传的参考图到副本（验证阶段不写回 plan，保证原子）
    merged_refs = dict(state_ref_images)
    for key, path in ref_paths.items():
        if path:
            merged_refs[key] = path

    # 收集当前全部待确认 shot_id（跨 variant 去重，保持首次出现顺序）
    pending_ids = []
    pending_seen = set()
    for variant in plan.get("variants", []):
        for shot in variant.get("timeline", []):
            if shot.get("needs_confirmation"):
                sid = shot["shot_id"]
                if sid not in pending_seen:
                    pending_seen.add(sid)
                    pending_ids.append(sid)
    pending_set = set(pending_ids)

    # ===== 全覆盖校验：decisions 必须恰好覆盖当前全部 pending shot =====
    # 缺一个、重复、未知 shot_id、空 action、replace 无 state 都整体失败且 plan 不变
    seen_ids = set()
    for decision in decisions:
        shot_id = decision.get("shot_id")
        if shot_id is None:
            return False, ["存在缺少 shot_id 的确认项，无法应用确认"]
        if shot_id in seen_ids:
            return False, [f"确认项重复指定 shot_id={shot_id}，无法应用确认"]
        seen_ids.add(shot_id)
        if shot_id not in pending_set:
            return False, [f"确认项包含未知或非待确认 shot_id={shot_id}，无法应用确认"]
        action = str(decision.get("action", "")).lower().strip()
        if not action:
            return False, [f"shot_id={shot_id} 的确认动作为空（必须为 keep 或 replace）"]
        if action not in ("keep", "replace"):
            return False, [f"shot_id={shot_id} 的确认动作无效（必须为 keep 或 replace）"]
        if action == "replace":
            state = str(decision.get("state", "")).lower().strip()
            if not state or state not in {"raw", "feeding", "grinding", "powder", "liquid"}:
                return False, [
                    f"shot_id={shot_id} 确认替换时必须指定有效状态（raw/feeding/grinding/powder/liquid）"
                ]
    if seen_ids != pending_set:
        missing = sorted(pending_set - seen_ids, key=lambda x: str(x))
        return False, [
            f"确认项未覆盖全部待确认镜头，缺少 shot_id={','.join(str(m) for m in missing)}，无法应用确认"
        ]

    # 构建 shot_id -> decision 映射（已通过全覆盖校验，无 None/重复/未知）
    decision_map = {decision.get("shot_id"): decision for decision in decisions}

    # ===== 第一遍：收集待应用变更并验证全部，任何失败立即返回且不修改 plan =====
    pending_targets = []
    for variant in plan.get("variants", []):
        for shot in variant.get("timeline", []):
            shot_id = shot["shot_id"]
            if not shot.get("needs_confirmation"):
                continue
            if shot_id not in decision_map:
                continue
            decision = decision_map[shot_id]
            action = str(decision.get("action", "")).lower().strip()

            if action == "keep":
                pending_targets.append({"kind": "keep", "shot": shot, "decision": decision})
                continue

            if action == "replace":
                state = str(decision.get("state", "")).lower().strip()
                if not state or state not in {"raw", "feeding", "grinding", "powder", "liquid"}:
                    return False, [
                        f"镜头{shot_id} 确认替换时必须指定有效状态（raw/feeding/grinding/powder/liquid）"
                    ]
                # 允许修改源原料
                new_source = decision.get("source_material", "")
                source_material = new_source or shot.get(
                    "source_material", material_profile.get("source_material", "")
                )
                # 确定参考图（支持多参考：grinding 需要 raw+powder）
                ref_keys = STATE_REFERENCE_KEYS.get(state, [state])
                reference_assets = []
                missing_keys = []
                for rk in ref_keys:
                    p = merged_refs.get(rk, "")
                    if p and _reference_image_available(p):
                        reference_assets.append(p)
                    else:
                        missing_keys.append(rk)
                if missing_keys:
                    # 禁止用 raw 近似 powder/liquid —— 缺少就保持待确认，不伪装精准替换
                    return False, [
                        f"镜头{shot_id} 缺少 {','.join(missing_keys)} 状态参考图（或参考图不可解码），"
                        f"无法执行替换。请上传对应状态参考图后再确认。"
                    ]
                # 源视频不可用时，replace 必须失败并保留待确认；
                # 绝不解除待确认后宣称渲染回退原片（那会伪装精准替换成功）
                if not source_video_available:
                    return False, [
                        f"镜头{shot_id} 确认替换为 {state}，但缺少可用的源视频裁片，"
                        f"无法精准多模态替换。请上传可解码的源视频/裁片后再确认，"
                        f"或选择保留原片。"
                    ]
                target_state_label = target_state_labels.get(state, f"{target_material}{state}")
                pending_targets.append({
                    "kind": "replace", "shot": shot, "decision": decision, "state": state,
                    "ref_keys": ref_keys, "reference_assets": reference_assets,
                    "target_state_label": target_state_label, "source_material": source_material,
                })
            else:
                return False, [f"镜头{shot_id} 的决策动作无效（必须为 keep 或 replace）"]

    # ===== 全部验证通过 → 一次性应用，写回合并后的参考图 =====
    material_profile["state_reference_images"] = merged_refs
    plan["material_profile"] = material_profile

    for t in pending_targets:
        shot = t["shot"]
        shot_id = shot["shot_id"]
        if t["kind"] == "keep":
            shot["operation"] = "keep"
            shot["source"] = "original"
            shot["needs_confirmation"] = False
            shot["reason"] = "用户确认保留原片"
            shot.pop("precise_multimodal", None)
            shot.pop("generation_prompt", None)
            shot.pop("negative_generation_prompt", None)
            shot.pop("prompt_provider", None)
            continue

        state = t["state"]
        reference_assets = t["reference_assets"]
        source_material = t["source_material"]
        # 允许修改该镜头的源原料
        if t["decision"].get("source_material", ""):
            shot["source_material"] = source_material
        shot["operation"] = "replace_material"
        shot["source"] = "generated"
        shot["audio_policy"] = "keep_original"
        shot["needs_confirmation"] = False
        shot["source_state"] = state
        shot["target_state"] = state
        shot["target_material"] = target_material
        shot["material_confidence"] = shot.get("material_confidence", 0.0)
        shot["target_state_label"] = t["target_state_label"]
        shot["reference_asset"] = reference_assets[0]
        shot["reference_assets"] = reference_assets
        shot["required_reference_states"] = list(t["ref_keys"])
        # 到这里所有参考图可解码 + 源视频可解码，precise_multimodal 为真
        shot["precise_multimodal"] = True
        shot["material_action"] = shot.get("material_action", "")
        shot["reason"] = (
            f"用户确认替换：{source_material}({state})→"
            f"{target_material}({t['target_state_label']})，保持原脚本功能和镜头时长"
        )
        shot["prompt"] = (
            shot.get("prompt", "") +
            f"；保持设备、产品、人物、手部、背景、构图、光线、机位、运动和时长；"
            f"只替换{source_material}及状态："
            f"{source_material}→{target_material}；"
            f"{source_material}→{t['target_state_label']}；"
            f"禁止{source_material}残留、原料残留痕迹、设备变形、手部变形、背景漂移"
        )

    _recompute_plan_stats(plan)

    # 产品/原料替换约束：只替换产品/原料，人脸信息仅用于提示词约束，不阻断生成
    for variant in plan.get("variants", []):
        warnings.extend(enforce_product_only_replacement(variant.get("timeline", [])))
    _recompute_plan_stats(plan)

    # 清除旧的 warnings 中关于人工确认的条目，重新生成
    old_warnings = [w for w in plan.get("warnings", []) if "人工确认" not in w and "需人工确认" not in w]
    remaining_pending = collect_pending_shots(plan)
    if remaining_pending:
        old_warnings.append(
            f"以下镜头仍需人工确认：{', '.join(str(s['shot_id']) for s in remaining_pending)}"
        )
    plan["warnings"] = list(dict.fromkeys(old_warnings + warnings))

    return True, plan.get("warnings", [])


# ──────────────────────────────────────────────────────────────
#  auto_rewrite — 智能创意复刻自动工作流
#
#  auto_rewrite 不是第七套生成实现，而是根据视频分析结果自动选择
#  和组合六种原子裂变策略，生成逐镜头替换方案。
# ──────────────────────────────────────────────────────────────

def auto_rewrite(
    storyboard,
    report=None,
    source_video_path="",
    product_image_paths=None,
    product_context="",
    model="picospark_video",
    options=None,
    material_profile=None,
):
    """智能创意复刻：根据分析结果自动选择/组合六种策略。

    返回一个融合计划，其 variants 的每个 shot 都携带 strategy 字段，
    标明该镜头选用了哪一种原子策略。整个计划 strategy="auto_rewrite"。

    路由规则：
    - product_visible + product_state != none → material（原料/产品状态替换）
    - has_face + speaking → avatar（人物替换）
    - role == hook（前3-5秒） → hook（钩子迁移）
    - 其余镜头 → replace（分镜替换）
    - 如果 storyboard 结构显示需要新增前贴 → expand（前贴新增）
    - remix 不在自动选择中（需要用户显式选择）
    """
    options = _as_dict(options)
    timeline_template = _base_timeline(storyboard)
    if not timeline_template:
        raise ValueError("分镜数据为空，无法创建复刻计划")

    warnings = []
    product_image_paths = [str(p) for p in _as_list(product_image_paths) if p]
    reference_image_path = product_image_paths[0] if product_image_paths else ""

    # 确定是否需要前贴：当 report 明确指示缺少强钩子时新增
    hook_detail = _as_dict(report).get("hook_detail", {})
    needs_preroll = False
    first_shot = timeline_template[0] if timeline_template else {}
    first_duration = _as_float(first_shot.get("duration_seconds"))
    has_strong_hook = _as_bool(_as_dict(report).get("has_strong_hook")) or bool(hook_detail)
    if not has_strong_hook and first_duration > 5.0:
        needs_preroll = True
        warnings.append("原片首镜缺少强钩子结构，auto_rewrite 将新增前贴钩子")

    # 构建 material_profile（如果产品可见）
    has_material_shots = any(
        _shot_material_analysis(s).get("is_material_shot")
        for s in _as_list(storyboard)
    )
    if has_material_shots and reference_image_path:
        material_profile = _build_material_profile(
            material_profile, reference_image_path, options, storyboard
        )

    plan_id = uuid.uuid4().hex
    count = 1
    variant_index = 0
    timeline = copy.deepcopy(timeline_template)

    # 逐镜头策略路由
    shot_strategies = {}
    # avatar 仅在用户启用人物替换时路由；默认产品复刻不替换人物
    enable_avatar = _as_bool(options.get("enable_avatar")) or _as_bool(options.get("replace_person"))
    for shot in timeline:
        sid = shot["shot_id"]
        idx = shot.get("original_index", 0)
        role = _infer_role(shot, idx)
        material = _shot_material_analysis(shot)
        is_material = material.get("is_material_shot", False)
        has_face = shot.get("has_face") or shot.get("face_visible")
        is_speaking = shot.get("is_speaking") or shot.get("speaking")
        # product_visible：产品在任一分析帧清晰可见即视为可见（不依赖 is_material_shot）
        objective = _as_dict(shot.get("objective_observation"))
        product = _as_dict(objective.get("product"))
        product_present = product.get("present")
        product_visible = (product_present is True) or is_material
        # has_objective: objective_observation 存在且含 product 键（表示经过产品分析）
        has_objective = bool(shot.get("objective_observation")) and "product" in objective

        # 产品识别未知 → needs_analysis 阻断（仅在经产品分析且 present=None 时，不因 hook 绕过）
        if has_objective and product_present is None:
            shot["operation"] = "blocked"
            shot["needs_analysis"] = True
            shot["reason"] = "产品识别未知，需重新识别（needs_analysis）"
            shot_strategies[sid] = "blocked"
            shot["strategy"] = "blocked"
            shot["shot_role"] = role
            shot["auto_rewrite"] = True
            continue

        # 策略路由优先级：
        # 1. 产品/原料可见镜头 → material（product_visible 优先于 hook）
        # 2. hook 角色镜头（前3-5秒）→ hook（钩子信息保留在 reason/shot_role）
        # 3. 人物口播镜头 → avatar（仅在用户启用人物替换时）
        # 4. 其余 → replace
        # 缺产品图/状态图/分析失败 → 阻断状态，不 operation=keep 伪装成功
        if product_visible:
            strategy = "material"
        elif role == "hook" and shot.get("start_time", 0) < 5.0:
            strategy = "hook"
        elif enable_avatar and has_face and is_speaking:
            strategy = "avatar"
        else:
            strategy = "replace"

        shot_strategies[sid] = strategy
        shot["strategy"] = strategy
        shot["shot_role"] = role
        shot["auto_rewrite"] = True

    # 应用各策略的标记
    for shot in timeline:
        sid = shot["shot_id"]
        strategy = shot_strategies.get(sid, "replace")
        if strategy == "blocked":
            continue  # 已标记 needs_analysis，不伪装成功
        if strategy == "hook":
            _mark_replace(
                shot, "replace_hook",
                "替换为新的高留存开头，后续正文结构保持不变",
                audio_policy="regenerate_hook_audio",
                positive_target="高留存开头钩子，后续正文结构保持不变",
                negative_constraints=["不改变后续镜头时长", "不偏离原片核心信息"],
            )
        elif strategy == "material":
            # material 策略标记（使用 _apply_material 的逻辑子集）
            mat = _shot_material_analysis(shot)
            objective = _as_dict(shot.get("objective_observation"))
            product = _as_dict(objective.get("product"))
            product_present = product.get("present")
            if product_present is True or mat.get("is_material_shot"):
                # is_material_shot 时用 state（如 powder/liquid，_shot_material_analysis 返回 "state" 字段）；
                # product.present=True 但非 material shot 时默认 raw（与 canonical _apply_material_product_object 对齐）
                target_state = mat.get("state") if mat.get("is_material_shot") else "raw"
                ref_keys = STATE_REFERENCE_KEYS.get(target_state, [target_state])
                state_refs = _as_dict(material_profile).get("state_reference_images", {})
                missing = [k for k in ref_keys if not _reference_image_available(state_refs.get(k, ""))]
                # 写全 required_reference_states、missing_reference_states、reference_assets/positive_target
                shot["required_reference_states"] = list(ref_keys)
                shot["missing_reference_states"] = list(missing)
                shot["reference_assets"] = {k: state_refs.get(k, "") for k in ref_keys}
                shot["positive_target"] = "替换为目标产品/原料状态，保持人物和场景不变"
                if missing:
                    # 缺状态参考图 → needs_confirmation 阻断，不写 operation=keep
                    shot["operation"] = "blocked"
                    shot["needs_confirmation"] = True
                    shot["reason"] = f"缺少{','.join(missing)}状态参考图，需补图后再替换"
                else:
                    _mark_replace(shot, "replace_material", "替换产品/原料状态",
                                  positive_target="替换为目标产品/原料状态，保持人物和场景不变",
                                  negative_constraints=["不替换人物外观", "不改变场景和构图"])
            else:
                _mark_replace(shot, "replace_material", "替换产品/原料状态",
                              positive_target="替换为目标产品/原料状态",
                              negative_constraints=["不替换人物外观"])
        elif strategy == "avatar":
            _mark_replace(
                shot, "replace_avatar",
                "人物替换：保持口播内容和场景，替换人物外观",
                audio_policy="keep_original",
                positive_target="替换人物外观，保持口播内容和场景",
                negative_constraints=["不改变口播文案", "不改变场景和构图"],
            )
        else:
            _mark_replace(
                shot, "replace_visual",
                "分镜替换：保留脚本和时长，替换视觉内容",
                audio_policy="keep_original",
                positive_target="保留脚本和时长，替换为新产品视觉",
                negative_constraints=["不改变镜头时长", "不偏离原片脚本意图"],
            )

    # 前贴新增
    if needs_preroll:
        expand_warnings = _apply_expand(timeline, variant_index, options)
        warnings.extend(expand_warnings)

    # 构建变体
    variant = {
        "variant_id": 1,
        "seed": _variant_seed("auto_rewrite", 0, timeline_template),
        "style": VARIANT_STYLES[0],
        "timeline": timeline,
        "full_prompt": _build_full_prompt("replace", timeline, 0, product_context),
        "operation_counts": _operation_counts(timeline),
        "execution_counts": _execution_counts(timeline),
        "status": "planned",
    }

    # 收集需要补图的状态
    needs_ref_states = set()
    for shot in timeline:
        if shot.get("needs_confirmation") and shot.get("required_reference_states"):
            needs_ref_states.update(shot["required_reference_states"])
    if needs_ref_states:
        warnings.append(f"需要补充产品状态参考图: {', '.join(sorted(needs_ref_states))}")

    plan = {
        "plan_id": plan_id,
        "created_at": int(time.time()),
        "strategy": "auto_rewrite",
        "strategy_name": "智能创意复刻",
        "strategy_summary": "根据分析结果自动选择/组合六种裂变策略，生成逐镜头替换方案",
        "render_mode": "shot_pipeline",
        "model": model,
        "count": count,
        "source_video_path": source_video_path,
        "reference_image_path": reference_image_path,
        "product_image_paths": product_image_paths,
        "product_image_count": len(product_image_paths),
        "product_context": product_context,
        "options": options,
        "warnings": list(dict.fromkeys(warnings)),
        "execution_estimate": {
            "generated_clips": variant["execution_counts"]["generated_clips"],
            "remixed_clips": variant["execution_counts"]["remixed_clips"],
            "reused_clips": variant["execution_counts"]["reused_clips"],
            "total_clips": variant["execution_counts"]["total_clips"],
            "needs_confirmation": variant["execution_counts"]["needs_confirmation"],
            "needs_analysis": variant["execution_counts"]["needs_analysis"],
        },
        "variants": [variant],
        "auto_rewrite": True,
        "shot_strategies": shot_strategies,
    }

    if material_profile:
        plan["material_profile"] = material_profile

    return plan
