# FFmpeg 后处理

## 定位

FFmpeg 是公共执行能力之一，负责裁切/音轨/字幕/合成。
所有策略共用，不在各策略中重复实现。

## EDL 是 remix 的唯一剪辑真源

- remix 策略生成 EDL → FFmpeg 执行
- EDL 定义：分辨率、帧率、音轨来源/偏移/策略、镜头列表、字幕列表
- 镜头 gap/overlap 是错误（必须修复）
- 字幕 overlap 是警告（允许）

## 功能

1. **裁切**：按 start_time/end_time 裁切原片或生成片段
2. **音轨**：
   - `reuse_original`：从原视频提取音频，支持正负偏移
   - `mute`：静音
   - `regenerate`：使用新音频
3. **字幕**：SRT 格式，绝对时间，`subtitles=` 滤镜
4. **合成**：concat 拼接所有片段
5. **冻帧**：`tpad` 克隆最后一帧（freeze_duration）
6. **缩放**：统一缩放到目标分辨率（默认 720×1280）

## 关键约束

- 小于 Provider 最小时长的镜头：生成5秒后裁回精确原时长
- 音画偏移：`audio.offset`（±秒），负值裁音频头，正值 `adelay`
- 最终验证：视频存在、音频符合策略、时长误差 ≤ 1.0s
- 失败不回退原片

## 素材库归档

FFmpeg 输出的资产类型：
- `source_clip` — 原片切割
- `generated_shot` — 生成的分镜片段
- `final_output` — 完整成片
- `failed_version` — 失败版本（保留用于调试）
