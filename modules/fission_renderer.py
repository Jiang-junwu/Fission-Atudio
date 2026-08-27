"""逐镜裂变渲染器：生成/复用片段、统一规格、拼接并做技术质检�?""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path


_app_data = os.environ.get("APP_DATA_DIR", "").strip()
BASE_DIR = Path(_app_data) if _app_data else Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_ROOT = BASE_DIR / "output" / "fission"
GENERATED_OPERATIONS = {
    "replace_visual",
    "replace_material",
    "replace_hook",
    "insert_preroll",
    "replace_avatar",
    "generate_visual",  # rebuild
}


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _safe_shot_name(shot_id):
    """�?shot_id 转为安全文件名片段，支持字符�?数字/None�?

    规避路径分隔符等危险字符，保证可直接拼入输出文件名�?
    """
    raw = "" if shot_id is None else str(shot_id)
    safe = re.sub(r"[^0-9A-Za-z_-]+", "_", raw).strip("_")
    return safe or "shot"


def _decide_shot_processing(shot, plan=None):
    """委托 canonical modules.fission.decide_shot_processing 统一判定�?

    返回 (processing, reason)。所有执行入口（render_plan / render_single_shot /
    canvas execute shot / force_regenerate / compose / 局部重生成 / 批量生成 /
    素材库版本生成）统一委托，禁止另写冲突判定�?
    processing 取值：generate_replace / reuse_original / needs_analysis�?
    """
    from modules.fission import decide_shot_processing as _canon
    material_profile = plan.get("material_profile") if isinstance(plan, dict) else None
    return _canon(shot, material_profile)


PRECISE_MULTIMODAL_OPERATIONS = {"replace_material"}


def _shot_replacement_mode(shot, plan=None):
    """读取替换主体模式：委�?modules.fission.shot_replacement_mode（canonical）�?

    优先 shot 自身 replacement_subject_mode，回退 plan material_profile �?
    replacement_subject_mode / entity_mode / product_entity_mode，再回退 shot �?
    product_object_mode 标记。render_plan �?render_single_shot 共用，统一 server/renderer 语义�?
    """
    from modules.fission import shot_replacement_mode
    material_profile = plan.get("material_profile") if isinstance(plan, dict) else None
    return shot_replacement_mode(shot, material_profile)


def _shot_has_visible_face(shot):
    """客观判定镜头是否含可见人脸（face_visible is True �?has_face）�?

    仅供提示词强�?统计参考，不作�?generate_replace 的阻断信号�?
    委托 modules.fission.shot_has_visible_face�?
    """
    from modules.fission import shot_has_visible_face
    return shot_has_visible_face(shot)


def _shot_passes_product_object_gate(shot, plan=None):
    """product_object 精确安全门（�?server.py 同义）�?

    委托 modules.fission.shot_passes_product_object_gate：product_object 模式�?
    product.present is True 才放行。is_primary_visual 仅影响提示词强调，不是替换前提�?
    """
    from modules.fission import shot_passes_product_object_gate
    material_profile = plan.get("material_profile") if isinstance(plan, dict) else None
    return shot_passes_product_object_gate(shot, material_profile)


def _shot_must_reuse_for_person(shot, plan=None):
    """委托 canonical decide_shot_processing：非 generate_replace 时复用�?

    人脸/人物不阻断替换——生成约束（只改变产�?原料，人物不得改变）由提示词保证�?
    """
    from modules.fission import shot_must_reuse_for_person as _canon
    material_profile = plan.get("material_profile") if isinstance(plan, dict) else None
    return _canon(shot, material_profile)


def _is_product_object_multimodal_shot(shot, plan, generate_multimodal_fn):
    """product_object 多模态路由（render_plan / render_single_shot 共用）�?

    product_object 模式 + product.present True + operation �?replace_material 时，
    路由�?generate_multimodal_fn（关键帧编辑 + 异步视频多模态链路）�?
    人脸不阻断路由——生成约束由提示词保证�?
    """
    if generate_multimodal_fn is None:
        return False
    if not _shot_passes_product_object_gate(shot, plan):
        return False
    operation = shot.get("operation") or "keep"
    if operation not in PRECISE_MULTIMODAL_OPERATIONS:
        return False
    return True


TRANSPORT_ERROR_MARKERS = (
    "timeout",
    "timed out",
    "connection",
    "max retries",
    "ssl",
    "read operation",
    "write operation",
    "网络",
    "连接",
    "超时",
)


class RenderCancelled(RuntimeError):
    pass


def _is_transport_failure(result):
    if result.get("error_type") == "transport":
        return True
    message = str(result.get("message") or "").lower()
    return any(marker in message for marker in TRANSPORT_ERROR_MARKERS)


def _binary(name):
    env_name = f"{name.upper()}_PATH"
    binary = os.environ.get(env_name) or shutil.which(name)
    if not binary:
        raise RuntimeError(f"未找�?{name}，请先安�?FFmpeg 并加�?PATH")
    return binary


def _run(command, timeout=900):
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=creation_flags,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "FFmpeg 执行失败")[-1800:]
        raise RuntimeError(detail.strip())
    return result


def _rate(value):
    try:
        numerator, denominator = str(value or "0/1").split("/", 1)
        return float(numerator) / max(float(denominator), 1.0)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def probe_media(path):
    media_path = Path(path)
    if not media_path.is_file():
        raise RuntimeError(f"媒体文件不存在：{media_path.name}")
    result = _run(
        [
            _binary("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height,r_frame_rate",
            "-of",
            "json",
            str(media_path),
        ],
        timeout=60,
    )
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    video = next((item for item in streams if item.get("codec_type") == "video"), {})
    return {
        "duration": round(float(data.get("format", {}).get("duration") or 0), 3),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": round(_rate(video.get("r_frame_rate")), 2),
        "has_video": bool(video),
        "has_audio": any(item.get("codec_type") == "audio" for item in streams),
    }


def _shot_duration(shot):
    try:
        return min(30.0, max(0.2, float(shot.get("duration_seconds") or 0.2)))
    except (TypeError, ValueError):
        return 0.2


def _extract_reference_clip(source_path, start_time, end_time, output_path,
                            min_duration=2.0):
    """从原视频裁出对应片段作为 reference_video，不�?min_duration 时安全补帧�?""
    duration = max(0.1, end_time - start_time)
    pad_duration = max(0.0, min_duration - duration)
    command = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]
    command.extend(["-ss", f"{max(0.0, start_time):.3f}"])
    command.extend(["-t", f"{duration:.3f}", "-i", str(source_path)])
    video_filter = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,format=yuv420p"
    if pad_duration > 0:
        video_filter += f",tpad=stop_mode=clone:stop_duration={pad_duration:.3f}"
    command.extend([
        "-vf", video_filter,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-an",
        "-t", f"{max(min_duration, duration):.3f}",
        "-movflags", "+faststart",
        str(output_path),
    ])
    _run(command, timeout=120)
    return output_path


def _trim_to_duration(generated_path, output_path, duration):
    """将生成视频本地适配为原镜头时长，不触发新的生成任务�?
    短于目标时长时克隆尾帧补足，长于目标时长时裁切。中间文件不保留
    provider 音轨，后续统一按镜�?audio_policy 重新挂载音频或静音�?    """
    command = [
        _binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(generated_path),
        "-vf", (f"tpad=stop_mode=clone:stop_duration={duration:.3f},"
                f"trim=duration={duration:.3f},setpts=PTS-STARTPTS"),
        "-t", f"{duration:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-an",
        "-movflags", "+faststart",
        str(output_path),
    ]
    _run(command, timeout=120)
    return output_path


