"""生成提供方抽象层。

统一图片与视频生成的 provider 接口，从环境变量读取配置，
禁止硬编码密钥。所有 provider 返回标准化结构，便于前端展示
实际使用的提供方与回退状态。

图片 provider：
  - PicoSpark（仅按 PICOSPARK_API_URL / PICOSPARK_API_KEY 接入，未配置时 unavailable）
  - PicoSpark（正式生图/生视频 provider）

视频 provider：
  - PicoSpark 异步视频（POST /api/generate/video/draft + 轮询），原料替换主链路唯一视频生成路径

环境变量：
  PICOSPARK_API_URL       PicoSpark 生图接口地址
  PICOSPARK_API_KEY       PicoSpark 密钥
  GEMINI_API_KEY          Gemini/OpenLux 密钥（首选变量名）
  OPENLUX_API_KEY         OpenLux 密钥（兼容别名）
  GEMINI_API_URL          Gemini OpenAI 兼容基址（OpenLux 默认 https://api.openlux.ai/v1）
  GEMINI_MODEL            Gemini 模型名
  PICOSPARK_VIDEO_MAX_POLLS       异步视频最大轮询次数
  PICOSPARK_VIDEO_DEADLINE_SECONDS 异步视频最长等待秒数
"""

from __future__ import annotations

import base64
import json
import math
import os
import threading
import time
import uuid

import requests


# ============================================================
# 通用辅助
# ============================================================
def _env(name, default=""):
    return os.environ.get(name, default).strip()


def _picospark_api_key():
    """PicoSpark API Key：优先从 OAuth 登录状态读取，回退到环境变量。
    用户主动退出登录后标记 logged_out，不回退到环境变量。"""
    try:
        from pathlib import Path as _P
        _app_data = os.environ.get("APP_DATA_DIR", "").strip()
        if _app_data:
            _auth_file = _P(_app_data) / "temp" / "auth_state.json"
        else:
            _base = _P(__file__).resolve().parent.parent
            _auth_file = _base / "temp" / "auth_state.json"
        if _auth_file.is_file():
            import json as _json
            _state = _json.loads(_auth_file.read_text(encoding="utf-8"))
            if _state.get("status") == "ok" and _state.get("token"):
                return _state["token"]
            if _state.get("status") == "logged_out":
                return ""
    except Exception:
        pass
    return _env("PICOSPARK_API_KEY")


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _safe_error_message(message, secret=""):
    if not isinstance(message, str):
        message = str(message)
    if secret:
        message = message.replace(secret, "***")
    return message[:500]


_MIME_BY_EXTENSION = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
}


def _detect_mime(path):
    """根据文件扩展名检测 MIME 类型，回退到 image/jpeg。"""
    ext = os.path.splitext(path)[1].lower()
    return _MIME_BY_EXTENSION.get(ext, "image/jpeg")


def _file_to_data_url(path, mime=None):
    if mime is None:
        mime = _detect_mime(path)
    with open(path, "rb") as handle:
        encoded = base64.b64encode(handle.read()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _output_dir():
    _app_data = os.environ.get("APP_DATA_DIR", "").strip()
    if _app_data:
        base = _app_data
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(base, "output", "providers")
    os.makedirs(out, exist_ok=True)
    return out


_PICOSPARK_SIZE_MAP = {
    "1024x1024": ("1K", "1:1"),
    "1024x1792": ("1K", "9:16"),
    "1792x1024": ("1K", "16:9"),
    "1536x640": ("1K", "16:9"),
    "640x1536": ("1K", "9:16"),
}


def _size_to_picospark(size):
    """把 1024x1024 这类尺寸映射到 PicoSpark 的 (resolution, aspectRatio)。"""
    if size in _PICOSPARK_SIZE_MAP:
        return _PICOSPARK_SIZE_MAP[size]
    parts = str(size).lower().split("x")
    if len(parts) == 2:
        try:
            w, h = int(parts[0]), int(parts[1])
            if h > w:
                return ("1K", "9:16")
            if w > h:
                return ("1K", "16:9")
            return ("1K", "1:1")
        except ValueError:
            pass
    return ("1K", "1:1")


def _find_picospark_url(value):
    """递归查找 PicoSpark 任务结果中的图片 URL。"""
    preferred = ("imageUrl", "image_url", "downloadUrl", "download_url", "url")
    if isinstance(value, dict):
        for key in preferred:
            url = value.get(key)
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                return url
        for nested in value.values():
            url = _find_picospark_url(nested)
            if url:
                return url
    elif isinstance(value, list):
        for item in value:
            url = _find_picospark_url(item)
            if url:
                return url
    return None


def _gemini_api_key():
    # 密钥只从进程环境读取；不读取设置文件或源码中的历史密钥。
    return _env("GEMINI_API_KEY") or _env("OPENLUX_API_KEY")


def _gemini_base_url():
    # OpenLux 提供 OpenAI 兼容的 /v1/chat/completions；业务层会在此基址后
    # 追加 /chat/completions。仍可通过 GEMINI_API_URL 切换到其他兼容服务。
    return _env("GEMINI_API_URL", "https://api.openlux.ai/v1").rstrip("/")


# ============================================================
# 图片 provider 基类
# ============================================================
class ImageProvider:
    """图片生成 provider 抽象基类。"""

    name = "base"

    def status(self):
        """返回 provider 可用性：{available, reason, model}"""
        raise NotImplementedError

    def generate(self, prompt, size="1024x1024", ref_image_path=None, timeout=120):
        """生成图片，返回标准结果。"""
        raise NotImplementedError


def image_provider_status(provider_name):
    """按名称查询图片 provider 配置状态，不发起真实请求。"""
    if provider_name == "picospark":
        provider = PicoSparkImageProvider()
    else:
        return None  # unsupported provider
    return provider.status()


# ============================================================
# PicoSpark 图片 provider（仅按环境变量接入，未验证协议时 unavailable）
# ============================================================
class PicoSparkImageProvider(ImageProvider):
    name = "picospark"
    BASE_URL = "https://picospark.cn"
    CREATE_URL = f"{BASE_URL}/api/generate/image/draft"
    TASK_URL_TEMPLATE = f"{BASE_URL}/api/generate/tasks/{{task_id}}"

    def __init__(self):
        self.api_key = _picospark_api_key()
        self.user_id = self._parse_user_id(self.api_key)

    @staticmethod
    def _parse_user_id(api_key):
        """从 user_<userId>.<secret> 格式解析 userId。"""
        import re
        match = re.fullmatch(r"user_(\d+)\..+", api_key)
        return match.group(1) if match else ""

    def status(self):
        available = bool(self.api_key and self.user_id)
        reason = "" if available else "PicoSpark 未配置 PICOSPARK_API_KEY 或格式不符 user_<id>.<secret>"
        return {
            "available": available,
            "reason": reason,
            "provider": self.name,
            "model": self.name,
        }

    def _headers(self, with_content_type=True):
        headers = {
            "X-API-Key": self.api_key,
            "X-External-User-Id": self.user_id,
        }
        if with_content_type:
            headers["Content-Type"] = "application/json"
        return headers

    @staticmethod
    def _emit_status(status_cb, **changes):
        if not status_cb:
            return
        try:
            status_cb(**changes)
        except Exception:
            pass

    def _poll_existing(self, task_id, timeout=120, status_cb=None):
        """GET-only poll/download for an already submitted image task."""
        poll_timeout = max(30, int(timeout))
        deadline = time.monotonic() + poll_timeout
        poll_interval = 3.0
        max_polls = max(1, int(poll_timeout / poll_interval) + 1)
        poll_count = 0
        task_url = self.TASK_URL_TEMPLATE.format(task_id=task_id)
        image_url = ""

        while poll_count < max_polls and time.monotonic() < deadline:
            poll_count += 1
            self._emit_status(status_cb, stage="polling", task_id=task_id,
                              submission_state="polling", poll_count=poll_count)
            try:
                poll_resp = requests.get(
                    task_url,
                    headers=self._headers(with_content_type=False),
                    timeout=(15, 60),
                )
                poll_resp.raise_for_status()
                poll_data = poll_resp.json()
            except Exception as error:
                if poll_count >= max_polls or time.monotonic() >= deadline:
                    self._emit_status(status_cb, stage="poll_timeout", task_id=task_id,
                                      submission_state="poll_timeout", poll_count=poll_count)
                    return {"status": "error", "message": _safe_error_message(error, self.api_key),
                            "task_id": task_id, "submission_state": "poll_timeout",
                            "poll_count": poll_count}
                time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))
                continue

            result = poll_data.get("data", {}).get("result") or poll_data.get("result") or {}
            status = poll_data.get("data", {}).get("status") or poll_data.get("status") or ""
            if status == "completed":
                image_url = _find_picospark_url(result)
                if not image_url:
                    self._emit_status(status_cb, stage="failed", task_id=task_id,
                                      submission_state="failed", poll_count=poll_count)
                    return {"status": "error", "message": "PicoSpark 任务完成但无图片 URL",
                            "task_id": task_id, "submission_state": "failed",
                            "poll_count": poll_count}
                break
            if status == "failed":
                err = result.get("error") or result.get("errorDetail") or "任务失败"
                self._emit_status(status_cb, stage="failed", task_id=task_id,
                                  submission_state="failed", poll_count=poll_count)
                return {"status": "error", "message": f"PicoSpark 任务失败：{err}",
                        "task_id": task_id, "submission_state": "failed",
                        "poll_count": poll_count}
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))

        if not image_url:
            self._emit_status(status_cb, stage="poll_timeout", task_id=task_id,
                              submission_state="poll_timeout", poll_count=poll_count)
            return {"status": "error", "message": f"PicoSpark 轮询超时（{poll_timeout}s）",
                    "task_id": task_id, "submission_state": "poll_timeout",
                    "poll_count": poll_count}

        try:
            img_resp = requests.get(image_url, timeout=(15, 120))
            img_resp.raise_for_status()
            img_path = os.path.join(_output_dir(), f"pico_{int(time.time())}_{uuid.uuid4().hex[:8]}.png")
            with open(img_path, "wb") as handle:
                handle.write(img_resp.content)
        except Exception as error:
            self._emit_status(status_cb, stage="download_failed", task_id=task_id,
                              submission_state="download_failed", poll_count=poll_count)
            return {"status": "error", "message": _safe_error_message(error, self.api_key),
                    "task_id": task_id, "submission_state": "download_failed",
                    "poll_count": poll_count}

        self._emit_status(status_cb, stage="completed", task_id=task_id,
                          submission_state="completed", poll_count=poll_count)
        return {
            "status": "ok",
            "requested_provider": self.name,
            "actual_provider": self.name,
            "image_path": img_path,
            "task_id": task_id,
            "submission_state": "completed",
            "poll_count": poll_count,
        }

    def generate(self, prompt, size="1024x1024", ref_image_path=None,
                 ref_image_paths=None, timeout=120, status_cb=None,
                 resume_task_id=""):
        """生成图片。ref_image_path 向后兼容单图；ref_image_paths 支持多图按序参考。
        ref_image_paths 非空时优先使用，payload.referenceImages 按序包含所有图片。"""
        if not (self.api_key and self.user_id):
            return {
                "requested_provider": self.name,
                "actual_provider": self.name,
                "status": "unavailable",
                "image_path": "",
                "message": self.status()["reason"],
            }
        t0 = time.time()
        if resume_task_id:
            return self._poll_existing(str(resume_task_id), timeout=timeout, status_cb=status_cb)
        # 尺寸映射到 PicoSpark 的 resolution/aspectRatio
        resolution, aspect_ratio = _size_to_picospark(size)
        reference_images = []
        # 多图参考：ref_image_paths 非空时，所有路径必须全部存在，任一缺失即失败
        # （fail closed，不得静默丢弃缺失参考图后继续单图生成）。
        all_ref_paths = []
        if ref_image_paths:
            missing = [p for p in ref_image_paths if not (p and os.path.exists(p))]
            if missing:
                return {
                    "requested_provider": self.name,
                    "actual_provider": self.name,
                    "status": "error",
                    "image_path": "",
                    "message": f"PicoSpark 多参考图缺失，拒绝生成：{missing}",
                }
            all_ref_paths = list(ref_image_paths)
        if not all_ref_paths and ref_image_path and os.path.exists(ref_image_path):
            all_ref_paths = [ref_image_path]
        for p in all_ref_paths:
            mime = _detect_mime(p)
            with open(p, "rb") as handle:
                b64 = base64.b64encode(handle.read()).decode("ascii")
            reference_images.append({"base64": b64, "mimeType": mime})
        payload = {
            "prompt": prompt,
            "referenceImages": reference_images,
            "config": {
                "resolution": resolution,
                "aspectRatio": aspect_ratio,
            },
        }
        self._emit_status(status_cb, stage="submitting", task_id="",
                          submission_state="submitting", poll_count=0)
        try:
            # 单次 POST；超时/连接错误/5xx/畸形响应均视为 submission_unknown，绝不盲目重提。
            resp = requests.post(
                self.CREATE_URL,
                json=payload,
                headers=self._headers(),
                timeout=(15, 60),
            )
        except Exception as error:
            self._emit_status(status_cb, stage="submission_unknown", task_id="",
                              submission_state="submission_unknown", poll_count=0)
            return {
                "status": "error",
                "message": _safe_error_message(error, self.api_key),
                "task_id": "",
                "submission_state": "submission_unknown",
            }

        if resp.status_code >= 500:
            self._emit_status(status_cb, stage="submission_unknown", task_id="",
                              submission_state="submission_unknown", poll_count=0)
            return {"status": "error", "message": f"PicoSpark 图片提交 HTTP {resp.status_code}",
                    "task_id": "", "submission_state": "submission_unknown"}
        if resp.status_code >= 400:
            self._emit_status(status_cb, stage="failed", task_id="",
                              submission_state="failed", poll_count=0)
            return {"status": "error", "message": f"PicoSpark 图片提交 HTTP {resp.status_code}",
                    "task_id": "", "submission_state": "failed"}
        try:
            data = resp.json()
        except Exception:
            self._emit_status(status_cb, stage="submission_unknown", task_id="",
                              submission_state="submission_unknown", poll_count=0)
            return {"status": "error", "message": "PicoSpark 图片提交响应非合法 JSON",
                    "task_id": "", "submission_state": "submission_unknown"}
        if data.get("success") is False:
            msg = data.get("message") or data.get("error") or "success=false"
            self._emit_status(status_cb, stage="failed", task_id="",
                              submission_state="failed", poll_count=0)
            return {"status": "error", "message": str(msg),
                    "task_id": "", "submission_state": "failed"}
        task_id = data.get("data", {}).get("taskId") or data.get("taskId")
        if not task_id:
            self._emit_status(status_cb, stage="submission_unknown", task_id="",
                              submission_state="submission_unknown", poll_count=0)
            return {"status": "error", "message": "PicoSpark 未返回 taskId",
                    "task_id": "", "submission_state": "submission_unknown"}

        self._emit_status(status_cb, stage="submitted", task_id=str(task_id),
                          submission_state="submitted", poll_count=0)
        result = self._poll_existing(str(task_id), timeout=timeout, status_cb=status_cb)
        result["elapsed"] = time.time() - t0
        if result.get("status") == "ok":
            print(f"[PicoSpark] 图片生成完成，耗时 {result['elapsed']:.1f}s")
        return result



