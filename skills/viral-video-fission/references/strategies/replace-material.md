# material — 原料/产品状态分镜替换

## 策略说明

使用 ProductStateGraph 替换全部清晰可见的原料/产品状态镜头。

## 路由优先级

- **product_visible=true 时优先路由 material**，即使该镜位于前 5 秒或 story_role=hook
- 此时保留 story_role=hook 和钩子功能要求，但主执行（primary_strategy）是产品/原料替换
- 钩子叙事作用体现在 positive_generation_target 中，不改变主策略

## 适用场景

- 原料/产品状态变化：完整原料 → 加工 → 粉末/液体/成品
- 需要保持设备/手法/构图不变，只替换原料

## 状态图

ProductStateGraph 定义状态和所需参考图：

| 状态 | 所需参考图 |
|------|-----------|
| raw | raw（整粒） |
| feeding | raw（复用） |
| grinding | raw + powder |
| powder | powder |
| liquid | liquid |
| none | 无 |
| unknown | 无（需人工确认） |

## 关键约束

1. **缺中间状态参考图时先列入 `missing_reference_states`，不能静默复用原片**
2. 禁止用 raw 近似 powder/liquid
3. `precise_multimodal = true` 需要源视频可解码 + 参考图可解码
4. 只替换产品/原料，人脸信息仅用于提示词约束，不阻断生成
5. **产品即使不是主视觉，只要清晰可见就必须进入替换**

## 执行规则

- `operation = replace_material`
- `audio_policy = keep_original`
- 需要源视频裁片（用于关键帧编辑多模态链路）
- 需要产品参考图（needs_image = true）

## 失败处理

- 源视频不可用 → 镜头保持 `needs_input`，不伪装精准替换
- 参考图缺失 → 列入 `missing_reference_states`，不回退原片
