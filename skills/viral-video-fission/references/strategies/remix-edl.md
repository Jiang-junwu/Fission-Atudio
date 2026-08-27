# remix — 重新混剪

## 策略说明

保留脚本功能顺序，重新设计画面、剪辑密度和转场。

## EDL 是唯一剪辑真源

1. 先生成 EDL（Edit Decision List）
2. EDL 是后续 FFmpeg 唯一剪辑真源
3. **默认不调用视频生成 Provider**

## EDL 格式

```json
{
  "version": 1,
  "timeline_in_fps": 30,
  "resolution": {"width": 720, "height": 1280},
  "audio": {"source_token": "...", "offset": 0, "policy": "reuse_original"},
  "shots": [{"source": {...}, "timeline": {...}, "trim": {...}, ...}],
  "subtitles": [{"id": "...", "start": 0, "end": 3, "text": "..."}]
}
```

## 执行规则

- `operation = remix_visual`
- **不在 `GENERATED_OPERATIONS` 中**（不产生付费视频任务）
- 统计为 `remixed_clips`，不是 `generated_clips` 或 `reused_clips`
- `audio_policy = keep_original`（复用原声）
- FFmpeg 重剪：改变景别/裁切/节奏/转场/速度

## 关键约束

- remix 不调用视频生成 Provider
- 只使用 FFmpeg 对原片进行重剪
- 保留原音频
- 不需要产品参考图（needs_image = false）