# ============================================================
# 图片生成统一入口：带回退 + asset_id
# ============================================================
def _generate_asset_id(image_path):
    """根据图片路径生成不可伪造的 opaque asset_id。"""
    if not image_path or not os.path.exists(image_path):
        return ""
    # 使用文件名 + 文件大小 + mtime 生成稳定标识
    stat = os.stat(image_path)
    raw = f"{os.path.basename(image_path)}:{stat.st_size}:{int(stat.st_mtime)}"
    import hashlib
    return "mat_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _asset_id_to_path(asset_id):
    """把 asset_id 解析回 output/providers 下的安全路径，拒绝目录穿越。"""
    if not asset_id or not asset_id.startswith("mat_"):
        return None
    out_dir = os.path.realpath(_output_dir())
    # asset_id 不直接映射文件名，需要扫描目录匹配
    for name in os.listdir(out_dir):
        full = os.path.join(out_dir, name)
        if _generate_asset_id(full) == asset_id:
            real = os.path.realpath(full)
            # 确保解析后的路径在 output/providers 下
            if real.startswith(out_dir + os.sep) and os.path.isfile(real):
                return real
    return None


def generate_image_with_fallback(prompt, requested_provider="picospark", size="1024x1024",
                                  ref_image_path=None, fallback_model="",
                                  timeout=120):
    """按 requested_provider 生成图片，无隐式回退。

    requested_provider="picospark" 时仅使用 PicoSpark，不可用则返回 error。
    不支持的 provider 返回错误。
    返回统一结构：requested_provider, actual_provider, status, image_path,
    image_url, asset_id, message, provider_notice。
    """
    if requested_provider == "picospark":
        pico = PicoSparkImageProvider()
        pico_status = pico.status()
        if not pico_status["available"]:
            return {
                "requested_provider": "picospark", "actual_provider": "picospark",
                "status": "error", "image_path": "", "image_url": "",
                "asset_id": "", "message": f"PicoSpark 未配置：{pico_status.get('reason', '')}",
                "provider_notice": "",
            }
        result = pico.generate(prompt, size=size, ref_image_path=ref_image_path, timeout=timeout)
        result["requested_provider"] = "picospark"
        result["actual_provider"] = "picospark"
        result["actual_model"] = "picospark"
        if result["status"] == "ok":
            result["asset_id"] = _generate_asset_id(result["image_path"])
            result["image_url"] = _asset_preview_url(result["image_path"])
        else:
            result["asset_id"] = ""
            result["image_url"] = ""
        result.setdefault("provider_notice", "")
        return result

    # 不支持的 provider 直接返回错误
    return {
        "requested_provider": requested_provider,
        "actual_provider": requested_provider,
        "status": "error",
        "image_path": "", "image_url": "", "asset_id": "",
        "message": f"不支持的图片 provider: {requested_provider}",
        "provider_notice": "",
    }

def _asset_preview_url(image_path):
    """把 output/providers 下的图片路径转为可预览的相对 URL。"""
    if not image_path:
        return ""
    try:
        real = os.path.realpath(image_path)
        _app_data = os.environ.get("APP_DATA_DIR", "").strip()
        _base = _app_data if _app_data else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out_dir = os.path.realpath(os.path.join(_base, "output"))
        if real.startswith(out_dir + os.sep):
            rel = os.path.relpath(real, out_dir).replace("\\", "/")
            return "/output/" + rel
    except Exception:
        pass
    return ""


def resolve_asset_id(asset_id):
    """把 asset_id 解析为安全文件路径，供 plan 接口使用。"""
    return _asset_id_to_path(asset_id)


# ============================================================
# 产品图分析：Gemini 多模态识别任意产品图的替换主体
# ============================================================
def _extract_content_text(data):
    """从 OpenAI/Gemini chat completions 响应中提取正文文本。

    兼容 content 为字符串或内容数组（Gemini/OpenAI 风格 content array，
    如 [{"type":"text","text":"..."}]）。缺失或无法识别时返回空字符串。
    不抛异常，不泄露原始信封以外的内容。
    """
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    message = _as_dict(choices[0]).get("message", {})
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
                continue
            item_dict = _as_dict(item)
            text = item_dict.get("text")
            if isinstance(text, str):
                parts.append(text)
                continue
            inner = item_dict.get("content")
            if isinstance(inner, str):
                parts.append(inner)
        return "\n".join(parts)
    return ""


def _extract_first_json_object(text):
    """从文本中安全提取首个平衡的 JSON 对象。

    使用字符级扫描跟踪字符串状态与花括号嵌套深度，兼容：
    - markdown JSON 代码块（```json ... ```）
    - JSON 前后的解释文字
    - 字段值字符串中包含花括号/引号
    避免贪婪正则（find/rfind 大括号）在带花括号的字符串值处误截断。
    返回解析后的 dict，或 None。
    """
    if not isinstance(text, str) or not text:
        return None
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    escape = False
    index = start
    length = len(text)
    while index < length:
        ch = text[index]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start:index + 1]
                    try:
                        return json.loads(candidate)
                    except (json.JSONDecodeError, ValueError):
                        # 该平衡段非合法 JSON，从其后继续寻找下一个 '{'
                        return _extract_first_json_object(text[index + 1:])
                if depth < 0:
                    return _extract_first_json_object(text[index + 1:])
        index += 1
    return None


# ============================================================
# chat/completions 瞬时故障重试（Gemini 请求路径）
# ============================================================
# 仅重试网络连接错误、读取/写入超时、HTTP 429、5xx；
# 401/403/其他不可重试 4xx 立即返回，交由调用方处理。
_RETRY_MAX_ATTEMPTS = 4
_RETRY_BACKOFF_STEPS = (1.0, 2.0, 4.0)
_RETRY_AFTER_CAP = 8.0

# requests 真实存在时取 RequestException（连接错误/超时基类）；
# 极端缺包环境下退化为 Exception，保证 import 不崩溃（实际不调用真实网络）。
try:
    _REQUEST_RETRY_EXCEPTION = requests.exceptions.RequestException
except AttributeError:  # pragma: no cover - 仅在 requests 被简易桩替换时触发
    _REQUEST_RETRY_EXCEPTION = Exception


class _ChatCompletionsRetryExhausted(RuntimeError):
    """chat/completions 瞬时故障重试耗尽。

    携带最后 HTTP 状态/异常与已尝试次数，供调用方在最终失败时返回包含
    “已重试/attempts”与最后状态的结构化错误，而非模糊失败。
    """

    def __init__(self, message, last_status=None, last_exception=None, attempts=0):
        super().__init__(message)
        self.last_status = last_status
        self.last_exception = last_exception
        self.attempts = attempts


def _retry_backoff_sleep(seconds):
    """重试退避睡眠钩子；测试可 patch providers._retry_backoff_sleep 为 no-op。"""
    time.sleep(seconds)


