"""统一 Provider 适配器/编排器。

所有视频 Provider 只能通过本模块调用，不在六个策略中直接 POST。
活动视频 provider 唯一：PicoSpark（picospark_video），通过 modules.providers.PicoSparkVideoProvider。
图片生成走 modules.providers.PicoSparkImageProvider。

旧 plan model=seedance 在调用方（server.py）兼容映射到 picospark_video。

生产执行在用户确认后调用真实 Provider；开发/回归测试使用 fake requests / 注入 fake。

关键设计：
  - 统一幂等键：run_id + plan_version + shot_id + prompt_hash + refs_hash + provider + params_hash
  - 任务持久化：taskId 与 client_request_id 在提交后立即持久化
  - POST 超时后先恢复/查询，不盲目重提
  - 轮询有间隔、最大次数和最长时间；服务重启后可恢复
  - 失败不回退成原片并标记成功
  - API Key 只从环境变量读取，不写入代码/配置/日志/fixture
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import threading
import time
import uuid

# ============================================================
# 统一幂等键
# ============================================================

def compute_idempotency_key(
    run_id: str,
    plan_version: int,
    shot_id: str,
    prompt: str,
    refs: list,
    provider: str,
    params: dict,
) -> str:
    """计算统一幂等键。

    幂等键至少包含：run_id + plan_version + shot_id + prompt_hash + refs_hash + provider + params_hash
    返回 SHA-256 hex digest。
    """
    prompt_hash = hashlib.sha256(str(prompt or "").encode("utf-8")).hexdigest()[:16]
    refs_hash = hashlib.sha256(
        json.dumps(sorted(str(r) for r in (refs or [])), ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    params_hash = hashlib.sha256(
        json.dumps(params or {}, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    parts = [
        run_id or "",
        str(plan_version or 1),
    shot_id or "",
        prompt_hash,
        refs_hash,
        provider or "",
        params_hash,
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def compute_param_fingerprint(
    prompt: str,
    ref_asset_id: str,
    time_range: str,
    model: str,
    ratio: str = "9:16",
    duration: int = 5,
    resolution: str = "720p",
    audio: str = "keep_original",
    source_material: str = "",
    target_material: str = "",
) -> str:
    """计算生成参数指纹（兼容 server.py 现有 _compute_param_fingerprint 的语义）。"""
    parts = [
        str(prompt or ""),
        str(ref_asset_id or ""),
        str(time_range or ""),
        str(model or ""),
        str(ratio or "9:16"),
        str(duration or 5),
        str(resolution or "720p"),
        str(audio or "keep_original"),
        str(source_material or ""),
        str(target_material or ""),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


# ============================================================
# 视频生成 Provider 抽象基类
# ============================================================

class VideoProvider:
    """视频生成 provider 抽象基类。所有视频 provider 实现此接口。"""

    name = "base"

    def status(self) -> dict:
        """返回 provider 可用性：{available, reason, provider, model}"""
        raise NotImplementedError

    def submit(self, prompt: str, first_frame_path: str = "", timeout: int = 0, params: dict | None = None) -> dict:
        """提交视频生成任务。返回 {status, taskId, submission_state, error}。

        submission_state:
          - "submitted": 拿到 taskId
          - "submission_unknown": 超时/连接错误/5xx/畸形响应（无 taskId）—— 不得再次 POST
          - "failed": 明确 4xx 失败（也不重提）
        """
        raise NotImplementedError

    def poll(self, task_id: str, timeout: int = 0) -> dict:
        """轮询任务状态。返回 {status, result_url, error}。"""
        raise NotImplementedError

    def build_payload(self, prompt: str, first_frame_path: str = "", params: dict | None = None) -> dict:
        """构建提交 payload。不包含密钥。"""
        raise NotImplementedError


# ============================================================
# 兼容工具
# ============================================================

def _compute_submit_duration(original_duration):
    """计算提交时长：max(5, ceil(原镜头时长))，最大 15。"""
    try:
        d = float(original_duration or 0)
    except (TypeError, ValueError):
        d = 0.0
    submit_dur = max(5, math.ceil(d))
    return min(submit_dur, 15)


# ============================================================
# Provider 注册表
# ============================================================

_PROVIDER_REGISTRY: dict[str, type[VideoProvider]] = {}
_PROVIDER_INSTANCES: dict[str, VideoProvider] = {}
_REGISTRY_LOCK = threading.Lock()


def register_video_provider(name: str, cls: type[VideoProvider]):
    """注册视频 provider 类。"""
    with _REGISTRY_LOCK:
        _PROVIDER_REGISTRY[name] = cls
        _PROVIDER_INSTANCES.pop(name, None)  # 清除旧实例缓存


def get_video_provider(name: str) -> VideoProvider | None:
    """按名称获取视频 provider 实例（单例缓存）。"""
    with _REGISTRY_LOCK:
        if name not in _PROVIDER_REGISTRY:
            return None
        if name not in _PROVIDER_INSTANCES:
            _PROVIDER_INSTANCES[name] = _PROVIDER_REGISTRY[name]()
        return _PROVIDER_INSTANCES[name]


def list_video_providers() -> list:
    """列出所有已注册的视频 provider 名称。"""
    with _REGISTRY_LOCK:
        return sorted(_PROVIDER_REGISTRY.keys())


def provider_status(name: str) -> dict | None:
    """查询指定 provider 的可用性状态。"""
    p = get_video_provider(name)
    return p.status() if p else None


def all_provider_status() -> dict:
    """查询所有已注册 provider 的状态。"""
    result = {}
    for name in list_video_providers():
        s = provider_status(name)
        if s:
            result[name] = s
    return result


# 注册内置 provider
# PicoSpark 延迟导入，避免循环依赖
def _register_builtin_providers():
    """注册内置视频 provider。活动 provider 唯一：PicoSpark。"""
    # PicoSpark（延迟注册：避免在 providers.py 不可用时崩溃）
    try:
        # PicoSparkVideoProvider 不是 VideoProvider 子类，
        # 但接口兼容（submit/poll/status），用适配器包装
        from modules.providers import PicoSparkVideoProvider as _PSVP
        # 创建一个适配器类，继承 VideoProvider 并委托给 PicoSparkVideoProvider
        class _PicoSparkVideoAdapter(VideoProvider):
            name = "picospark_video"

            def __init__(self):
                self._inner = _PSVP()

            def status(self):
                return self._inner.status()

            def build_payload(self, prompt, first_frame_path="", params=None):
                return self._inner.build_payload(prompt, first_frame_path)

            def submit(self, prompt, first_frame_path="", timeout=0, params=None):
                return self._inner.submit(prompt, first_frame_path, timeout)

            def poll(self, task_id, timeout=0):
                return self._inner.poll(task_id, timeout)

        register_video_provider("picospark_video", _PicoSparkVideoAdapter)
    except Exception:
        pass  # PicoSpark 注册失败时保持空注册表


_register_builtin_providers()


# ============================================================
# 统一任务持久化
# ============================================================

def _jobs_dir() -> str:
    """统一任务持久化目录，与 server.py CANVAS_SHOT_JOB_DIR 同一权威来源。

    不再使用 output/shot_jobs 第二套目录；所有 persist/find/recover 都指向
    server.py 的 temp/canvas_shot_jobs，确保只有一套互相通的 job JSON。
    """
    _app_data = os.environ.get("APP_DATA_DIR", "").strip()
    base = _app_data if _app_data else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    d = os.path.join(base, "temp", "canvas_shot_jobs")
    os.makedirs(d, exist_ok=True)
    return d


def _job_record_path(job_id: str) -> str:
    return os.path.join(_jobs_dir(), f"{job_id}.json")


def _atomic_write_json(path: str, data: dict):
    """原子写入 JSON：先写 .tmp，验证后替换。Windows 兼容。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    # 验证
    with open(tmp, "r", encoding="utf-8") as f:
        json.load(f)
    try:
        os.replace(tmp, path)
    except OSError:
        # Windows 可能因文件锁导致 os.replace 失败，回退到直接写入
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            os.remove(tmp)
        except OSError:
            pass


