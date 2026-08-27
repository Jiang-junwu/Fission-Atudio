from modules.engine import analyze_video
result = analyze_video('D:/AI/Claude/视频/7.28/clips/shot01_handdrawn_to_live_preview.mp4')
import json
for shot in result.get('storyboard', []):
    print(f"镜头{shot['shot_id']} | {shot['time_range']} | {shot['shot_type']} | {shot['camera_movement']} | {shot['duration']}")
    print(f"  画面: {shot['description'][:100]}")
    print(f"  有人物: {shot['has_person']} | 有产品: {shot['has_product']} | 钩子: {shot['is_hook']} | 情绪: {shot['emotion']}")
    print()
print(f"钩子分析: {result.get('hook_analysis','')[:120]}")
print(f"叙事结构: {result.get('structure','')}")
print(f"节奏: {result.get('rhythm','')}")
print(f"总镜头: {result.get('total_shots')} | 时长: {result.get('video_duration')}s | FPS: {result.get('fps')}")