def _shot_prompt(plan, variant, shot):
    duration = _shot_duration(shot)
    transcript = shot.get("transcript") or "无口�?
    product = plan.get("product_context") or "严格遵循用户上传的产品参考图"
    # 优先使用 Gemini 生成�?generation_prompt，禁止退回泛化产�?prompt
    generation_prompt = shot.get("generation_prompt", "")
    negative_gen = shot.get("negative_generation_prompt", "")
    prompt_provider = shot.get("prompt_provider", "")
    if generation_prompt:
        base_prompt = generation_prompt
    elif shot.get('video_prompt'):
        base_prompt = shot.get('video_prompt')
    else:
        base_prompt = shot.get('prompt') or shot.get('description') or '产品展示镜头'
    negative_part = negative_gen or "禁止无关品牌、水印、乱码、黑边、横屏构图和重复�?
    provider_tag = f"[prompt:{prompt_provider}]" if prompt_provider else ""
    return f"""生成一个可直接用于电商短视频拼接的独立竖屏镜头�?
时长：严�?{duration:.2f} 秒；画幅�?:16；风格：{variant.get('style', '')}�?
镜头功能：{shot.get('role', 'body')}；执行操作：{shot.get('operation', '')}�?
画面：{base_prompt}
产品约束：{product}。产品包装、Logo、颜色、材质不得漂移�?
禁止：{negative_part}
对应口播：{transcript}�?
镜头首尾动作必须完整、主体位置稳定，便于与前后镜头硬切拼接。{provider_tag}"""


def _video_filter(shot, duration):
    editing = shot.get("editing") or {}
    crop = editing.get("crop")
    if crop == "close":
        scale_crop = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    elif crop == "wide":
        scale_crop = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    else:
        scale_crop = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    return (
        f"{scale_crop},setsar=1,fps=30,setpts=PTS-STARTPTS,"
        f"tpad=stop_mode=clone:stop_duration={duration:.3f},"
        f"trim=duration={duration:.3f},format=yuv420p"
    )


def _normalise_segment(
    video_path,
    output_path,
    duration,
    shot,
    *,
    video_start=0.0,
    audio_path=None,
    audio_start=0.0,
):
    command = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]
    if video_start > 0:
        command.extend(["-ss", f"{video_start:.3f}"])
    command.extend(["-t", f"{duration:.3f}", "-i", str(video_path)])

    if audio_path:
        if audio_start > 0:
            command.extend(["-ss", f"{audio_start:.3f}"])
        command.extend(["-t", f"{duration:.3f}", "-i", str(audio_path)])
    else:
        command.extend(
            [
                "-f",
                "lavfi",
                "-t",
                f"{duration:.3f}",
                "-i",
                "anullsrc=r=48000:cl=stereo",
            ]
        )

    filter_complex = (
        f"[0:v]{_video_filter(shot, duration)}[v];"
        f"[1:a]aresample=48000:async=1:first_pts=0,apad,"
        f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS[a]"
    )
    command.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-t",
            f"{duration:.3f}",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )
    _run(command)


def _concat_segments(segment_paths, output_path):
    list_path = output_path.with_suffix(".concat.txt")
    list_path.parent.mkdir(parents=True, exist_ok=True)
    with list_path.open("w", encoding="utf-8", newline="\n") as handle:
        for path in segment_paths:
            escaped = str(Path(path).resolve()).replace("'", "'\\''")
            handle.write(f"file '{escaped}'\n")
    try:
        _run(
            [
                _binary("ffmpeg"),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_path),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
        )
    finally:
        try:
            list_path.unlink(missing_ok=True)
        except OSError:
            pass


def gemini_qa_status():
    """Gemini 画质质检状态�?

    只有真实配置并真实调用成功后才是 "passed" �?"failed"�?
    未配置或未调用时�?"capability_limited"。绝不能�?score_output 的规则检�?
    “通过/优秀”冒�?Gemini QA passed——quality 字段是启发式打分，与 qa_status 分离�?
    本轮未接入真实付�?Gemini QA，统一返回 capability_limited�?
    """
    return "capability_limited"


def score_output(path, expected_duration, total_clips, successful_clips):
    media = probe_media(path)
    expected_duration = max(0.2, float(expected_duration or 0.2))
    duration_delta = abs(media["duration"] - expected_duration)
    duration_score = max(0.0, 100.0 - duration_delta / expected_duration * 120.0)
    coverage_score = min(100.0, successful_clips / max(total_clips, 1) * 100.0)
    resolution_score = min(
        100.0,
        (media["width"] / 720.0 * 50.0) + (media["height"] / 1280.0 * 50.0),
    )
    fps_score = min(100.0, media["fps"] / 30.0 * 100.0)
    audio_score = 100.0 if media["has_audio"] else 0.0
    overall = round(
        coverage_score * 0.40
        + duration_score * 0.25
        + resolution_score * 0.15
        + fps_score * 0.10
        + audio_score * 0.10,
        1,
    )
    return {
        "overall": overall,
        "grade": "优秀" if overall >= 90 else "通过" if overall >= 75 else "需复核",
        "coverage_score": round(coverage_score, 1),
        "duration_score": round(duration_score, 1),
        "resolution_score": round(resolution_score, 1),
        "fps_score": round(fps_score, 1),
        "audio_score": round(audio_score, 1),
        "expected_duration": round(expected_duration, 2),
        "actual_duration": media["duration"],
        "duration_delta": round(duration_delta, 2),
        "width": media["width"],
        "height": media["height"],
        "fps": media["fps"],
        "has_audio": media["has_audio"],
    }


