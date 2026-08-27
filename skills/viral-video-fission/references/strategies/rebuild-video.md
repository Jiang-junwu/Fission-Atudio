# rebuild — 全片逐镜重制

## 策略说明

对参考视频的全部有效源分镜逐镜重制为新镜头视频。不是只替换某几段，也不是 FFmpeg 混剪。

## 触发方式

- **rebuild 属于用户显式选择的计划级策略**，与 remix 同级，不进入逐镜自动路由
- 用户选择 rebuild 后，整份计划进入全片逐镜重制模式
- 全部有效源镜头使用 `strategy=rebuild`，不再走默认 material/hook/avatar/replace 的逐镜主策略路由

## 输入

- 参考视频（本地/链接/千川私有库）
- 1～N 张产品图（用户无需填写图片用途）

## 输入输出（每镜）

| 字段 | 说明 |
|------|------|
| `strategy` | `rebuild`（主生成策略 primary_strategy） |
| `action` | `generate` |
| `operation` | `rebuild_shot` |
| `provider` | `picospark_video` |
| `estimated_task_count` | `1`（严格一个视频任务） |
| `anchor_frame_asset_id` | 选定锚点帧资产 ID（见两阶段链路） |
| `generated_reference_image_asset_id` | 可选。需要产品出镜时由 PicoSpark 生成的产品参考图资产 ID |

## 两阶段生成链路

每个有效源分镜：

1. **联合分析与锚点选择** — 首/中/尾帧只用于 Gemini 联合分析，不分别生成视频。分析输出精准时间段、画面描述、人物/动作/场景/构图/光线/景别/运镜、产品位置与状态、口播/字幕/音轨和叙事作用。从首/中/尾帧中选择**一个**能最好表达构图、人物动作和产品状态的 `anchor_frame`。
2. **产品参考图生成（条件性）** — 当目标镜头需要出现或替换产品时：锚点帧 + 产品图交给 PicoSpark 生图，生成一张产品已正确进入场景的 `generated_reference_image`。不需要产品出镜的镜头跳过此步，但仍必须生成一条新视频，不能复用原片。
3. **视频生成** — `generated_reference_image`（或锚点帧）+ 该分镜的详细正向视频提示词交给 PicoSpark 生视频。

### 任务计数硬约束

- 每个源分镜**最多一个** PicoSpark 图片任务（仅当需要产品出镜时）
- 每个源分镜**严格一个** PicoSpark 视频任务
- 不得用首/中/尾帧分别生成视频，一个分镜只允许一个付费视频任务

## 时长处理

- 小于 Provider 最小时长时按 5 秒生成，再由 FFmpeg 裁回原分镜精准时长
- 提交时长 = max(5, ceil(原分镜时长)），最大 15

## 音频与字幕

- 默认复用原音频和字幕，`generateAudio=false`
- 用户可以在统一确认门选择重新生成音频/字幕
- 字幕默认 `subtitle_strategy = keep_original`

## 合成

- 最后由 FFmpeg 按原时间线合成
- **rebuild 不改变镜头顺序**，除非用户另行叠加 remix
- 画幅 9:16 竖屏

## 产品状态变化

有加工、粉末、液体等产品状态变化时：
- rebuild **内部读取 ProductStateGraph** 生成正确状态参考图
- 但主策略仍是 `rebuild`，**不再另建第二个付费视频任务**
- 也不把 `primary_strategy` 改为 `material`
- ProductStateGraph 只作为 rebuild 内部状态生成能力，不接管主策略

## 成本统计

单独统计并在确认门展示：
- `estimated_image_task_count` — PicoSpark 预计生图任务数（需要产品出镜的镜头数）
- `estimated_video_task_count` — PicoSpark 预计视频任务数（正常应等于全部可生成的源镜头数）
- `estimated_task_count`（每镜）= 1（视频任务）

## 确认门

rebuild 用户确认时必须一次性展示：
- 总源镜头数、计划重制镜头数、阻断镜头数
- PicoSpark 预计生图任务数（`estimated_image_task_count`）
- PicoSpark 预计视频任务数（`estimated_video_task_count`）；正常应等于全部可生成的源镜头数
- 每镜锚点缩略图、产品图、生成参考图状态、详细提示词摘要、原时长
- 音频/字幕策略、画幅 9:16

**只有确认后才能产生付费 POST；取消为 0 POST。**

## 失败处理

- 分析失败 → `analysis_failed`，保持阻断，不静默复用
- 缺产品图/参考资产 → `needs_input`，保持阻断，不静默复用
- 分析无效/无法判断 → `needs_analysis`，保持阻断
- 这些阻断状态不得伪装为 `reuse_original` 成功
- 生成失败 → `failed`，不回退原片

## 与其他策略的边界

| 策略 | 范围 | 生成方式 |
|------|------|---------|
| **replace** | 只替换用户选中的一个或多个镜头；未选镜头复用原片 | 逐镜生成（选中镜） |
| **rebuild** | 对参考视频全部有效源分镜生成新镜头视频 | 每镜生成一条新视频 |
| **remix** | FFmpeg 重剪，默认不调用视频生成 | 不生成视频 |
| **material** | 单镜产品状态替换 | 单镜生成 |

- **replace 是局部选镜替换**：未选镜头 `action=reuse`，不得写成整片全部生成
- **rebuild 是整片逐镜生成**：全部有效源镜头都生成新视频，不是只替换某几段
- rebuild 不改变镜头顺序；需要改变顺序应叠加 remix
- rebuild 内部产品状态变化用 ProductStateGraph，但主策略不变为 material