def _chat_completions_retry_after_seconds(resp, default):
    """从响应头解析数值 Retry-After（秒）；非法/缺失/HTTP 日期形式时返回 default。

    返回值不超过 _RETRY_AFTER_CAP，避免单次退避被服务器强制为过长等待。
    """
    try:
        headers = getattr(resp, "headers", None)
    except Exception:
        return default
    if not headers or not hasattr(headers, "get"):
        return default
    raw = headers.get("Retry-After")
    if not raw:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        # HTTP 日期形式（RFC 1123）不解析，使用指数退避默认值
        return default
    if value <= 0:
        return default
    return min(value, _RETRY_AFTER_CAP)


def _chat_completions_post_with_retry(url, *, json, headers, timeout,
                                      max_attempts=_RETRY_MAX_ATTEMPTS,
                                      request_desc="chat/completions"):
    """带瞬时故障重试的 chat/completions POST（Gemini 请求路径）。

    重试条件（仅瞬时故障）：
    - 网络连接错误、读取/写入超时（requests.exceptions.RequestException 的可重试子类）；
    - HTTP 429、5xx。
    不重试：401/403/其他不可重试 4xx —— 立即返回响应，交由调用方处理
    （response_format 400/422 兼容回退、raise_for_status、JSON 提取与一次格式修正）。

    退避：指数 1/2/4 秒，可在测试中 patch providers._retry_backoff_sleep 注入。
    若 429/5xx 响应含数值 Retry-After，则取其与指数退避的较大值，但不超过 _RETRY_AFTER_CAP。
    最多 max_attempts 次总尝试，绝不无限重试；耗尽时抛出 _ChatCompletionsRetryExhausted，
    其消息含 “已重试/attempts=N/M” 与最后 HTTP 状态/异常，不会只返回模糊失败。

    返回 requests.Response（成功或不可重试状态码）。
    """
    last_status = None
    last_exception = None
    attempt = 0
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.post(url, json=json, headers=headers, timeout=timeout)
        except _REQUEST_RETRY_EXCEPTION as exc:
            last_status = None
            last_exception = exc
            if attempt < max_attempts:
                idx = min(attempt - 1, len(_RETRY_BACKOFF_STEPS) - 1)
                _retry_backoff_sleep(_RETRY_BACKOFF_STEPS[idx])
                continue
            break
        # 真实 requests.Response 恒有 int 型 status_code；缺失/非 int（如简易桩）
        # 时无法判定为 429/5xx，直接返回交由调用方 raise_for_status/json 校验，
        # 不重试，避免误把无法分类的响应当作瞬时故障无限重试。
        status = getattr(resp, "status_code", None)
        last_status = status
        last_exception = None
        if isinstance(status, int) and (status == 429 or 500 <= status < 600):
            if attempt < max_attempts:
                idx = min(attempt - 1, len(_RETRY_BACKOFF_STEPS) - 1)
                base = _RETRY_BACKOFF_STEPS[idx]
                wait = max(base, _chat_completions_retry_after_seconds(resp, base))
                _retry_backoff_sleep(wait)
                continue
            break
        # 2xx / 401 / 403 / 400 / 422 / 其他 4xx / 无法分类：立即返回，由调用方处理
        return resp
    if last_exception is not None:
        detail = f"最后异常：{type(last_exception).__name__}: {last_exception}"
    else:
        detail = f"最后 HTTP 状态：{last_status}"
    raise _ChatCompletionsRetryExhausted(
        f"{request_desc} 瞬时故障重试耗尽（已重试/attempts={attempt}/{max_attempts}），{detail}",
        last_status=last_status, last_exception=last_exception, attempts=attempt,
    )


def analyze_product_image(image_path, timeout=60):
    """用 Gemini 多模态 chat 接口分析任意产品图片，返回替换主体信息。

    返回 {status, target_name, category, entity_mode, visual_traits, confidence, message}。
    entity_mode: "ingredient_state"（食材/原料加工类，有状态变化）或
                 "product_object"（成品物件类，如珠宝/杯/电器，无状态变化）。
    无结果时 fail closed：status=error，不得用占位名称冒充。
    不打印/返回密钥、原始响应或 data URL。

    解析鲁棒性：
    - 兼容 content 为字符串或内容数组；
    - 兼容 markdown 代码块、JSON 前后解释文字、字段值含花括号（平衡扫描）；
    - 首次无法解析为 JSON 或缺少必要字段时，最多一次格式纠正重试（temperature=0）；
    - 低置信度/占位名称/非法 entity_mode 仍严格失败，不凭猜测成功；
    - 若网关支持 response_format=json_object 则使用，不支持（400/422）时自动去掉重发；
    - 瞬时故障（429/5xx/超时/连接错误）有界重试（最多 4 次尝试，指数退避 1/2/4s，
      尊重数值 Retry-After 且上限 8s）；401/403/其他不可重试 4xx 立即失败；
      重试耗尽时 message 含 attempts 与最后 HTTP 状态/异常，不返回模糊失败；
    - 网络/API 错误安全失败，不与一次格式纠正重试相乘。
    错误消息区分：响应缺正文 / JSON 解析失败 / 字段校验失败 / 瞬时重试耗尽。
    """
    if not image_path or not os.path.exists(image_path):
        return {"status": "error", "target_name": "", "message": "产品图路径无效或文件不存在"}

    api_key = _gemini_api_key()
    base_url = _gemini_base_url()
    if not api_key:
        return {"status": "error", "target_name": "", "message": "Gemini 未配置"}

    try:
        image_data_url = _file_to_data_url(image_path)
    except Exception as error:
        return {"status": "error", "target_name": "",
                "message": f"读取产品图失败：{_safe_error_message(error, api_key)}"}

    model = _env("GEMINI_MODEL", "gemini-2.5-flash")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    user_prompt = (
        "请分析这张产品图片，识别图中核心产品/原料，返回 JSON：\n"
        '{"target_name": "产品/原料的中文名称", '
        '"category": "产品类别（如珠宝/食品原料/电器/容器等）", '
        '"entity_mode": "ingredient_state 或 product_object", '
        '"visual_traits": "视觉特征简述（颜色/材质/形状等）", '
        '"confidence": 0.0到1.0的浮点数}\n\n'
        "entity_mode 判定规则：\n"
        "- ingredient_state: 食材/原料/加工品，有状态变化（raw/feeding/grinding/powder/liquid）\n"
        "- product_object: 成品物件（珠宝/手串/杯/电器/容器等），无状态变化，按物体替换\n"
        "confidence 低于 0.5 表示不确定。只返回 JSON，不要其他文字。"
    )
    correction_prompt = (
        "上一次返回无法解析为合法 JSON 或缺少必要字段。请重新分析这张产品图片，"
        "严格只返回一个 JSON 对象，不要 markdown 代码块，不要任何解释文字或前后缀：\n"
        '{"target_name": "产品/原料的中文名称", '
        '"category": "产品类别", '
        '"entity_mode": "ingredient_state 或 product_object", '
        '"visual_traits": "视觉特征简述", '
        '"confidence": 0.0到1.0的浮点数}\n'
        "entity_mode 仅可为 ingredient_state 或 product_object。"
    )

    use_response_format = True
    last_error = ""

    def post_once(prompt, temperature):
        """单次 POST /chat/completions，兼容不支持 response_format 的网关。

        返回 (content_text, error_kind, error_message)：
        - error_kind 为 None 表示成功取到非空正文；
        - "http_error"：瞬时故障重试已耗尽（429/5xx/超时/连接错误）或不可重试
          HTTP 错误（401/403 等），安全失败且不泄露密钥；错误消息含 attempts/最后状态；
        - "no_body"：响应缺正文（不重试，直接失败）。

        瞬时故障（429/5xx/超时/连接错误）的有界重试在 do_post ->
        _chat_completions_post_with_retry 内完成；此处不再重试，避免与一次格式
        纠正重试相乘。response_format 400/422 兼容回退仅重发一次（内容协商，非瞬时重试）。
        """
        nonlocal use_response_format
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": image_data_url}},
                    ],
                }
            ],
            "max_tokens": 1000,
            "temperature": temperature,
        }
        if use_response_format:
            payload["response_format"] = {"type": "json_object"}

        def do_post(with_response_format):
            local_payload = dict(payload)
            if not with_response_format:
                local_payload.pop("response_format", None)
            return _chat_completions_post_with_retry(
                f"{base_url}/chat/completions",
                json=local_payload,
                headers=headers,
                timeout=(15, timeout),
                request_desc="产品图分析 chat/completions",
            )

        try:
            resp = do_post(use_response_format)
        except Exception as error:
            return "", "http_error", _safe_error_message(error, api_key)

        # 兼容不支持 response_format 的网关：仅当携带该参数且网关明确拒绝（400/422）时去掉重发一次
        if use_response_format and resp.status_code in (400, 422):
            use_response_format = False
            try:
                resp = do_post(False)
            except Exception as error:
                return "", "http_error", _safe_error_message(error, api_key)

        try:
            resp.raise_for_status()
        except Exception as error:
            return "", "http_error", _safe_error_message(error, api_key)
        try:
            data = resp.json()
        except Exception:
            return "", "http_error", "模型响应信封解析失败"

        content_text = _extract_content_text(data)
        if not content_text.strip():
            return "", "no_body", "模型响应缺少正文"
        return content_text, None, ""

    required_fields = ("target_name", "entity_mode", "visual_traits", "confidence")
    placeholder_names = {"", "目标原料", "未知", "unknown", "null", "none", "n/a", "产品", "原料"}

    for attempt in range(2):
        prompt = user_prompt if attempt == 0 else correction_prompt
        temperature = 0.2 if attempt == 0 else 0.0
        content_text, err_kind, err_msg = post_once(prompt, temperature)
        if err_kind == "http_error":
            # 瞬时故障重试已耗尽或不可重试 HTTP 错误：安全失败（err_msg 含 attempts/最后状态）
            return {"status": "error", "target_name": "", "message": err_msg}
        if err_kind == "no_body":
            # 响应缺正文：区分错误类别，不重试
            return {"status": "error", "target_name": "", "message": "模型响应缺少正文"}

        parsed = _extract_first_json_object(content_text)
        if not isinstance(parsed, dict):
            # JSON 解析失败：进入一次格式纠正重试
            last_error = "模型返回非合法 JSON"
            continue
        missing = [name for name in required_fields if name not in parsed]
        if missing:
            # 缺少必要字段：进入一次格式纠正重试
            last_error = "模型返回缺少必要字段：" + ",".join(missing)
            continue

        # 字段值校验：严格 fail closed，不因值问题重试
        target_name = str(parsed.get("target_name") or "").strip()
        entity_mode = str(parsed.get("entity_mode") or "").strip()
        visual_traits = str(parsed.get("visual_traits") or "").strip()
        confidence = _as_float_safe(parsed.get("confidence"), -1.0)

        if not target_name or target_name.lower() in placeholder_names:
            return {"status": "error", "target_name": "",
                    "message": "模型返回 target_name 无效或占位"}
        if not visual_traits:
            return {"status": "error", "target_name": "",
                    "message": "模型返回 visual_traits 为空"}
        if confidence < 0 or confidence > 1:
            return {"status": "error", "target_name": "",
                    "message": "模型返回 confidence 非数值或超出 0-1 范围"}
        if confidence < 0.5:
            return {"status": "error", "target_name": "",
                    "message": f"模型分析置信度过低（{confidence:.2f} < 0.5），拒绝创建计划"}
        if entity_mode not in ("ingredient_state", "product_object"):
            return {"status": "error", "target_name": "",
                    "message": "模型返回 entity_mode 无效"}

        return {
            "status": "ok",
            "target_name": target_name,
            "category": str(parsed.get("category") or ""),
            "entity_mode": entity_mode,
            "visual_traits": visual_traits,
            "confidence": confidence,
            "analysis_provider": "gemini_multimodal",
            "analysis_model": model,
            "message": "",
        }

    return {"status": "error", "target_name": "",
            "message": last_error or "模型返回无法解析"}


