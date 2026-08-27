"""
EDL 校验单元测试（离线，不调用 FFmpeg、不调用付费接口）。
覆盖：时间段、重叠/间隙（P0 修复后为 error）、时长、裁切、音频偏移、字幕绝对时间、
freeze_duration 校验、首镜头必须从 0 开始。
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules.edl import (
    validate_edl, default_edl, default_shot, default_subtitle,
    total_duration, shot_timeline_range, subtitle_absolute_range,
    DEFAULT_FREEZE_DURATION, _build_segment_command,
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


def test_basic_structure():
    """EDL 基本结构校验。"""
    print("=== test_basic_structure ===")
    edl = default_edl()
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "空 EDL 应通过校验")
    assert_eq(v["total_duration"], 0.0, "空 EDL 总时长为 0")
    assert_eq(len(v["errors"]), 0, "空 EDL 无错误")
    assert_eq(len(v["warnings"]), 0, "空 EDL 无警告")


def test_shot_time_range():
    """镜头时间段校验。"""
    print("=== test_shot_time_range ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0, "source": {"kind": "original"}, "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "单镜头应通过校验")
    assert_eq(v["total_duration"], 4.0, "总时长应为 4.0")

    # 开始时间为负
    edl["shots"][0]["timeline"]["start"] = -1.0
    v = validate_edl(edl)
    assert_true(not v["ok"], "负开始时间应失败")
    assert_true(any("负" in e for e in v["errors"]), "应报告负开始时间错误")


def test_shot_overlap_is_error():
    """镜头时间重叠现在是 error（P0 修复）。"""
    print("=== test_shot_overlap_is_error ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0, "source": {}, "source_offset": 0, "trim": {}},
        {"shot_id": 2, "timeline": {"start": 3.5, "end": 7.0}, "duration": 3.5, "source": {}, "source_offset": 0, "trim": {}},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "重叠镜头应为 error")
    assert_true(any("重叠" in e for e in v["errors"]), "应在 errors 中报告重叠")


def test_shot_gap_is_error():
    """镜头间隙现在是 error（P0 修复，渲染拒绝）。"""
    print("=== test_shot_gap_is_error ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0, "source": {}, "source_offset": 0, "trim": {}},
        {"shot_id": 2, "timeline": {"start": 5.0, "end": 8.0}, "duration": 3.0, "source": {}, "source_offset": 0, "trim": {}},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "有间隙的镜头应为 error（渲染拒绝）")
    assert_true(any("间隙" in e for e in v["errors"]), "应在 errors 中报告间隙")


def test_continuous_timeline():
    """连续时间线（无重叠无间隙）。"""
    print("=== test_continuous_timeline ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0, "source": {}, "source_offset": 0, "trim": {}},
        {"shot_id": 2, "timeline": {"start": 4.0, "end": 7.33}, "duration": 3.33, "source": {}, "source_offset": 0, "trim": {}},
        {"shot_id": 3, "timeline": {"start": 7.33, "end": 10.83}, "duration": 3.5, "source": {}, "source_offset": 0, "trim": {}},
        {"shot_id": 4, "timeline": {"start": 10.83, "end": 15.04}, "duration": 4.21, "source": {}, "source_offset": 0, "trim": {}},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "四镜头连续时间线应通过校验")
    assert_eq(v["total_duration"], 15.04, "总时长应为 15.04")
    assert_eq(len(v["warnings"]), 0, "无间隙无重叠应无警告")


def test_duration_mismatch():
    """duration 与 timeline 不一致。"""
    print("=== test_duration_mismatch ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 5.0, "source": {}, "source_offset": 0, "trim": {}},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "duration 与 timeline 不一致应失败")
    assert_true(any("不一致" in e for e in v["errors"]), "应报告 duration 不一致")


def test_trim_validation():
    """裁切校验。"""
    print("=== test_trim_validation ===")
    edl = default_edl()
    # 出点小于入点
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0, "source": {}, "source_offset": 0,
         "trim": {"in_point": 2.0, "out_point": 1.0}},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "出点小于入点应失败")
    assert_true(any("出点" in e for e in v["errors"]), "应报告裁切错误")

    # 负入点
    edl["shots"][0]["trim"] = {"in_point": -1.0, "out_point": 0}
    v = validate_edl(edl)
    assert_true(not v["ok"], "负入点应失败")

    # 合法裁切：out_point >= duration（或 0 表示取到源结尾）
    edl["shots"][0]["trim"] = {"in_point": 0.0, "out_point": 0}
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "合法裁切应通过")


def test_source_offset():
    """源视频偏移量校验。"""
    print("=== test_source_offset ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.21}, "duration": 4.21, "source": {"kind": "generated"},
         "source_offset": 0.40, "trim": {"in_point": 0, "out_point": 0}},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "正偏移应通过")

    edl["shots"][0]["source_offset"] = -1.0
    v = validate_edl(edl)
    assert_true(not v["ok"], "负偏移应失败")


def test_audio_offset():
    """音频偏移校验（支持正负）。"""
    print("=== test_audio_offset ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0, "source": {}, "source_offset": 0, "trim": {}},
    ]
    edl["audio"] = {"offset": 0.0, "policy": "reuse_original"}
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "零偏移应通过")

    # 正偏移应通过
    edl["audio"]["offset"] = 1.0
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "正偏移应通过")

    # 负偏移应通过
    edl["audio"]["offset"] = -1.0
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "负偏移应通过")

    # 过大偏移
    edl["audio"]["offset"] = 5000.0
    v = validate_edl(edl)
    assert_true(not v["ok"], "过大偏移应失败")

    # 未知策略
    edl["audio"]["offset"] = 0.0
    edl["audio"]["policy"] = "unknown"
    v = validate_edl(edl)
    assert_true(not v["ok"], "未知音频策略应失败")


def test_subtitle_absolute_time():
    """字幕绝对时间校验。"""
    print("=== test_subtitle_absolute_time ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0, "source": {}, "source_offset": 0, "trim": {}},
    ]
    edl["subtitles"] = [
        {"id": "s1", "start": 0.0, "end": 1.25, "text": "以前她挑首饰"},
        {"id": "s2", "start": 1.25, "end": 2.55, "text": "第一眼一定要够亮"},
        {"id": "s3", "start": 2.55, "end": 4.0, "text": "可戴过几次又觉得太用力"},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "合法字幕应通过")
    assert_eq(len(v["errors"]), 0, "无错误")

    # 字幕超出总时长
    edl["subtitles"][0]["end"] = 10.0
    v = validate_edl(edl)
    assert_true(not v["ok"], "字幕超出总时长应失败")

    # 字幕结束小于开始
    edl["subtitles"][0]["end"] = 1.25
    edl["subtitles"][0]["start"] = 2.0
    edl["subtitles"][0]["end"] = 1.0
    v = validate_edl(edl)
    assert_true(not v["ok"], "字幕结束小于开始应失败")

    # 空文本
    edl["subtitles"][0]["start"] = 0.0
    edl["subtitles"][0]["end"] = 1.25
    edl["subtitles"][0]["text"] = ""
    v = validate_edl(edl)
    assert_true(not v["ok"], "空文本字幕应失败")


def test_subtitle_precision():
    """字幕时间精确到 0.01 秒。"""
    print("=== test_subtitle_precision ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 5.0}, "duration": 5.0, "source": {}, "source_offset": 0, "trim": {}},
    ]
    # 合法：精确到 0.01
    edl["subtitles"] = [{"id": "s1", "start": 0.0, "end": 1.25, "text": "测试"}]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "0.01 精度应通过")

    # 非法：超过 0.01 精度
    edl["subtitles"][0]["start"] = 0.123
    v = validate_edl(edl)
    assert_true(not v["ok"], "超过 0.01 精度应失败")


def test_first_shot_must_start_at_zero():
    """首镜头必须从 0 开始（P0 修复）。"""
    print("=== test_first_shot_must_start_at_zero ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 1.0, "end": 4.0}, "duration": 3.0, "source": {}, "source_offset": 0, "trim": {}},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "首镜头不从 0 开始应失败")
    assert_true(any("必须为 0" in e for e in v["errors"]), "应报告首镜头必须从 0 开始")


def test_freeze_duration_validation():
    """freeze_duration 校验（P0 修复）。"""
    print("=== test_freeze_duration_validation ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0, "source": {}, "source_offset": 0,
         "trim": {}, "last_frame_freeze": True, "freeze_duration": 0.20},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "合法 freeze_duration 应通过")

    # freeze_duration 大于镜头时长
    edl["shots"][0]["freeze_duration"] = 5.0
    v = validate_edl(edl)
    assert_true(not v["ok"], "freeze_duration 大于镜头时长应失败")

    # 负 freeze_duration
    edl["shots"][0]["freeze_duration"] = -1.0
    v = validate_edl(edl)
    assert_true(not v["ok"], "负 freeze_duration 应失败")


def test_reference_baseline_edl():
    """验收基线 EDL：虎眼石手串四镜头。"""
    print("=== test_reference_baseline_edl ===")
    edl = default_edl()
    edl["resolution"] = {"width": 720, "height": 1280}
    edl["audio"] = {"source_token": "", "offset": 0.0, "policy": "reuse_original"}
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "generated", "asset_token": "/asset:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": True, "last_frame_freeze": False},
        {"shot_id": 2, "timeline": {"start": 4.0, "end": 7.33}, "duration": 3.33,
         "source": {"kind": "generated", "asset_token": "/asset:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": True, "last_frame_freeze": False},
        {"shot_id": 3, "timeline": {"start": 7.33, "end": 10.83}, "duration": 3.5,
         "source": {"kind": "original", "asset_token": "/asset:cccccccccccccccccccccccccccccccc"},
         "source_offset": 0, "trim": {"in_point": 0, "out_point": 0}, "mute": False, "last_frame_freeze": True, "freeze_duration": 0.20},
        {"shot_id": 4, "timeline": {"start": 10.83, "end": 15.04}, "duration": 4.21,
         "source": {"kind": "generated", "asset_token": "/asset:dddddddddddddddddddddddddddddddd"},
         "source_offset": 0.40, "trim": {"in_point": 0, "out_point": 0}, "mute": True, "last_frame_freeze": False},
    ]
    edl["subtitles"] = [
        {"id": "s1", "start": 0.0, "end": 1.25, "text": "以前她挑首饰"},
        {"id": "s2", "start": 1.25, "end": 2.55, "text": "第一眼一定要够亮"},
        {"id": "s3", "start": 2.55, "end": 4.0, "text": "可戴过几次又觉得太用力"},
        {"id": "s4", "start": 10.83, "end": 12.0, "text": "还是会顺手拿起它"},
        {"id": "s5", "start": 12.0, "end": 15.04, "text": "你是不是也有这样一件东西"},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "验收基线 EDL 应通过校验")
    assert_eq(v["total_duration"], 15.04, "总时长应为 15.04")
    assert_eq(len(v["warnings"]), 0, "无间隙无重叠应无警告")


def test_shot_timeline_range_helper():
    """shot_timeline_range 辅助函数。"""
    print("=== test_shot_timeline_range_helper ===")
    shot = {"timeline": {"start": 3.0, "end": 7.0}}
    s, e = shot_timeline_range(shot)
    assert_eq(s, 3.0, "start")
    assert_eq(e, 7.0, "end")


def test_subtitle_absolute_range_helper():
    """subtitle_absolute_range 辅助函数。"""
    print("=== test_subtitle_absolute_range_helper ===")
    sub = {"start": 1.25, "end": 2.55}
    s, e = subtitle_absolute_range(sub)
    assert_eq(s, 1.25, "start")
    assert_eq(e, 2.55, "end")


def test_total_duration_helper():
    """total_duration 辅助函数。"""
    print("=== test_total_duration_helper ===")
    edl = {"shots": [
        {"timeline": {"start": 0, "end": 4}},
        {"timeline": {"start": 4, "end": 15.04}},
    ]}
    assert_eq(total_duration(edl), 15.04, "总时长")


def test_end_before_start():
    """结束时间小于开始时间。"""
    print("=== test_end_before_start ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 5.0, "end": 3.0}, "duration": -2.0, "source": {}, "source_offset": 0, "trim": {}},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "结束小于开始应失败")


def test_last_frame_freeze_zero_duration():
    """末帧定格但时长为 0。"""
    print("=== test_last_frame_freeze_zero_duration ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 0.0}, "duration": 0.0,
         "source": {}, "source_offset": 0, "trim": {}, "last_frame_freeze": True, "freeze_duration": 0.20},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "末帧定格但时长为 0 应失败")


def test_invalid_edl_type():
    """非合法 EDL 类型。"""
    print("=== test_invalid_edl_type ===")
    v = validate_edl("not a dict")
    assert_true(not v["ok"], "非 dict 应失败")
    v = validate_edl(None)
    assert_true(not v["ok"], "None 应失败")


def test_subtitle_overlap_warning():
    """字幕时间重叠（warning，不阻塞）。"""
    print("=== test_subtitle_overlap_warning ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 5.0}, "duration": 5.0, "source": {}, "source_offset": 0, "trim": {}},
    ]
    edl["subtitles"] = [
        {"id": "s1", "start": 0.0, "end": 2.0, "text": "A"},
        {"id": "s2", "start": 1.5, "end": 3.0, "text": "B"},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "字幕重叠不阻塞（只是 warning）")
    assert_true(any("重叠" in w for w in v["warnings"]), "应有字幕重叠警告")


def test_default_shot_has_freeze_duration():
    """default_shot 应包含 freeze_duration 字段。"""
    print("=== test_default_shot_has_freeze_duration ===")
    shot = default_shot(1)
    assert_true("freeze_duration" in shot, "default_shot 应包含 freeze_duration")
    assert_eq(shot["freeze_duration"], DEFAULT_FREEZE_DURATION, "默认值应为 0.20")


def test_outpoint_short_without_freeze_error():
    """out_point 短于 duration 且未启用定格 → 校验错误"""
    print("=== test_outpoint_short_without_freeze_error ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original"}, "source_offset": 0,
         "trim": {"in_point": 0, "out_point": 2.0}, "mute": False, "last_frame_freeze": False},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "out_point 短于 duration 且无定格应失败")
    assert_true(any("必须启用末帧定格" in e for e in v["errors"]), "应提示启用末帧定格")


def test_outpoint_short_with_insufficient_freeze_error():
    """out_point 短于 duration 且定格时长不足 → 校验错误"""
    print("=== test_outpoint_short_with_insufficient_freeze_error ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original"}, "source_offset": 0,
         "trim": {"in_point": 0, "out_point": 2.0}, "mute": False,
         "last_frame_freeze": True, "freeze_duration": 0.50},
    ]
    v = validate_edl(edl)
    assert_true(not v["ok"], "定格时长不足应失败")
    assert_true(any("不足以补齐" in e for e in v["errors"]), "应提示定格时长不足")


def test_outpoint_short_with_sufficient_freeze_ok():
    """out_point 短于 duration 且定格时长足够 → 通过"""
    print("=== test_outpoint_short_with_sufficient_freeze_ok ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original"}, "source_offset": 0,
         "trim": {"in_point": 0, "out_point": 2.0}, "mute": False,
         "last_frame_freeze": True, "freeze_duration": 2.0},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "定格时长足够应通过")


def test_outpoint_equal_duration_no_freeze_ok():
    """out_point == duration 且无定格 → 通过"""
    print("=== test_outpoint_equal_duration_no_freeze_ok ===")
    edl = default_edl()
    edl["shots"] = [
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 4.0}, "duration": 4.0,
         "source": {"kind": "original"}, "source_offset": 0,
         "trim": {"in_point": 0, "out_point": 4.0}, "mute": False, "last_frame_freeze": False},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "out_point == duration 且无定格应通过")


def test_source_offset_generated_vs_reuse_seek():
    """P0-2: 生成片段 source_offset=0, 复用原片 source_offset=start_time; 验证 edl.py seek 语义一致"""
    print("=== test_source_offset_generated_vs_reuse_seek ===")
    # 构造包含生成片段和复用片段的 EDL
    edl = default_edl()
    edl["shots"] = [
        # 生成片段：source_offset=0, timeline 0-5
        {"shot_id": 1, "timeline": {"start": 0.0, "end": 5.0}, "duration": 5.0,
         "source": {"kind": "generated", "asset_token": "/asset:" + "a" * 32},
         "source_offset": 0.0, "trim": {"in_point": 0, "out_point": 0},
         "mute": True, "last_frame_freeze": False},
        # 复用原片：source_offset=5.0, timeline 5-10
        {"shot_id": 2, "timeline": {"start": 5.0, "end": 10.0}, "duration": 5.0,
         "source": {"kind": "original", "asset_token": "/asset:" + "b" * 32},
         "source_offset": 5.0, "trim": {"in_point": 0, "out_point": 0},
         "mute": False, "last_frame_freeze": False},
    ]
    v = validate_edl(edl)
    assert_eq(v["ok"], True, "EDL with generated+reuse shots should pass validation")

    # 验证 _build_segment_command 的 seek 语义
    # 生成片段：source_offset=0 + in_point=0 → start_seek=0 → 不加 -ss（从 0 开始）
    gen_cmd = _build_segment_command("/tmp/gen.mp4", "/tmp/gen_out.mp4", edl["shots"][0], 720, 1280)
    assert_true(isinstance(gen_cmd, list), "build_segment_command returns a list")
    # start_seek = 0 + 0 = 0, so no -ss flag (seek is skipped when start_seek <= 0)
    assert_true("-ss" not in gen_cmd, "generated shot (offset=0): no -ss flag (seek from 0)")

    # 复用原片：source_offset=5.0 + in_point=0 → start_seek=5.0 → -ss 5.000
    orig_cmd = _build_segment_command("/tmp/orig.mp4", "/tmp/orig_out.mp4", edl["shots"][1], 720, 1280)
    assert_true("-ss" in orig_cmd, "reuse shot (offset=5): has -ss flag")
    ss_idx = orig_cmd.index("-ss")
    assert_eq(float(orig_cmd[ss_idx + 1]), 5.0, "reuse shot seek = 5.0 (source_offset + in_point)")

    # 验证最终时间线 start/end 不变
    assert_eq(edl["shots"][0]["timeline"]["start"], 0.0, "generated timeline start = 0")
    assert_eq(edl["shots"][0]["timeline"]["end"], 5.0, "generated timeline end = 5")
    assert_eq(edl["shots"][1]["timeline"]["start"], 5.0, "reuse timeline start = 5")
    assert_eq(edl["shots"][1]["timeline"]["end"], 10.0, "reuse timeline end = 10")

    # 验证 duration 严格等于时间段长度
    assert_eq(edl["shots"][0]["duration"], 5.0, "generated duration = 5")
    assert_eq(edl["shots"][1]["duration"], 5.0, "reuse duration = 5")


if __name__ == "__main__":
    tests = [
        test_basic_structure,
        test_shot_time_range,
        test_shot_overlap_is_error,
        test_shot_gap_is_error,
        test_continuous_timeline,
        test_duration_mismatch,
        test_trim_validation,
        test_source_offset,
        test_audio_offset,
        test_subtitle_absolute_time,
        test_subtitle_precision,
        test_first_shot_must_start_at_zero,
        test_freeze_duration_validation,
        test_reference_baseline_edl,
        test_shot_timeline_range_helper,
        test_subtitle_absolute_range_helper,
        test_total_duration_helper,
        test_end_before_start,
        test_last_frame_freeze_zero_duration,
        test_invalid_edl_type,
        test_subtitle_overlap_warning,
        test_default_shot_has_freeze_duration,
        test_outpoint_short_without_freeze_error,
        test_outpoint_short_with_insufficient_freeze_error,
        test_outpoint_short_with_sufficient_freeze_ok,
        test_outpoint_equal_duration_no_freeze_ok,
        test_source_offset_generated_vs_reuse_seek,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  EXCEPTION in {t.__name__}: {e}")
    print(f"\n{'='*50}")
    print(f"EDL 校验测试：{passed} 通过，{failed} 失败")
    sys.exit(1 if failed else 0)
