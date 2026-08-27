"""
剪辑工作台 EDL（Edit Decision List）模块。

提供：
1. EDL 数据结构（结构化 JSON，等价于 EDL）
2. EDL 校验：时间段、重叠/间隙（渲染级拒绝）、时长、裁切、音频偏移、字幕绝对时间
3. FFmpeg 命令构造与渲染：精确裁切（入点/出点）、竖屏缩放、拼接、末帧定格、
   字幕叠加、原音频裁切/偏移/复用、最终合成。

安全约束：
- 所有 FFmpeg 调用使用参数数组（subprocess.run(command, ...)），禁止 shell=True；
- 输入路径必须由调用方（server.py）传入已 resolve 的受控路径，本模块不信任前端字符串；
- stderr 摘要截断，不含密钥；
- 默认输出 9:16、720x1280、H.264；音频在最终阶段统一添加。

渲染流水线（P0 修复后）：
1. 每个镜头标准化为 video-only 段（-an，无音频轨），确保 concat 稳定；
2. 拼接所有 video-only 段；
3. 字幕叠加（使用 escaped 路径，兼容 Windows 中文/空格）；
4. 音频合成：
   - policy=mute → 最终输出无音频轨（-an）；
   - policy=reuse_original → 从原音频受控路径提取，支持正负偏移，裁切到总时长；
     原音频 token 未解析/文件缺失 → 明确失败。
5. 最终校验：时长、视频轨道、音频轨道（按 policy）。
"""

import json
import os
import re
import subprocess
import shutil
from pathlib import Path

# ============================================================
# 常量
# ============================================================
DEFAULT_WIDTH = 720
DEFAULT_HEIGHT = 1280
DEFAULT_VIDEO_CODEC = "libx264"
DEFAULT_AUDIO_CODEC = "aac"
DEFAULT_AUDIO_BITRATE = "128k"
DEFAULT_AUDIO_SAMPLE_RATE = 48000
DEFAULT_CRF = 21
DEFAULT_PRESET = "veryfast"
DEFAULT_FPS = 30
DEFAULT_FREEZE_DURATION = 0.20  # 默认末帧定格时长（秒）
FFMPEG_TIMEOUT = 600  # 10 分钟
PROBE_TIMEOUT = 60

_EPSILON = 0.005  # 5ms 容差，用于浮点时间比较


# ============================================================
# 辅助函数
# ============================================================
def _as_float(value, default=0.0):
    try:
        f = float(value)
        return f if f == f else default  # NaN check
    except (TypeError, ValueError):
        return default


def _round2(value):
    return round(_as_float(value), 2)


def _binary(name):
    env_name = f"{name.upper()}_PATH"
    binary = os.environ.get(env_name) or shutil.which(name)
    if not binary:
        raise RuntimeError(f"未找到 {name}，请先安装 FFmpeg 并加入 PATH")
    return binary


def _run_ffmpeg(command, timeout=FFMPEG_TIMEOUT):
    """以参数数组调用 FFmpeg，禁止 shell=True。捕获 stderr 摘要。"""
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
        detail = (result.stderr or result.stdout or "FFmpeg 执行失败")[-1200:]
        raise RuntimeError(detail.strip())
    return result


