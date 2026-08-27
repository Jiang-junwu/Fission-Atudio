# hook — 爆款结构/钩子迁移

## 策略说明

替换前3～5秒钩子，保留后续正文和转化结构。

## 路由条件

- 仅当 story_role=hook **且 product_visible=false** 时路由到 hook 策略
- 若 product_visible=true，即使 story_role=hook 也优先路由 material（保留 hook 叙事作用）
- hook 策略不与 material 竞争同一镜头的主执行权

## 适用场景

- 原片开头吸引力不足（非产品可见的钩子镜头）
- 需要迁移高留存钩子结构到新产品
- 保持情绪路径和CTA作用

## 迁移规则

迁移的是**钩子功能**，不是原文案：
- ✅ 迁移：钩子功能、情绪路径、节奏、CTA作用
- ❌ 不照抄：原文案、品牌名、产品事实

## 执行规则

1. 识别前3～5秒钩子镜头（story_role = hook 且 product_visible=false）
2. `operation = replace_hook`
3. `audio_policy = regenerate_hook_audio`（钩子音频重新生成）
4. 正文中 subsequent 镜头保持不变
5. 需要爆款开头库（可选，缺时依据通用高留存结构生成）

## 提示词要求

- 正向描述目标钩子效果（首屏冲击/结果前置/冲突制造）
- 禁止项使用 `negative_constraints` 独立字段
- 不混入原品牌名或原产品事实
