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

# Provider 注册表初始化
_REGISTRY_LOCK = threading.RLock()
_PROVIDER_REGISTRY = {}
_PROVIDER_INSTANCES = {}

# ============================================================
# 统一幂等键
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

