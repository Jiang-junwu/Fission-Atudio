"""完整付费测试：真实 Gemini 分析/提示词、PicoSpark 状态图、PicoSpark 逐镜视频、FFmpeg 合成。

不启动服务器，直接调用后端函数。
输出完整项目到 D:\AI\Claude\视频\爆款学习\素材\测试1
"""
import os
import sys
import json
import time
import shutil
import subprocess as sp
from pathlib import Path

# ============================================================
# 1. 环境配置
# ============================================================
# 绕过代理（proxy 会阻止 API 连接）
for k in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"]:
    os.environ.pop(k, None)
os.environ["NO_PROXY"] = "*"
os.environ["no_proxy"] = "*"

# 从注册表读取 PicoSpark API Key（仅用于状态参考图，绝不打印密钥）
try:
    import winreg
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment")
    pico_key = winreg.QueryValueEx(key, "PICOSPARK_API_KEY")[0]
    winreg.CloseKey(key)
    if pico_key:
        os.environ["PICOSPARK_API_KEY"] = pico_key
except Exception:
    pass


PROJECT_DIR = Path(__file__).parent
sys.path.insert(0, str(PROJECT_DIR))

# 测试素材
SOURCE_VIDEO = r"D:\AI\Claude\视频\爆款学习\素材\微信视频2026-08-19_184045_582.mp4"
PRODUCT_IMAGE = r"D:\AI\Claude\视频\爆款学习\素材\huaban-6993327159.png"
OUTPUT_ROOT = Path(r"D:\AI\Claude\视频\爆款学习\素材\测试1")

# 如果输出目录非空，使用时间戳子目录
if OUTPUT_ROOT.exists() and any(OUTPUT_ROOT.iterdir()):
    ts = time.strftime("%Y%m%d_%H%M%S")
    OUTPUT_ROOT = OUTPUT_ROOT / f"run_{ts}"
OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

print(f"[配置] 输出根目录: {OUTPUT_ROOT}")
print(f"[配置] 源视频: {SOURCE_VIDEO}")
print(f"[配置] 产品图: {PRODUCT_IMAGE}")

# 检查 provider 状态
from modules.providers import (
    PicoSparkImageProvider, PicoSparkVideoProvider,
    GeminiMaterialPromptProvider, OriginTaskImageProvider,
)
pico = PicoSparkImageProvider()
pico_video = PicoSparkVideoProvider()
gemini = GeminiMaterialPromptProvider()
origin = OriginTaskImageProvider()
print(f"[Provider] PicoSpark: {pico.status()['available']}")
print(f"[Provider] PicoSpark Video: {pico_video.status()['available']} ({pico_video.status().get('reason', '')})")
print(f"[Provider] Gemini: {gemini.status()['available']}")
print(f"[Provider] OriginTask: {origin.status()['available']}")

# ============================================================
# 2. 导入素材为受控资产
# ============================================================
import server as srv

# 注册源视频为受控资产
source_asset = srv._register_canvas_asset_from_local(SOURCE_VIDEO)
if not source_asset:
    print("[错误] 源视频注册失败")
    sys.exit(1)
source_token = "/asset:" + source_asset["asset_id"]
source_local = str(Path(SOURCE_VIDEO))
print(f"[导入] 源视频受控资产: {source_token}")

# 注册产品图为受控资产
product_asset = srv._register_canvas_image_from_local(PRODUCT_IMAGE)
if not product_asset:
    print("[错误] 产品图注册失败")
    sys.exit(1)
product_token = "/asset:" + product_asset["asset_id"]
product_local = product_asset["save_path"]
print(f"[导入] 产品图受控资产: {product_token}")

# ============================================================
# 3. 视频拆解分析（真实 Gemini）
# ============================================================
print("\n[3] 开始视频拆解分析（真实 Gemini）...")
from modules import engine

t0 = time.time()
try:
    analysis = engine.analyze_video(source_local)
    storyboard = analysis.get("storyboard", [])
    print(f"[分析] 完成，耗时 {time.time()-t0:.1f}s，镜头数: {len(storyboard)}")
    print(f"[分析] 视频时长: {analysis.get('video_duration', 0)}s, fps: {analysis.get('fps', 0)}")
    print(f"[分析] 降级: {'是' if analysis.get('degraded') else '否'}")
except Exception as e:
    print(f"[分析] 失败: {e}")
    import traceback; traceback.print_exc()
    sys.exit(1)

