---
name: viral-video-fission
description: 视频裂变能力统一化 + 智能创意复刻自动工作流。当用户需要视频裂变/复刻/拆解后重新生成、智能创意复刻（auto_rewrite）、全片逐镜重制（rebuild）、分镜替换、原料替换、人物替换、爆款结构迁移、重新混剪、前贴新增、视频理解/分析到逐镜头生成和FFmpeg合成、或剪辑工作台操作时使用
---

# viral-video-fission

视频裂变能力统一化 + 智能创意复刻自动工作流。

## 触发条件

当用户需要以下操作时触发：
- 视频裂变/复刻/拆解后重新生成
- 智能创意复刻（auto_rewrite）
- 全片逐镜重制（rebuild）
- 分镜替换、原料替换、人物替换、爆款结构迁移、重新混剪、前贴新增
- 视频理解/分析 → 逐镜头生成 → FFmpeg 合成
- 剪辑工作台操作

## 产品模型

1个主控自动化能力 + 7种原子裂变策略 + 公共执行能力 + 统一剪辑工作台：

- **auto_rewrite**：主控自动化能力，根据分析结果组合下列七种策略（不是第八种策略，也不作为 ShotDecision.primary_strategy）
- **replace**：分镜替换 — 保留脚本、时间线、音频，替换画面
- **material**：原料/产品状态分镜替换 — 使用 ProductStateGraph
- **avatar**：人物替换 — 外观/动作/口播/声音分开建模
- **hook**：爆款结构/钩子迁移 — 迁移钩子功能、情绪路径、节奏和CTA
- **remix**：重新混剪 — 生成EDL，FFmpeg唯一剪辑真源，默认不调用视频生成
- **expand**：前贴新增 — 新增2～5秒钩子前贴
- **rebuild**：全片逐镜重制 — 对参考视频全部有效源分镜逐镜生成新视频，不是只替换某几段，也不是 FFmpeg 混剪
- 公共执行能力：FFmpeg后处理、异步任务管理
- 统一剪辑工作台：收束为单一节点

## 策略路由（auto_rewrite）

```
对每个镜头按优先级选择策略：

0. 分析有效性检查
   - 先判断该镜头的分析是否有效（status=ok 且有有效画面描述）
   - 无法判断或分析失败 → needs_analysis，不得伪装复用
   - 不得将单次运行上下文、测试特例或临时外部状态固化为通用规则

1. product_visible=true → material（原料/产品替换）
   - 即使该镜位于前 5 秒或 story_role=hook，也优先路由 material
   - 此时保留 story_role=hook 和钩子功能要求，但主执行仍是产品/原料替换

2. 非产品可见的 hook（story_role=hook 且 product_visible=false）→ hook（钩子迁移）

3. 用户显式启用人物替换 + has_face + is_speaking → avatar（人物替换）
   - 默认产品复刻不替换人物

4. 其余 → replace（分镜替换）

5. 首段缺乏强钩子时 → 追加 expand（前贴新增）

remix 不在自动选择中（需用户显式选择，因为 remix 改变剪辑结构）
rebuild 不在自动选择中（需用户显式选择，因为 rebuild 对全部有效源分镜逐镜生成，是计划级策略）
remix 和 rebuild 都属于用户显式选择的计划级策略；默认逐镜自动路由不应误触发整片重制
缺产品图/状态图/参考资产 → needs_input；分析无效 → needs_analysis；分析失败 → analysis_failed；生成失败 → failed，均阻断不伪装成功
```

## 公共约束

1. **生产执行与测试分离**：生产执行在用户确认后可调用真实 Provider；开发/回归测试使用注入 fake provider，默认不产生费用
2. **API Key 只从环境变量读取**，不写入代码/配置/日志/fixture/commit
3. **失败不回退原片**：失败必须有明确状态和原因，不伪装成功
4. **首中尾帧只用于联合分析**：不各自生成视频，一个分镜只允许一个付费视频任务
5. **默认竖屏 9:16**：复用原音频时 generateAudio=false
6. **小于最小时长按支持时长生成后裁回**：例如5秒生成后FFmpeg裁回精确时长
7. **不暴露底层实现**：前端不显示 OpenCV/Whisper/Provider内部字段/置信度调试信息
8. **提示词以正向目标为主**：禁止项使用独立结构化字段，不污染最终提示词
9. **每镜只允许一个主生成策略**：同一镜可保留 hook 叙事作用，但不重复生成

## 确认门

用户确认必须一次性展示以下内容（不新增人工确认节点）：
- 镜头统计：总镜头数、生成/复用/新增/混剪镜头数
- 缺少状态图：`missing_reference_states` 列表
- PicoSpark 生图任务数（产品状态参考图补图）
- PicoSpark 视频任务数（逐镜生成）
- 画幅：9:16 竖屏
- 音频策略
- 逐镜缩略图：首中尾帧
- 原画面/目标画面
- 保留/替换项
- 可编辑提示词摘要

**只有用户确认后的有效计划才能发生付费任务；取消时 0 POST。**

## 渐进加载

本 SKILL.md 只保留触发、策略路由、公共约束和确认门。
具体规则按需加载 references/ 下的文档：

- `references/contracts.md` — 统一数据协议/Schema 定义
- `references/video-understanding.md` — 视频理解规则
- `references/smart-rewrite.md` — auto_rewrite 详细规则
- `references/strategies/{replace-shot,replace-material,replace-avatar,rewrite-structure,remix-edl,insert-preroll,rebuild-video}.md` — 七种策略详细规则
- `references/{product-state-graph,picospark-generation,ffmpeg-postprocess,async-job-management,quality-control}.md` — 公共能力规则

**Skill 只负责理解、规划和输出统一计划；不在各策略里重复实现 Provider 调用或 FFmpeg。**