def preprocess_keyframe_with_picospark(reference_video_path,
                                        target_product_image_path, output_dir,
                                        shot_prompt="", timeout=120,
                                        status_cb=None, resume_task_id=""):
    """PicoSpark 关键帧预处理：为 PicoSpark 异步视频生成准备编辑后的首帧参考图。

    流程：
    1. 从本镜头 ref_clip（reference_video_path）抽中点帧（场景关键帧）
    2. 将场景帧 + 目标产品图作为双参考图传给 PicoSpark 图生图
    3. PicoSpark 只替换产品，保持人物/手部/背景/构图/光线
    4. 编辑后的关键帧作为 PicoSpark 异步视频的首帧（first_frame）

    reference_video_path 是 fission_renderer 为本镜头裁出的 ref_clip（精确对应该镜头时间段），
    不是整段源视频。从该 clip 的中点抽帧，而非从整段视频 start_time=0 抽帧。

    失败返回 status=error，不回原片冒充成功。
    返回 {status, edited_keyframe_path, scene_frame_path, preprocess_provider, message}。
    """
    import subprocess as sp
    import shutil as sh

    if not reference_video_path or not os.path.exists(reference_video_path):
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": "",
                "message": "本镜头 ref_clip 不可访问，无法抽帧"}
    if not target_product_image_path or not os.path.exists(target_product_image_path):
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": "",
                "message": "目标产品图不可访问"}
    ffmpeg = sh.which("ffmpeg")
    ffprobe = sh.which("ffprobe")
    if not ffmpeg or not ffprobe:
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": "",
                "message": "ffmpeg/ffprobe 不可用"}

    output_dir = os.path.join(output_dir, "keyframe_preprocess")
    os.makedirs(output_dir, exist_ok=True)

    # 1. 从本镜头 ref_clip 抽中点帧（用 ffprobe 获取 ref_clip 时长，取中点）
    # ffprobe 失败必须 fail closed：不得编造 2 秒默认时长，否则会从错误位置抽帧。
    clip_duration = 0.0
    try:
        probe = sp.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json",
             str(reference_video_path)],
            capture_output=True, text=True, timeout=30,
        )
        if probe.returncode != 0:
            return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": "",
                    "message": f"ffprobe 探测 ref_clip 时长失败（returncode={probe.returncode}），拒绝编造时长"}
        probe_data = json.loads(probe.stdout or "{}")
        clip_duration = float(probe_data.get("format", {}).get("duration") or 0)
    except Exception as error:
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": "",
                "message": f"ffprobe 探测 ref_clip 时长异常，拒绝编造时长：{error}"}
    if clip_duration <= 0:
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": "",
                "message": "ffprobe 返回 ref_clip 时长为 0，无法定位中点帧"}
    mid_time = clip_duration / 2.0

    scene_frame_path = os.path.join(output_dir, f"scene_mid_{uuid.uuid4().hex[:8]}.jpg")
    try:
        sp.run([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{mid_time:.3f}", "-i", str(reference_video_path),
            "-frames:v", "1", "-q:v", "2",
            scene_frame_path,
        ], check=True, capture_output=True, timeout=30)
    except Exception as error:
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": "",
                "message": f"从 ref_clip 抽中点帧失败：{error}"}

    if not os.path.exists(scene_frame_path):
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": "",
                "message": "中点帧文件未生成"}

    # 2. 调用 PicoSpark 图生图（双参考：场景帧 + 目标产品图）
    pico = PicoSparkImageProvider()
    pico_status = pico.status()
    if not pico_status["available"]:
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": scene_frame_path,
                "message": f"PicoSpark 不可用：{pico_status.get('reason', '')}"}

    edit_prompt = shot_prompt or (
        "Replace the product in this scene with the target product shown in the second reference image. "
        "Keep the hand, wrist, background, composition, lighting, and camera angle unchanged. "
        "Only swap the product object. Do not change anything else."
    )

    # 双参考图：ref_image_paths = [场景帧, 目标产品图]
    result = pico.generate(
        edit_prompt, size="720x1280",
        ref_image_paths=[scene_frame_path, target_product_image_path],
        timeout=timeout,
        status_cb=status_cb,
        resume_task_id=resume_task_id,
    )

    if result.get("status") != "ok" or not result.get("image_path"):
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": scene_frame_path,
                "message": f"PicoSpark 关键帧编辑失败：{result.get('message', '')}",
                "task_id": result.get("task_id", ""),
                "submission_state": result.get("submission_state", "failed"),
                "poll_count": result.get("poll_count", 0)}

    edited_path = result["image_path"]
    if not os.path.exists(edited_path) or os.path.getsize(edited_path) == 0:
        return {"status": "error", "edited_keyframe_path": "", "scene_frame_path": scene_frame_path,
                "message": "PicoSpark 编辑关键帧文件为空"}

    return {
        "status": "ok",
        "edited_keyframe_path": edited_path,
        "scene_frame_path": scene_frame_path,
        "preprocess_provider": "picospark",
        "task_id": result.get("task_id", ""),
        "submission_state": result.get("submission_state", "completed"),
        "poll_count": result.get("poll_count", 0),
        "message": "",
    }


# ============================================================
# PicoSpark 异步视频生成（POST /api/generate/video/draft + 轮询）
# ------------------------------------------------------------
# 用户显式规则覆盖 skill 默认参数：垂直项目固定 duration=5 / resolution=720p /
# ratio=9:16 / generateAudio=false，不传 model。编辑后的关键帧作为 inputs[0]
# (type=image_url, data URL, role=first_frame)。不发送参考视频。
# 单次 POST，超时/5xx/畸形/无 taskId → submission_unknown，绝不自动重提。
# 任务记录不含密钥/base64/prompt，仅含 taskId+ids+指纹+安全参数+状态+结果。
# ============================================================
_PICOSPARK_VIDEO_MAX_POLLS_DEFAULT = 120
_PICOSPARK_VIDEO_DEADLINE_SECONDS_DEFAULT = 900  # 15 分钟
_PICOSPARK_VIDEO_POLL_INTERVAL = 6.0
_PICOSPARK_VIDEO_POST_TIMEOUT = (15, 60)   # (connect, read)
_PICOSPARK_VIDEO_GET_TIMEOUT = (15, 30)
# 垂直项目固定参数（用户规则）
_PICOSPARK_VIDEO_VERTICAL_PARAMS = {
    "duration": 5,
    "resolution": "1080p",
    "ratio": "9:16",
    "generateAudio": False,
}


def _compute_submit_duration(original_duration):
    """把目标时长映射到 Provider 支持的生成档位。

    默认档位为 5/10/15 秒；可通过 PICOSPARK_VIDEO_SUPPORTED_DURATIONS
    配置实际上游档位（例如 ``5,10,15``）。不再提交 6.2→7 秒这种
    上游未必支持的任意秒数；单镜生成后仍由 FFmpeg 适配剪辑时长。
    """
    try:
        d = float(original_duration or 0)
    except (TypeError, ValueError):
        d = 0.0
    configured = _env("PICOSPARK_VIDEO_SUPPORTED_DURATIONS") or "5,10,15"
    buckets = []
    for item in configured.split(","):
        try:
            value = int(float(item.strip()))
            if 1 <= value <= 60:
                buckets.append(value)
        except (TypeError, ValueError):
            continue
    buckets = sorted(set(buckets)) or [5, 10, 15]
    target = max(float(buckets[0]), d)
    for bucket in buckets:
        if bucket >= target:
            return bucket
    return buckets[-1]


def _picospark_video_max_polls():
    raw = _env("PICOSPARK_VIDEO_MAX_POLLS")
    try:
        v = int(raw)
        return v if v > 0 else _PICOSPARK_VIDEO_MAX_POLLS_DEFAULT
    except (TypeError, ValueError):
        return _PICOSPARK_VIDEO_MAX_POLLS_DEFAULT


def _picospark_video_deadline():
    raw = _env("PICOSPARK_VIDEO_DEADLINE_SECONDS")
    try:
        v = int(raw)
        return v if v > 0 else _PICOSPARK_VIDEO_DEADLINE_SECONDS_DEFAULT
    except (TypeError, ValueError):
        return _PICOSPARK_VIDEO_DEADLINE_SECONDS_DEFAULT