# 保存 storyboard 和完整分析结果
storyboard_path = OUTPUT_ROOT / "storyboard.json"
with open(storyboard_path, "w", encoding="utf-8") as f:
    json.dump(storyboard, f, ensure_ascii=False, indent=2)
print(f"[分析] storyboard 已保存: {storyboard_path}")

analysis_path = OUTPUT_ROOT / "analysis_full.json"
with open(analysis_path, "w", encoding="utf-8") as f:
    json.dump(analysis, f, ensure_ascii=False, indent=2)
print(f"[分析] 完整分析已保存: {analysis_path}")

# ============================================================
# 4. 构建原料分镜计划
# ============================================================
print("\n[4] 构建原料分镜计划...")
from modules import fission

# 推断目标产品/原料名称：用 Gemini 多模态分析产品图，不硬编码
from modules.providers import analyze_product_image
product_analysis = analyze_product_image(product_local)
if product_analysis.get("status") != "ok":
    print(f"[错误] 产品图分析失败：{product_analysis.get('message', '')}")
    sys.exit(1)
target_material = product_analysis["target_name"]
entity_mode = product_analysis["entity_mode"]
print(f"[分析] 目标产品：{target_material}（{entity_mode}），置信度 {product_analysis.get('confidence', 0):.2f}")

material_profile = {
    "source_material": "",  # 从 storyboard 推断
    "target_material": target_material,
    "replacement_subject_mode": entity_mode,
    "target_visual_traits": product_analysis.get("visual_traits", ""),
    "product_analysis_provenance": {
        "analysis_provider": product_analysis.get("analysis_provider", ""),
        "analysis_model": product_analysis.get("analysis_model", ""),
        "confidence": product_analysis.get("confidence", 0),
        "category": product_analysis.get("category", ""),
    },
    "requested_image_provider": "picospark",
    "state_reference_images": {
        "raw": product_local,  # 产品图作为 raw 状态参考
    },
}

try:
    plan = fission.build_fission_plan(
        storyboard,
        strategy="material",
        count=1,
        model="picospark_video",
        source_video_path=source_local,
        reference_image_path=product_local,
        material_profile=material_profile,
        report=analysis,
    )
    # 用 Gemini 生成原料替换提示词
    from modules.providers import enrich_material_plan_prompts
    gemini_warnings = enrich_material_plan_prompts(plan)
    if gemini_warnings:
        print(f"[计划] Gemini 提示词生成警告: {gemini_warnings}")
    print(f"[计划] plan_id: {plan['plan_id']}")
    print(f"[计划] 策略: {plan['strategy']}")
    print(f"[计划] 镜头数: {plan['execution_estimate']['total_clips']}")
    print(f"[计划] 生成镜头: {plan['execution_estimate']['generated_clips']}")
    print(f"[计划] 复用镜头: {plan['execution_estimate']['reused_clips']}")
    print(f"[计划] 待确认: {plan['execution_estimate']['needs_confirmation']}")
except Exception as e:
    print(f"[计划] 构建失败: {e}")
    import traceback; traceback.print_exc()
    sys.exit(1)

# 保存 fission plan
plan_path = OUTPUT_ROOT / "fission_plan.json"
with open(plan_path, "w", encoding="utf-8") as f:
    json.dump(plan, f, ensure_ascii=False, indent=2)
print(f"[计划] 已保存: {plan_path}")

# ============================================================
# 5. 生成所需状态参考图（真实 Gemini + PicoSpark）
# ============================================================
print("\n[5] 检查并生成所需状态参考图...")

material_profile = plan.get("material_profile", {})
state_refs = material_profile.get("state_reference_images", {})
needed_states = []

# 检查每个 generate_replace 镜头需要哪些状态
for variant in plan.get("variants", []):
    for shot in variant.get("timeline", []):
        if shot.get("operation") in fission.GENERATED_OPERATIONS and not shot.get("needs_confirmation"):
            ref_keys = shot.get("required_reference_states") or []
            for rk in ref_keys:
                if rk not in state_refs or not Path(state_refs[rk]).is_file():
                    if rk not in needed_states:
                        needed_states.append(rk)