def persist_shot_job(job_data: dict) -> str:
    """持久化 shot job 到磁盘。返回 job_id。"""
    job_id = job_data.get("job_id") or uuid.uuid4().hex
    job_data["job_id"] = job_id
    job_data["updated_at"] = int(time.time())
    if "created_at" not in job_data:
        job_data["created_at"] = job_data["updated_at"]
    path = _job_record_path(job_id)
    job_data["record_path"] = path
    _atomic_write_json(path, job_data)
    return job_id


def load_shot_job(job_id: str) -> dict | None:
    """从磁盘加载 shot job。"""
    path = _job_record_path(job_id)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def find_existing_job(
    project_id: str,
    plan_id: str,
    shot_id: str,
    generation_version: int,
    idempotency_key: str,
) -> dict | None:
    """查找现有 job（幂等检查）。

    扫描 shot_jobs 目录，匹配 (project_id, plan_id, shot_id, generation_version, idempotency_key)。
    返回 job_data 或 None。
    """
    jobs_dir = _jobs_dir()
    if not os.path.isdir(jobs_dir):
        return None
    for fname in os.listdir(jobs_dir):
        if not fname.endswith(".json"):
            continue
        path = os.path.join(jobs_dir, fname)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        if (
            data.get("project_id") == project_id
            and data.get("plan_id") == plan_id
            and data.get("shot_id") == shot_id
            and data.get("generation_version") == generation_version
            and data.get("idempotency_key") == idempotency_key
        ):
            return data
    return None