def _picospark_video_atomic_write_json(path, data):
    """原子写入 JSON 任务记录（先写临时文件校验再替换）。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    with open(tmp, "r", encoding="utf-8") as handle:
        json.load(handle)  # 校验可解析
    try:
        os.replace(tmp, path)
    except OSError:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.unlink(tmp)
        except OSError:
            pass


class PicoSparkVideoProvider:
    """PicoSpark 异步视频生成 provider。

    POST https://picospark.cn/api/generate/video/draft（单次尝试，绝不重试）。
    GET  https://picospark.cn/api/generate/tasks/{taskId}（轮询）。

    安全：X-API-Key / X-External-User-Id 永不打印/序列化/持久化；base64 图片数据
    永不写入日志/记录。密钥仅用于请求头，payload 中的 data URL 仅发往 PicoSpark。
    """

    name = "picospark_video"
    BASE_URL = "https://picospark.cn"
    DRAFT_URL = f"{BASE_URL}/api/generate/video/draft"
    TASK_URL_TEMPLATE = f"{BASE_URL}/api/generate/tasks/{{task_id}}"

    def __init__(self):
        self.api_key = _picospark_api_key()
        self.user_id = self._parse_user_id(self.api_key)

    @staticmethod
    def _parse_user_id(api_key):
        import re
        match = re.fullmatch(r"user_(\d+)\..+", api_key)
        return match.group(1) if match else ""

    def status(self):
        available = bool(self.api_key and self.user_id)
        return {
            "available": available,
            "reason": "" if available else "PicoSpark 视频未配置 PICOSPARK_API_KEY 或格式不符 user_<id>.<secret>",
            "provider": self.name,
            "model": self.name,
        }

    def _headers(self, with_content_type=True):
        # 密钥仅用于请求头，绝不返回到调用方/日志/记录
        headers = {
            "X-API-Key": self.api_key,
            "X-External-User-Id": self.user_id,
        }
        if with_content_type:
            headers["Content-Type"] = "application/json"
        return headers

    def build_payload(self, prompt, first_frame_path=None, duration=None,
                      reference_image_path=None):
        """构建垂直项目固定 payload。不包含密钥。
        first_frame 以 data URL 形式放入 inputs (role=first_frame)。
        reference_image 以 data URL 形式放入 inputs (role=reference_image)，
        模型参考产品外观但不强制从该图开始生成，避免白底图废帧。
        两者不能同时使用。"""
        dur = duration if duration is not None else _PICOSPARK_VIDEO_VERTICAL_PARAMS["duration"]
        payload = {
            "prompt": prompt,
            "duration": dur,
            "resolution": _PICOSPARK_VIDEO_VERTICAL_PARAMS["resolution"],
            "ratio": _PICOSPARK_VIDEO_VERTICAL_PARAMS["ratio"],
            "generateAudio": _PICOSPARK_VIDEO_VERTICAL_PARAMS["generateAudio"],
        }
        if first_frame_path and os.path.exists(first_frame_path):
            mime = _detect_mime(first_frame_path)
            data_url = _file_to_data_url(first_frame_path, mime)
            payload["inputs"] = [{
                "type": "image_url",
                "image_url": {"url": data_url},
                "role": "first_frame",
            }]
        elif reference_image_path and os.path.exists(reference_image_path):
            mime = _detect_mime(reference_image_path)
            data_url = _file_to_data_url(reference_image_path, mime)
            payload["inputs"] = [{
                "type": "image_url",
                "image_url": {"url": data_url},
                "role": "reference_image",
            }]
        return payload

    def submit(self, prompt, first_frame_path=None, timeout=None, duration=None,
               reference_image_path=None):
        """单次 POST 提交。绝不重试。返回 {status, taskId, submission_state, error}。

        submission_state:
          - "submitted": 拿到 taskId
          - "submission_unknown": 超时/连接错误/5xx/畸形响应（无 taskId）—— 不得再次 POST
          - "failed": 明确 4xx 失败（也不重提）
        """
        if not (self.api_key and self.user_id):
            return {"status": "error", "taskId": "", "submission_state": "failed",
                    "error": "PicoSpark 视频未配置密钥"}
        payload = self.build_payload(prompt, first_frame_path, duration=duration,
                                     reference_image_path=reference_image_path)
        to = timeout or _PICOSPARK_VIDEO_POST_TIMEOUT
        try:
            resp = requests.post(self.DRAFT_URL, json=payload,
                                 headers=self._headers(), timeout=to)
        except _REQUEST_RETRY_EXCEPTION as exc:
            # 连接/读/写超时等网络模糊：不得再次 POST
            return {"status": "error", "taskId": "", "submission_state": "submission_unknown",
                    "error": _safe_error_message(exc, self.api_key)}
        status_code = getattr(resp, "status_code", None)
        if status_code is None or status_code >= 500:
            # 5xx / 无状态码：网络模糊，不得再次 POST
            return {"status": "error", "taskId": "", "submission_state": "submission_unknown",
                    "error": f"PicoSpark 视频提交 HTTP {status_code}"}
        if status_code < 200 or status_code >= 300:
            # 4xx 明确失败（也不重提），带响应体方便诊断
            _err_body = ""
            try:
                _err_body = resp.text[:500]
            except Exception:
                pass
            return {"status": "error", "taskId": "", "submission_state": "failed",
                    "error": f"PicoSpark 视频提交 HTTP {status_code}：{_err_body}"}
        try:
            data = resp.json()
        except Exception:
            # 畸形响应：不得再次 POST
            return {"status": "error", "taskId": "", "submission_state": "submission_unknown",
                    "error": "PicoSpark 视频提交响应非合法 JSON"}
        task_id = ""
        if isinstance(data, dict):
            d = data.get("data") or {}
            if isinstance(d, dict):
                task_id = d.get("taskId") or ""
            task_id = task_id or data.get("taskId") or ""
        if not task_id:
            # 成功状态但无 taskId：不得再次 POST
            return {"status": "error", "taskId": "", "submission_state": "submission_unknown",
                    "error": "PicoSpark 视频提交成功但未返回 taskId"}
        return {"status": "ok", "taskId": task_id, "submission_state": "submitted", "error": ""}

    def poll(self, task_id, timeout=None):
        """单次 GET 查询。返回 {status, video_url|error, transient}。

        status ∈ {completed, failed, pending, error}。completed/failed 终态。
        transient=True 表示瞬时错误（可在有限预算内继续）。
        """
        if not task_id:
            return {"status": "error", "error": "无 taskId", "transient": False}
        to = timeout or _PICOSPARK_VIDEO_GET_TIMEOUT
        try:
            resp = requests.get(self.TASK_URL_TEMPLATE.format(task_id=task_id),
                                 headers=self._headers(with_content_type=False), timeout=to)
        except _REQUEST_RETRY_EXCEPTION as exc:
            return {"status": "error", "error": _safe_error_message(exc, self.api_key),
                    "transient": True}
        status_code = getattr(resp, "status_code", None)
        if status_code is None or status_code >= 500:
            return {"status": "error", "error": f"GET HTTP {status_code}", "transient": True}
        if status_code < 200 or status_code >= 300:
            return {"status": "error", "error": f"GET HTTP {status_code}", "transient": True}
        try:
            data = resp.json()
        except Exception:
            return {"status": "error", "error": "GET 响应非合法 JSON", "transient": True}
        d = data.get("data") if isinstance(data, dict) else None
        state = (d.get("status") if isinstance(d, dict) else "") or (data.get("status") if isinstance(data, dict) else "") or ""
        result = (d.get("result") if isinstance(d, dict) else None) or (data.get("result") if isinstance(data, dict) else None) or {}
        if state == "completed":
            video_url = result.get("videoUrl") or _find_picospark_url(result) or ""
            return {"status": "completed", "video_url": video_url, "result": result}
        if state == "failed":
            err = result.get("error") or result.get("errorDetail") or "任务失败"
            return {"status": "failed", "error": _safe_error_message(err, self.api_key)}
        return {"status": "pending"}

    def download(self, video_url, dest_path, timeout=(15, 120)):
        try:
            r = requests.get(video_url, timeout=timeout)
            r.raise_for_status()
        except _REQUEST_RETRY_EXCEPTION as exc:
            return {"status": "error", "error": _safe_error_message(exc, self.api_key)}
        if not r.content:
            return {"status": "error", "error": "下载视频内容为空"}
        with open(dest_path, "wb") as f:
            f.write(r.content)
        if os.path.getsize(dest_path) == 0:
            return {"status": "error", "error": "下载视频文件为空"}
        return {"status": "ok", "video_path": dest_path}


class PicoSparkVideoTask:
    """编排 PicoSpark 异步视频任务：提交→持久化→轮询→下载，支持 GET-only 恢复。

    任务记录（无密钥/base64/prompt）写入 record_path，作为重启恢复的唯一依据。
    - submit_and_wait: 全新提交（单次 POST）+ 轮询 + 下载
    - resume_and_wait: GET-only 恢复（绝不 POST）
    轮询有最大次数与绝对截止时间双重上限，绝不无限循环。
    """

    def __init__(self, provider, record_path, ids, first_frame_path="",
                 scene_frame_path="", max_polls=None, deadline_seconds=None,
                 poll_interval=None, status_cb=None, sleep_fn=None, duration=None,
                 reference_image_path=""):
        self.provider = provider
        self.record_path = record_path
        self.ids = ids or {}
        self.first_frame_path = first_frame_path or ""
        self.reference_image_path = reference_image_path or ""
        self.scene_frame_path = scene_frame_path or ""
        self.duration = duration if duration is not None else _PICOSPARK_VIDEO_VERTICAL_PARAMS["duration"]
        self.max_polls = max_polls if max_polls is not None else _picospark_video_max_polls()
        self.deadline_seconds = deadline_seconds if deadline_seconds is not None else _picospark_video_deadline()
        self.poll_interval = poll_interval if poll_interval is not None else _PICOSPARK_VIDEO_POLL_INTERVAL
        self.status_cb = status_cb or (lambda **kw: None)
        self.sleep_fn = sleep_fn or time.sleep

    def _safe_params(self):
        return {
            "duration": self.duration,
            "resolution": _PICOSPARK_VIDEO_VERTICAL_PARAMS["resolution"],
            "ratio": _PICOSPARK_VIDEO_VERTICAL_PARAMS["ratio"],
            "generateAudio": _PICOSPARK_VIDEO_VERTICAL_PARAMS["generateAudio"],
            "has_first_frame": bool(self.first_frame_path),
            "has_reference_image": bool(self.reference_image_path),
        }

    def _fingerprint(self, prompt):
        import hashlib
        h = hashlib.sha256()
        h.update(json.dumps(self._safe_params(), sort_keys=True).encode("utf-8"))
        h.update(b"|")
        h.update((prompt or "").encode("utf-8"))
        return h.hexdigest()

    def _write_record(self, record):
        record["updated_at"] = int(time.time())
        _picospark_video_atomic_write_json(self.record_path, record)

    def read_record(self):
        try:
            with open(self.record_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _dest_path(self, task_id):
        d = os.path.dirname(self.record_path) or "."
        return os.path.join(d, f"picospark_video_{task_id}_{uuid.uuid4().hex[:8]}.mp4")

    def submit_and_wait(self, prompt):
        """全新提交+轮询+下载。单次 POST，绝不重试 POST。"""
        now = int(time.time())
        record = {
            "task_id": "", "provider": self.provider.name,
            "plan_id": self.ids.get("plan_id", ""),
            "variant_id": self.ids.get("variant_id", ""),
            "shot_id": self.ids.get("shot_id", ""),
            "payload_fingerprint": self._fingerprint(prompt),
            "request_params": self._safe_params(),
            "first_frame_path": self.first_frame_path,
            "reference_image_path": self.reference_image_path,
            "scene_frame_path": self.scene_frame_path,
            "status": "submitting", "poll_count": 0,
            "poll_deadline": now + self.deadline_seconds,
            "created_at": now, "updated_at": now,
            "result_url": "", "result_path": "",
            "failure_stage": "", "error": "",
        }
        # 提交前持久化 submitting（无 taskId），保证崩溃后可识别为 submission_unknown，绝不重 POST
        self._write_record(record)
        self.status_cb(stage="submitting", record=record)

        sub = self.provider.submit(prompt, first_frame_path=self.first_frame_path,
                                    duration=self.duration,
                                    reference_image_path=self.reference_image_path)
        state = sub.get("submission_state")
        if state != "submitted" or not sub.get("taskId"):
            # 超时/5xx/畸形/无 taskId → submission_unknown；4xx → failed。均不重提。
            record["status"] = state or "submission_unknown"
            record["error"] = sub.get("error", "")
            record["failure_stage"] = "picospark_video_submit"
            self._write_record(record)
            self.status_cb(stage=record["status"], record=record)
            return {"status": "error", "video_path": "", "task_id": "",
                    "submission_state": record["status"], "error": record["error"],
                    "failure_stage": record["failure_stage"]}

        # taskId 到手，原子持久化后再轮询
        task_id = sub["taskId"]
        record["task_id"] = task_id
        record["status"] = "submitted"
        self._write_record(record)
        self.status_cb(stage="submitted", record=record, task_id=task_id)
        return self._poll_loop(record, task_id)

    def _poll_loop(self, record, task_id):
        record["status"] = "polling"
        self._write_record(record)
        self.status_cb(stage="polling", record=record, task_id=task_id,
                       poll_count=record.get("poll_count", 0), deadline=record["poll_deadline"])
        count = int(record.get("poll_count", 0))
        last_error = ""
        while count < self.max_polls:
            if time.time() >= record["poll_deadline"]:
                break
            count += 1
            pr = self.provider.poll(task_id)
            record["poll_count"] = count
            st = pr.get("status")
            if st == "completed":
                video_url = pr.get("video_url", "")
                record["result_url"] = video_url
                if not video_url:
                    record["status"] = "failed"
                    record["error"] = "任务完成但无 videoUrl"
                    record["failure_stage"] = "picospark_video_no_url"
                    self._write_record(record)
                    self.status_cb(stage="failed", record=record, task_id=task_id)
                    return {"status": "error", "video_path": "", "task_id": task_id,
                            "error": record["error"], "failure_stage": record["failure_stage"],
                            "video_url": ""}
                dest = self._dest_path(task_id)
                dl = self.provider.download(video_url, dest)
                if dl.get("status") == "ok":
                    record["status"] = "completed"
                    record["result_path"] = dl["video_path"]
                    self._write_record(record)
                    self.status_cb(stage="completed", record=record, task_id=task_id)
                    return {"status": "ok", "video_path": dl["video_path"], "task_id": task_id,
                            "video_url": video_url, "result_url": video_url}
                record["status"] = "failed"
                record["error"] = dl.get("error", "下载失败")
                record["failure_stage"] = "picospark_video_download"
                self._write_record(record)
                self.status_cb(stage="failed", record=record, task_id=task_id)
                return {"status": "error", "video_path": "", "task_id": task_id,
                        "error": record["error"], "failure_stage": record["failure_stage"],
                        "video_url": video_url}
            if st == "failed":
                record["status"] = "failed"
                record["error"] = pr.get("error", "任务失败")
                record["failure_stage"] = "picospark_video_task_failed"
                self._write_record(record)
                self.status_cb(stage="failed", record=record, task_id=task_id)
                return {"status": "error", "video_path": "", "task_id": task_id,
                        "error": record["error"], "failure_stage": record["failure_stage"]}
            # pending 或瞬时 GET 错误：在有限预算内继续
            if st == "error":
                last_error = pr.get("error", "")
            self.status_cb(stage="polling", record=record, task_id=task_id,
                           poll_count=count, deadline=record["poll_deadline"])
            remaining = record["poll_deadline"] - time.time()
            if remaining <= 0:
                break
            self.sleep_fn(min(self.poll_interval, remaining))
        # 预算耗尽：failed
        record["status"] = "failed"
        record["error"] = last_error or f"轮询超时（{self.max_polls}次/{self.deadline_seconds}s）"
        record["failure_stage"] = "picospark_video_poll_timeout"
        self._write_record(record)
        self.status_cb(stage="failed", record=record, task_id=task_id)
        return {"status": "error", "video_path": "", "task_id": task_id,
                "error": record["error"], "failure_stage": record["failure_stage"]}

    def resume_and_wait(self):
        """GET-only 恢复：绝不 POST。基于已持久化的非终态记录按 taskId 轮询。"""
        record = self.read_record()
        if not record:
            return {"status": "error", "video_path": "", "task_id": "",
                    "error": "无可恢复的任务记录", "failure_stage": "resume_no_record"}
        st = record.get("status")
        task_id = record.get("task_id", "")
        # 终态：直接返回（completed 需有本地视频）
        if st == "completed":
            return {"status": "ok" if record.get("result_path") and os.path.exists(record.get("result_path", "")) else "error",
                    "video_path": record.get("result_path", ""), "task_id": task_id,
                    "video_url": record.get("result_url", "")}
        if st == "failed":
            return {"status": "error", "video_path": "", "task_id": task_id,
                    "error": record.get("error", "任务已失败"), "failure_stage": record.get("failure_stage", "")}
        # submission_unknown / submitting 无 taskId：不得 POST，不得轮询；等待用户显式重提
        if not task_id:
            record["status"] = record.get("status") or "submission_unknown"
            self._write_record(record)
            return {"status": "error", "video_path": "", "task_id": "",
                    "submission_state": "submission_unknown",
                    "error": record.get("error", "提交结果未知，等待用户显式重提"),
                    "failure_stage": record.get("failure_stage", "picospark_video_submit")}
        # submitted/polling/submitting(有 taskId) → GET-only 轮询
        self.first_frame_path = record.get("first_frame_path", "") or self.first_frame_path
        self.reference_image_path = record.get("reference_image_path", "") or self.reference_image_path
        self.scene_frame_path = record.get("scene_frame_path", "") or self.scene_frame_path
        return self._poll_loop(record, task_id)


def generate_picospark_shot_video(prompt, *, reference_video_path=None,
                                 reference_image_path=None,
                                 target_reference_image_path=None,
                                 target_reference_image_paths=None,
                                 scene_frame_dir=None, output_dir,
                                 ids=None, status_cb=None,
                                 max_polls=None, deadline_seconds=None,
                                 sleep_fn=None, preprocess_fn=None, duration=None):
    """PicoSpark 异步视频生成编排（关键帧预处理 + 提交 + 轮询 + 下载 + 恢复）。

    唯一受控入口：单次 POST，绝不重试 POST；GET-only 恢复。失败不回退原片。
    编辑后的关键帧作为 inputs[0] (first_frame)；不发送参考视频。
    提交时长=max(5, ceil(原镜头时长))，最大 15；完成后由 renderer FFmpeg 裁回原时长。
    首帧是必需输入时，缺少引用不得退化成文生视频；在创建任务前明确 blocked（create POST=0）。

    返回 render_single_shot 期望的 result dict：含 status/video_path/actual_provider/
    actual_model/edited_keyframe_path/scene_frame_path/preprocess_provider/mode/
    task_id/video_url/failure_stage/submission_state/message。
    """
    ids = ids or {}
    record_dir = output_dir or _output_dir()
    os.makedirs(record_dir, exist_ok=True)
    record_path = os.path.join(record_dir, "picospark_video_task.json")
    submit_duration = _compute_submit_duration(duration)

    # 1. 关键帧预处理：PicoSpark 图编辑（仅在没有可复用 edited keyframe 时运行）。
    #    复用已持久化的 first_frame_path，避免恢复时重跑 PicoSpark 图编辑付费调用。
    existing = None
    try:
        with open(record_path, "r", encoding="utf-8") as f:
            existing = json.load(f)
    except Exception:
        existing = None

    edited_keyframe_path = ""
    scene_frame_path = ""
    preprocess_provider = ""
    _reference_image_for_video = ""
    if existing and existing.get("first_frame_path") and os.path.exists(existing["first_frame_path"]):
        edited_keyframe_path = existing["first_frame_path"]
        scene_frame_path = existing.get("scene_frame_path", "")
        preprocess_provider = existing.get("preprocess_provider", "picospark")
    else:
        keyframe_target = (target_reference_image_path
                           or (target_reference_image_paths[0] if target_reference_image_paths else "")
                           or reference_image_path or "")
        if reference_video_path and keyframe_target:
            _preprocess = preprocess_fn or preprocess_keyframe_with_picospark
            pp = _preprocess(reference_video_path, keyframe_target, scene_frame_dir or record_dir,
                             shot_prompt=prompt)
            if pp.get("status") != "ok":
                # 关键帧预处理失败 → 失败，不回退原片；保留 scene_frame 与失败阶段
                return {
                    "status": "error", "video_path": "", "actual_provider": "picospark_video",
                    "actual_model": "picospark_video", "mode": "keyframe_preprocess",
                    "edited_keyframe_path": "", "scene_frame_path": pp.get("scene_frame_path", ""),
                    "preprocess_provider": pp.get("preprocess_provider", "picospark"),
                    "failure_stage": "picospark_keyframe_preprocess",
                    "task_id": "", "video_url": "",
                    "message": f"关键帧预处理失败：{pp.get('message', '')}",
                }
            edited_keyframe_path = pp["edited_keyframe_path"]
            scene_frame_path = pp.get("scene_frame_path", "")
            preprocess_provider = pp.get("preprocess_provider", "picospark")
        else:
            # 无参考视频：产品白底图作为 reference_image（非 first_frame），
            # 模型参考产品外观但不强制从白底图开始生成，避免开头废帧
            edited_keyframe_path = ""
            _reference_image_for_video = keyframe_target if (keyframe_target and os.path.exists(keyframe_target)) else ""

    # 2. PicoSpark 视频任务（提交/恢复 + 轮询 + 下载）
    provider = PicoSparkVideoProvider()
    pstatus = provider.status()
    if not pstatus["available"]:
        return {
            "status": "error", "video_path": "", "actual_provider": "picospark_video",
            "actual_model": "picospark_video", "mode": "first_frame",
            "edited_keyframe_path": edited_keyframe_path, "scene_frame_path": scene_frame_path,
            "preprocess_provider": preprocess_provider, "failure_stage": "picospark_video_unavailable",
            "task_id": "", "video_url": "",
            "message": f"PicoSpark 视频不可用：{pstatus.get('reason', '')}",
        }

    # 必需输入检查：有参考视频时需 first_frame（edited_keyframe_path）；
    # 无参考视频时需 reference_image（_reference_image_for_video）。
    # 缺少引用不得退化成文生视频；在创建任务前明确 blocked（create POST=0）
    _existing_status = existing.get("status") if existing else ""
    _is_new_submit = _existing_status not in (
        "submitting", "submitted", "polling", "submission_unknown",
        "completed", "failed", "error", "timeout")
    _has_required_input = bool(edited_keyframe_path or _reference_image_for_video)
    if _is_new_submit and not _has_required_input:
        _now = int(time.time())
        _blocked_record = {
            "task_id": "", "provider": "picospark_video",
            "plan_id": ids.get("plan_id", ""),
            "variant_id": ids.get("variant_id", ""),
            "shot_id": ids.get("shot_id", ""),
            "first_frame_path": "",
            "reference_image_path": "",
            "scene_frame_path": scene_frame_path,
            "preprocess_provider": preprocess_provider,
            "request_params": {"duration": submit_duration, "ratio": "9:16",
                               "resolution": "1080p", "generateAudio": False},
            "status": "failed", "poll_count": 0, "poll_deadline": 0,
            "created_at": _now, "updated_at": _now,
            "result_url": "", "result_path": "",
            "failure_stage": "picospark_input_blocked",
            "error": "首帧/参考图缺失，阻断生成（create POST=0）",
        }
        _picospark_video_atomic_write_json(record_path, _blocked_record)
        if status_cb:
            try:
                status_cb(stage="failed", task_id="")
            except Exception:
                pass
        return {
            "status": "error", "video_path": "",
            "actual_provider": "picospark_video", "actual_model": "picospark_video",
            "mode": "reference_image",
            "edited_keyframe_path": "", "scene_frame_path": scene_frame_path,
            "preprocess_provider": preprocess_provider,
            "failure_stage": "picospark_input_blocked",
            "task_id": "", "video_url": "",
            "submission_state": "failed",
            "message": "首帧/参考图缺失，阻断生成（create POST=0）",
            "provider": "picospark_video",
        }

    task = PicoSparkVideoTask(
        provider, record_path, ids, first_frame_path=edited_keyframe_path,
        scene_frame_path=scene_frame_path, status_cb=status_cb,
        max_polls=max_polls, deadline_seconds=deadline_seconds, sleep_fn=sleep_fn,
        duration=submit_duration,
        reference_image_path=_reference_image_for_video)

    # 3. 决策：有已持久化记录则恢复（resume_and_wait 处理所有终态/非终态），无记录则全新提交
    if existing:
        result = task.resume_and_wait()
    else:
        result = task.submit_and_wait(prompt)

    return {
        "status": result.get("status", "error"),
        "video_path": result.get("video_path", ""),
        "actual_provider": "picospark_video",
        "actual_model": "picospark_video",
        "mode": "first_frame" if edited_keyframe_path else ("reference_image" if _reference_image_for_video else "text_to_video"),
        "edited_keyframe_path": edited_keyframe_path,
        "scene_frame_path": scene_frame_path,
        "preprocess_provider": preprocess_provider,
        "failure_stage": result.get("failure_stage", ""),
        "task_id": result.get("task_id", ""),
        "video_url": result.get("video_url", "") or result.get("result_url", ""),
        "submission_state": result.get("submission_state", ""),
        "message": result.get("error", ""),
        "provider": "picospark_video",
    }



# ============================================================
# 镜头状态规范化
# ============================================================
_SHOT_STATUS_NORMALIZE = {
    "ok": "generated", "succeeded": "generated", "success": "generated",
    "reuse": "reused", "reused": "reused",
    "generated": "generated", "running": "running",
    "pending": "pending", "queued": "pending",
    "failed": "failed", "error": "failed", "cancelled": "failed",
}

SHOT_ACTIVE_STATES = ("pending", "running", "generated", "reused", "failed")
SHOT_TERMINAL_STATES = ("generated", "reused", "failed")
SHOT_SUCCESS_STATES = ("generated", "reused")


def normalize_shot_status(status):
    """规范化镜头状态。

    活跃状态：pending / running / generated / reused / failed。
    读取层接受旧 ok/succeeded/reuse 并规范化；新写入只写当前状态。
    未知状态统一为 failed。
    """
    if not status:
        return "pending"
    return _SHOT_STATUS_NORMALIZE.get(str(status).strip().lower(), "failed")


def _as_float_safe(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ============================================================
# Gemini 原料提示词生成 provider
# ============================================================
class GeminiMaterialPromptProvider:
    """用 Gemini 生成原料替换的视频编辑提示词。

    从环境变量读取 Gemini 配置，密钥不写入任何文件。
    """

    name = "gemini"

    def __init__(self):
        self.base_url = _gemini_base_url()
        self.api_key = _gemini_api_key()
        self.model = _env("GEMINI_MODEL", "gemini-2.5-flash")

    def status(self):
        available = bool(self.base_url and self.api_key)
        return {
            "available": available,
            "reason": "" if available else "Gemini 未配置",
            "provider": self.name,
            "model": self.model,
        }

    def _headers(self):
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

    def _build_prompt(self, shot_info):
        """构建 Gemini 提示词，输入包含所有约束，使用通用约束而非特定原料。"""
        source_material = shot_info.get("source_material", "")
        source_state = shot_info.get("source_state", "")
        target_material = shot_info.get("target_material", "")
        target_state = shot_info.get("target_state", "")
        action = shot_info.get("action", "")
        description = shot_info.get("description", "")
        target_state_label = shot_info.get("target_state_label", "")
        duration = shot_info.get("duration_seconds", 0)

        return f"""你是一名专业视频编辑和 AI 视频生成提示词工程师。请为以下原料替换镜头生成一段可直接用于 AI 视频生成的中文提示词。

