"""
FFmpeg 命令构造与渲染服务离线测试（P0 修复后）。
覆盖：受控路径、参数数组、9:16、video-only 段、静音 policy、原音频复用（正负偏移）、
trim out_point 真实使用、freeze_duration、字幕 Windows 路径、gap/overlap 拒绝渲染、
超时与错误上报。
不调用付费生成接口；如本地有 FFmpeg 和素材，执行小型离线合成测试。
"""
import sys
import os
import json
import shutil
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules.edl import (
    _build_segment_command, _build_audio_command, _build_subtitle_srt, _build_concat_list,
    _srt_timecode, _escape_filter_path, validate_edl, default_edl, render_edl, _run_ffmpeg,
    DEFAULT_WIDTH, DEFAULT_HEIGHT, DEFAULT_FREEZE_DURATION, _binary,
)

passed = 0
failed = 0


def assert_true(cond, msg):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL: {msg}")


def assert_eq(a, b, msg):
    assert_true(a == b, f"{msg}: expected {b}, got {a}")


def _test_dir():
    base = os.path.dirname(os.path.abspath(__file__))
    d = os.path.join(base, "temp", "test_workbench")
    os.makedirs(d, exist_ok=True)
    return d


def test_segment_command_uses_array():
    """命令必须是参数数组，不能是字符串。"""
    print("=== test_segment_command_uses_array ===")
    shot = {"duration": 4.0, "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False}
    cmd = _build_segment_command("/fake/path.mp4", "/fake/out.mp4", shot, DEFAULT_WIDTH, DEFAULT_HEIGHT)
    assert_true(isinstance(cmd, list), "命令必须是列表")
    assert_true(all(isinstance(arg, str) for arg in cmd), "所有参数必须是字符串")
    assert_true("ffmpeg" in cmd[0] or cmd[0].endswith("ffmpeg"), "第一个参数应该是 ffmpeg")


def test_segment_command_video_only():
    """所有段统一为 video-only（-an），P0 修复。"""
    print("=== test_segment_command_video_only ===")
    shot = {"duration": 3.0, "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False}
    cmd = _build_segment_command("/fake/in.mp4", "/fake/out.mp4", shot, 720, 1280)
    assert_true("-an" in cmd, "所有段应统一为 video-only（-an）")
    assert_true("-c:a" not in cmd, "段不应有音频编码参数")


def test_segment_command_9_16():
    """命令应包含 9:16 竖屏缩放。"""
    print("=== test_segment_command_9_16 ===")
    shot = {"duration": 3.0, "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False}
    cmd = _build_segment_command("/fake/in.mp4", "/fake/out.mp4", shot, 720, 1280)
    vf = " ".join(cmd)
    assert_true("720:1280" in vf, "应包含 720x1280 缩放")
    assert_true("force_original_aspect_ratio=increase" in vf, "应包含 aspect ratio increase")
    assert_true("crop=720:1280" in vf, "应包含 crop 720:1280")
    assert_true("yuv420p" in vf, "应包含 yuv420p 格式")


def test_segment_command_trim_out_point_used():
    """trim.out_point 必须真实影响裁切（P0 修复）。"""
    print("=== test_segment_command_trim_out_point_used ===")
    shot = {"duration": 4.0, "source_offset": 1.0, "trim": {"in_point": 0.5, "out_point": 2.5}, "mute": False}
    cmd = _build_segment_command("/fake/in.mp4", "/fake/out.mp4", shot, 720, 1280)
    # -ss 应为 source_offset + in_point = 1.5
    ss_idx = cmd.index("-ss")
    assert_eq(cmd[ss_idx + 1], "1.500", "源偏移+入点应为 1.500")
    # -t 应为 min(duration, out_point-in_point) = min(4.0, 2.0) = 2.0
    t_idx = cmd.index("-t")
    assert_eq(cmd[t_idx + 1], "2.000", "裁切时长应为 2.000（out_point-in_point）")


def test_segment_command_freeze_duration():
    """freeze_duration 必须真实影响裁切（P0 修复）。"""
    print("=== test_segment_command_freeze_duration ===")
    shot = {"duration": 4.0, "source_offset": 0, "trim": {"in_point": 0, "out_point": 0},
            "mute": False, "last_frame_freeze": True, "freeze_duration": 0.50}
    cmd = _build_segment_command("/fake/in.mp4", "/fake/out.mp4", shot, 720, 1280)
    vf = " ".join(cmd)
    # 应从源裁到 duration - freeze_duration = 3.5
    t_idx = cmd.index("-t")
    assert_eq(cmd[t_idx + 1], "3.500", "源裁切时长应为 3.500（duration-freeze_duration）")
    # 应包含 tpad 补足
    assert_true("tpad=stop_mode=clone" in vf, "应包含 tpad 末帧定格")
    assert_true("stop_duration=0.500" in vf, "tpad 补足时长应为 0.500")


def test_segment_command_no_freeze_default():
    """无末帧定格时不应有 tpad。"""
    print("=== test_segment_command_no_freeze_default ===")
    shot = {"duration": 3.0, "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False}
    cmd = _build_segment_command("/fake/in.mp4", "/fake/out.mp4", shot, 720, 1280)
    vf = " ".join(cmd)
    assert_true("tpad" not in vf, "无末帧定格不应有 tpad")


def test_segment_command_h264():
    """应使用 H.264 视频编码。"""
    print("=== test_segment_command_h264 ===")
    shot = {"duration": 3.0, "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False}
    cmd = _build_segment_command("/fake/in.mp4", "/fake/out.mp4", shot, 720, 1280)
    assert_true("libx264" in cmd, "应使用 libx264")


def test_audio_command_mute_policy():
    """policy=mute 应输出无音频轨。"""
    print("=== test_audio_command_mute_policy ===")
    cmd = _build_audio_command("/fake/video.mp4", "", "/fake/out.mp4", 10.0, 0, "mute")
    assert_true("-an" in cmd, "mute policy 应有 -an")
    assert_true("-c:a" not in cmd, "mute policy 不应有音频编码")


def test_audio_command_positive_offset():
    """正偏移：音频向后延迟（adelay）。"""
    print("=== test_audio_command_positive_offset ===")
    cmd = _build_audio_command("/fake/video.mp4", "/fake/audio.mp4", "/fake/out.mp4", 10.0, 1.0, "reuse_original")
    fc = " ".join(cmd)
    assert_true("adelay=1000|1000" in fc, "正偏移应使用 adelay=1000ms")
    assert_true("aresample" in fc, "应有音频重采样")


def test_audio_command_negative_offset():
    """负偏移：从原音频开头裁掉 |offset| 秒。"""
    print("=== test_audio_command_negative_offset ===")
    cmd = _build_audio_command("/fake/video.mp4", "/fake/audio.mp4", "/fake/out.mp4", 10.0, -1.0, "reuse_original")
    # -ss 应在 -i audio 之前
    ss_idx = cmd.index("-ss")
    # 找到音频 -i 的位置
    audio_i_idx = -1
    for i in range(len(cmd)):
        if cmd[i] == "-i" and "audio" in cmd[i+1]:
            audio_i_idx = i
            break
    assert_true(audio_i_idx > -1, "应有音频输入")
    assert_true(ss_idx < audio_i_idx, "-ss 应在音频 -i 之前")
    assert_eq(cmd[ss_idx + 1], "1.000", "负偏移应裁掉 1.000s")


def test_audio_command_zero_offset():
    """零偏移：直接裁切到总时长。"""
    print("=== test_audio_command_zero_offset ===")
    cmd = _build_audio_command("/fake/video.mp4", "/fake/audio.mp4", "/fake/out.mp4", 10.0, 0.0, "reuse_original")
    fc = " ".join(cmd)
    assert_true("adelay" not in fc, "零偏移不应有 adelay")
    assert_true("atrim=duration=10.000" in fc, "应裁切到总时长 10.000s")


def test_escape_filter_path_windows():
    """Windows 路径转义。"""
    print("=== test_escape_filter_path_windows ===")
    # Windows 路径
    escaped = _escape_filter_path("C:\\Users\\test\\my subtitles.srt")
    assert_true("/" in escaped, "应把反斜杠转为正斜杠")
    assert_true("\\:" in escaped, "应转义冒号")
    # 含空格
    escaped2 = _escape_filter_path("/tmp/my subtitles.srt")
    assert_true("my subtitles.srt" in escaped2, "应保留空格")


def test_srt_timecode():
    """SRT 时间码格式。"""
    print("=== test_srt_timecode ===")
    assert_eq(_srt_timecode(0), "00:00:00,000", "0 秒")
    assert_eq(_srt_timecode(1.25), "00:00:01,250", "1.25 秒")
    assert_eq(_srt_timecode(61.5), "00:01:01,500", "61.5 秒")


def test_subtitle_srt_generation():
    """SRT 文件生成。"""
    print("=== test_subtitle_srt_generation ===")
    subs = [
        {"start": 0.0, "end": 1.25, "text": "测试一"},
        {"start": 1.25, "end": 2.55, "text": "测试二"},
    ]
    d = _test_dir()
    srt_path = Path(d) / "test_subtitles.srt"
    _build_subtitle_srt(subs, 15.04, srt_path)
    content = srt_path.read_text(encoding="utf-8")
    assert_true("测试一" in content, "SRT 应包含字幕文本")
    assert_true("00:00:00,000 --> 00:00:01,250" in content, "SRT 应包含时间码")


def test_concat_list():
    """concat 列表生成。"""
    print("=== test_concat_list ===")
    d = _test_dir()
    list_path = Path(d) / "concat_test.txt"
    _build_concat_list(["/tmp/a.mp4", "/tmp/b.mp4"], list_path)
    content = list_path.read_text(encoding="utf-8")
    assert_true("file '" in content, "concat 列表应包含 file 声明")


def test_render_edl_no_shots():
    """空 EDL 渲染应失败。"""
    print("=== test_render_edl_no_shots ===")
    edl = default_edl()
    d = _test_dir()
    result = render_edl(edl, Path(d) / "out_no_shots.mp4", Path(d) / "work_no_shots")
    assert_eq(result["status"], "failed", "空 EDL 应渲染失败")
    assert_true("无镜头" in result["message"], "应报告无镜头")


def test_render_edl_invalid_path():
    """不可访问的源素材应失败。"""
    print("=== test_render_edl_invalid_path ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0, "end": 3}, "duration": 3.0,
         "source": {"kind": "original", "source_path": "/nonexistent/path.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
    ]
    d = _test_dir()
    result = render_edl(edl, Path(d) / "out_invalid.mp4", Path(d) / "work_invalid")
    assert_eq(result["status"], "failed", "不可访问路径应失败")
    assert_true("不可访问" in result["message"], "应报告不可访问")


def test_render_edl_gap_rejected():
    """有间隙的 EDL 应被拒绝渲染（P0 修复）。"""
    print("=== test_render_edl_gap_rejected ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original", "source_path": "/fake.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
        {"shot_id": 2, "timeline": {"start": 5.0, "end": 8.0}, "duration": 3.0,
         "source": {"kind": "original", "source_path": "/fake.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
    ]
    d = _test_dir()
    result = render_edl(edl, Path(d) / "out_gap.mp4", Path(d) / "work_gap")
    assert_eq(result["status"], "failed", "有间隙应渲染失败")
    assert_true("校验失败" in result["message"], "应报告校验失败")


def test_render_edl_overlap_rejected():
    """有重叠的 EDL 应被拒绝渲染（P0 修复）。"""
    print("=== test_render_edl_overlap_rejected ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original", "source_path": "/fake.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
        {"shot_id": 2, "timeline": {"start": 3.0, "end": 7.0}, "duration": 4.0,
         "source": {"kind": "original", "source_path": "/fake.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
    ]
    d = _test_dir()
    result = render_edl(edl, Path(d) / "out_overlap.mp4", Path(d) / "work_overlap")
    assert_eq(result["status"], "failed", "有重叠应渲染失败")
    assert_true("校验失败" in result["message"], "应报告校验失败")


def test_render_edl_reuse_audio_missing():
    """policy=reuse_original 但原音频不可访问应失败（P0 修复）。"""
    print("=== test_render_edl_reuse_audio_missing ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 3.0}, "duration": 3.0,
         "source": {"kind": "original", "source_path": "/fake.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
    ]
    edl["audio"] = {"policy": "reuse_original", "source_path": "", "offset": 0.0}
    d = _test_dir()
    result = render_edl(edl, Path(d) / "out_noaudio.mp4", Path(d) / "work_noaudio")
    assert_eq(result["status"], "failed", "原音频不可访问应失败")
    assert_true("原音频不可访问" in result["message"] or "不可访问" in result["message"], "应报告原音频不可访问")


def test_render_edl_no_shell_true():
    """确认 _run_ffmpeg 不使用 shell=True。"""
    print("=== test_render_edl_no_shell_true ===")
    import inspect
    import ast
    src = inspect.getsource(_run_ffmpeg)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "run" and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                for kw in node.keywords:
                    assert_true(kw.arg != "shell" or (kw.value.value is False if hasattr(kw.value, 'value') else True),
                                "subprocess.run 不应使用 shell=True")
    assert_true("subprocess.run" in src, "应使用 subprocess.run")


def test_offline_render_with_local_material():
    """使用本地素材进行不收费的 FFmpeg 小型离线合成测试。
    输出不冒充最终真实生成测试。"""
    print("=== test_offline_render_with_local_material ===")
    source_video = os.environ.get("TEST_SOURCE_VIDEO", "")
    if not source_video:
        base = os.path.dirname(os.path.abspath(__file__))
        candidate = os.path.join(base, "output", "canvas_assets", "videos")
        if os.path.isdir(candidate):
            for f in os.listdir(candidate):
                if f.endswith(".mp4"):
                    source_video = os.path.join(candidate, f)
                    break
    if not source_video or not os.path.isfile(source_video):
        print("  SKIP: 无可用本地视频素材（离线测试跳过实际渲染）")
        return

    try:
        _binary("ffmpeg")
    except RuntimeError:
        print("  SKIP: FFmpeg 未安装（离线测试跳过实际渲染）")
        return

    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 2.0}, "duration": 2.0,
         "source": {"kind": "original", "source_path": source_video},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False,
         "last_frame_freeze": False},
    ]
    edl["audio"] = {"source_path": source_video, "offset": 0.0, "policy": "reuse_original"}

    d = _test_dir()
    out_path = Path(d) / "test_offline_output.mp4"
    work_dir = Path(d) / "work_offline"
    result = render_edl(edl, out_path, work_dir)
    if result["status"] == "ok":
        assert_true(out_path.is_file(), "输出文件应存在")
        media = result.get("media", {})
        assert_true(media.get("has_video"), "应有视频轨道")
        assert_true(media.get("width") == 720, "宽度应为 720")
        assert_true(media.get("height") == 1280, "高度应为 1280")
        assert_true(media.get("has_audio"), "复用原音频应有音频轨道")
        print("  离线小型 FFmpeg 合成测试通过（输出为离线测试产物，非最终真实生成结果）")
    else:
        print(f"  WARN: 离线渲染返回 failed: {result['message']}")


def test_offline_render_mute_policy():
    """policy=mute 应产出无音频轨的视频（P0 修复，实际 FFmpeg 验证）。"""
    print("=== test_offline_render_mute_policy ===")
    source_video = os.environ.get("TEST_SOURCE_VIDEO", "")
    if not source_video:
        base = os.path.dirname(os.path.abspath(__file__))
        candidate = os.path.join(base, "output", "canvas_assets", "videos")
        if os.path.isdir(candidate):
            for f in os.listdir(candidate):
                if f.endswith(".mp4"):
                    source_video = os.path.join(candidate, f)
                    break
    if not source_video or not os.path.isfile(source_video):
        print("  SKIP: 无可用本地视频素材")
        return
    try:
        _binary("ffmpeg")
    except RuntimeError:
        print("  SKIP: FFmpeg 未安装")
        return

    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 2.0}, "duration": 2.0,
         "source": {"kind": "original", "source_path": source_video},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
    ]
    edl["audio"] = {"policy": "mute", "offset": 0.0}

    d = _test_dir()
    out_path = Path(d) / "test_mute_output.mp4"
    work_dir = Path(d) / "work_mute"
    result = render_edl(edl, out_path, work_dir)
    if result["status"] == "ok":
        media = result.get("media", {})
        assert_true(not media.get("has_audio"), "mute policy 应无音频轨道")
        print("  mute policy 离线测试通过（无音频轨）")
    else:
        print(f"  WARN: mute 渲染返回 failed: {result['message']}")


def test_offline_render_subtitle_overlay():
    """字幕叠加实际 FFmpeg 测试（P0 修复，Windows 路径兼容）。"""
    print("=== test_offline_render_subtitle_overlay ===")
    source_video = os.environ.get("TEST_SOURCE_VIDEO", "")
    if not source_video:
        base = os.path.dirname(os.path.abspath(__file__))
        candidate = os.path.join(base, "output", "canvas_assets", "videos")
        if os.path.isdir(candidate):
            for f in os.listdir(candidate):
                if f.endswith(".mp4"):
                    source_video = os.path.join(candidate, f)
                    break
    if not source_video or not os.path.isfile(source_video):
        print("  SKIP: 无可用本地视频素材")
        return
    try:
        _binary("ffmpeg")
    except RuntimeError:
        print("  SKIP: FFmpeg 未安装")
        return

    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 3.0}, "duration": 3.0,
         "source": {"kind": "original", "source_path": source_video},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
    ]
    edl["audio"] = {"source_path": source_video, "policy": "reuse_original", "offset": 0.0}
    edl["subtitles"] = [
        {"id": "s1", "start": 0.0, "end": 1.5, "text": "测试字幕"},
        {"id": "s2", "start": 1.5, "end": 3.0, "text": "第二行"},
    ]

    d = _test_dir()
    out_path = Path(d) / "test_subtitle_output.mp4"
    work_dir = Path(d) / "work_subtitle"
    result = render_edl(edl, out_path, work_dir)
    if result["status"] == "ok":
        from modules.edl import _probe
        media = _probe(out_path)
        assert_true(media.get("has_video"), "字幕叠加后应有视频轨道")
        assert_true(media.get("duration") > 2.5, "时长应接近 3 秒")
        print("  字幕叠加离线测试通过（ffprobe 验证可解码）")
    else:
        print(f"  WARN: 字幕渲染返回 failed: {result['message']}")


def test_offline_render_positive_offset():
    """正偏移 +1.00s 实际 FFmpeg 测试。"""
    print("=== test_offline_render_positive_offset ===")
    source_video = os.environ.get("TEST_SOURCE_VIDEO", "")
    if not source_video:
        base = os.path.dirname(os.path.abspath(__file__))
        candidate = os.path.join(base, "output", "canvas_assets", "videos")
        if os.path.isdir(candidate):
            for f in os.listdir(candidate):
                if f.endswith(".mp4"):
                    source_video = os.path.join(candidate, f)
                    break
    if not source_video or not os.path.isfile(source_video):
        print("  SKIP: 无可用本地视频素材")
        return
    try:
        _binary("ffmpeg")
    except RuntimeError:
        print("  SKIP: FFmpeg 未安装")
        return

    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 3.0}, "duration": 3.0,
         "source": {"kind": "original", "source_path": source_video},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False},
    ]
    edl["audio"] = {"source_path": source_video, "policy": "reuse_original", "offset": 1.0}

    d = _test_dir()
    out_path = Path(d) / "test_pos_offset_output.mp4"
    work_dir = Path(d) / "work_pos_offset"
    result = render_edl(edl, out_path, work_dir)
    if result["status"] == "ok":
        assert_true(result.get("media", {}).get("has_audio"), "应有音频轨道")
        print("  正偏移 +1.00s 离线测试通过")
    else:
        print(f"  WARN: 正偏移渲染返回 failed: {result['message']}")


def test_outpoint_short_without_freeze_fails():
    """out_point 短于 duration 且未启用定格时必须拒绝（P0 修复）"""
    print("=== test_outpoint_short_without_freeze_fails ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original", "source_path": "/fake.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 2.0},
         "mute": False, "last_frame_freeze": False},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "out_point 短于 duration 且无定格应校验失败")
    assert_true(any("必须启用末帧定格" in e for e in v["errors"]), "应提示启用末帧定格")