def _probe(path):
    """用 ffprobe 探测媒体信息。"""
    result = _run_ffmpeg(
        [
            _binary("ffprobe"),
            "-v", "error",
            "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate",
            "-of", "json",
            str(path),
        ],
        timeout=PROBE_TIMEOUT,
    )
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    return {
        "duration": round(float(data.get("format", {}).get("duration") or 0), 3),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "has_video": bool(video),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def _escape_filter_path(path):
    """转义 FFmpeg filter 路径中的特殊字符，兼容 Windows 反斜杠和空格。
    subtitles 滤镜需要把 \\ 替换为 / 并转义 : 和 ' 。"""
    p = str(path)
    # Windows 路径统一为正斜杠
    p = p.replace("\\", "/")
    # 转义冒号（Windows 盘符 D: → D\:）
    p = p.replace(":", "\\:")
    # 转义单引号
    p = p.replace("'", "'\\''")
    return p


# ============================================================
# EDL 数据结构与校验
# ============================================================

def default_edl():
    """返回一个空白 EDL 结构。"""
    return {
        "version": 1,
        "timeline_in_fps": DEFAULT_FPS,
        "resolution": {"width": DEFAULT_WIDTH, "height": DEFAULT_HEIGHT},
        "audio": {
            "source_token": "",         # 原音频受控资产 token（/asset:<hex>），由 server 解析
            "source_path": "",           # server 内部 resolve 后的真实路径（不回传前端）
            "offset": 0.0,              # 原音频整体偏移（秒），可正可负
            "policy": "reuse_original",  # reuse_original | mute
        },
        "shots": [],   # 见 _validate_shot
        "subtitles": [],  # 见 _validate_subtitle
    }


def default_shot(shot_id=1):
    """返回一个空白镜头。"""
    return {
        "shot_id": shot_id,
        "label": "",
        "source": {
            "kind": "original",        # original | generated | image
            "asset_token": "",         # 受控资产 token（/asset:<hex>）
            "source_path": "",          # server 内部 resolve 后路径
        },
        "timeline": {
            "start": 0.0,              # 在整片中的绝对开始时间（秒）
            "end": 0.0,                # 在整片中的绝对结束时间（秒）
        },
        "source_offset": 0.0,          # 源视频中的偏移量（秒），从源视频的该时间点开始取
        "trim": {
            "in_point": 0.0,            # 源素材入点（秒）
            "out_point": 0.0,           # 源素材出点（秒），0 表示取到源结尾
        },
        "duration": 0.0,               # 该镜头在时间线上的时长（秒）
        "mute": False,                  # 是否静音该镜头（生成镜头默认静音）
        "last_frame_freeze": False,    # 末帧安全定格/补帧
        "freeze_duration": 0.20,       # 末帧定格时长（秒），启用时默认 0.20
        "status": "ok",                 # ok | failed | pending
    }


def default_subtitle():
    return {
        "id": "",
        "start": 0.0,   # 绝对开始时间（秒），精确到 0.01
        "end": 0.0,     # 绝对结束时间（秒），精确到 0.01
        "text": "",
    }


def validate_edl(edl):
    """校验整个 EDL。

    返回 {"ok": bool, "errors": [str], "warnings": [str], "total_duration": float}

    P0 修复：gap/overlap 现在是 errors（渲染级拒绝），不是 warnings。
    """
    errors = []
    warnings = []
    if not isinstance(edl, dict):
        return {"ok": False, "errors": ["EDL 不是合法的 JSON 对象"], "warnings": [], "total_duration": 0.0}

    shots = edl.get("shots", [])
    subtitles = edl.get("subtitles", [])
    if not isinstance(shots, list):
        errors.append("shots 必须是数组")
        shots = []
    if not isinstance(subtitles, list):
        errors.append("subtitles 必须是数组")
        subtitles = []

    # 校验镜头
    for i, shot in enumerate(shots):
        serrs = _validate_shot(shot, i)
        errors.extend(serrs)

    # 镜头时间排序与连续性检查
    sorted_shots = sorted(
        [s for s in shots if isinstance(s, dict)],
        key=lambda s: _as_float(s.get("timeline", {}).get("start")),
    )
    if sorted_shots:
        # 重叠检测 → error（渲染级拒绝）
        for j in range(len(sorted_shots) - 1):
            cur_end = _as_float(sorted_shots[j].get("timeline", {}).get("end"))
            nxt_start = _as_float(sorted_shots[j + 1].get("timeline", {}).get("start"))
            if nxt_start < cur_end - _EPSILON:
                errors.append(
                    f"镜头时间重叠：镜头{sorted_shots[j].get('shot_id')}结束于 {cur_end:.2f}s，"
                    f"镜头{sorted_shots[j+1].get('shot_id')}开始于 {nxt_start:.2f}s"
                )
            gap = nxt_start - cur_end
            if gap > _EPSILON:
                errors.append(
                    f"镜头间隙：镜头{sorted_shots[j].get('shot_id')}与"
                    f"镜头{sorted_shots[j+1].get('shot_id')}之间有 {gap:.2f}s 间隙（渲染拒绝，请填充间隙或调整时间线）"
                )
        total_duration = _as_float(sorted_shots[-1].get("timeline", {}).get("end"))
        # 首镜头必须从 0 开始
        first_start = _as_float(sorted_shots[0].get("timeline", {}).get("start"))
        if first_start > _EPSILON:
            errors.append(f"首镜头开始时间({first_start:.2f}s)必须为 0")
    else:
        total_duration = 0.0

    # 校验字幕
    for i, sub in enumerate(subtitles):
        serrs = _validate_subtitle(sub, i, total_duration)
        errors.extend(serrs)

    # 字幕时间重叠检测（warning）
    sorted_subs = sorted(
        [s for s in subtitles if isinstance(s, dict)],
        key=lambda s: _as_float(s.get("start")),
    )
    for j in range(len(sorted_subs) - 1):
        cur_end = _as_float(sorted_subs[j].get("end"))
        nxt_start = _as_float(sorted_subs[j + 1].get("start"))
        if nxt_start < cur_end - _EPSILON:
            warnings.append(
                f"字幕时间重叠：'{sorted_subs[j].get('text','')[:20]}'结束于 {cur_end:.2f}s，"
                f"'{sorted_subs[j+1].get('text','')[:20]}'开始于 {nxt_start:.2f}s"
            )

    # 音频偏移校验
    audio = edl.get("audio", {})
    if isinstance(audio, dict):
        offset = _as_float(audio.get("offset"))
        if not abs(offset) < 1000:
            errors.append(f"音频偏移过大：{offset:.2f}s")
        policy = audio.get("policy", "reuse_original")
        if policy not in ("reuse_original", "mute"):
            errors.append(f"未知音频策略：{policy}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "total_duration": round(total_duration, 2),
    }


def _validate_shot(shot, index):
    """校验单个镜头。"""
    errs = []
    if not isinstance(shot, dict):
        return [f"镜头#{index} 不是合法对象"]

    tl = shot.get("timeline", {})
    if not isinstance(tl, dict):
        errs.append(f"镜头#{index} 缺少 timeline 对象")
        return errs

    start = _as_float(tl.get("start"))
    end = _as_float(tl.get("end"))
    if start < 0:
        errs.append(f"镜头#{index} 开始时间不能为负：{start:.2f}s")
    if end < 0:
        errs.append(f"镜头#{index} 结束时间不能为负：{end:.2f}s")
    if end < start - _EPSILON:
        errs.append(f"镜头#{index} 结束时间({end:.2f}s)小于开始时间({start:.2f}s)")

    duration = _as_float(shot.get("duration"))
    expected = end - start
    if duration > 0 and abs(duration - expected) > _EPSILON * 2:
        errs.append(
            f"镜头#{index} duration({duration:.2f}s)与 timeline(end-start={expected:.2f}s)不一致"
        )

    # 裁切校验
    trim = shot.get("trim", {})
    if isinstance(trim, dict):
        in_pt = _as_float(trim.get("in_point"))
        out_pt = _as_float(trim.get("out_point"))
        if in_pt < 0:
            errs.append(f"镜头#{index} 入点不能为负：{in_pt:.2f}s")
        if out_pt > 0 and out_pt < in_pt - _EPSILON:
            errs.append(f"镜头#{index} 出点({out_pt:.2f}s)小于入点({in_pt:.2f}s)")
        # P0 修复：out_point 短于 timeline duration 时必须启用末帧定格补齐
        if out_pt > 0 and end - start > _EPSILON:
            source_avail = out_pt - in_pt
            timeline_dur = end - start
            if source_avail < timeline_dur - _EPSILON:
                if not shot.get("last_frame_freeze"):
                    errs.append(
                        f"镜头#{index} 有效裁切时长({source_avail:.2f}s)短于时间线时长({timeline_dur:.2f}s)，"
                        f"必须启用末帧定格补齐差值（{timeline_dur-source_avail:.2f}s）"
                    )
                else:
                    freeze_dur = _as_float(shot.get("freeze_duration"), DEFAULT_FREEZE_DURATION)
                    needed_freeze = timeline_dur - source_avail
                    if freeze_dur < needed_freeze - _EPSILON:
                        errs.append(
                            f"镜头#{index} 末帧定格时长({freeze_dur:.2f}s)不足以补齐裁切差值"
                            f"（需 {needed_freeze:.2f}s）"
                        )

    source_offset = _as_float(shot.get("source_offset"))
    if source_offset < 0:
        errs.append(f"镜头#{index} source_offset 不能为负：{source_offset:.2f}s")

    # 末帧定格合理性
    freeze_dur = _as_float(shot.get("freeze_duration"), DEFAULT_FREEZE_DURATION)
    if shot.get("last_frame_freeze"):
        if end - start < _EPSILON:
            errs.append(f"镜头#{index} 启用末帧定格但时长为 0")
        if freeze_dur < 0 or freeze_dur > (end - start):
            errs.append(f"镜头#{index} freeze_duration({freeze_dur:.2f}s)无效或大于镜头时长")

    return errs


def _validate_subtitle(sub, index, total_duration):
    """校验单个字幕。"""
    errs = []
    if not isinstance(sub, dict):
        return [f"字幕#{index} 不是合法对象"]

    start = _as_float(sub.get("start"))
    end = _as_float(sub.get("end"))
    text = sub.get("text", "")

    if start < 0:
        errs.append(f"字幕#{index} 开始时间不能为负：{start:.2f}s")
    if end < 0:
        errs.append(f"字幕#{index} 结束时间不能为负：{end:.2f}s")
    if end < start - _EPSILON:
        errs.append(f"字幕#{index} 结束时间({end:.2f}s)小于开始时间({start:.2f}s)")
    if not text or not str(text).strip():
        errs.append(f"字幕#{index} 文本为空")
    # 精度检查：时间精确到 0.01 秒
    if round(start, 2) != start:
        errs.append(f"字幕#{index} 开始时间未精确到 0.01 秒：{start}")
    if round(end, 2) != end:
        errs.append(f"字幕#{index} 结束时间未精确到 0.01 秒：{end}")
    # 超出总时长
    if total_duration > 0 and end > total_duration + _EPSILON:
        errs.append(f"字幕#{index} 结束时间({end:.2f}s)超出整片时长({total_duration:.2f}s)")

    return errs


# ============================================================
# FFmpeg 命令构造与渲染
# ============================================================

def _build_segment_command(source_path, output_path, shot, width, height):
    """构造单镜头标准化命令：裁切（入点/出点）+ 竖屏缩放 + 末帧定格。

    P0 修复：
    - 所有段统一为 video-only（-an），音频在最终阶段统一添加；
    - trim.in_point 和 trim.out_point 真实影响裁切；
    - last_frame_freeze 使用 freeze_duration，裁到 duration-freeze_duration 后克隆末帧；
    - 输出严格匹配 timeline duration。

    返回参数数组（list[str]），不使用 shell。
    """
    command = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]

    # 源偏移 + 入点：-ss 放在 -i 之前（快速 seek）
    source_offset = _as_float(shot.get("source_offset"))
    in_point = _as_float(shot.get("trim", {}).get("in_point"))
    out_point = _as_float(shot.get("trim", {}).get("out_point"))
    start_seek = source_offset + in_point

    duration = _as_float(shot.get("duration"))
    if duration <= 0:
        tl = shot.get("timeline", {})
        duration = _as_float(tl.get("end")) - _as_float(tl.get("start"))

    # 计算实际提取时长
    # 若有 out_point > 0，限制从源中提取的时长
    source_extract_duration = duration
    if out_point > 0:
        source_extract_duration = max(0.1, out_point - in_point)
        # 但不能超过 timeline duration
        source_extract_duration = min(source_extract_duration, duration)

    # 末帧定格：从源片裁到 duration-freeze_duration，再克隆末帧
    freeze_duration = 0.0
    if shot.get("last_frame_freeze"):
        freeze_duration = _as_float(shot.get("freeze_duration"), DEFAULT_FREEZE_DURATION)
        freeze_duration = max(0.0, min(freeze_duration, duration - 0.1))
    video_extract_duration = max(0.1, duration - freeze_duration)

    if start_seek > 0:
        command.extend(["-ss", f"{start_seek:.3f}"])
    # 限制从源中提取的时长为 video_extract_duration 或 source_extract_duration（取较小值）
    extract_t = min(video_extract_duration, source_extract_duration)
    command.extend(["-t", f"{extract_t:.3f}", "-i", str(source_path)])

    # 视频滤镜：缩放裁剪为竖屏 + format=yuv420p
    vf = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},format=yuv420p"

    # 末帧定格：克隆末帧补足到 timeline duration
    if freeze_duration > 0:
        pad_dur = duration - extract_t
        if pad_dur > 0:
            vf += f",tpad=stop_mode=clone:stop_duration={pad_dur:.3f}"

    command.extend(["-vf", vf])

    # 编码：video-only（统一无音频）
    command.extend([
        "-c:v", DEFAULT_VIDEO_CODEC,
        "-preset", DEFAULT_PRESET,
        "-crf", str(DEFAULT_CRF),
        "-r", str(DEFAULT_FPS),
        "-an",  # 所有中间段无音频
        "-t", f"{max(0.1, duration):.3f}",  # 严格匹配 timeline duration
        "-movflags", "+faststart",
        str(output_path),
    ])
    return command