if needed_states:
    print(f"[状态图] 需要生成: {needed_states}")
    # 使用 Gemini 生成提示词 + PicoSpark 生成图片
    from modules.providers import generate_state_reference_prompt_strict

    for state in needed_states:
        if state in ("raw", "feeding"):
            # raw/feeding 使用产品图
            state_refs[state] = product_local
            continue

        target_state_label = material_profile.get("target_state_labels", {}).get(
            state, f"{target_material}{state}"
        )
        source_material = material_profile.get("source_material", "原料")

        # Gemini 生成提示词
        print(f"[状态图] {state}: 调用 Gemini 生成提示词...")
        prompt_result = generate_state_reference_prompt_strict(
            state, source_material, target_material, target_state_label, ""
        )
        if prompt_result.get("status") != "ok":
            print(f"[状态图] {state}: Gemini 失败 - {prompt_result.get('message', '')}")
            continue

        gen_prompt = prompt_result["generation_prompt"]
        print(f"[状态图] {state}: 提示词长度 {len(gen_prompt)}")

        # PicoSpark 生成图片
        print(f"[状态图] {state}: 调用 PicoSpark 生成图片...")
        gen_result = pico.generate(gen_prompt, "1024x1024", product_local, 120)
        if gen_result.get("status") != "ok":
            print(f"[状态图] {state}: PicoSpark 失败 - {gen_result.get('message', '')}")
            continue

        state_image_path = gen_result["image_path"]
        # 保存状态图到输出目录
        state_image_dest = OUTPUT_ROOT / f"state_ref_{state}.png"
        shutil.copy2(state_image_path, state_image_dest)
        state_refs[state] = str(state_image_dest)
        print(f"[状态图] {state}: 已生成 {state_image_dest}")
else:
    print("[状态图] 无需额外生成")

# 更新 plan 中的状态参考图
material_profile["state_reference_images"] = state_refs
plan["material_profile"] = material_profile

# ============================================================
# 6. 执行逐镜渲染（真实 PicoSpark Video + FFmpeg）
# ============================================================
print("\n[6] 执行逐镜渲染...")

from modules import fission_renderer
from modules.fission_renderer import render_plan, probe_media, validate_segment

# 检查源视频信息
source_media = probe_media(source_local)
print(f"[渲染] 源视频: {source_media['width']}x{source_media['height']}, "
      f"{source_media['fps']}fps, {source_media['duration']}s, "
      f"audio={'yes' if source_media['has_audio'] else 'no'}")

# 使用 strict_no_fallback 模式渲染
render_output = OUTPUT_ROOT / "render"
render_output.mkdir(parents=True, exist_ok=True)

# 生成函数：复用 server.py 的正式 provider wiring（_canvas_setup_providers），
# 不得自建绕过 keyframe_preprocess 的 generate_video wrapper。
# _canvas_setup_providers 返回的 generate_multimodal_clip 会为每个待替换镜头
# 同时传入产品图和该镜头受控 ref_clip（reference_video_path），并构建
# keyframe_preprocess（PicoSpark 关键帧编辑 + PicoSpark 异步视频链路）。
generate_clip, generate_multimodal_clip, provider_meta = srv._canvas_setup_providers(plan)
print(f"[网关] 选择: {provider_meta.get('actual_provider', '')} (model={provider_meta.get('actual_model', '')})")


def on_progress(update):
    print(f"  [进度] {update.get('progress', 0):.0f}% - {update.get('message', '')}")

t0 = time.time()
try:
    result = render_plan(
        plan,
        generate_fn=generate_clip,
        generate_multimodal_fn=generate_multimodal_clip,
        on_progress=on_progress,
        strict_no_fallback=True,
        output_root=str(render_output),
    )
    elapsed = time.time() - t0
    print(f"\n[渲染] 完成，耗时 {elapsed:.1f}s")
    print(f"[渲染] 总状态: {result['status']}")
    print(f"[渲染] 成功: {result['success_count']}, 失败: {result.get('failed_count', 0)}")

    for item in result.get("results", []):
        print(f"  版本{item.get('variant_id')}: status={item.get('status')}, "
              f"generated={item.get('generated_success', 0)}/{item.get('generated_clips', 0)}, "
              f"fallback={item.get('fallback_clips', 0)}")
        if item.get("video_path"):
            media = probe_media(item["video_path"])
            print(f"    master: {media['width']}x{media['height']}, "
                  f"{media['fps']}fps, {media['duration']}s, "
                  f"audio={'yes' if media['has_audio'] else 'no'}")
            print(f"    path: {item['video_path']}")

        # per-shot 详情
        for shot_meta in item.get("shots", []):
            print(f"    镜头{shot_meta['shot_id']}: {shot_meta['processing']} "
                  f"{shot_meta['start_time']:.2f}s-{shot_meta['end_time']:.2f}s "
                  f"status={shot_meta['status']} "
                  f"provider={shot_meta.get('provider', '')} "
                  f"fallback={shot_meta.get('fallback', False)}")

