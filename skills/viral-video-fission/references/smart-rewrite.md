# 智能创意复刻 (auto_rewrite)

## 定位

auto_rewrite **不是第八套生成实现**，而是根据分析结果组合七种原子裂变策略。auto_rewrite 是主控自动化能力，不作为 ShotDecision.primary_strategy。

## 流程

```
参考视频（本地/链接/千川私有库） + 1～N张产品图
→ 视频理解
→ 拆解结构
→ auto_rewrite 自动选择/组合七种策略
→ 生成逐镜头替换方案
→ 用户一次确认
→ 补产品状态参考图（需要时）
→ 逐镜头视频生成
→ FFmpeg裁切/音轨/字幕/合成
→ QC
→ 素材库归档
```

## 策略路由

对每个镜头按优先级选择策略：

0. **分析有效性检查**
   - 先判断该镜头的分析是否有效（status=ok 且有有效画面描述）
   - 无法判断或分析失败 → `needs_analysis`，不得伪装复用
   - 不得将单次运行上下文、测试特例或临时外部状态固化为通用规则

1. **material** — product_visible=true → 原料/产品状态替换
   - **即使该镜位于前 5 秒或 story_role=hook，也优先路由 material**
   - 此时保留 story_role=hook 和钩子功能要求，但主执行仍是产品/原料替换
   - 缺中间状态参考图时列入 `missing_reference_states`，不静默复用原片

2. **hook** — 非产品可见的 hook（story_role=hook 且 product_visible=false）→ 钩子迁移

3. **avatar** — 用户显式启用人物替换 + has_face + is_speaking → 人物替换
   - 外观、动作、口播、声音分开建模
   - 不得将单次运行上下文或测试特例固化为永久通用规则
   - 默认产品复刻不替换人物

4. **replace** — 其余镜头 → 分镜替换

5. **expand** — 原片首镜缺少强钩子时追加前贴

**remix 不在自动选择中**（需要用户显式选择，因为 remix 改变剪辑结构）。
**rebuild 不在自动选择中**（需要用户显式选择，因为 rebuild 对全部有效源分镜逐镜生成，是计划级策略）。

## rebuild 模式

用户显式选择 rebuild 后，整份计划进入全片逐镜重制模式：
- 全部有效源镜头使用 `strategy=rebuild`，不能再走默认 material/hook/avatar/replace 的逐镜主策略路由
- 每个源分镜 `action=generate`、`operation=rebuild_shot`、`provider=picospark_video`、`estimated_task_count=1`
- rebuild 详见 `references/strategies/rebuild-video.md`
- ProductStateGraph 只作为 rebuild 内部状态生成能力（产品状态变化时读取状态图生成正确状态参考图），主策略仍是 rebuild，不改为 material

## 每镜单策略约束

- 同一镜可保留 hook 叙事作用（story_role=hook），但 primary_strategy 只有一个
- 一个需要生成的分镜只允许一个付费视频任务
- 不重复生成

## 确认门

用户确认一次性展示：
- 镜头统计：总镜头数、生成/复用/新增/混剪镜头数
- 缺少状态图：`missing_reference_states`
- PicoSpark 生图任务数 `estimated_image_task_count`（产品状态参考图补图）
- PicoSpark 视频任务数 `estimated_video_task_count`（逐镜生成，不含 remix）
- 画幅：9:16 竖屏
- 音频策略
- 逐镜头首中尾缩略图、原画面、目标画面
- 保留/替换项、策略、可编辑提示词摘要

确认是工作流阶段或面板，**不新增"人工确认节点"**。
**只有用户确认后的有效计划才能发生付费任务；取消时 0 POST。**

## 关键约束

- 首中尾帧只用于联合分析，不能各自生成视频
- 复用原音频时 generateAudio=false
- 小于 Provider 最小时长的镜头按支持时长生成后裁回
- 失败不回退成原片并标记成功