## 原镜头信息
- 客观描述：{description}
- 源原料：{source_material}
- 源状态：{source_state}
- 原料动作：{action or '无法判断'}
- 镜头时长：{duration:.2f} 秒

## 替换目标
- 目标原料：{target_material}
- 目标状态：{target_state}（{target_state_label}）
- 参考图用途：锁定目标原料的外观（颜色、形状、质感），不改变场景和机位

## 必须保留
- 设备外观、位置、品牌标识
- 产品外观、包装、颜色和 Logo
- 人物手部（如有）的动作和位置
- 背景环境、构图、光线、机位、镜头运动
- 镜头时长

## 禁止
- {source_material}残留
- 原料残留痕迹、不自然颜色残留
- 设备变形、手部变形
- 背景漂移、构图变化

## 输出格式
只输出一个合法 JSON 对象，不要 Markdown：
{{
  "generation_prompt": "完整的中文视频生成提示词，包含主体、动作、场景、景别、机位、运镜、光线、风格和时长",
  "negative_prompt": "需要避免的元素",
  "preserve_notes": "必须保留的元素清单"
}}
"""

    def _call_chat(self, user_prompt, timeout=60):
        """调用 Gemini chat completions，返回 content 字符串。

        瞬时故障（429/5xx/超时/连接错误）经 _chat_completions_post_with_retry
        有界重试；耗尽时抛出 _ChatCompletionsRetryExhausted（含 attempts/最后状态），
        由 generate_prompt 捕获后走 fallback。401/403 等不可重试错误立即失败。
        """
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": user_prompt}],
            "max_tokens": 2000,
            "temperature": 0.3,
        }
        resp = _chat_completions_post_with_retry(
            f"{self.base_url}/chat/completions",
            json=payload,
            headers=self._headers(),
            timeout=timeout,
            request_desc="原料提示词 chat/completions",
        )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("模型响应缺少正文")
        return content

    def _parse_json_content(self, content):
        """解析模型返回的 JSON 内容，兼容代码块和前后说明文字。"""
        import re
        cleaned = content.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start == -1 or end <= start:
                raise
            return json.loads(cleaned[start:end + 1])

    def generate_prompt(self, shot_info, timeout=60):
        """为单个镜头生成提示词，返回 {status, prompt_provider, generation_prompt, ...}。

        JSON 解析失败时允许一次 Gemini JSON 修复重试，再失败才 fallback。
        """
        if not self.status()["available"]:
            return self._fallback_prompt(shot_info, "Gemini 不可用，使用 fallback 提示词")
        user_prompt = self._build_prompt(shot_info)
        try:
            content = self._call_chat(user_prompt, timeout=timeout)
            try:
                parsed = self._parse_json_content(content)
            except (json.JSONDecodeError, ValueError):
                # 首次 JSON 解析失败，让 Gemini 修复一次（不重新生成内容）
                repair_instruction = (
                    "把下面内容修复为一个合法 JSON 对象。不得新增事实，不得删减已有字段，"
                    "只输出纯 JSON，不要代码块或说明。\n\n" + content
                )
                repaired_content = self._call_chat(repair_instruction, timeout=timeout)
                parsed = self._parse_json_content(repaired_content)
            return {
                "status": "ok",
                "prompt_provider": "gemini",
                "generation_prompt": str(parsed.get("generation_prompt", "")).strip(),
                "negative_prompt": str(parsed.get("negative_prompt", "")).strip(),
                "preserve_notes": parsed.get("preserve_notes", []),
                "message": "",
            }
        except Exception as error:
            return self._fallback_prompt(shot_info, _safe_error_message(error, self.api_key))

    def _fallback_prompt(self, shot_info, reason):
        """确定性 fallback，明确标记非 Gemini，使用通用约束。"""
        source_material = shot_info.get("source_material", "原料")
        target_material = shot_info.get("target_material", "目标原料")
        source_state = shot_info.get("source_state", "raw")
        target_state = shot_info.get("target_state", "raw")
        target_state_label = shot_info.get("target_state_label", target_material)
        description = shot_info.get("description", "")
        duration = shot_info.get("duration_seconds", 0)
        gen_prompt = (
            f"保持原镜头的设备、产品、人物、手部、背景、构图、光线、机位和镜头运动不变，"
            f"只将{source_material}({source_state})替换为{target_state_label}。"
            f"原画面：{description}。"
            f"目标：{target_material}处于{target_state}状态，颜色和质感与参考图一致。"
            f"时长{duration:.2f}秒，9:16竖屏。"
        )
        neg_prompt = (
            f"禁止{source_material}残留、原料残留痕迹、不自然颜色残留、"
            f"设备变形、手部变形、背景漂移、构图变化、无关品牌、水印、乱码"
        )
        return {
            "status": "ok",
            "prompt_provider": "fallback",
            "generation_prompt": gen_prompt,
            "negative_prompt": neg_prompt,
            "preserve_notes": ["设备外观", "产品外观", "人物手部", "背景环境", "构图", "光线", "机位", "镜头运动", "时长"],
            "message": reason,
        }


def generate_material_prompts_batch(shots, material_profile):
    """为所有需要生成的镜头批量调用 Gemini 生成提示词。

    shots: timeline 中的镜头列表（会被原地修改，写入 generation_prompt/prompt_provider）
    material_profile: 含 target_material, target_state_labels, source_material
    返回 warnings 列表
    """
    provider = GeminiMaterialPromptProvider()
    warnings = []
    target_state_labels = _as_dict(material_profile.get("target_state_labels"))
    target_material = material_profile.get("target_material", "")
    source_material = material_profile.get("source_material", "")

    # 收集需要生成的唯一镜头
    to_generate = []
    for shot in shots:
        if shot.get("operation") == "replace_material" and not shot.get("needs_confirmation"):
            to_generate.append(shot)

    if not to_generate:
        return warnings

    for shot in to_generate:
        source_state = shot.get("source_state", "raw")
        target_state = shot.get("target_state", "raw")
        shot_info = {
            "source_material": shot.get("source_material", source_material),
            "source_state": source_state,
            "target_material": target_material,
            "target_state": target_state,
            "target_state_label": target_state_labels.get(target_state, target_material),
            "action": shot.get("material_action", ""),
            "description": shot.get("description", ""),
            "duration_seconds": shot.get("duration_seconds", 0),
        }
        result = provider.generate_prompt(shot_info)
        shot["generation_prompt"] = result.get("generation_prompt", "")
        shot["negative_generation_prompt"] = result.get("negative_prompt", "")
        shot["prompt_provider"] = result.get("prompt_provider", "fallback")
        if result.get("prompt_provider") != "gemini":
            warnings.append(
                f"镜头{shot.get('shot_id')} 提示词由 fallback 生成（非 Gemini）：{result.get('message', '')}"
            )
    return warnings


def enrich_material_plan_prompts(plan):
    """对已构建的 plan 中的唯一镜头签名调用 Gemini 一次，复用到所有 variants。

    按 shot_id/source_state/target_state/action/description 去重，
    成功写入所有同签名镜头。Gemini 失败时使用 fallback 并添加 warning。
    返回 warnings 列表。
    """
    provider = GeminiMaterialPromptProvider()
    warnings = []
    material_profile = _as_dict(plan.get("material_profile"))
    target_state_labels = _as_dict(material_profile.get("target_state_labels"))
    target_material = material_profile.get("target_material", "")
    source_material = material_profile.get("source_material", "")

    # 收集所有 variants 中需要生成的镜头签名
    signature_to_shots = {}
    for variant in plan.get("variants", []):
        for shot in variant.get("timeline", []):
            if shot.get("operation") == "replace_material" and not shot.get("needs_confirmation"):
                sig = (
                    shot.get("source_state", ""),
                    shot.get("target_state", ""),
                    shot.get("source_material", source_material),
                    shot.get("material_action", ""),
                    shot.get("description", ""),
                    shot.get("duration_seconds", 0),
                )
                signature_to_shots.setdefault(sig, []).append(shot)

    if not signature_to_shots:
        return warnings

    # 每个唯一签名只调用 Gemini 一次
    for sig, shots in signature_to_shots.items():
        source_state, target_state, src_mat, action, description, duration = sig
        shot_info = {
            "source_material": src_mat or source_material,
            "source_state": source_state,
            "target_material": target_material,
            "target_state": target_state,
            "target_state_label": target_state_labels.get(target_state, target_material),
            "action": action,
            "description": description,
            "duration_seconds": duration,
        }
        result = provider.generate_prompt(shot_info, timeout=30)
        gen_prompt = result.get("generation_prompt", "")
        neg_prompt = result.get("negative_prompt", "")
        prompt_provider = result.get("prompt_provider", "fallback")
        for shot in shots:
            shot["generation_prompt"] = gen_prompt
            shot["negative_generation_prompt"] = neg_prompt
            shot["prompt_provider"] = prompt_provider
        if prompt_provider != "gemini":
            shot_ids = [str(s.get("shot_id", "?")) for s in shots]
            warnings.append(
                f"镜头{','.join(shot_ids)} 提示词由 fallback 生成（非 Gemini）：{result.get('message', '')}"
            )
    return warnings


def generate_powder_reference_prompt(source_material, target_material, target_state_label,
                                     user_requirements="", timeout=30):
    """用 Gemini 生成适合粉末参考图生图的结构化 prompt。

    返回 {status, prompt_provider, generation_prompt, message}
    """
    provider = GeminiMaterialPromptProvider()
    if not provider.status()["available"]:
        return _powder_fallback_prompt(source_material, target_material, target_state_label,
                                        user_requirements, "Gemini 不可用")
    user_prompt = f"""你是一名产品摄影和 AI 图片生成提示词工程师。请为以下参考图生图任务生成一段中文生图提示词。