except Exception as e:
    print(f"[渲染] 失败: {e}")
    import traceback; traceback.print_exc()

# 保存渲染结果
render_result_path = OUTPUT_ROOT / "render_result.json"
with open(render_result_path, "w", encoding="utf-8") as f:
    # 移除本机绝对路径用于安全存储
    safe_result = json.loads(json.dumps(result, ensure_ascii=False, default=str))
    json.dump(safe_result, f, ensure_ascii=False, indent=2)

# ============================================================
# 7. 合成最终视频（FFmpeg，复用原音轨）
# ============================================================
print("\n[7] 合成最终视频...")

# 找到成功的渲染结果
master_video = None
for item in result.get("results", []):
    if item.get("status") == "ok" and item.get("video_path"):
        master_video = item["video_path"]
        break

if master_video and Path(master_video).is_file():
    # 复制 master 到输出目录
    master_dest = OUTPUT_ROOT / "master.mp4"
    shutil.copy2(master_video, master_dest)
    print(f"[合成] master 已复制: {master_dest}")

    # 校验 master
    master_media = probe_media(master_dest)
    print(f"[合成] master 校验: {master_media['width']}x{master_media['height']}, "
          f"{master_media['fps']}fps, {master_media['duration']}s, "
          f"audio={'yes' if master_media['has_audio'] else 'no'}, "
          f"video={'yes' if master_media['has_video'] else 'no'}")
else:
    print("[合成] 无可用 master 视频（渲染未成功）")
    master_dest = None

# ============================================================
# 8. 生成 manifest.json 和验收报告
# ============================================================
print("\n[8] 生成 manifest 和验收报告...")

# 收集所有段信息
segments_info = []
for item in result.get("results", []):
    for shot_meta in item.get("shots", []):
        seg_info = {
            "shot_id": shot_meta["shot_id"],
            "start_time": shot_meta["start_time"],
            "end_time": shot_meta["end_time"],
            "duration": shot_meta["duration"],
            "processing": shot_meta["processing"],
            "status": shot_meta["status"],
            "source": shot_meta["source"],
            "fallback": shot_meta.get("fallback", False),
            "provider": shot_meta.get("provider", ""),
            "mode": shot_meta.get("mode", ""),
            # 真实 provenance：actual_provider/actual_model + 场景/编辑关键帧路径
            "actual_provider": shot_meta.get("actual_provider", ""),
            "actual_model": shot_meta.get("actual_model", ""),
            "scene_frame_path": os.path.basename(shot_meta.get("scene_frame_path", "")) if shot_meta.get("scene_frame_path") else "",
            "edited_keyframe_path": os.path.basename(shot_meta.get("edited_keyframe_path", "")) if shot_meta.get("edited_keyframe_path") else "",
            "preprocess_provider": shot_meta.get("preprocess_provider", ""),
            "state_references": [os.path.basename(r) for r in shot_meta.get("state_references", [])],
            "required_reference_states": shot_meta.get("required_reference_states", []),
            "segment_path": os.path.basename(shot_meta.get("segment_path", "")) if shot_meta.get("segment_path") else "",
        }
        segments_info.append(seg_info)

# 统计
replace_total = sum(1 for s in segments_info if s["processing"] == "generate_replace")
replace_success = sum(1 for s in segments_info if s["processing"] == "generate_replace" and s["status"] == "ok")
reuse_total = sum(1 for s in segments_info if s["processing"] == "reuse_original")
fallback_count = sum(1 for s in segments_info if s.get("fallback", False))

# Provider provenance
provider_provenance = []
for s in segments_info:
    if s["processing"] == "generate_replace" and (s.get("provider") or s.get("actual_provider")):
        provider_provenance.append({
            "shot_id": s["shot_id"],
            "provider": s.get("provider", ""),
            "actual_provider": s.get("actual_provider", ""),
            "actual_model": s.get("actual_model", ""),
            "mode": s.get("mode", ""),
            "scene_frame_path": s.get("scene_frame_path", ""),
            "edited_keyframe_path": s.get("edited_keyframe_path", ""),
            "preprocess_provider": s.get("preprocess_provider", ""),
        })