def _build_subtitle_srt(subtitles, total_duration, srt_path):
    """把 EDL 字幕列表写成 SRT 文件。时间精确到毫秒。"""
    lines = []
    for i, sub in enumerate(subtitles, 1):
        start = _as_float(sub.get("start"))
        end = _as_float(sub.get("end"))
        text = str(sub.get("text", "")).strip()
        if not text:
            continue
        lines.append(str(i))
        lines.append(f"{_srt_timecode(start)} --> {_srt_timecode(end)}")
        lines.append(text)
        lines.append("")
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text("\n".join(lines), encoding="utf-8")
    return srt_path


def _srt_timecode(seconds):
    """秒 → SRT 时间码 HH:MM:SS,mmm"""
    total_ms = int(round(seconds * 1000))
    h = total_ms // 3600000
    m = (total_ms % 3600000) // 60000
    s = (total_ms % 60000) // 1000
    ms = total_ms % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _build_concat_list(segment_paths, list_path):
    """写 concat 列表文件。"""
    list_path.parent.mkdir(parents=True, exist_ok=True)
    with list_path.open("w", encoding="utf-8", newline="\n") as f:
        for p in segment_paths:
            escaped = str(Path(p).resolve()).replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")
    return list_path


def _build_audio_command(video_path, audio_source, output_path, total_duration, audio_offset, policy):
    """构造最终音频合成命令。

    P0 修复：
    - policy=mute → 输出无音频轨（-an）；
    - policy=reuse_original → 支持正负偏移：
        正数 = 音频向后延迟（adelay），裁掉原音频开头 offset 秒使其与视频对齐后再延迟；
        负数 = 从原音频开头裁掉 |offset| 秒使其提前；
        0 = 直接裁切到总时长；
      最终时长严格等于 EDL 总时长。
    """
    total_duration = max(0.1, total_duration)

    if policy == "mute":
        # 最终无音频：复制视频并禁用音频
        return [
            _binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(video_path),
            "-c:v", "copy",
            "-an",
            "-t", f"{total_duration:.3f}",
            "-movflags", "+faststart",
            str(output_path),
        ]

    # policy=reuse_original
    cmd = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]

    # 输入0：视频
    cmd.extend(["-i", str(video_path)])

    # 输入1：原音频，应用 offset
    # 负偏移：从原音频开头裁掉 |offset| 秒（-ss before -i）
    # 正偏移：先裁掉0，再用 adelay 延迟
    audio_trim_start = 0.0
    audio_delay_ms = 0
    if audio_offset < 0:
        audio_trim_start = abs(audio_offset)
    elif audio_offset > 0:
        audio_delay_ms = int(round(audio_offset * 1000))

    if audio_trim_start > 0:
        cmd.extend(["-ss", f"{audio_trim_start:.3f}"])
    cmd.extend(["-t", f"{total_duration + abs(audio_offset):.3f}", "-i", str(audio_source)])

    # 构建音频滤镜
    audio_filter = "[1:a]aresample=48000:async=1:first_pts=0"
    if audio_delay_ms > 0:
        audio_filter += f",adelay={audio_delay_ms}|{audio_delay_ms}"
    audio_filter += f",atrim=duration={total_duration:.3f},asetpts=PTS-STARTPTS,apad,atrim=duration={total_duration:.3f}[a]"

    cmd.extend([
        "-filter_complex", audio_filter,
        "-map", "0:v",
        "-map", "[a]",
        "-c:v", "copy",
        "-c:a", DEFAULT_AUDIO_CODEC, "-b:a", DEFAULT_AUDIO_BITRATE,
        "-ar", str(DEFAULT_AUDIO_SAMPLE_RATE), "-ac", "2",
        "-t", f"{total_duration:.3f}",
        "-movflags", "+faststart",
        str(output_path),
    ])
    return cmd