# ============================================================
# 轮询控制
# ============================================================

DEFAULT_POLL_INTERVAL = 5.0       # 秒
DEFAULT_MAX_POLLS = 120            # 最大轮询次数
DEFAULT_POLL_DEADLINE = 900        # 最长等待秒数


def poll_with_limits(
    provider: VideoProvider,
    task_id: str,
    max_polls: int = DEFAULT_MAX_POLLS,
    poll_deadline: float = DEFAULT_POLL_DEADLINE,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    on_poll: callable = None,
) -> dict:
    """带限制的轮询：有间隔、最大次数和最长时间。

    on_poll: 可选回调，每次轮询后调用 on_poll(poll_count, result) 用于持久化。
    返回最终轮询结果 {status, result_url, error}。
    """
    deadline = time.time() + poll_deadline
    for poll_count in range(1, max_polls + 1):
        if time.time() > deadline:
            return {
                "status": "timeout",
                "result_url": "",
                "error": f"轮询超时：达到最长等待 {poll_deadline} 秒",
                "poll_count": poll_count,
            }
        result = provider.poll(task_id)
        if on_poll:
            try:
                on_poll(poll_count, result)
            except Exception:
                pass
        status = result.get("status", "")
        if status in ("completed", "succeeded", "ok"):
            return result
        if status in ("failed", "error"):
            return result
        # 仍在处理中，等待下一轮
        remaining = deadline - time.time()
        if remaining <= 0:
            return {
                "status": "timeout",
                "result_url": "",
                "error": f"轮询超时：达到最长等待 {poll_deadline} 秒",
                "poll_count": poll_count,
            }
        wait = min(poll_interval, remaining)
        time.sleep(wait)
    # 达到最大轮询次数
    return {
        "status": "timeout",
        "result_url": "",
        "error": f"轮询超时：达到最大轮询次数 {max_polls}",
        "poll_count": max_polls,
    }


# ============================================================
# 恢复机制
# ============================================================

ACTIVE_STATES = {"queued", "running", "submitting", "submitted", "polling"}
TERMINAL_STATES = {"completed", "ok", "failed", "timeout", "submission_unknown"}


def recover_job(job_data: dict, provider: VideoProvider | None = None) -> dict:
    """恢复已有 job：POST 超时后先恢复/查询，不盲目重提。

    - terminal completed → 返回缓存结果
    - terminal failed → 返回失败信息
    - submitting 无 taskId → submission_unknown（等待用户显式重提）
    - submitted/polling 有 taskId → query-only/no create retry 恢复轮询
    """
    status = job_data.get("status", "")
    task_id = job_data.get("task_id", "")

    # 已完成
    if status in ("completed", "ok"):
        return {
            "status": "completed",
            "result_url": job_data.get("output_url", ""),
            "output_asset_id": job_data.get("output_asset_id", ""),
            "recovered": True,
        }

    # 已失败
    if status in ("failed", "timeout", "submission_unknown"):
        return {
            "status": status,
            "error": job_data.get("failure_reason", "未知失败"),
            "recovered": True,
        }

    # 提交中无 taskId：不重提
    if status == "submitting" and not task_id:
        job_data["status"] = "submission_unknown"
        job_data["failure_reason"] = "POST 超时或网络模糊，未获得 taskId，等待用户显式重提"
        persist_shot_job(job_data)
        return {
            "status": "submission_unknown",
            "error": job_data["failure_reason"],
            "recovered": True,
        }

    # 已提交/轮询中：query-only/no create retry 恢复
    if status in ("submitted", "polling") and task_id:
        if provider is None:
            provider_name = job_data.get("provider", "")
            provider = get_video_provider(provider_name)
        if provider is None:
            return {
                "status": "failed",
                "error": f"无法恢复：provider {job_data.get('provider', '')} 不可用",
                "recovered": True,
            }
        result = poll_with_limits(
            provider,
            task_id,
            max_polls=job_data.get("max_polls", DEFAULT_MAX_POLLS),
            poll_deadline=job_data.get("poll_deadline", DEFAULT_POLL_DEADLINE),
        )
        return {**result, "recovered": True}

    return {
        "status": status or "unknown",
        "error": "未知状态，无法恢复",
        "recovered": True,
    }
