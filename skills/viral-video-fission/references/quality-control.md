# 质量控制 (QC)

## 定位

QC 是生成流程的最后阶段，在 EDITING → QUALITY_CHECKING → COMPLETED 之间执行。

## 检查项

1. **视频存在**：输出文件包含视频流
2. **音频符合策略**：
   - `reuse_original` → 有音频流
   - `mute` → 无音频流或静音
3. **时长误差**：|实际时长 - 预期时长| ≤ 1.0s
4. **分辨率**：符合目标（默认 720×1280 竖屏）
5. **画面一致性**：产品外观/颜色/Logo 在所有镜头中一致
6. **字幕安全区**：字幕不超出安全区
7. **无水印/乱码**：禁止生成无关品牌、水印和乱码

## 结果状态

- 全部通过 → `COMPLETED`
- 部分失败 → `PARTIAL_SUCCESS`（保留失败镜头状态，不回退原片）
- 全部失败 → `FAILED`
- 用户暂停 → `PAUSED`

## 失败处理

- 失败镜头状态为 `failed`，保留 `failure_reason`
- **不回退原片并标记成功**
- 失败版本存入素材库 `failed_version` 类型

## 素材库归档

QC 通过后，完整成片存入素材库：
- Asset.asset_type = "final_output"
- Asset.project_id, run_id, shot_id, version, source_asset_id 完整记录
