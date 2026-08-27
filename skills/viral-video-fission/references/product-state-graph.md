# 产品状态图 (ProductStateGraph)

## 定义

ProductStateGraph 描述产品从原料到成品的状态变化路径，每个状态对应所需的参考图。

## 多图输入

- 接受 1～N 张产品图，用户无需填写"图片用途"
- 先识别图片内容，再匹配 ProductStateGraph 状态
- 识别后自动关联到对应状态的 `reference_asset_id`

## 状态定义

| 状态 | 说明 | 所需参考图 |
|------|------|-----------|
| raw | 整粒/完整原料 | raw |
| feeding | 倒入/投料 | raw（复用） |
| grinding | 研磨过程 | raw + powder |
| powder | 粉末状态 | powder |
| liquid | 液体/浆状 | liquid |
| none | 无产品可见 | 无 |
| unknown | 不可判定 | 无（需人工确认） |

## 关键约束

1. **禁止用 raw 近似 powder/liquid** — 缺少就保持待确认，不伪装精准替换
2. grinding 状态需要 raw + powder 两种参考图
3. `has_reference = false` 时镜头进入 `needs_input`
4. 参考图不可解码时同样进入待确认
5. **产品即使不是主视觉，只要清晰可见就必须进入替换**

## 补图计划（missing_reference_states）

当 auto_rewrite 检测到 material 策略镜头缺少参考图时：
- 收集所有 `missing_reference_states`（缺失的状态列表）
- 在计划 `warnings` 中列出需补图状态
- 用户确认前必须补齐参考图或选择保留原片
- 补图方式：用户上传对应状态图，或在确认后授权 PicoSpark 生图
- **不得用 raw 冒充 powder/liquid，也不得静默复用含原产品的镜头**

## 素材库分类

产品状态参考图存储在素材库的 `state_reference` 类型下：
- Asset.asset_type = "state_reference"
- Asset.shot_id = 对应镜头
- Asset.run_id = 运行实例