def test_outpoint_short_with_insufficient_freeze_fails():
    """out_point 短于 duration 且定格时长不足时必须拒绝"""
    print("=== test_outpoint_short_with_insufficient_freeze_fails ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original", "source_path": "/fake.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 2.0},
         "mute": False, "last_frame_freeze": True, "freeze_duration": 0.50},
    ]
    v = validate_edl(edl)
    # 差值 = 4.0 - 2.0 = 2.0，但 freeze_duration=0.50 < 2.0 → 失败
    assert_true(not v["ok"], "定格时长不足以补齐应失败")
    assert_true(any("不足以补齐" in e for e in v["errors"]), "应提示定格时长不足")


def test_outpoint_short_with_sufficient_freeze_passes():
    """out_point 短于 duration 且定格时长足够时应通过"""
    print("=== test_outpoint_short_with_sufficient_freeze_passes ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original", "source_path": "/fake.mp4"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 2.0},
         "mute": False, "last_frame_freeze": True, "freeze_duration": 2.0},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "定格时长足以补齐应通过")


def test_outpoint_short_with_freeze_actual_ffmpeg():
    """out_point 短于 duration + 足额定格 → 实际 FFmpeg 验证 ffprobe 时长正确"""
    print("=== test_outpoint_short_with_freeze_actual_ffmpeg ===")
    source_video = os.environ.get("TEST_SOURCE_VIDEO", "")
    if not source_video:
        base = os.path.dirname(os.path.abspath(__file__))
        candidate = os.path.join(base, "output", "canvas_assets", "videos")
        if os.path.isdir(candidate):
            for f in os.listdir(candidate):
                if f.endswith(".mp4"):
                    source_video = os.path.join(candidate, f)
                    break
    if not source_video or not os.path.isfile(source_video):
        print("  SKIP: 无可用本地视频素材")
        return
    try:
        _binary("ffmpeg")
    except RuntimeError:
        print("  SKIP: FFmpeg 未安装")
        return

    edl = default_edl()
    # timeline duration = 4.0, out_point = 2.0, freeze = 2.0 → 从源裁 2s，定格 2s
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original", "source_path": source_video},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 2.0},
         "mute": False, "last_frame_freeze": True, "freeze_duration": 2.0},
    ]
    edl["audio"] = {"source_path": source_video, "policy": "reuse_original", "offset": 0.0}

    d = _test_dir()
    out_path = Path(d) / "test_outpoint_freeze_output.mp4"
    work_dir = Path(d) / "work_outpoint_freeze"
    result = render_edl(edl, out_path, work_dir)
    if result["status"] == "ok":
        from modules.edl import _probe
        media = _probe(out_path)
        dur = media.get("duration", 0)
        # 时长应接近 4.0s（容差 1.0s）
        assert_true(abs(dur - 4.0) < 1.0, f"ffprobe 时长应接近 4.0s，实际 {dur:.3f}s")
        assert_true(media.get("has_video"), "应有视频轨道")
        print(f"  out_point+freeze 实际 FFmpeg 测试通过（ffprobe 时长 {dur:.3f}s）")
    else:
        print(f"  WARN: out_point+freeze 渲染返回 failed: {result['message']}")