manifest = {
    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    "output_root": str(OUTPUT_ROOT),
    "source_video": SOURCE_VIDEO,
    "product_image": PRODUCT_IMAGE,
    "source_media": source_media,
    "master_media": master_media if master_dest else None,
    "storyboard_shots": len(storyboard),
    "plan": {
        "plan_id": plan["plan_id"],
        "strategy": plan["strategy"],
        "model": plan["model"],
    },
    "providers": {
        "picospark": pico.status(),
        "gemini": gemini.status(),
        "origintask": origin.status(),
    },
    "segments": segments_info,
    "statistics": {
        "replace_shot_total": replace_total,
        "replace_shot_success": replace_success,
        "reuse_shot_count": reuse_total,
        "fallback_count": fallback_count,
        "total_shots": len(segments_info),
    },
    "provider_provenance": provider_provenance,
    "render_status": result.get("status"),
    "render_success_count": result.get("success_count"),
    "render_failed_count": result.get("failed_count"),
    "state_reference_images": {k: os.path.basename(v) for k, v in state_refs.items() if v},
    "strict_no_fallback": True,
}

manifest_path = OUTPUT_ROOT / "manifest.json"
with open(manifest_path, "w", encoding="utf-8") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=2)
print(f"[manifest] 已保存: {manifest_path}")

# 验收报告
# 硬化验收：每条 generate_replace 镜头必须带真实 provenance 与关键帧路径
gen_shots = [s for s in segments_info if s["processing"] == "generate_replace"]
gen_ok_shots = [s for s in gen_shots if s["status"] == "ok"]
missing_provenance = [s for s in gen_ok_shots if not s.get("actual_provider")]
missing_keyframes = [s for s in gen_ok_shots
                     if material_profile.get("replacement_subject_mode") == "product_object"
                     and not s.get("edited_keyframe_path")]
# master 时长与源片接近（容差 1.5s）
duration_close = bool(
    master_dest and source_media.get("duration")
    and master_media.get("duration")
    and abs(master_media["duration"] - source_media["duration"]) <= 1.5
)
# product_object 实体确认
is_product_object = material_profile.get("replacement_subject_mode") == "product_object"

acceptance = {
    "test_name": "原料分镜替换完整链路付费测试",
    "test_date": time.strftime("%Y-%m-%d %H:%M:%S"),
    "source_video": SOURCE_VIDEO,
    "output_root": str(OUTPUT_ROOT),
    "strict_no_fallback": True,
    "source": {
        "duration": source_media["duration"],
        "resolution": f"{source_media['width']}x{source_media['height']}",
        "fps": source_media["fps"],
        "has_video": source_media["has_video"],
        "has_audio": source_media["has_audio"],
    },
    "master": {
        "duration": master_media["duration"] if master_dest else 0,
        "resolution": f"{master_media['width']}x{master_media['height']}" if master_dest else "N/A",
        "fps": master_media["fps"] if master_dest else 0,
        "has_video": master_media["has_video"] if master_dest else False,
        "has_audio": master_media["has_audio"] if master_dest else False,
        "path": str(master_dest) if master_dest else "",
        "decodable": bool(master_dest and master_media.get("has_video")),
        "duration_close_to_source": duration_close,
    },
    "replacement": {
        "total_shots": replace_total,
        "successful_shots": replace_success,
        "all_succeeded": replace_total == replace_success,
        "fallback_count": fallback_count,
        "fallback_zero": fallback_count == 0,
        "real_generated_count_gt_zero": replace_success > 0,
    },
    "reuse": {
        "reuse_shot_count": reuse_total,
        "provenance": "人物/人脸/非产品镜头原片复用（only_replace_product）",
    },
    "per_shot": segments_info,
    "per_shot_provenance": {
        "generate_replace_total": len(gen_shots),
        "generate_replace_ok": len(gen_ok_shots),
        "missing_actual_provider": [s["shot_id"] for s in missing_provenance],
        "missing_edited_keyframe": [s["shot_id"] for s in missing_keyframes],
    },
    "product_object_entity": is_product_object,
    "state_references": {k: os.path.basename(v) for k, v in state_refs.items() if v},
    "provider_provenance": provider_provenance,
    "render_status": result.get("status"),
    "acceptance_passed": (
        result.get("status") == "ok"
        and replace_total == replace_success
        and replace_total > 0
        and fallback_count == 0
        and (not master_dest or master_media.get("has_video"))
        and duration_close
        and bool(target_material) and target_material not in ("", "目标原料", "未知", "unknown")
        and (not source_media.get("has_audio") or (master_dest and master_media.get("has_audio")))
        and not missing_provenance
        and (not is_product_object or not missing_keyframes)
    ),
    "issues": [],
}