def render_edl(edl, output_path, work_dir, resolve_fn=None):
    """从 EDL 渲染最终视频。

    参数：
    - edl: EDL dict（shots 已由调用方 resolve 好 source_path）
    - output_path: 最终输出路径（Path 或 str）
    - work_dir: 临时段文件目录
    - resolve_fn: 可选回调 (asset_token) -> Path，用于把 token 解析为受控路径。
                  若 shots 已含 source_path 则不需要。

    返回：
    - {"status": "ok"|"failed", "master_path": str, "message": str, "timeline": list, "media": dict}

    安全：所有路径必须由调用方传入已校验的受控路径；本模块不信任前端字符串。
    """
    output_path = Path(output_path)
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    # 先校验 EDL（gap/overlap 现在是 error）
    v = validate_edl(edl)
    if not v["ok"]:
        return {
            "status": "failed",
            "master_path": "",
            "message": "EDL 校验失败：" + "; ".join(v["errors"]),
            "timeline": [],
            "media": None,
        }

    shots = edl.get("shots", [])
    if not shots:
        return {
            "status": "failed",
            "master_path": "",
            "message": "EDL 无镜头",
            "timeline": [],
            "media": None,
        }

    resolution = edl.get("resolution", {})
    width = int(resolution.get("width", DEFAULT_WIDTH))
    height = int(resolution.get("height", DEFAULT_HEIGHT))

    audio = edl.get("audio", {})
    audio_policy = audio.get("policy", "reuse_original")
    audio_source = audio.get("source_path", "")
    audio_offset = _as_float(audio.get("offset"))

    # 音频策略前置校验
    if audio_policy == "reuse_original":
        if not audio_source or not Path(audio_source).is_file():
            return {
                "status": "failed",
                "master_path": "",
                "message": "音频策略为复用原音频但原音频不可访问（token 未解析或文件缺失）",
                "timeline": [],
                "media": None,
            }

    # 1. 为每个镜头生成标准化段（全部 video-only）
    sorted_shots = sorted(shots, key=lambda s: _as_float(s.get("timeline", {}).get("start")))
    segment_paths = []
    timeline = []

    for shot in sorted_shots:
        shot_id = shot.get("shot_id", "?")
        source = shot.get("source", {})
        source_path = source.get("source_path", "")
        if not source_path and resolve_fn and source.get("asset_token"):
            try:
                source_path = str(resolve_fn(source["asset_token"]))
            except Exception:
                source_path = ""

        if not source_path or not Path(source_path).is_file():
            return {
                "status": "failed",
                "master_path": "",
                "message": f"镜头{shot_id} 源素材不可访问",
                "timeline": [],
                "media": None,
            }

        seg_path = work_dir / f"segment_{shot_id}.mp4"
        cmd = _build_segment_command(source_path, seg_path, shot, width, height)
        try:
            _run_ffmpeg(cmd)
        except Exception as e:
            return {
                "status": "failed",
                "master_path": "",
                "message": f"镜头{shot_id} 标准化失败：{e}",
                "timeline": [],
                "media": None,
            }

        # 校验段时长
        try:
            seg_media = _probe(seg_path)
        except Exception:
            seg_media = {}
        seg_dur = seg_media.get("duration", 0)
        expected_dur = _as_float(shot.get("duration"))
        if expected_dur <= 0:
            tl = shot.get("timeline", {})
            expected_dur = _as_float(tl.get("end")) - _as_float(tl.get("start"))
        if seg_dur > 0 and abs(seg_dur - expected_dur) > 0.5:
            return {
                "status": "failed",
                "master_path": "",
                "message": f"镜头{shot_id} 段时长异常：期望 {expected_dur:.2f}s，实际 {seg_dur:.2f}s",
                "timeline": [],
                "media": None,
            }

        segment_paths.append(str(seg_path))
        timeline.append({
            "shot_id": shot_id,
            "start": _as_float(shot.get("timeline", {}).get("start")),
            "end": _as_float(shot.get("timeline", {}).get("end")),
            "duration": _as_float(shot.get("duration")),
            "segment_path": str(seg_path),
        })

    # 2. 拼接（video-only 段，concat copy 稳定）
    concat_path = work_dir / "concat.txt"
    _build_concat_list(segment_paths, concat_path)
    concat_output = work_dir / "concat.mp4"
    try:
        _run_ffmpeg([
            _binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_path),
            "-c", "copy", "-movflags", "+faststart",
            str(concat_output),
        ])
    except Exception as e:
        return {
            "status": "failed", "master_path": "",
            "message": f"FFmpeg 拼接失败：{e}", "timeline": timeline, "media": None,
        }

    current_output = concat_output

    # 3. 字幕叠加（使用转义路径，兼容 Windows 中文/空格）
    subtitles = edl.get("subtitles", [])
    if subtitles:
        srt_path = work_dir / "subtitles.srt"
        _build_subtitle_srt(subtitles, v["total_duration"], srt_path)
        subtitled_output = work_dir / "subtitled.mp4"
        escaped_srt = _escape_filter_path(srt_path)
        try:
            _run_ffmpeg([
                _binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(current_output),
                "-vf", f"subtitles='{escaped_srt}'",
                "-c:v", DEFAULT_VIDEO_CODEC, "-preset", DEFAULT_PRESET, "-crf", str(DEFAULT_CRF),
                "-an",  # 字幕阶段仍 video-only
                "-movflags", "+faststart",
                str(subtitled_output),
            ])
            current_output = subtitled_output
        except Exception as e:
            return {
                "status": "failed", "master_path": "",
                "message": f"字幕叠加失败：{e}", "timeline": timeline, "media": None,
            }

    # 4. 音频合成（最终阶段统一添加）
    total_dur = v["total_duration"]
    if audio_policy == "mute":
        # 最终无音频
        final_output = work_dir / "final_mute.mp4"
        cmd = _build_audio_command(current_output, "", final_output, total_dur, 0, "mute")
        try:
            _run_ffmpeg(cmd)
            current_output = final_output
        except Exception as e:
            return {
                "status": "failed", "master_path": "",
                "message": f"静音输出失败：{e}", "timeline": timeline, "media": None,
            }
    elif audio_policy == "reuse_original":
        if not audio_source or not Path(audio_source).is_file():
            return {
                "status": "failed", "master_path": "",
                "message": "音频策略为复用原音频但原音频不可访问",
                "timeline": timeline, "media": None,
            }
        final_output = work_dir / "final_audio.mp4"
        cmd = _build_audio_command(current_output, audio_source, final_output, total_dur, audio_offset, "reuse_original")
        try:
            _run_ffmpeg(cmd)
            current_output = final_output
        except Exception as e:
            return {
                "status": "failed", "master_path": "",
                "message": f"原音频合成失败：{e}", "timeline": timeline, "media": None,
            }

    # 5. 复制到最终输出
    try:
        shutil.copyfile(str(current_output), str(output_path))
    except Exception as e:
        return {
            "status": "failed", "master_path": "",
            "message": f"输出复制失败：{e}", "timeline": timeline, "media": None,
        }

    # 6. 校验产物
    try:
        media = _probe(output_path)
    except Exception as e:
        return {
            "status": "failed", "master_path": "",
            "message": f"合成产物不可解码：{e}", "timeline": timeline, "media": None,
        }

    if not media.get("has_video"):
        return {
            "status": "failed", "master_path": "",
            "message": "合成产物无视频轨道", "timeline": timeline, "media": media,
        }

    # 音频校验：policy=mute 必须无音频；reuse_original 必须有音频
    if audio_policy == "mute" and media.get("has_audio"):
        return {
            "status": "failed", "master_path": "",
            "message": "音频策略为 mute 但产物含音频轨", "timeline": timeline, "media": media,
        }
    if audio_policy == "reuse_original" and not media.get("has_audio"):
        return {
            "status": "failed", "master_path": "",
            "message": "音频策略为复用原音频但产物无音频轨", "timeline": timeline, "media": media,
        }

    # 时长校验
    expected_dur = v["total_duration"]
    if expected_dur > 0 and abs(media["duration"] - expected_dur) > 1.0:
        return {
            "status": "failed", "master_path": "",
            "message": f"合成时长异常：期望 {expected_dur:.2f}s，实际 {media['duration']:.2f}s",
            "timeline": timeline, "media": media,
        }

    return {
        "status": "ok",
        "master_path": str(output_path),
        "message": "渲染完成",
        "timeline": timeline,
        "media": media,
    }


# ============================================================
# EDL 工具函数（前端可用）
# ============================================================
def shot_timeline_range(shot):
    """返回镜头在整片中的绝对时间段 (start, end)。"""
    tl = shot.get("timeline", {})
    return _as_float(tl.get("start")), _as_float(tl.get("end"))


def subtitle_absolute_range(sub):
    """返回字幕在整片中的绝对时间段 (start, end)，精确到 0.01 秒。"""
    return round(_as_float(sub.get("start")), 2), round(_as_float(sub.get("end")), 2)


def total_duration(edl):
    """计算 EDL 总时长（最后一个镜头的 end）。"""
    shots = edl.get("shots", [])
    if not shots:
        return 0.0
    end = max(_as_float(s.get("timeline", {}).get("end")) for s in shots if isinstance(s, dict))
    return round(end, 2)