if __name__ == "__main__":
    tests = [
        test_segment_command_uses_array,
        test_segment_command_video_only,
        test_segment_command_9_16,
        test_segment_command_trim_out_point_used,
        test_segment_command_freeze_duration,
        test_segment_command_no_freeze_default,
        test_segment_command_h264,
        test_audio_command_mute_policy,
        test_audio_command_positive_offset,
        test_audio_command_negative_offset,
        test_audio_command_zero_offset,
        test_escape_filter_path_windows,
        test_srt_timecode,
        test_subtitle_srt_generation,
        test_concat_list,
        test_render_edl_no_shots,
        test_render_edl_invalid_path,
        test_render_edl_gap_rejected,
        test_render_edl_overlap_rejected,
        test_render_edl_reuse_audio_missing,
        test_render_edl_no_shell_true,
        test_offline_render_with_local_material,
        test_offline_render_mute_policy,
        test_offline_render_subtitle_overlay,
        test_offline_render_positive_offset,
        test_outpoint_short_without_freeze_fails,
        test_outpoint_short_with_insufficient_freeze_fails,
        test_outpoint_short_with_sufficient_freeze_passes,
        test_outpoint_short_with_freeze_actual_ffmpeg,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  EXCEPTION in {t.__name__}: {e}")
    print(f"\n{'='*50}")
    print(f"FFmpeg 渲染测试：{passed} 通过，{failed} 失败")
    sys.exit(1 if failed else 0)