## 任务
为原料替换项目生成一张粉末状态参考图。

## 原料信息
- 源原料：{source_material}
- 目标原料：{target_material}
- 目标状态：{target_state_label}（粉末状态）
- 用户额外要求：{user_requirements or '无'}

## 要求
- 参考图用于锁定目标原料粉末状态的外观（颜色、形状、质感）
- 白色或浅色背景，柔和自然光，特写镜头
- 粉末质感细腻均匀
- 无源原料残留，无深色粉末

## 输出格式
只输出一个合法 JSON 对象：
{{
  "generation_prompt": "完整的中文生图提示词",
  "negative_prompt": "需要避免的元素"
}}
"""
    try:
        content = provider._call_chat(user_prompt, timeout=timeout)
        try:
            parsed = provider._parse_json_content(content)
        except (json.JSONDecodeError, ValueError):
            repair_instruction = (
                "把下面内容修复为一个合法 JSON 对象。不得新增事实，不得删减已有字段，"
                "只输出纯 JSON，不要代码块或说明。\n\n" + content
            )
            repaired_content = provider._call_chat(repair_instruction, timeout=timeout)
            parsed = provider._parse_json_content(repaired_content)
        return {
            "status": "ok",
            "prompt_provider": "gemini",
            "generation_prompt": str(parsed.get("generation_prompt", "")).strip(),
            "negative_prompt": str(parsed.get("negative_prompt", "")).strip(),
            "message": "",
        }
    except Exception as error:
        return _powder_fallback_prompt(source_material, target_material, target_state_label,
                                        user_requirements, _safe_error_message(error, provider.api_key))


def _powder_fallback_prompt(source_material, target_material, target_state_label,
                             user_requirements, reason):
    """粉末参考图 prompt 的确定性 fallback，使用 target_material 动态构造。"""
    prompt = (
        f"细腻{target_material}粉堆放在木勺上，特写镜头，柔和自然光，"
        f"白色背景，粉末质感细腻均匀，无{source_material}残留"
    )
    if user_requirements:
        prompt += f"；{user_requirements}"
    return {
        "status": "ok",
        "prompt_provider": "fallback",
        "generation_prompt": prompt,
        "negative_prompt": f"禁止{source_material}残留、原料残留痕迹",
        "message": reason,
    }


# 各状态参考图的描述与外观要求（用于 Gemini 提示词与 fallback）
_STATE_REFERENCE_META = {
    "powder": {
        "label": "粉末状态",
        "appearance": "粉末质感细腻均匀，堆放在器皿上",
        "forbid": "无源原料残留，无深色结块",
    },
    "liquid": {
        "label": "液体/浆状状态",
        "appearance": "流动或粘稠的液体/浆状质感，盛于透明或浅色容器",
        "forbid": "无源原料颗粒残留，无杂质悬浮",
    },
}


def generate_state_reference_prompt(state, source_material, target_material, target_state_label,
                                    user_requirements="", timeout=30):
    """用 Gemini 为指定状态（powder/liquid）生成参考图生图提示词。

    返回 {status, prompt_provider, generation_prompt, negative_prompt, message}。
    Gemini 不可用或调用失败时使用确定性 fallback（prompt_provider=fallback），
    不伪造 Gemini 成功。
    """
    state = str(state or "").lower().strip()
    if state == "powder":
        return generate_powder_reference_prompt(source_material, target_material, target_state_label,
                                                user_requirements, timeout=timeout)
    meta = _STATE_REFERENCE_META.get(state)
    if not meta:
        return _state_fallback_prompt(state, source_material, target_material, target_state_label,
                                      user_requirements, f"不支持的状态：{state}")
    provider = GeminiMaterialPromptProvider()
    if not provider.status()["available"]:
        return _state_fallback_prompt(state, source_material, target_material, target_state_label,
                                       user_requirements, "Gemini 不可用")
    user_prompt = f"""你是一名产品摄影和 AI 图片生成提示词工程师。请为以下参考图生图任务生成一段中文生图提示词。