def render_plan(plan, generate_fn, on_progress=None, should_cancel=None, output_root=None,
                generate_multimodal_fn=None, strict_no_fallback=False):
    """同步执行完整计划；由服务层放入工作线程�?

    generate_multimodal_fn: 可选的精准多模态生成函数，签名�?
        (prompt, reference_video_path, reference_image_path, duration) -> result dict
        返回 {status, video_path, mode, requested_provider, actual_provider, ...}
    strict_no_fallback: True 时生成失败一律标 failed，不回退原片冒充成功�?
        只有所有预定替换镜头均得到可解码、时长正确的真实产物�?status=ok�?
    """

    source_path = Path(plan.get("source_video_path") or "")
    if not source_path.is_file():
        raise RuntimeError("逐镜渲染需要可访问的原始参考视频，请重新导入后再生成计�?)
    source_media = probe_media(source_path)
    if not source_media["has_video"]:
        raise RuntimeError("参考文件不包含可用视频轨道")

    root = Path(output_root or DEFAULT_OUTPUT_ROOT) / str(plan["plan_id"])
    root.mkdir(parents=True, exist_ok=True)
    reference_image = plan.get("reference_image_path") or None
    variants = plan.get("variants") or []
    total_steps = sum(len(item.get("timeline") or []) for item in variants)
    completed_steps = 0
    results = []
    consecutive_generation_failures = 0
    generation_circuit_reason = ""

    def cancelled():
        return bool(should_cancel and should_cancel())

    def progress(payload):
        if on_progress:
            on_progress(
                {
                    "completed_steps": completed_steps,
                    "total_steps": total_steps,
                    "progress": round(completed_steps / max(total_steps, 1) * 100, 1),
                    **payload,
                }
            )

    for variant in variants:
        if cancelled():
            raise RenderCancelled("用户已取消裂变任�?)
        variant_id = variant.get("variant_id")
        variant_dir = root / f"variant_{variant_id}"
        variant_dir.mkdir(parents=True, exist_ok=True)
        segment_paths = []
        warnings = []
        generated_total = 0
        generated_success = 0
        fallback_clips = 0
        kept_clips = 0
        rendered_success = 0
        started_at = time.time()
        variant_error = ""
        variant_providers = []
        variant_modes = []
        variant_state_mappings = []
        shot_results = []  # per-shot 元数�?

        for shot_index, shot in enumerate(variant.get("timeline") or [], start=1):
            if cancelled():
                raise RenderCancelled("用户已取消裂变任�?)
            operation = shot.get("operation") or "keep"
            duration = _shot_duration(shot)
            start_time = max(0.0, float(shot.get("start_time") or 0.0))
            generated_path = None
            fallback_to_source = False
            generation_mode = "standard"
            generation_provider = ""
            state_mapping = {}
            shot_providers = []
            shot_modes = []
            # generated �?reuse_original 分支不会被赋值，�?shot_results 仍需回填
            # provenance（空值），故每轮初始化为�?dict，避�?NameError�?
            generated = {}
            progress(
                {
                    "stage": "generating" if operation in GENERATED_OPERATIONS else "processing",
                    "variant_id": variant_id,
                    "shot_index": shot_index,
                    "message": f"版本{variant_id} · 镜头{shot_index} · {operation}",
                }
            )

            # needs_confirmation：缺参考产品图/状态参考图，是独立阻塞态�?
            # 不裁原片冒充成功，不进入 compose 的成功清单�?
            if shot.get("needs_confirmation"):
                warnings.append(
                    f"镜头{shot_index}缺少产品/状态参考图，补齐后可生�?
                )
                shot_results.append({
                    "shot_id": shot.get("shot_id", shot_index),
                    "shot_index": shot_index,
                    "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "needs_confirmation",
                    "status": "blocked",
                    "source": "original",
                    "segment_path": "",
                    "fallback": False,
                    "provider": "", "mode": "",
                    "state_references": shot.get("reference_assets") or [],
                    "audio_policy": shot.get("audio_policy", "keep_original"),
                    "required_reference_states": shot.get("required_reference_states") or [],
                    **_provenance_fields({}),
                })
                completed_steps += 1
                continue

            # canonical 判定（唯一来源）：�?product.present 裁决，不因人�?人物退回原片�?
            # 产品/原料在场 �?generate_replace；不在场 �?reuse_original；未�?�?needs_analysis�?
            processing, _reason = _decide_shot_processing(shot, plan)
            if processing == "needs_analysis":
                # 产品识别未知：blocked，不裁原片冒充成功，不进�?compose 的成功清�?
                warnings.append(f"镜头{shot_index}产品识别未知，需重新识别")
                shot_results.append({
                    "shot_id": shot.get("shot_id", shot_index),
                    "shot_index": shot_index,
                    "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "needs_analysis",
                    "status": "blocked",
                    "source": "original",
                    "segment_path": "",
                    "fallback": False,
                    "provider": "", "mode": "",
                    "state_references": shot.get("reference_assets") or [],
                    "audio_policy": shot.get("audio_policy", "keep_original"),
                    "required_reference_states": shot.get("required_reference_states") or [],
                    **_provenance_fields({}),
                })
                completed_steps += 1
                continue
            if processing == "reuse_original":
                # �?reuse_original 才裁原片，进�?compose
                kept_clips += 1
                segment_path = variant_dir / f"segment_{shot_index:03d}.mp4"
                try:
                    _normalise_segment(
                        source_path, segment_path, duration, shot,
                        video_start=start_time,
                        audio_path=source_path if source_media["has_audio"] else None,
                        audio_start=start_time,
                    )
                    segment_paths.append(segment_path)
                    _res = {
                        "shot_id": shot.get("shot_id", shot_index),
                        "shot_index": shot_index,
                        "start_time": round(start_time, 2),
                        "end_time": round(start_time + duration, 2),
                        "duration": round(duration, 2),
                        "processing": "reuse_original",
                        "status": "ok",
                        "source": "original",
                        "segment_path": str(segment_path),
                        "fallback": False,
                        "provider": "",
                        "mode": "",
                        "state_references": shot.get("reference_assets") or [],
                        "audio_policy": shot.get("audio_policy", "keep_original"),
                        "required_reference_states": shot.get("required_reference_states") or [],
                        **_provenance_fields({}),
                    }
                    shot_results.append(_res)
                except Exception as error:
                    variant_error = f"镜头{shot_index}标准化失败：{error}"
                    break
                completed_steps += 1
                continue

            # canonical 判定 generate_replace：若 operation 被旧 enforce 降级�?keep（present=True
            # �?op=keep），�?replace_material 作为有效操作路由到生成链路（不改�?shot 本身）�?
            if operation not in GENERATED_OPERATIONS:
                operation = "replace_material"

            is_precise = (
                shot.get("precise_multimodal")
                and operation in PRECISE_MULTIMODAL_OPERATIONS
                and generate_multimodal_fn is not None
                and shot.get("reference_asset")
            )
            # product_object 精确安全门：�?render_single_shot 共用 canonical 判定�?
            # 即便 precise_multimodal=false 也路由到 generate_multimodal_fn（网关关键帧预处理）
            is_product_object = _is_product_object_multimodal_shot(
                shot, plan, generate_multimodal_fn
            )

            if (is_precise or is_product_object) and not generation_circuit_reason:
                # 多模态生成：裁切参考片�?�?抽帧/多图参考生�?�?裁回原时�?
                generated_total += 1
                ref_clip_path = variant_dir / f"ref_clip_{shot_index:03d}.mp4"
                try:
                    _extract_reference_clip(
                        source_path, start_time, start_time + duration, ref_clip_path
                    )
                except Exception as error:
                    if is_product_object and not is_precise:
                        # product_object 必须 ref_clip（网关关键帧预处理依赖），失败即 failed
                        warnings.append(f"镜头{shot_index}裁出 ref_clip 失败：{error}")
                        if strict_no_fallback:
                            variant_error = (
                                f"镜头{shot_index}裁出 ref_clip 失败（strict_no_fallback）：{error}"
                            )
                            shot_results.append({
                                "shot_id": shot.get("shot_id", shot_index),
                                "shot_index": shot_index,
                                "start_time": round(start_time, 2),
                                "end_time": round(start_time + duration, 2),
                                "duration": round(duration, 2),
                                "processing": "generate_replace",
                                "status": "failed",
                                "source": "generated",
                                "segment_path": "",
                                "error": f"裁出 ref_clip 失败：{error}",
                                "fallback": False,
                                "provider": "",
                                "mode": "",
                                "state_references": shot.get("reference_assets") or [],
                                **_provenance_fields({}),
                            })
                            break
                        is_product_object = False
                    else:
                        warnings.append(
                            f"镜头{shot_index}裁切参考片段失败，回退普通生成：{error}"
                        )
                        is_precise = False
                        is_product_object = False

            if (is_precise or is_product_object) and not generation_circuit_reason:
                try:
                    mm_duration = max(4, min(15, int(duration) if duration >= 4 else 4))
                    # 多状态参考图列表（grinding=raw+powder 等），兼容旧�?reference_asset
                    ref_assets = shot.get("reference_assets")
                    if isinstance(ref_assets, list) and ref_assets:
                        target_ref_paths = [r for r in ref_assets if r and os.path.exists(r)]
                    else:
                        target_ref_paths = None
                    generated = generate_multimodal_fn(
                        _shot_prompt(plan, variant, shot),
                        reference_video_path=str(ref_clip_path),
                        reference_image_path=shot.get("reference_asset", ""),
                        duration=mm_duration,
                        scene_frame_dir=str(variant_dir),
                        target_reference_image_path=shot.get("reference_asset", ""),
                        target_reference_image_paths=target_ref_paths,
                    )
                except Exception as error:
                    generated = {
                        "status": "error",
                        "message": f"多模态生成异常：{error}",
                    }
                if generated.get("status") == "ok" and generated.get("video_path"):
                    raw_path = Path(generated["video_path"])
                    if raw_path.is_file():
                        # 裁回原镜头时�?
                        trimmed_path = variant_dir / f"gen_{shot_index:03d}.mp4"
                        try:
                            _trim_to_duration(raw_path, trimmed_path, duration)
                            generated_path = trimmed_path
                            # 使用 provider 实际返回�?mode，不硬编�?
                            generation_mode = generated.get("mode", "multireference_image")
                            generation_provider = generated.get("actual_provider", "picospark_video")
                            generated_success += 1
                            consecutive_generation_failures = 0
                        except Exception as error:
                            warnings.append(f"镜头{shot_index}裁回原时长失败：{error}")
                            generated_path = None
                    else:
                        generated_path = None
                if generated_path is None:
                    failure_message = generated.get("message") or "多模态生成无结果"
                    if not generated.get("skipped"):
                        consecutive_generation_failures += 1
                        if _is_transport_failure(generated):
                            generation_circuit_reason = f"生成服务网络异常（{failure_message}�?
                        elif consecutive_generation_failures >= 2:
                            generation_circuit_reason = f"连续 {consecutive_generation_failures} 个镜头生成失败（{failure_message}�?
                    if strict_no_fallback:
                        variant_error = f"镜头{shot_index}多模态生成失败（strict_no_fallback）：{failure_message}"
                        shot_results.append({
                            "shot_id": shot.get("shot_id", shot_index),
                            "shot_index": shot_index,
                            "start_time": round(start_time, 2),
                            "end_time": round(start_time + duration, 2),
                            "duration": round(duration, 2),
                            "processing": "generate_replace",
                            "status": "failed",
                            "source": "generated",
                            "segment_path": "",
                            "error": failure_message,
                            "fallback": False,
                            "provider": generated.get("actual_provider", ""),
                            "mode": generated.get("mode", ""),
                            "state_references": shot.get("reference_assets") or [],
                            **_provenance_fields(generated),
                        })
                        break
                    if int(shot.get("original_index", -1)) >= 0:
                        fallback_to_source = True
                        fallback_clips += 1
                        warnings.append(f"镜头{shot_index}多模态生成失败，已回退原片：{failure_message}")
                    else:
                        variant_error = f"镜头{shot_index}多模态生成失败：{failure_message}"
                        break
            elif operation in GENERATED_OPERATIONS:
                # 路由不变量：通过 product_object 精确安全门的镜头必须�?PicoSpark 关键帧编�?+
                # PicoSpark Video 多模态链路（generate_multimodal_fn），禁止降级�?
                # 旧普通生成路径。仅�?
                # generate_multimodal_fn 完全不可用（多模态链路缺失）时才在此失败�?
                # generate_multimodal_fn 可用时已在上方多模态分支处理（即便 reference_asset 缺失�?
                # 也由网关/keyframe_preprocess 据真实参考裁决，不回退 generate_fn）�?
                if (
                    operation in PRECISE_MULTIMODAL_OPERATIONS
                    and _shot_passes_product_object_gate(shot, plan)
                    and generate_multimodal_fn is None
                ):
                    missing_reason = "generate_multimodal_fn 不可�?
                    failure_message = (
                        f"product_object 安全镜头必须走多模态链路，�?{missing_reason}�?
                        f"禁止降级到普通生�?
                    )
                    generated_total += 1
                    if strict_no_fallback:
                        variant_error = f"镜头{shot_index}（strict_no_fallback）：{failure_message}"
                        shot_results.append({
                            "shot_id": shot.get("shot_id", shot_index),
                            "shot_index": shot_index,
                            "start_time": round(start_time, 2),
                            "end_time": round(start_time + duration, 2),
                            "duration": round(duration, 2),
                            "processing": "generate_replace",
                            "status": "failed",
                            "source": "generated",
                            "segment_path": "",
                            "error": failure_message,
                            "fallback": False,
                            "provider": "",
                            "mode": "",
                            "state_references": shot.get("reference_assets") or [],
                            **_provenance_fields({}),
                        })
                        break
                    if int(shot.get("original_index", -1)) >= 0:
                        fallback_to_source = True
                        fallback_clips += 1
                        warnings.append(f"镜头{shot_index}{failure_message}，已回退原片")
                    else:
                        variant_error = f"镜头{shot_index}{failure_message}"
                        break
                    completed_steps += 1
                    continue
                generated_total += 1
                if generation_circuit_reason:
                    generated = {
                        "status": "error",
                        "message": f"生成通道已熔断：{generation_circuit_reason}",
                        "skipped": True,
                    }
                else:
                    generated = generate_fn(
                        _shot_prompt(plan, variant, shot),
                        model=plan.get("model") or "picospark_video",
                        ref_image_path=reference_image,
                    )
                generation_mode = "standard"
                generation_provider = generated.get("actual_provider", "picospark_video")
                if generated.get("status") == "ok" and generated.get("video_path"):
                    generated_path = Path(generated["video_path"])
                    if generated_path.is_file():
                        generated_success += 1
                        consecutive_generation_failures = 0
                    else:
                        generated_path = None
                if generated_path is None:
                    failure_message = generated.get("message") or "模型无结�?
                    if not generated.get("skipped"):
                        consecutive_generation_failures += 1
                        if _is_transport_failure(generated):
                            generation_circuit_reason = f"生成服务网络异常（{failure_message}�?
                        elif consecutive_generation_failures >= 2:
                            generation_circuit_reason = f"连续 {consecutive_generation_failures} 个镜头生成失败（{failure_message}�?
                    if strict_no_fallback:
                        variant_error = f"镜头{shot_index}生成失败（strict_no_fallback）：{failure_message}"
                        shot_results.append({
                            "shot_id": shot.get("shot_id", shot_index),
                            "shot_index": shot_index,
                            "start_time": round(start_time, 2),
                            "end_time": round(start_time + duration, 2),
                            "duration": round(duration, 2),
                            "processing": "generate_replace",
                            "status": "failed",
                            "source": "generated",
                            "segment_path": "",
                            "error": failure_message,
                            "fallback": False,
                            "provider": generated.get("actual_provider", "picospark_video"),
                            "mode": generated.get("mode", "standard"),
                            "state_references": [],
                            **_provenance_fields(generated),
                        })
                        break
                    if int(shot.get("original_index", -1)) >= 0:
                        fallback_to_source = True
                        fallback_clips += 1
                        if generated.get("skipped"):
                            warnings.append(f"镜头{shot_index}未调用生成模型，已回退原片：{failure_message}")
                        else:
                            warnings.append(f"镜头{shot_index}生成失败，已回退原片：{failure_message}")
                    else:
                        variant_error = f"镜头{shot_index}生成失败：{failure_message}"
                        break
            else:
                kept_clips += 1

            # 记录状态映�?
            if shot.get("source_state") and shot.get("target_state"):
                state_mapping = {
                    "source_state": shot.get("source_state"),
                    "target_state": shot.get("target_state"),
                    "source_material": shot.get("source_material"),
                    "target_material": shot.get("target_material"),
                }
                variant_state_mappings.append(state_mapping)
            if generation_provider:
                variant_providers.append(generation_provider)
            if generation_mode and generation_mode != "standard":
                variant_modes.append(generation_mode)

            segment_path = variant_dir / f"segment_{shot_index:03d}.mp4"
            use_source_video = operation not in GENERATED_OPERATIONS or fallback_to_source
            video_path = source_path if use_source_video else generated_path
            video_start = start_time if use_source_video else 0.0

            audio_policy = shot.get("audio_policy") or "keep_original"
            audio_path = None
            audio_start = 0.0
            if audio_policy == "keep_original" or fallback_to_source or operation == "remix_visual":
                if source_media["has_audio"]:
                    audio_path, audio_start = source_path, start_time
            elif generated_path:
                generated_media = probe_media(generated_path)
                if generated_media["has_audio"]:
                    audio_path = generated_path
                elif audio_policy == "regenerate_hook_audio" and source_media["has_audio"]:
                    audio_path, audio_start = source_path, start_time
                    warnings.append(f"镜头{shot_index}生成片段无音轨，暂时复用原音")

            try:
                _normalise_segment(
                    video_path,
                    segment_path,
                    duration,
                    shot,
                    video_start=video_start,
                    audio_path=audio_path,
                    audio_start=audio_start,
                )
                segment_paths.append(segment_path)
                rendered_success += 1 if not fallback_to_source else 0
                # per-shot 元数�?
                shot_results.append({
                    "shot_id": shot.get("shot_id", shot_index),
                    "shot_index": shot_index,
                    "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "reuse_original" if use_source_video else "generate_replace",
                    "status": "ok" if not fallback_to_source else "fallback",
                    "source": "original" if use_source_video else "generated",
                    "segment_path": str(segment_path),
                    "fallback": fallback_to_source,
                    "provider": generation_provider,
                    "mode": generation_mode,
                    "state_references": shot.get("reference_assets") or [],
                    "audio_policy": audio_policy,
                    "required_reference_states": shot.get("required_reference_states") or [],
                    **_provenance_fields(generated),
                })
            except Exception as error:
                variant_error = f"镜头{shot_index}标准化失败：{error}"
                shot_results.append({
                    "shot_id": shot.get("shot_id", shot_index),
                    "shot_index": shot_index,
                    "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "generate_replace" if operation in GENERATED_OPERATIONS else "reuse_original",
                    "status": "failed",
                    "source": "original" if operation not in GENERATED_OPERATIONS else "generated",
                    "segment_path": "",
                    "error": str(error),
                    "fallback": False,
                    **_provenance_fields(generated),
                })
                break
            completed_steps += 1
            progress(
                {
                    "stage": "processed",
                    "variant_id": variant_id,
                    "shot_index": shot_index,
                    "message": f"版本{variant_id} · 已完成镜头{shot_index}",
                }
            )

        if variant_error:
            results.append(
                {
                    "variant_id": variant_id,
                    "style": variant.get("style", ""),
                    "status": "failed" if strict_no_fallback else "error",
                    "message": variant_error,
                    "warnings": warnings,
                    "shots": shot_results,
                }
            )
            continue
        # �?blocked 镜头（needs_analysis/needs_confirmation）时拒绝合成�?
        # blocked 镜头没有 segment，非 strict 模式继续合成会生成时长缺失的残片并可能报成功�?
        # 只要存在 needs_analysis �?needs_confirmation，就不得把不完整视频标成成功�?
        # 应返回明�?blocked/failed 结果且不调用 _concat_segments�?
        blocked_shots = [r for r in shot_results if r.get("status") == "blocked"]
        if blocked_shots:
            results.append(
                {
                    "variant_id": variant_id,
                    "style": variant.get("style", ""),
                    "status": "failed",
                    "message": f"{len(blocked_shots)} 个镜头处�?blocked 状态（needs_analysis/needs_confirmation），拒绝合成",
                    "warnings": warnings,
                    "shots": shot_results,
                }
            )
            continue
        if not segment_paths:
            results.append(
                {
                    "variant_id": variant_id,
                    "style": variant.get("style", ""),
                    "status": "error",
                    "message": "没有可拼接的镜头片段",
                    "warnings": warnings,
                    "shots": shot_results,
                }
            )
            continue

        progress(
            {
                "stage": "composing",
                "variant_id": variant_id,
                "shot_index": len(segment_paths),
                "message": f"版本{variant_id} · 正在拼接与质检",
            }
        )
        final_path = root / f"fission_{plan['strategy']}_v{variant_id}.mp4"
        _concat_segments(segment_paths, final_path)
        expected_duration = sum(_shot_duration(item) for item in variant.get("timeline") or [])
        successful_clips = len(segment_paths) - fallback_clips
        quality = score_output(
            final_path,
            expected_duration,
            len(variant.get("timeline") or []),
            successful_clips,
        )
        if generated_total == 0:
            result_status = "ok"
            result_type = "remixed"
            result_message = "本机混剪完成，未调用生成模型"
        elif strict_no_fallback:
            # strict: 只有所有预定替换镜头均成功�?ok；任何失�?�?failed
            if generated_success == generated_total:
                result_status = "ok"
                result_type = "generated"
                result_message = f"{generated_success}/{generated_total} 个目标镜头生成成功（strict_no_fallback�?
            else:
                result_status = "failed"
                result_type = "strict_failure"
                result_message = (
                    f"strict_no_fallback：{generated_success}/{generated_total} 个目标镜头生成成功，"
                    f"{generated_total - generated_success} 个失败，不回退原片"
                )
        elif generated_success == generated_total:
            result_status = "ok"
            result_type = "generated"
            result_message = f"{generated_success}/{generated_total} 个目标镜头生成成�?
        elif generated_success > 0:
            result_status = "degraded"
            result_type = "partial_fallback"
            result_message = f"�?{generated_success}/{generated_total} 个目标镜头生成成功，其余 {fallback_clips} 个已回退原片"
        else:
            result_status = "fallback_only"
            result_type = "fallback_only"
            result_message = f"{generated_total} 个目标镜头全部生成失败，当前产物为原片回退版，不计为裂变成�?
        results.append(
            {
                "variant_id": variant_id,
                "style": variant.get("style", ""),
                "status": result_status,
                "result_type": result_type,
                "message": result_message,
                "video_path": str(final_path),
                "elapsed": round(time.time() - started_at, 1),
                "generated_clips": generated_total,
                "generated_success": generated_success,
                "fallback_clips": fallback_clips,
                "kept_clips": kept_clips,
                "source_clips": fallback_clips + kept_clips,
                "reused_clips": fallback_clips + kept_clips,
                "warnings": warnings,
                "quality": quality,
                # Gemini QA 状态：未配�?未调用真�?Gemini QA 时为 capability_limited�?
                # 不得�?quality 的规则分冒充 passed。回退产物不计 generated/succeeded�?
                "qa_status": gemini_qa_status(),
                "providers": list(dict.fromkeys(variant_providers)),
                "modes": list(dict.fromkeys(variant_modes)),
                "state_mappings": variant_state_mappings,
                "shots": shot_results,
            }
        )

    statuses = [item.get("status") for item in results]
    if strict_no_fallback:
        if statuses and all(status == "ok" for status in statuses):
            overall_status = "ok"
        else:
            overall_status = "failed"
    elif statuses and all(status == "ok" for status in statuses):
        overall_status = "ok"
    elif statuses and all(status == "fallback_only" for status in statuses):
        overall_status = "fallback_only"
    elif any(status in {"ok", "degraded", "fallback_only"} for status in statuses):
        overall_status = "degraded"
    else:
        overall_status = "error"
    return {
        "status": overall_status,
        "results": results,
        "success_count": sum(1 for item in results if item.get("status") == "ok"),
        "degraded_count": sum(1 for item in results if item.get("status") == "degraded"),
        "fallback_count": sum(1 for item in results if item.get("status") == "fallback_only"),
        "failed_count": sum(1 for item in results if item.get("status") == "failed"),
        "output_count": sum(1 for item in results if item.get("video_path")),
        "qa_status": gemini_qa_status(),
    }


# ============================================================
# 逐镜执行与合成（供画�?shot/compose 节点直接调用�?
# ============================================================
def validate_segment(path, expected_duration, tolerance=0.5):
    """校验生成段是否可解码且时长在容差内�?

    返回 (ok:bool, info:dict)。info 包含 duration/width/height/fps/has_audio�?
    不可解码、文件不存在、时长偏差超 tolerance 均返�?False�?
    """
    try:
        media = probe_media(path)
    except Exception:
        return False, {"error": "文件不可解码"}
    if not media.get("has_video"):
        return False, {"error": "无视频轨�?}
    if expected_duration > 0 and abs(media["duration"] - expected_duration) > tolerance:
        return False, {
            "error": f"时长异常：期�?{expected_duration:.2f}s，实�?{media['duration']:.2f}s",
            "duration": media["duration"],
            "expected": expected_duration,
        }
    return True, media


def _provenance_fields(generated):
    """�?provider 结果中提�?provenance 字段（actual_provider/model + 场景/编辑关键帧路径）�?

    �?render_single_shot / render_plan 在每条返回路径上统一回填�?
    确保 job 结果与库元数据可追溯到真实使用的 renderer/gateway 与关键帧�?
    """
    if not isinstance(generated, dict):
        generated = {}
    return {
        "actual_provider": generated.get("actual_provider", generated.get("requested_provider", "")),
        "actual_model": generated.get("actual_model", ""),
        "scene_frame_path": generated.get("scene_frame_path", ""),
        "edited_keyframe_path": generated.get("edited_keyframe_path", ""),
        "preprocess_provider": generated.get("preprocess_provider", ""),
        "failure_stage": generated.get("failure_stage", ""),
        "task_id": generated.get("task_id", ""),
        "video_url": generated.get("video_url", ""),
        "submission_state": generated.get("submission_state", ""),
    }


def render_single_shot(shot, plan, source_path, output_dir, generate_fn=None,
                       generate_multimodal_fn=None, strict_no_fallback=True):
    """执行单个镜头，返�?per-shot 结果 dict�?

    处理方式�?canonical decide_shot_processing 裁决（产品链路按 product.present�?
    通用裂变�?operation；人脸不阻断）：generate_replace / reuse_original / needs_analysis�?
    needs_confirmation 是独立阻塞态，优先�?canonical，在任何裁片/生成前返�?blocked�?
    strict_no_fallback=True 时生成失败标 failed，不回退原片�?
    """
    source_path = Path(source_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    shot_id = shot.get("shot_id", 0)
    operation = shot.get("operation") or "keep"
    duration = _shot_duration(shot)
    start_time = max(0.0, float(shot.get("start_time") or 0.0))

    # needs_confirmation：缺参考产品图/状态参考图，是独立阻塞态�?
    # 在任何裁�?生成前返�?blocked，force/regenerate 不得绕过�?
    if shot.get("needs_confirmation"):
        return {
            "shot_id": shot_id, "start_time": round(start_time, 2),
            "end_time": round(start_time + duration, 2),
            "duration": round(duration, 2),
            "processing": "needs_confirmation", "status": "blocked",
            "source": "original", "segment_path": "",
            "fallback": False, "provider": "", "mode": "",
            "state_references": shot.get("reference_assets") or [],
            "audio_policy": shot.get("audio_policy", "keep_original"),
            "required_reference_states": shot.get("required_reference_states") or [],
        }

    # canonical 判定（唯一来源）：�?product.present 裁决，不因人�?人物退回原片�?
    processing, _reason = _decide_shot_processing(shot, plan)

    safe_id = _safe_shot_name(shot_id)
    segment_path = output_dir / f"segment_{safe_id}.mp4"

    if processing == "reuse_original":
        # 直接从原片裁剪并标准�?
        try:
            source_media = probe_media(source_path)
            _normalise_segment(
                source_path, segment_path, duration, shot,
                video_start=start_time,
                audio_path=source_path if source_media.get("has_audio") else None,
                audio_start=start_time,
            )
            ok, info = validate_segment(segment_path, duration)
            if not ok:
                return {
                    "shot_id": shot_id, "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "reuse_original", "status": "failed",
                    "source": "original", "segment_path": "",
                    "error": info.get("error", "标准化段校验失败"),
                    "fallback": False, "provider": "", "mode": "",
                    "state_references": [], "audio_policy": shot.get("audio_policy", "keep_original"),
                    "required_reference_states": [],
                }
            return {
                "shot_id": shot_id, "start_time": round(start_time, 2),
                "end_time": round(start_time + duration, 2),
                "duration": round(duration, 2),
                "processing": "reuse_original", "status": "ok",
                "source": "original", "segment_path": str(segment_path),
                "fallback": False, "provider": "", "mode": "",
                "state_references": [],
                "audio_policy": shot.get("audio_policy", "keep_original"),
                "required_reference_states": [],
            }
        except Exception as error:
            return {
                "shot_id": shot_id, "start_time": round(start_time, 2),
                "end_time": round(start_time + duration, 2),
                "duration": round(duration, 2),
                "processing": "reuse_original", "status": "failed",
                "source": "original", "segment_path": "",
                "error": str(error), "fallback": False, "provider": "", "mode": "",
                "state_references": [], "audio_policy": shot.get("audio_policy", "keep_original"),
                "required_reference_states": [],
            }

    if processing == "needs_analysis":
        # 产品识别未知：blocked，不裁原片冒充成功，不进�?compose 的成功清�?
        return {
            "shot_id": shot_id, "start_time": round(start_time, 2),
            "end_time": round(start_time + duration, 2),
            "duration": round(duration, 2),
            "processing": "needs_analysis", "status": "blocked",
            "source": "original", "segment_path": "",
            "fallback": False, "provider": "", "mode": "",
            "state_references": [], "audio_policy": shot.get("audio_policy", "keep_original"),
            "required_reference_states": [],
        }

    # generate_replace：若 operation 被旧 enforce 降级�?keep（present=True �?op=keep），
    # �?replace_material 作为有效操作路由到生成链路（不改�?shot 本身）�?
    if operation not in GENERATED_OPERATIONS:
        operation = "replace_material"
    is_precise = (
        shot.get("precise_multimodal")
        and operation in PRECISE_MULTIMODAL_OPERATIONS
        and generate_multimodal_fn is not None
        and shot.get("reference_asset")
    )
    # product_object 精确安全门：�?render_plan 共用 canonical 判定�?
    # 即便 precise_multimodal=false 也路由到 generate_multimodal_fn（网关关键帧预处理）
    is_product_object = _is_product_object_multimodal_shot(
        shot, plan, generate_multimodal_fn
    )
    ref_clip_path = output_dir / f"ref_clip_{safe_id}.mp4"
    # generated 在所�?generate_replace 返回路径中均需可见（provenance 回填用）�?
    # 提前初始化为�?dict，避�?ref_clip 裁切失败等早返回�?NameError�?
    generated = {}

    if is_precise:
        try:
            _extract_reference_clip(
                source_path, start_time, start_time + duration, ref_clip_path
            )
        except Exception as error:
            is_precise = False

    if is_product_object and not is_precise:
        # product_object 模式也裁�?ref_clip（供网关分支关键帧预处理使用�?
        try:
            _extract_reference_clip(
                source_path, start_time, start_time + duration, ref_clip_path
            )
        except Exception as error:
            return {
                "shot_id": shot_id, "start_time": round(start_time, 2),
                "end_time": round(start_time + duration, 2),
                "duration": round(duration, 2),
                "processing": "generate_replace", "status": "failed",
                "source": "generated", "segment_path": "",
                "error": f"裁出 ref_clip 失败：{error}", "fallback": False,
                "provider": "", "mode": "",
                "state_references": shot.get("reference_assets") or [],
                "audio_policy": shot.get("audio_policy", "keep_original"),
                "required_reference_states": shot.get("required_reference_states") or [],
                **_provenance_fields(generated),
            }

    if (is_precise or is_product_object) and generate_multimodal_fn:
        mm_duration = max(4, min(15, int(duration) if duration >= 4 else 4))
        ref_assets = shot.get("reference_assets")
        if isinstance(ref_assets, list) and ref_assets:
            target_ref_paths = [r for r in ref_assets if r and os.path.exists(r)]
        else:
            target_ref_paths = None
        try:
            generated = generate_multimodal_fn(
                _shot_prompt(plan, {"variant_id": 1, "style": ""}, shot),
                reference_video_path=str(ref_clip_path),
                reference_image_path=shot.get("reference_asset", ""),
                duration=mm_duration,
                scene_frame_dir=str(output_dir),
                target_reference_image_path=shot.get("reference_asset", ""),
                target_reference_image_paths=target_ref_paths,
            )
        except Exception as error:
            generated = {"status": "error", "message": f"多模态生成异常：{error}"}
    elif (
        operation in PRECISE_MULTIMODAL_OPERATIONS
        and _shot_passes_product_object_gate(shot, plan)
        and generate_multimodal_fn is None
    ):
        # 路由不变量：product_object 安全镜头必须走多模态链路；仅当 generate_multimodal_fn
        # 完全不可用（多模态链路缺失）时禁止降级到 generate_fn（普通生成），直接失败以保留不变量�?
        # generate_multimodal_fn 可用时已在上方多模态分支处理（即便 reference_asset 缺失，也�?
        # 网关/keyframe_preprocess 据真实参考裁决，不回退 generate_fn）�?
        generated = {
            "status": "error",
            "message": (
                "product_object 安全镜头必须走多模态链路，�?generate_multimodal_fn 不可用，"
                "禁止降级到普通生�?
            ),
        }
    elif generate_fn:
        try:
            generated = generate_fn(
                _shot_prompt(plan, {"variant_id": 1, "style": ""}, shot),
                model=plan.get("model") or "picospark_video",
                ref_image_path=plan.get("reference_image_path"),
            )
        except Exception as error:
            generated = {"status": "error", "message": f"生成异常：{error}"}
    else:
        generated = {"status": "error", "message": "无可用生成函�?}

    if generated.get("status") == "ok" and generated.get("video_path"):
        raw_path = Path(generated["video_path"])
        if raw_path.is_file():
            trimmed_path = output_dir / f"gen_{safe_id}.mp4"
            try:
                _trim_to_duration(raw_path, trimmed_path, duration)
            except Exception as error:
                return {
                    "shot_id": shot_id, "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "generate_replace", "status": "failed",
                    "source": "generated", "segment_path": "",
                    "error": f"裁回原时长失败：{error}", "fallback": False,
                    "provider": generated.get("actual_provider", ""),
                    "mode": generated.get("mode", ""),
                    "state_references": shot.get("reference_assets") or [],
                    "audio_policy": shot.get("audio_policy", "keep_original"),
                    "required_reference_states": shot.get("required_reference_states") or [],
                    **_provenance_fields(generated),
                }
            # 校验裁回段可解码且时长正确（失败�?failed�?
            ok, info = validate_segment(trimmed_path, duration)
            if not ok:
                return {
                    "shot_id": shot_id, "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "generate_replace", "status": "failed",
                    "source": "generated", "segment_path": "",
                    "error": info.get("error", "生成段校验失�?), "fallback": False,
                    "provider": generated.get("actual_provider", ""),
                    "mode": generated.get("mode", ""),
                    "state_references": shot.get("reference_assets") or [],
                    "audio_policy": shot.get("audio_policy", "keep_original"),
                    "required_reference_states": shot.get("required_reference_states") or [],
                    **_provenance_fields(generated),
                }
            # 标准化生成段为统一规格；失败必�?failed，禁止改�?trimmed_path 冒充成功
            try:
                source_media = probe_media(source_path)
                audio_policy = str(shot.get("audio_policy", "keep_original") or "keep_original")
                keep_source_audio = audio_policy not in {"mute", "regenerate", "replace", "none"}
                _normalise_segment(
                    trimmed_path, segment_path, duration, shot,
                    video_start=0.0,
                    audio_path=source_path if source_media.get("has_audio") and keep_source_audio else None,
                    audio_start=start_time,
                )
            except Exception as error:
                return {
                    "shot_id": shot_id, "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "generate_replace", "status": "failed",
                    "source": "generated", "segment_path": "",
                    "error": f"生成段标准化失败：{error}", "fallback": False,
                    "provider": generated.get("actual_provider", ""),
                    "mode": generated.get("mode", ""),
                    "state_references": shot.get("reference_assets") or [],
                    "audio_policy": shot.get("audio_policy", "keep_original"),
                    "required_reference_states": shot.get("required_reference_states") or [],
                    **_provenance_fields(generated),
                }
            # 返回 ok 前严�?probe 标准化段
            ok, info = validate_segment(segment_path, duration)
            if not ok:
                return {
                    "shot_id": shot_id, "start_time": round(start_time, 2),
                    "end_time": round(start_time + duration, 2),
                    "duration": round(duration, 2),
                    "processing": "generate_replace", "status": "failed",
                    "source": "generated", "segment_path": "",
                    "error": info.get("error", "标准化段校验失败"), "fallback": False,
                    "provider": generated.get("actual_provider", ""),
                    "mode": generated.get("mode", ""),
                    "state_references": shot.get("reference_assets") or [],
                    "audio_policy": shot.get("audio_policy", "keep_original"),
                    "required_reference_states": shot.get("required_reference_states") or [],
                    **_provenance_fields(generated),
                }
            return {
                "shot_id": shot_id, "start_time": round(start_time, 2),
                "end_time": round(start_time + duration, 2),
                "duration": round(duration, 2),
                "processing": "generate_replace", "status": "ok",
                "source": "generated", "segment_path": str(segment_path),
                "fallback": False,
                "provider": generated.get("actual_provider", generated.get("requested_provider", "")),
                "mode": generated.get("mode", ""),
                "state_references": shot.get("reference_assets") or [],
                "audio_policy": shot.get("audio_policy", "keep_original"),
                "required_reference_states": shot.get("required_reference_states") or [],
                **_provenance_fields(generated),
            }
        else:
            return {
                "shot_id": shot_id, "start_time": round(start_time, 2),
                "end_time": round(start_time + duration, 2),
                "duration": round(duration, 2),
                "processing": "generate_replace", "status": "failed",
                "source": "generated", "segment_path": "",
                "error": "生成视频文件不存�?, "fallback": False,
                "provider": generated.get("actual_provider", ""),
                "mode": generated.get("mode", ""),
                "state_references": shot.get("reference_assets") or [],
                "audio_policy": shot.get("audio_policy", "keep_original"),
                "required_reference_states": shot.get("required_reference_states") or [],
                **_provenance_fields(generated),
            }
    else:
        failure_message = generated.get("message") or "生成无结�?
        return {
            "shot_id": shot_id, "start_time": round(start_time, 2),
            "end_time": round(start_time + duration, 2),
            "duration": round(duration, 2),
            "processing": "generate_replace", "status": "failed",
            "source": "generated", "segment_path": "",
            "error": failure_message, "fallback": False,
            "provider": generated.get("actual_provider", ""),
            "mode": generated.get("mode", ""),
            "state_references": shot.get("reference_assets") or [],
            "audio_policy": shot.get("audio_policy", "keep_original"),
            "required_reference_states": shot.get("required_reference_states") or [],
            **_provenance_fields(generated),
        }


def compose_segments(segment_specs, output_path, source_audio_path=None,
                     strict_no_fallback=True, duration_tolerance=1.0):
    """按分镜顺序用 FFmpeg 合成，复用原音轨�?

    segment_specs: list of dict，每项含:
        segment_path (str): 标准化段路径
        processing (str): "reuse_original" | "generate_replace"
        status (str): "ok" | "failed"
        start_time (float): 原片起始时间
        end_time (float): 原片结束时间
        duration (float): 镜头时长
        audio_policy (str): 音频策略

    strict_no_fallback=True 时：任何 generate_replace �?status != ok �?合成失败�?
    source_audio_path: 原视频路径，用于提取音轨覆盖到合成产物；原片有音频时�?
        音轨提取/混流任一步失败即返回 failed（禁�?except pass 吞错）�?
    duration_tolerance: master 时长与分镜总时长的容许偏差（秒）�?

    返回 {status, master_path, message, timeline, audio_policy}
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # strict 校验：所�?generate_replace 段必须为成功状态（generated/reused�?
    # needs_analysis/needs_confirmation �?blocked，不得进�?compose 的成功清�?
    from modules.providers import normalize_shot_status
    if strict_no_fallback:
        blocked_specs = [
            s for s in segment_specs
            if s.get("processing") in ("needs_analysis", "needs_confirmation")
        ]
        if blocked_specs:
            return {
                "status": "failed",
                "master_path": "",
                "message": f"strict_no_fallback：{len(blocked_specs)} 个镜头处�?blocked 状态，拒绝合成",
                "timeline": [],
                "failed_shots": [s.get("shot_id") for s in blocked_specs],
            }
        failed_shots = [
            s for s in segment_specs
            if s.get("processing") == "generate_replace"
            and normalize_shot_status(s.get("status")) not in ("generated", "reused")
        ]
        if failed_shots:
            return {
                "status": "failed",
                "master_path": "",
                "message": f"strict_no_fallback：{len(failed_shots)} 个生成段失败，拒绝合�?,
                "timeline": [],
                "failed_shots": [s.get("shot_id") for s in failed_shots],
            }

    # 收集可拼接的段路�?
    segment_paths = []
    timeline = []
    for spec in segment_specs:
        seg_path = spec.get("segment_path", "")
        if not seg_path or not os.path.isfile(seg_path):
            if spec.get("processing") == "reuse_original":
                return {
                    "status": "failed", "master_path": "",
                    "message": f"镜头{spec.get('shot_id')} 复用原片段不存在：{seg_path}",
                    "timeline": [],
                }
            # generate_replace failed in non-strict �?skip (but shouldn't happen in strict)
            continue
        segment_paths.append(seg_path)
        timeline.append({
            "shot_id": spec.get("shot_id"),
            "start_time": spec.get("start_time"),
            "end_time": spec.get("end_time"),
            "duration": spec.get("duration"),
            "processing": spec.get("processing"),
            "status": spec.get("status"),
            "segment_path": seg_path,
        })

    if not segment_paths:
        return {
            "status": "failed", "master_path": "",
            "message": "没有可拼接的�?, "timeline": [],
        }

    # 拼接
    try:
        _concat_segments(segment_paths, output_path)
    except Exception as error:
        return {
            "status": "failed", "master_path": "",
            "message": f"FFmpeg 拼接失败：{error}", "timeline": [],
        }

    # 原片有音频时，提�?混流音轨覆盖合成产物；任一步失败即 failed（禁�?except pass�?
    source_has_audio = False
    if source_audio_path and os.path.isfile(source_audio_path):
        try:
            source_media = probe_media(source_audio_path)
        except Exception as error:
            return {
                "status": "failed", "master_path": "",
                "message": f"原片音轨探测失败：{error}", "timeline": timeline,
            }
        source_has_audio = bool(source_media.get("has_audio"))
        if source_has_audio:
            total_duration = sum(float(s.get("duration") or 0.0) for s in segment_specs)
            audio_temp = output_path.with_suffix(".audio_tmp.mp4")
            cmd = [
                _binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(output_path),
                "-ss", "0", "-t", f"{total_duration:.3f}", "-i", str(source_audio_path),
                "-map", "0:v", "-map", "1:a",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                "-shortest", "-movflags", "+faststart",
                str(audio_temp),
            ]
            try:
                _run(cmd, timeout=120)
            except Exception as error:
                try:
                    audio_temp.unlink(missing_ok=True)
                except OSError:
                    pass
                return {
                    "status": "failed", "master_path": "",
                    "message": f"原片音轨混流失败：{error}", "timeline": timeline,
                }
            if not audio_temp.is_file():
                return {
                    "status": "failed", "master_path": "",
                    "message": "原片音轨混流未产出文�?, "timeline": timeline,
                }
            try:
                os.replace(audio_temp, output_path)
            except OSError as error:
                return {
                    "status": "failed", "master_path": "",
                    "message": f"原片音轨覆盖失败：{error}", "timeline": timeline,
                }

    # 校验 master：可解码、有视频、（原片有音频时）有音频、参数有效、时长在容差�?
    try:
        master_media = probe_media(output_path)
    except Exception as error:
        return {
            "status": "failed", "master_path": "",
            "message": f"合成产物不可解码：{error}", "timeline": timeline,
        }
    if not master_media.get("has_video"):
        return {
            "status": "failed", "master_path": "",
            "message": "合成产物无视频轨�?, "timeline": timeline,
        }
    if source_has_audio and not master_media.get("has_audio"):
        return {
            "status": "failed", "master_path": "",
            "message": "合成产物缺少音轨（原片含音频�?, "timeline": timeline,
        }
    if not (master_media.get("width") and master_media.get("height")
            and master_media.get("fps")):
        return {
            "status": "failed", "master_path": "",
            "message": "合成产物视频参数无效（width/height/fps�?, "timeline": timeline,
        }
    total_duration = sum(float(s.get("duration") or 0.0) for s in segment_specs)
    if total_duration > 0 and abs(master_media["duration"] - total_duration) > duration_tolerance:
        return {
            "status": "failed", "master_path": "",
            "message": (
                f"合成时长异常：期�?{total_duration:.2f}s�?
                f"实际 {master_media['duration']:.2f}s，容�?{duration_tolerance}s"
            ),
            "timeline": timeline,
        }

    return {
        "status": "ok",
        "master_path": str(output_path),
        "message": "合成完成",
        "timeline": timeline,
        "audio_policy": "keep_original",
        "master_media": master_media,
    }