if result.get("status") != "ok":
    acceptance["issues"].append(f"渲染状态非 ok: {result.get('status')}")
if fallback_count > 0:
    acceptance["issues"].append(f"存在 {fallback_count} 个 fallback（应为 0）")
if replace_total == 0:
    acceptance["issues"].append("replace_total=0：没有识别到可替换的产品/原料镜头，计划无效")
if replace_success == 0:
    acceptance["issues"].append("replace_success=0：无任何真实生成成功的替换镜头")
if replace_total != replace_success:
    acceptance["issues"].append(f"生成镜头未全部成功：{replace_success}/{replace_total}")
if not target_material or target_material in ("目标原料", "未知", "unknown"):
    acceptance["issues"].append(f"target_name 无效：'{target_material}'")
if master_dest and source_media.get("has_audio") and not master_media.get("has_audio"):
    acceptance["issues"].append("master 缺少原音轨（源片含音频但合成产物无音轨）")
if master_dest and not duration_close:
    acceptance["issues"].append(
        f"master 时长 {master_media['duration']}s 与源片 {source_media['duration']}s 偏差超 1.5s")
if missing_provenance:
    acceptance["issues"].append(
        f"生成镜头缺少 actual_provider provenance：{[s['shot_id'] for s in missing_provenance]}")
if is_product_object and missing_keyframes:
    acceptance["issues"].append(
        f"product_object 生成镜头缺少 edited_keyframe_path：{[s['shot_id'] for s in missing_keyframes]}")

acceptance_path = OUTPUT_ROOT / "acceptance_report.json"
with open(acceptance_path, "w", encoding="utf-8") as f:
    json.dump(acceptance, f, ensure_ascii=False, indent=2)
print(f"[验收] 报告已保存: {acceptance_path}")
print(f"[验收] 通过: {acceptance['acceptance_passed']}")
if acceptance["issues"]:
    print(f"[验收] 问题: {acceptance['issues']}")

# ============================================================
# 9. 复制源素材引用
# ============================================================
print("\n[9] 复制源素材引用...")
source_copy = OUTPUT_ROOT / "source_video.mp4"
shutil.copy2(SOURCE_VIDEO, source_copy)
print(f"[素材] 源视频已复制: {source_copy}")

product_copy = OUTPUT_ROOT / "product_image.png"
shutil.copy2(PRODUCT_IMAGE, product_copy)
print(f"[素材] 产品图已复制: {product_copy}")

# ============================================================
# 10. 保存画布项目元数据
# ============================================================
print("\n[10] 保存画布项目/模板元数据...")

canvas_project = {
    "project_id": "paid_test_" + str(int(time.time())),
    "name": "原料分镜替换付费测试",
    "created_at": int(time.time()),
    "source_video_token": source_token,
    "product_image_token": product_token,
    "plan_id": plan["plan_id"],
    "storyboard": storyboard,
    "fission_plan_id": plan["plan_id"],
    "render_result_status": result.get("status"),
    "output_root": str(OUTPUT_ROOT),
}

canvas_project_path = OUTPUT_ROOT / "canvas_project.json"
with open(canvas_project_path, "w", encoding="utf-8") as f:
    json.dump(canvas_project, f, ensure_ascii=False, indent=2)
print(f"[画布] 项目元数据已保存: {canvas_project_path}")