## 任务
为原料替换项目生成一张{meta["label"]}参考图。

## 原料信息
- 源原料：{source_material}
- 目标原料：{target_material}
- 目标状态：{target_state_label}（{meta["label"]}）
- 用户额外要求：{user_requirements or '无'}

## 要求
- 参考图用于锁定目标原料{meta["label"]}的外观（颜色、形状、质感）
- 白色或浅色背景，柔和自然光，特写镜头
- {meta["appearance"]}
- {meta["forbid"]}

## 输出格式
只输出一个合法 JSON 对象：
{{
  "generation_prompt": "完整的中文生图提示词",
  "negative_prompt": "需要避免的元素"
}}
"""
    try:
        content = provider._call_chat(user_prompt, timeout=timeout)
        try:
            parsed = provider._parse_json_content(content)
        except (json.JSONDecodeError, ValueError):
            repair_instruction = (
                "把下面内容修复为一个合法 JSON 对象。不得新增事实，不得删减已有字段，"
                "只输出纯 JSON，不要代码块或说明。\n\n" + content
            )
            repaired_content = provider._call_chat(repair_instruction, timeout=timeout)
            parsed = provider._parse_json_content(repaired_content)
        return {
            "status": "ok",
            "prompt_provider": "gemini",
            "generation_prompt": str(parsed.get("generation_prompt", "")).strip(),
            "negative_prompt": str(parsed.get("negative_prompt", "")).strip(),
            "message": "",
        }
    except Exception as error:
        return _state_fallback_prompt(state, source_material, target_material, target_state_label,
                                      user_requirements, _safe_error_message(error, provider.api_key))


def _state_fallback_prompt(state, source_material, target_material, target_state_label,
                           user_requirements, reason):
    """指定状态参考图 prompt 的确定性 fallback，使用 target_material 动态构造。"""
    state = str(state or "").lower().strip()
    meta = _STATE_REFERENCE_META.get(state, {"appearance": str(target_state_label or target_material),
                                              "forbid": f"无{source_material}残留"})
    prompt = (
        f"{target_material}的{meta.get('appearance', target_state_label)}，特写镜头，"
        f"柔和自然光，白色背景，无{source_material}残留"
    )
    if user_requirements:
        prompt += f"；{user_requirements}"
    return {
        "status": "ok",
        "prompt_provider": "fallback",
        "generation_prompt": prompt,
        "negative_prompt": f"禁止{source_material}残留、原料残留痕迹",
        "message": reason,
    }


def _build_state_reference_user_prompt(meta, source_material, target_material,
                                        target_state_label, user_requirements):
    """构建状态参考图生图提示词的 Gemini user prompt（powder/liquid 通用）。"""
    return f"""你是一名产品摄影和 AI 图片生成提示词工程师。请为以下参考图生图任务生成一段中文生图提示词。

## 任务
为原料替换项目生成一张{meta["label"]}参考图。

## 原料信息
- 源原料：{source_material}
- 目标原料：{target_material}
- 目标状态：{target_state_label}（{meta["label"]}）
- 用户额外要求：{user_requirements or '无'}

## 要求
- 参考图用于锁定目标原料{meta["label"]}的外观（颜色、形状、质感）
- 白色或浅色背景，柔和自然光，特写镜头
- {meta["appearance"]}
- {meta["forbid"]}

## 输出格式
只输出一个合法 JSON 对象：
{{
  "generation_prompt": "完整的中文生图提示词",
  "negative_prompt": "需要避免的元素"
}}
"""


def generate_state_reference_prompt_strict(state, source_material, target_material,
                                            target_state_label, user_requirements="",
                                            timeout=30):
    """严格模式：仅当 Gemini 真调用成功且返回合法非空内容时 status=ok、prompt_provider=gemini。

    Gemini 未配置、异常、返回空或非法内容一律 status=error，禁止确定性 fallback 返回 ok。
    供 ai_fill_state 使用；旧端点继续使用允许 fallback 的 generate_state_reference_prompt。
    返回 {status, prompt_provider, generation_prompt, negative_prompt, message}。
    """
    state = str(state or "").lower().strip()
    meta = _STATE_REFERENCE_META.get(state)
    if not meta:
        return {"status": "error", "prompt_provider": "", "generation_prompt": "",
                "negative_prompt": "", "message": f"不支持的状态：{state}"}
    provider = GeminiMaterialPromptProvider()
    if not provider.status()["available"]:
        return {"status": "error", "prompt_provider": "", "generation_prompt": "",
                "negative_prompt": "", "message": "Gemini 未配置，无法生成状态参考图提示词"}
    user_prompt = _build_state_reference_user_prompt(
        meta, source_material, target_material, target_state_label, user_requirements)
    try:
        content = provider._call_chat(user_prompt, timeout=timeout)
        try:
            parsed = provider._parse_json_content(content)
        except (json.JSONDecodeError, ValueError):
            return {"status": "error", "prompt_provider": "", "generation_prompt": "",
                    "negative_prompt": "", "message": "Gemini 返回非法 JSON，无法生成状态参考图提示词"}
        gen_prompt = str(parsed.get("generation_prompt", "")).strip()
        neg_prompt = str(parsed.get("negative_prompt", "")).strip()
        if not gen_prompt:
            return {"status": "error", "prompt_provider": "", "generation_prompt": "",
                    "negative_prompt": "", "message": "Gemini 返回的 generation_prompt 为空"}
        return {
            "status": "ok",
            "prompt_provider": "gemini",
            "generation_prompt": gen_prompt,
            "negative_prompt": neg_prompt,
            "message": "",
        }
    except Exception as error:
        return {"status": "error", "prompt_provider": "", "generation_prompt": "",
                "negative_prompt": "", "message": _safe_error_message(error, provider.api_key)}
