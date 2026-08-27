# expand — 前贴新增

## 策略说明

在原片开头新增2～5秒钩子前贴，明确与原镜头的视觉和音频衔接。

## 适用场景

- 原片首镜缺少强钩子
- 需要在保持原片完整性的前提下增加开头吸引力
- auto_rewrite 在首镜缺少强钩子时自动追加

## 执行规则

1. 新增一个 `insert_preroll` 镜头插入时间线开头
2. 钩子时长 2～5 秒（可配置 `expand_hook_duration`）
3. `action = insert`（新增，非替换）
4. `operation = insert_preroll`
5. `audio_policy = hook_audio`（钩子音频）
6. 原镜头全部保持复用（`operation = keep`），不逐镜生成

## 视觉和音频衔接

- 前贴结尾与原首镜画面自然衔接
- 音频平滑过渡（淡入淡出或直接切）
- 前贴内容：首屏强视觉冲击或结果前置

## 统计

- `inserted_count = 1`
- 原镜头 `reused_count` 不变
- 付费视频任务数 = 1（前贴生成）

## 提示词要求

- 正向描述前贴钩子效果
- 明确与原首镜的视觉和音频衔接关系
- 禁止项使用 `negative_constraints` 独立字段