# 项目视频库
video_library = {
    "project_id": canvas_project["project_id"],
    "entries": [{
        "entry_id": "v1_" + str(int(time.time())),
        "version": 1,
        "created_at": int(time.time()),
        "source": source_token,
        "plan_id": plan["plan_id"],
        "storyboard": storyboard,
        "fission_plan": {"plan_id": plan["plan_id"], "strategy": plan["strategy"]},
        "segments": segments_info,
        "master": master_dest.name if master_dest else "",
        "master_media": master_media if master_dest else None,
        "timeline": [{"shot_id": s["shot_id"], "start_time": s["start_time"],
                       "end_time": s["end_time"], "duration": s["duration"],
                       "processing": s["processing"], "status": s["status"]}
                      for s in segments_info],
        "audio_policy": "keep_original",
        "provider_provenance": provider_provenance,
        "compose_status": "ok" if master_dest else "failed",
        "provider_status": "real_provider",
        "fallback_count": fallback_count,
        "replace_shot_total": replace_total,
        "replace_shot_success": replace_success,
        "reuse_shot_count": reuse_total,
    }],
}

video_lib_path = OUTPUT_ROOT / "video_library.json"
with open(video_lib_path, "w", encoding="utf-8") as f:
    json.dump(video_library, f, ensure_ascii=False, indent=2)
print(f"[视频库] 已保存: {video_lib_path}")

# Provider 日志（脱敏）
provider_log = {
    "picospark": {"available": pico.status()["available"], "calls": []},
    "picospark_video": {"available": pico_video.status()["available"], "calls": []},
    "gemini": {"available": gemini.status()["available"], "calls": []},
    "origintask": {"available": origin.status()["available"], "calls": []},
}

# 从渲染结果中提取真实 provider 调用信息（按 provenance 记录，不得伪造）
for item in result.get("results", []):
    for shot_meta in item.get("shots", []):
        if shot_meta.get("processing") != "generate_replace":
            continue
        # PicoSpark 关键帧预处理调用：仅当 preprocess_provider=picospark 或
        # edited_keyframe_path 存在时记录（真实 provenance，不伪造）
        pp = shot_meta.get("preprocess_provider", "")
        edited_kf = shot_meta.get("edited_keyframe_path", "")
        if pp == "picospark" or edited_kf:
            provider_log["picospark"]["calls"].append({
                "shot_id": shot_meta["shot_id"],
                "status": "ok" if edited_kf else "error",
                "scene_frame_path": os.path.basename(shot_meta.get("scene_frame_path", "")) if shot_meta.get("scene_frame_path") else "",
                "edited_keyframe_path": os.path.basename(edited_kf) if edited_kf else "",
                "failure_stage": shot_meta.get("failure_stage", ""),
            })
        # 视频生成调用：按 actual_provider 归类，记录实际 provider/model
        actual_provider = shot_meta.get("actual_provider", "") or shot_meta.get("provider", "")
        actual_model = shot_meta.get("actual_model", "")
        call_entry = {
            "shot_id": shot_meta["shot_id"],
            "status": shot_meta["status"],
            "actual_provider": actual_provider,
            "actual_model": actual_model,
            "mode": shot_meta.get("mode", ""),
            "failure_stage": shot_meta.get("failure_stage", ""),
        }
        if "picospark" in actual_provider:
            provider_log["picospark_video"]["calls"].append(call_entry)
        elif "origintask" in actual_provider:
            provider_log["origintask"]["calls"].append(call_entry)

provider_log_path = OUTPUT_ROOT / "provider_log.json"
with open(provider_log_path, "w", encoding="utf-8") as f:
    json.dump(provider_log, f, ensure_ascii=False, indent=2)
print(f"[日志] Provider 日志已保存: {provider_log_path}")

# ============================================================
# 汇总
# ============================================================
print("\n" + "=" * 60)
print("完整付费测试汇总")
print("=" * 60)
print(f"输出根目录: {OUTPUT_ROOT}")
print(f"源视频: {source_media['duration']}s, {source_media['width']}x{source_media['height']}")
print(f"渲染状态: {result.get('status')}")
print(f"替换镜头: {replace_success}/{replace_total} 成功")
print(f"复用原片: {reuse_total} 镜头")
print(f"回退数: {fallback_count} (应为 0)")
print(f"验收通过: {acceptance['acceptance_passed']}")
if master_dest:
    print(f"最终成片: {master_dest}")
    print(f"成片校验: {master_media['width']}x{master_media['height']}, "
          f"{master_media['fps']}fps, {master_media['duration']}s, "
          f"video={'yes' if master_media['has_video'] else 'no'}, "
          f"audio={'yes' if master_media['has_audio'] else 'no'}")
print("\n输出文件:")
for f in sorted(OUTPUT_ROOT.iterdir()):
    print(f"  {f.name} ({f.stat().st_size} bytes)")
print("=" * 60)
