# PicoSpark 视频生成

## 定位

PicoSpark 是图像和视频生成的唯一活动 Provider。
- 图像生成：`modules/providers.py::PicoSparkImageProvider`
- 视频生成：`modules/providers.py::PicoSparkVideoProvider` / `generate_picospark_shot_video`
- 产品状态参考图和镜头视频均走 PicoSpark。

本项目不直接调用 Seedance API。如果 PicoSpark 网关底层使用 Seedance，那是 PicoSpark 内部实现；
本项目只配置、调用和展示 PicoSpark Provider。旧 plan `model=seedance` 兼容映射到 `picospark_video`。

## 适配器

`modules/providers.py` 中的 `PicoSparkVideoProvider`：
- POST `https://picospark.cn/api/generate/video/draft`（单次提交，绝不重试）
- GET `https://picospark.cn/api/generate/tasks/{taskId}`（轮询）
- 生产执行在用户确认后调用真实 PicoSpark API
- 开发/回归测试使用 fake requests / mock，默认不产生费用
- 真实接入时通过环境变量配置 API Key

所有视频生成都通过 `provider_orchestrator` 或 `providers.py` 统一入口调用：
- `get_video_provider(name)` — 获取 provider 实例（活动唯一：picospark_video）
- `compute_idempotency_key()` — 计算统一幂等键
- `persist_shot_job()` / `load_shot_job()` — 任务持久化
- `recover_job()` — POST 超时恢复
- `poll_with_limits()` — 带限制的轮询

**不在策略中直接 POST。**

## 环境变量

```
PICOSPARK_API_KEY             — API 密钥（只从环境变量读取，格式 user_<id>.<secret>）
PICOSPARK_API_URL             — PicoSpark 接口地址（默认 https://picospark.cn）
PICOSPARK_VIDEO_MAX_POLLS     — 异步视频最大轮询次数（默认 120）
PICOSPARK_VIDEO_DEADLINE_SECONDS — 异步视频最长等待秒数（默认 900）
```

**API Key 只能从环境变量读取，不得写入代码/配置/日志/fixture/commit。**

## 默认参数

- 画幅：9:16 竖屏
- 复用原音频时 `generateAudio = false`
- 提交时长 = max(5, ceil(原镜头时长))，最大 15；完成后由 FFmpeg 裁回原时长
- 分辨率：720p

## 幂等与安全

- 一个需生成的镜头最多提交一个付费视频任务
- **rebuild 每镜最多一次 PicoSpark 图片任务**（仅当镜头需要产品出镜时），**严格一次 PicoSpark 视频任务**
- rebuild 的图片任务（产品参考图 `generated_reference_image`）和视频任务都只走 PicoSpark，不调用 Seedance API
- project + plan + variant + shot + generation params 形成稳定幂等键
- taskId、client_request_id、状态、poll_count、deadline 持久化；重启后继续查询同一任务
- POST 超时进入 submission_unknown，没有 taskId 时禁止盲目重提
- 已完成任务复用结果；失败/超时不自动重新 POST
- 轮询有最大次数和绝对截止时间，重启不重置预算
- 首帧/产品状态图缺失时阻断（create POST=0），不得退化成文生视频
