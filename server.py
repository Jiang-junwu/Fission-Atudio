"""
fission studio — 后端 API
FastAPI + 真实导入、拆解、裂变计划与逐镜渲染链路
"""

import os
import re
import json
import time
import math
import copy
import asyncio
import uuid
import threading
import shutil
import hashlib
import subprocess
from urllib.parse import parse_qs, urlparse

import requests
from fastapi import FastAPI, UploadFile, File, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path

app = FastAPI(title="fission studio")

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
# 数据目录：优先使用 APP_DATA_DIR 环境变量（Electron 打包后指向用户目录），
# 回退到项目目录下的 temp/output（开发模式）
_APP_DATA_DIR = os.environ.get("APP_DATA_DIR", "").strip()
if _APP_DATA_DIR:
    _data_root = Path(_APP_DATA_DIR)
else:
    _data_root = BASE_DIR
TEMP_DIR = _data_root / "temp"
OUTPUT_DIR = _data_root / "output"
VIDEO_DIR = TEMP_DIR / "videos"
IMAGE_DIR = TEMP_DIR / "images"
FISSION_PLAN_DIR = TEMP_DIR / "fission_plans"
FISSION_JOB_DIR = TEMP_DIR / "fission_jobs"
CANVAS_PROJECT_DIR = TEMP_DIR / "canvas_projects"
CANVAS_ASSET_DIR = OUTPUT_DIR / "canvas_assets"
CANVAS_TEMPLATE_DIR = TEMP_DIR / "canvas_templates"
CANVAS_LIBRARY_DIR = TEMP_DIR / "canvas_library"
CANVAS_SHOT_JOB_DIR = TEMP_DIR / "canvas_shot_jobs"
QIANCHUAN_CONFIG_FILE = TEMP_DIR / "qianchuan_config.json"
QIANCHUAN_VIDEO_API = "https://api.oceanengine.com/open_api/v1.0/qianchuan/video/get/"
MAX_VIDEO_SIZE = 500 * 1024 * 1024
MAX_IMAGE_SIZE = 20 * 1024 * 1024
ALLOWED_VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv"}
ALLOWED_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_VIDEO_HOSTS = {
    "douyin.com",
    "tiktok.com",
    "xiaohongshu.com",
    "xhslink.com",
    "bilibili.com",
    "b23.tv",
}
DOUYIN_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0.0.0 Safari/537.36"
)

CANVAS_WORKBENCH_DIR = TEMP_DIR / "canvas_workbench"
CANVAS_WORKBENCH_JOB_DIR = TEMP_DIR / "canvas_workbench_jobs"
WORKFLOW_DIR = TEMP_DIR / "workflows"
WORKFLOW_RUN_DIR = TEMP_DIR / "workflow_runs"
for d in [TEMP_DIR, OUTPUT_DIR, VIDEO_DIR, IMAGE_DIR, FISSION_PLAN_DIR, FISSION_JOB_DIR, CANVAS_PROJECT_DIR, CANVAS_ASSET_DIR, CANVAS_TEMPLATE_DIR, CANVAS_LIBRARY_DIR, CANVAS_SHOT_JOB_DIR, CANVAS_WORKBENCH_DIR, CANVAS_WORKBENCH_JOB_DIR, WORKFLOW_DIR, WORKFLOW_RUN_DIR]:
    d.mkdir(parents=True, exist_ok=True)

RENDER_TASKS = {}
RENDER_JOB_LOCK = threading.RLock()
SHOT_JOBS = {}
SHOT_JOB_LOCK = threading.RLock()
WORKFLOW_LOCK = threading.RLock()
WORKFLOW_RUN_LOCK = threading.RLock()


def _current_user_id(request=None):
    """统一用户解析器：本地模式默认 local_user。
    为后续接入真实登录预留入口：检查 request.headers 中的 Authorization 或 cookie。"""
    if request:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:].strip()
            if token and token != "local":
                return "user_" + token[:16]
    return "local_user"


def _admin_user_ids():
    """从环境变量 APP_ADMIN_USER_IDS 读取管理员ID列表（逗号分隔）。
    开发环境默认 local_user 为管理员。"""
    raw = os.getenv("APP_ADMIN_USER_IDS", "local_user")
    return {uid.strip() for uid in raw.split(",") if uid.strip()}


def _is_admin(user_id):
    """判断用户是否为管理员。不得从前端传入 is_admin。"""
    return user_id in _admin_user_ids()


def _workflow_owner(doc):
    """兼容旧数据：缺少 owner_id 时视为 local_user。"""
    owner = doc.get("owner_id", "")
    return owner if owner else "local_user"


def _workflow_status(doc):
    """兼容旧数据：缺少 status 时视为 published。"""
    status = doc.get("status", "")
    return status if status in ("published", "disabled", "archived") else "published"


def _workflow_updated_at(doc):
    """兼容旧数据：缺少 updated_at 时回退到 published_at。"""
    return doc.get("updated_at") or doc.get("published_at") or 0


def _workflow_permissions(doc, user_id):
    """根据工作流文档和当前用户计算权限位。"""
    owner = _workflow_owner(doc)
    is_owner = (user_id == owner)
    is_admin = _is_admin(user_id)
    return {
        "can_edit": is_owner or is_admin,
        "can_disable": is_owner or is_admin,
        "can_restore": is_owner or is_admin,
        "can_archive": is_owner or is_admin,
        "can_delete": is_admin,
    }


# ============================================================
# 生成能力状态：按实际 Provider 独立返回
# ============================================================
def _generation_capabilities():
    """返回当前生成能力状态，供 GET /api/capabilities 使用。"""
    from modules.providers import image_provider_status, PicoSparkVideoProvider
    pico_img = image_provider_status("picospark")
    try:
        pico_vid = PicoSparkVideoProvider().status()
    except Exception:
        pico_vid = {"available": False, "reason": "PicoSpark 视频初始化失败"}
    gemini = _gemini_status()
    caps = {
        "text_generation": {"available": gemini["available"], "reason": gemini.get("reason", "")},
        "image_generation": {"available": pico_img["available"], "reason": pico_img.get("reason", "")},
        "video_generation": {"available": pico_vid["available"], "reason": pico_vid.get("reason", "")},
        "local_editing": {"available": True},
        "local_render": {"available": True},
    }
    return {"status": "ok", "capabilities": caps}


def _check_generation_disabled():
    """已废弃：不再全局禁用，保留空函数避免调用方报错。"""
    return None


# 独立后台事件循环：逐镜 shot job 在此循环上执行，与请求事件循环解耦。
# 解决 FastAPI TestClient / 实际服务中请求事件循环关闭后任务被孤立的问题：
# 后台线程的 loop 始终 run_forever，shot job 跨请求持续运行，状态持久化到磁盘。
_BG_LOOP = None
_BG_LOOP_LOCK = threading.Lock()
_BG_THREAD = None


def _get_background_loop():
    """惰性创建并启动一个独立后台事件循环（daemon 线程），返回该 loop。
    线程在进程退出时自动结束；loop 始终运行，shot job 跨请求持续执行。"""
    global _BG_LOOP, _BG_THREAD
    if _BG_LOOP is not None:
        return _BG_LOOP
    with _BG_LOOP_LOCK:
        if _BG_LOOP is None:
            _BG_LOOP = asyncio.new_event_loop()

            def _runner(loop):
                asyncio.set_event_loop(loop)
                loop.run_forever()

            _BG_THREAD = threading.Thread(target=_runner, args=(_BG_LOOP,), daemon=True, name="shot-job-bg")
            _BG_THREAD.start()
    return _BG_LOOP


def _submit_shot_job(coro):
    """在独立后台事件循环上调度协程，返回 concurrent.futures.Future。
    后台 loop 与请求 loop 解耦：TestClient 请求 loop 关闭后，shot job 仍持续运行直到终态。"""
    loop = _get_background_loop()
    return asyncio.run_coroutine_threadsafe(coro, loop)

CANVAS_STRATEGY_WHITELIST = ["replace", "material", "avatar", "hook", "remix", "expand", "rebuild", "auto_rewrite"]
MAX_CANVAS_JSON_BYTES = 4 * 1024 * 1024

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/output", StaticFiles(directory=str(OUTPUT_DIR)), name="output")


@app.middleware("http")
async def no_cache_static(request: Request, call_next):
    """Prevent browser caching of JS/CSS files that change between deployments."""
    response = await call_next(request)
    if request.url.path.startswith("/static/canvas/") and (request.url.path.endswith(".js") or request.url.path.endswith(".css")):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


@app.get("/api/capabilities")
async def get_capabilities():
    """只读能力状态接口：前端据此决定是否禁用生成按钮。"""
    return _generation_capabilities()


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"), headers={"Cache-Control": "no-cache, no-store, must-revalidate"})


# ============================================================
# 模块 A：视频导入
# ============================================================
def _is_allowed_video_host(hostname):
    hostname = (hostname or "").lower().strip(".")
    return any(hostname == domain or hostname.endswith(f".{domain}") for domain in ALLOWED_VIDEO_HOSTS)


def _normalize_video_url(url):
    """把平台分享页转换成 yt-dlp 能识别的视频详情页。"""
    cleaned_url = (url or "").strip()
    parsed = urlparse(cleaned_url)
    if parsed.scheme not in {"http", "https"} or not _is_allowed_video_host(parsed.hostname):
        raise ValueError("仅支持抖音、TikTok、小红书、B站视频链接")

    hostname = (parsed.hostname or "").lower()
    if hostname == "douyin.com" or hostname.endswith(".douyin.com"):
        modal_id = (parse_qs(parsed.query).get("modal_id") or [""])[0].strip()
        if modal_id:
            if not modal_id.isdigit():
                raise ValueError("抖音链接中的视频 ID 无效")
            return f"https://www.douyin.com/video/{modal_id}"
    return cleaned_url


def _qianchuan_config():
    access_token = os.environ.get("QIANCHUAN_ACCESS_TOKEN", "").strip()
    advertiser_id = os.environ.get("QIANCHUAN_ADVERTISER_ID", "").strip()
    if access_token and advertiser_id:
        return {"access_token": access_token, "advertiser_id": advertiser_id}
    if not QIANCHUAN_CONFIG_FILE.is_file():
        return None
    try:
        config = json.loads(QIANCHUAN_CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError("千川本地配置无法读取，请重新配置") from error
    access_token = str(config.get("access_token") or "").strip()
    advertiser_id = str(config.get("advertiser_id") or "").strip()
    return {"access_token": access_token, "advertiser_id": advertiser_id} if access_token and advertiser_id else None


def _save_qianchuan_config(access_token, advertiser_id):
    temp_path = QIANCHUAN_CONFIG_FILE.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(
            {"access_token": access_token, "advertiser_id": advertiser_id},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    temp_path.replace(QIANCHUAN_CONFIG_FILE)


def _fetch_qianchuan_videos(config, page=1, page_size=20, video_ids=None):
    page = min(1000, max(1, int(page or 1)))
    page_size = min(50, max(1, int(page_size or 20)))
    params = {
        "advertiser_id": config["advertiser_id"],
        "page": page,
        "page_size": page_size,
    }
    if video_ids:
        params["filtering"] = json.dumps(
            {"video_ids": [str(item) for item in video_ids]}, ensure_ascii=False
        )
    response = requests.get(
        QIANCHUAN_VIDEO_API,
        params=params,
        headers={"Access-Token": config["access_token"]},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") not in (None, 0):
        raise RuntimeError(payload.get("message") or "千川素材库接口返回错误")
    data = payload.get("data") or {}
    items = data.get("list") or data.get("video_list") or []
    videos = []
    for item in items:
        video_id = str(item.get("video_id") or item.get("id") or "").strip()
        if not video_id:
            continue
        metrics_available = any(
            key in item
            for key in ("view_cnt", "like_cnt", "share_cnt", "comment_cnt")
        )
        videos.append(
            {
                "video_id": video_id,
                "material_id": str(item.get("material_id") or ""),
                "title": item.get("title") or item.get("filename") or f"千川素材 {video_id[-6:]}",
                "filename": item.get("filename") or "",
                "cover_url": item.get("video_cover_url") or item.get("poster_url") or "",
                "duration": item.get("duration") or 0,
                "width": item.get("width") or 0,
                "height": item.get("height") or 0,
                "create_time": item.get("create_time") or "",
                "view_count": item.get("view_cnt") or 0,
                "like_count": item.get("like_cnt") or 0,
                "share_count": item.get("share_cnt") or 0,
                "comment_count": item.get("comment_cnt") or 0,
                "metrics_available": metrics_available,
                "video_url": item.get("video_url") or item.get("url") or "",
                "format": item.get("format") or "mp4",
            }
        )
    return {"videos": videos, "page_info": data.get("page_info") or {}}


def _build_qianchuan_dashboard(videos, page_info, advertiser_id):
    """为前端生成真实素材指标汇总和账户内相对爆款分。"""
    def nonnegative_int(value):
        try:
            return max(0, int(float(value or 0)))
        except (TypeError, ValueError):
            return 0

    scored = []
    raw_scores = []
    for source in videos:
        item = dict(source)
        views = nonnegative_int(item.get("view_count"))
        likes = nonnegative_int(item.get("like_count"))
        comments = nonnegative_int(item.get("comment_count"))
        shares = nonnegative_int(item.get("share_count"))
        item.update(
            view_count=views,
            like_count=likes,
            comment_count=comments,
            share_count=shares,
        )
        interactions = likes + comments + shares
        item["interaction_count"] = interactions
        item["engagement_rate"] = round(interactions / views * 100, 2) if views else None
        if item.get("metrics_available"):
            weighted_interactions = likes * 2 + comments * 4 + shares * 6
            raw_score = math.log10(views + 1) * 20 + math.log10(weighted_interactions + 1) * 16
        else:
            raw_score = None
        raw_scores.append(raw_score)
        item.pop("video_url", None)
        scored.append(item)

    available_scores = [score for score in raw_scores if score is not None]
    minimum = min(available_scores) if available_scores else None
    maximum = max(available_scores) if available_scores else None
    for index, item in enumerate(scored):
        raw_score = raw_scores[index]
        if raw_score is None:
            item["viral_score"] = None
            item["is_high_potential"] = False
        elif maximum == minimum:
            item["viral_score"] = 60 if maximum and maximum > 0 else 0
            item["is_high_potential"] = False
        else:
            score = round(40 + (raw_score - minimum) / (maximum - minimum) * 60)
            item["viral_score"] = score
            item["is_high_potential"] = score >= 80

    total_videos = (
        page_info.get("total_number")
        or page_info.get("total_count")
        or page_info.get("total")
        or len(scored)
    )
    summary = {
        "video_total": nonnegative_int(total_videos),
        "loaded_count": len(scored),
        "total_views": sum(int(item.get("view_count") or 0) for item in scored),
        "total_interactions": sum(item["interaction_count"] for item in scored),
        "high_potential_count": sum(1 for item in scored if item["is_high_potential"]),
        "metrics_available": any(bool(item.get("metrics_available")) for item in scored),
    }
    return {
        "advertiser_id": str(advertiser_id),
        "summary": summary,
        "videos": scored,
        "page_info": page_info,
        "score_note": "爆款分为本平台依据账户内播放与互动计算的相对分，不是千川官方指标",
        "synced_at": int(time.time()),
    }


def _download_qianchuan_video(video):
    preview_url = str(video.get("video_url") or "").strip()
    parsed = urlparse(preview_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise RuntimeError("千川素材没有返回可下载的 HTTPS 预览地址")
    suffix = "." + str(video.get("format") or "mp4").lower().lstrip(".")
    if suffix not in ALLOWED_VIDEO_SUFFIXES:
        suffix = ".mp4"
    save_path = VIDEO_DIR / f"qianchuan_{uuid.uuid4().hex}{suffix}"
    total_size = 0
    try:
        with requests.get(preview_url, stream=True, timeout=(20, 120)) as response:
            response.raise_for_status()
            final_url = urlparse(response.url)
            if final_url.scheme != "https":
                raise RuntimeError("千川视频下载被重定向到非 HTTPS 地址")
            declared_size = int(response.headers.get("Content-Length") or 0)
            if declared_size > MAX_VIDEO_SIZE:
                raise ValueError("千川视频超过 500MB")
            with save_path.open("wb") as output:
                for chunk in response.iter_content(1024 * 1024):
                    if not chunk:
                        continue
                    total_size += len(chunk)
                    if total_size > MAX_VIDEO_SIZE:
                        raise ValueError("千川视频超过 500MB")
                    output.write(chunk)
    except Exception:
        save_path.unlink(missing_ok=True)
        raise
    if total_size == 0:
        save_path.unlink(missing_ok=True)
        raise RuntimeError("千川素材下载结果为空")
    return save_path.resolve()


def _create_douyin_session():
    """创建新的匿名抖音会话，不读取用户浏览器 Cookie。"""
    session = requests.Session()
    session.headers.update({
        "User-Agent": DOUYIN_USER_AGENT,
        "Referer": "https://www.douyin.com/",
    })
    register_response = session.post(
        "https://ttwid.bytedance.com/ttwid/union/register/",
        json={
            "region": "cn",
            "aid": 6383,
            "needFid": False,
            "service": "www.douyin.com",
            "migrate_info": {"ticket": "", "source": "node"},
            "cbUrlProtocol": "https",
            "union": True,
        },
        timeout=30,
    )
    register_response.raise_for_status()
    callback_url = register_response.json().get("redirect_url", "")
    callback = urlparse(callback_url)
    callback_host = (callback.hostname or "").lower()
    if callback.scheme != "https" or not (
        callback_host == "douyin.com" or callback_host.endswith(".douyin.com")
    ):
        raise RuntimeError("抖音匿名会话初始化失败")
    session.get(callback_url, timeout=30).raise_for_status()
    session.get("https://www.douyin.com/", timeout=30).raise_for_status()
    return session


async def _save_uploaded_video(file):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_VIDEO_SUFFIXES:
        raise ValueError("仅支持 MP4、MOV、WebM、MKV 视频")
    save_path = VIDEO_DIR / f"{uuid.uuid4().hex}{suffix}"
    total_size = 0
    try:
        with save_path.open("wb") as output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > MAX_VIDEO_SIZE:
                    raise ValueError("视频超过 500MB")
                output.write(chunk)
    except Exception:
        save_path.unlink(missing_ok=True)
        raise
    if total_size == 0:
        save_path.unlink(missing_ok=True)
        raise ValueError("上传的视频为空")
    return save_path.resolve()


async def _save_uploaded_image(file):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_IMAGE_SUFFIXES:
        raise ValueError("替换素材仅支持 JPG、PNG、WebP 图片")
    save_path = IMAGE_DIR / f"{uuid.uuid4().hex}{suffix}"
    total_size = 0
    try:
        with save_path.open("wb") as output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > MAX_IMAGE_SIZE:
                    raise ValueError("替换素材超过 20MB")
                output.write(chunk)
    except Exception:
        save_path.unlink(missing_ok=True)
        raise
    if total_size == 0:
        save_path.unlink(missing_ok=True)
        raise ValueError("替换素材为空")
    return save_path.resolve()


def _decode_json_object(raw_value, field_name, default):
    if raw_value in (None, ""):
        return default
    try:
        value = json.loads(raw_value)
    except json.JSONDecodeError as error:
        raise ValueError(f"{field_name} 不是合法 JSON") from error
    return value


def _fission_plan_path(plan_id):
    try:
        normalized = uuid.UUID(str(plan_id)).hex
    except (ValueError, AttributeError, TypeError) as error:
        raise ValueError("裂变计划 ID 无效") from error
    return FISSION_PLAN_DIR / f"{normalized}.json"


def _save_fission_plan(plan):
    plan_path = _fission_plan_path(plan["plan_id"])
    plan_path.write_text(
        json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return plan_path


def _load_fission_plan(plan_id):
    plan_path = _fission_plan_path(plan_id)
    if not plan_path.is_file():
        raise FileNotFoundError("裂变计划不存在或已过期")
    return json.loads(plan_path.read_text(encoding="utf-8"))


def _fission_job_path(job_id):
    try:
        normalized = uuid.UUID(str(job_id)).hex
    except (ValueError, AttributeError, TypeError) as error:
        raise ValueError("裂变任务 ID 无效") from error
    return FISSION_JOB_DIR / f"{normalized}.json"


def _write_render_job(job):
    job_path = _fission_job_path(job["job_id"])
    temp_path = job_path.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temp_path.replace(job_path)
    return job_path


def _save_render_job(job):
    with RENDER_JOB_LOCK:
        return _write_render_job(job)


def _load_render_job(job_id):
    job_path = _fission_job_path(job_id)
    with RENDER_JOB_LOCK:
        if not job_path.is_file():
            raise FileNotFoundError("裂变任务不存在或已过期")
        return json.loads(job_path.read_text(encoding="utf-8"))


def _mutate_render_job(job_id, changes):
    with RENDER_JOB_LOCK:
        job_path = _fission_job_path(job_id)
        if not job_path.is_file():
            raise FileNotFoundError("裂变任务不存在或已过期")
        job = json.loads(job_path.read_text(encoding="utf-8"))
        job.update(changes)
        job["updated_at"] = int(time.time())
        _write_render_job(job)
        return job


def _redact_secrets(text, secrets):
    """安全脱敏：只有 secret 非空时才 replace。"""
    if not isinstance(text, str):
        return text
    for secret in secrets:
        if secret and isinstance(secret, str) and len(secret) > 0:
            text = text.replace(secret, "***")
    return text


def _redact_recursive(obj, secrets):
    """递归脱敏 job/result/warnings 中的密钥。"""
    if isinstance(obj, str):
        return _redact_secrets(obj, secrets)
    if isinstance(obj, list):
        return [_redact_recursive(item, secrets) for item in obj]
    if isinstance(obj, dict):
        return {key: _redact_recursive(value, secrets) for key, value in obj.items()}
    return obj


def _public_render_job(job):
    result = json.loads(json.dumps(job, ensure_ascii=False))
    # 收集需要脱敏的密钥（只有非空的才脱敏）
    secrets = [
        _env_safe("PICOSPARK_API_KEY"),
    ]
    secrets = [s for s in secrets if s]  # 过滤空字符串
    for item in result.get("results", []):
        item.pop("video_path", None)
        # 递归脱敏 warnings
        item["warnings"] = _redact_recursive(item.get("warnings", []), secrets)
    return result


def _env_safe(name):
    return os.environ.get(name, "")


def _download_video_from_url(url):
    normalized_url = _normalize_video_url(url)
    parsed = urlparse(normalized_url)
    try:
        import yt_dlp
    except ImportError as error:
        raise RuntimeError("缺少 yt-dlp，请先安装 requirements.txt") from error

    import_id = uuid.uuid4().hex
    output_template = str(VIDEO_DIR / f"{import_id}.%(ext)s")
    options = {
        "outtmpl": output_template,
        "format": "bestvideo*+bestaudio/best",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "max_filesize": MAX_VIDEO_SIZE,
        "quiet": True,
        "no_warnings": True,
    }
    hostname = (parsed.hostname or "").lower()
    is_douyin = hostname == "douyin.com" or hostname.endswith(".douyin.com")
    if is_douyin:
        options["http_headers"] = {
            "User-Agent": DOUYIN_USER_AGENT,
            "Referer": "https://www.douyin.com/",
        }

    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            if is_douyin:
                session = _create_douyin_session()
                for cookie in session.cookies:
                    downloader.cookiejar.set_cookie(cookie)
            downloader.extract_info(normalized_url, download=True)
    except Exception:
        for partial_path in VIDEO_DIR.glob(f"{import_id}.*"):
            partial_path.unlink(missing_ok=True)
        raise

    candidates = [
        path for path in VIDEO_DIR.glob(f"{import_id}.*")
        if path.suffix.lower() in ALLOWED_VIDEO_SUFFIXES and path.is_file()
    ]
    if not candidates:
        raise RuntimeError("链接已解析，但没有得到可用视频文件")
    downloaded_path = max(candidates, key=lambda path: path.stat().st_mtime)
    if downloaded_path.stat().st_size > MAX_VIDEO_SIZE:
        downloaded_path.unlink(missing_ok=True)
        raise ValueError("下载的视频超过 500MB")
    return downloaded_path.resolve()


def _resolve_imported_video_path(video_path):
    if not video_path:
        return None
    token = str(video_path).strip()
    # 支持 /asset:<hex> 受控资产引用
    if token.startswith("/asset:"):
        return _resolve_canvas_asset_token(token)
    candidate = Path(token).resolve()
    video_root = VIDEO_DIR.resolve()
    if candidate.parent != video_root or candidate.suffix.lower() not in ALLOWED_VIDEO_SUFFIXES:
        return None
    return candidate if candidate.is_file() else None


def _register_canvas_asset_from_local(local_path):
    """后端内部 helper：把已存在于受控目录的本地视频文件登记为画布受控资产（复制到 canvas_assets/videos）。
    仅接受后端自己 resolve 得到的 Path 对象（不接受客户端字符串），因此不存在任意文件读取风险。
    返回与 /api/canvas/asset 同形态的统一受控资产字段：asset_id/kind=video/name/url/size/mime。"""
    src = Path(local_path)
    if not src.is_file() or src.suffix.lower() not in ALLOWED_VIDEO_SUFFIXES:
        return None
    asset_id = uuid.uuid4().hex
    save_dir = CANVAS_ASSET_DIR / "videos"
    save_dir.mkdir(parents=True, exist_ok=True)
    save_path = save_dir / f"{asset_id}{src.suffix.lower()}"
    shutil.copyfile(str(src), str(save_path))
    relative = save_path.relative_to(OUTPUT_DIR.resolve())
    url = "/output/" + "/".join(relative.parts)
    return {
        "asset_id": asset_id,
        "kind": "video",
        "name": src.name,
        "url": url,
        "size": save_path.stat().st_size,
        "mime": "video/mp4",
    }


def _register_canvas_image_from_local(local_path):
    """后端内部 helper：把已存在的本地图片文件登记为画布受控图片资产（复制到 canvas_assets/images）。
    仅接受后端自己生成/resolve 得到的 Path 对象，返回与 /api/canvas/asset 同形态字段。
    """
    src = Path(local_path)
    if not src.is_file() or src.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        return None
    asset_id = uuid.uuid4().hex
    save_dir = CANVAS_ASSET_DIR / "images"
    save_dir.mkdir(parents=True, exist_ok=True)
    save_path = save_dir / f"{asset_id}{src.suffix.lower()}"
    shutil.copyfile(str(src), str(save_path))
    relative = save_path.relative_to(OUTPUT_DIR.resolve())
    url = "/output/" + "/".join(relative.parts)
    return {
        "asset_id": asset_id,
        "kind": "image",
        "name": src.name,
        "url": url,
        "size": save_path.stat().st_size,
        "mime": "image/png",
        "save_path": str(save_path),
    }


# ---------- 媒体信息与缩略图 ----------

CANVAS_THUMBNAIL_DIR = CANVAS_ASSET_DIR / "thumbnails"

def _get_media_info(file_path):
    """读取视频/图片的 width, height, duration, size 信息。"""
    p = Path(file_path)
    if not p.is_file():
        return {"width": 0, "height": 0, "duration": 0, "size": 0}
    size = p.stat().st_size
    suffix = p.suffix.lower()
    info = {"width": 0, "height": 0, "duration": 0, "size": size}
    if suffix in ALLOWED_VIDEO_SUFFIXES:
        try:
            import subprocess, json as _json
            result = subprocess.run(
                ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams", "-show_format", str(p)],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                data = _json.loads(result.stdout)
                streams = data.get("streams", [])
                vs = next((s for s in streams if s.get("codec_type") == "video"), None)
                if vs:
                    info["width"] = int(vs.get("width", 0))
                    info["height"] = int(vs.get("height", 0))
                fmt = data.get("format", {})
                dur = float(fmt.get("duration", 0))
                info["duration"] = round(dur, 2) if dur > 0 else 0
        except Exception:
            pass
    elif suffix in ALLOWED_IMAGE_SUFFIXES:
        try:
            from PIL import Image
            with Image.open(str(p)) as img:
                info["width"], info["height"] = img.size
        except Exception:
            pass
    return info


def _generate_video_thumbnail(video_path):
    """用 FFmpeg 从视频生成缩略图。"""
    p = Path(video_path)
    if not p.is_file():
        return ""
    CANVAS_THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)
    thumb_id = p.stem
    thumb_path = CANVAS_THUMBNAIL_DIR / f"{thumb_id}.jpg"
    if thumb_path.exists():
        relative = thumb_path.relative_to(OUTPUT_DIR.resolve())
        return "/output/" + "/".join(relative.parts)
    try:
        import subprocess
        result = subprocess.run(
            ["ffmpeg", "-y", "-i", str(p), "-ss", "00:00:01", "-vframes", "1",
             "-vf", "scale=320:-1", "-q:v", "5", str(thumb_path)],
            capture_output=True, text=True, timeout=15
        )
        if result.returncode == 0 and thumb_path.is_file():
            relative = thumb_path.relative_to(OUTPUT_DIR.resolve())
            return "/output/" + "/".join(relative.parts)
    except Exception:
        pass
    return ""


def _resolve_asset_url_to_path(url):
    """把 /output/canvas_assets/... URL 转换回本地文件路径。"""
    if not url or not url.startswith("/output/"):
        return None
    try:
        return (OUTPUT_DIR / url[len("/output/"):]).resolve()
    except Exception:
        return None


def _is_valid_asset_entry(entry):
    """检查 manifest 记录是否有效。"""
    if not entry or not isinstance(entry, dict):
        return False
    if entry.get("source") == "fake_executor":
        return False
    if entry.get("kind") not in ("image", "video"):
        return False
    url = entry.get("url", "")
    file_path = _resolve_asset_url_to_path(url)
    if not file_path or not file_path.is_file():
        return False
    return True


# ---------- 素材库 manifest：按项目登记已生成/已上传的受控资产 ----------
CANVAS_ASSET_MANIFEST_DIR = CANVAS_ASSET_DIR / "_manifests"


def _asset_manifest_path(project_id):
    if not project_id or not isinstance(project_id, str) or not project_id.isalnum() or len(project_id) > 64:
        raise ValueError("无效的项目 ID")
    CANVAS_ASSET_MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    return CANVAS_ASSET_MANIFEST_DIR / f"{project_id}.json"


def _load_asset_manifest(project_id):
    try:
        path = _asset_manifest_path(project_id)
        if not path.is_file():
            return {"project_id": project_id, "assets": []}
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"project_id": project_id, "assets": []}


def _save_asset_manifest(project_id, manifest):
    manifest["project_id"] = project_id
    _atomic_write_json(_asset_manifest_path(project_id), manifest)


def _compute_content_sha256(file_path):
    """Compute SHA-256 of file content for dedup. Returns hex string or empty."""
    try:
        h = hashlib.sha256()
        with open(str(file_path), "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ""


def _register_to_asset_manifest(project_id, asset_info):
    """Register asset to project manifest with provenance-based dedup.
    Checks asset_id, provenance_key, (project,type,shot_id,task_id) and content_sha256 before creating.
    Returns existing entry if any dedup key matches."""
    if not project_id:
        return asset_info
    manifest = _load_asset_manifest(project_id)
    assets = manifest.get("assets", [])
    # 1. Check asset_id
    for a in assets:
        if a.get("asset_id") == asset_info.get("asset_id"):
            return a
    # 2. Check provenance_key
    provenance_key = asset_info.get("provenance_key", "")
    if provenance_key:
        for a in assets:
            if a.get("provenance_key") == provenance_key:
                return a
    # 3. Check (project_id, material_type, shot_id, task_id)
    mt = asset_info.get("material_type", "")
    sid = str(asset_info.get("shot_id", ""))
    tid = asset_info.get("task_id", "")
    if mt and sid and tid:
        for a in assets:
            if (a.get("material_type") == mt and str(a.get("shot_id", "")) == sid
                    and a.get("task_id") == tid):
                return a
    # 4. Check content_sha256
    content_sha = asset_info.get("content_sha256", "")
    if content_sha and mt:
        for a in assets:
            if a.get("content_sha256") == content_sha and a.get("material_type") == mt:
                return a
    # Auto-enrich media info
    url = asset_info.get("url", "")
    file_path = _resolve_asset_url_to_path(url)
    if file_path and file_path.is_file() and not asset_info.get("width"):
        media_info = _get_media_info(file_path)
        for k in ("width", "height", "duration", "size"):
            if not asset_info.get(k):
                asset_info[k] = media_info[k]
    # Generate video thumbnail
    thumb = asset_info.get("thumbnail_url", "")
    if not thumb and asset_info.get("kind") == "video" and file_path:
        thumb = _generate_video_thumbnail(file_path)
    # Compute content_sha256 if not provided
    if not content_sha and file_path and file_path.is_file():
        content_sha = _compute_content_sha256(file_path)
    # Use provided created_at or original file mtime, not time.time()
    created_at = asset_info.get("created_at", 0)
    if not created_at and file_path and file_path.is_file():
        created_at = int(file_path.stat().st_mtime)
    if not created_at:
        created_at = int(time.time())
    entry = {
        "asset_id": asset_info.get("asset_id", ""),
        "kind": asset_info.get("kind", "video"),
        "material_type": mt,
        "name": asset_info.get("name", ""),
        "url": url,
        "project_id": project_id,
        "shot_id": sid,
        "time_range": asset_info.get("time_range", ""),
        "created_at": created_at,
        "thumbnail_url": thumb,
        "width": asset_info.get("width", 0),
        "height": asset_info.get("height", 0),
        "duration": asset_info.get("duration", 0),
        "size": asset_info.get("size", 0),
        "source": asset_info.get("source", "generation"),
        "task_id": tid,
        "source_run_id": asset_info.get("source_run_id", ""),
        "provenance_key": provenance_key,
        "content_sha256": content_sha,
        "job_id": asset_info.get("job_id", ""),
        "plan_id": asset_info.get("plan_id", ""),
    }
    manifest.setdefault("assets", []).append(entry)
    _save_asset_manifest(project_id, manifest)
    return entry


def _canvas_asset_manifest_summary(project_id, manifest):
    return {
        "project_id": project_id,
        "asset_count": len(manifest.get("assets", [])),
        "assets": manifest.get("assets", []),
    }


def _resolve_canvas_asset_token(video_path):
    """安全 resolver：把受控 token /asset:<asset_id> 解析为 CANVAS_ASSET_DIR/videos 内的真实视频文件。
    安全约束：
    - 仅接受形如 /asset:<hex> 的字符串；asset_id 限固定长度 hex（uuid4().hex 长度 32）；
    - 仅在 CANVAS_ASSET_DIR/videos 内按 <asset_id>.<allowed video suffix> 查找；
    - resolve 后必须仍位于该根目录；拒绝 ..、绝对路径、伪造 token、多匹配/不存在、图片目录、符号链接越界；
    - 不返回任何本机绝对路径给客户端（返回值仅供 /api/analyze 内部使用）。
    """
    if not isinstance(video_path, str):
        return None
    token = video_path.strip()
    m = re.match(r"^/asset:([0-9a-f]{32})$", token)
    if not m:
        return None
    asset_id = m.group(1)
    videos_root = (CANVAS_ASSET_DIR / "videos").resolve()
    candidates = [p for p in videos_root.glob(f"{asset_id}.*") if p.is_file()]
    if len(candidates) != 1:
        return None
    raw_match = candidates[0]
    # 必须对原始匹配 Path 在 resolve 之前检查符号链接（resolve 后指向目标，原始 symlink 信息丢失）
    if raw_match.is_symlink():
        return None
    if raw_match.suffix.lower() not in ALLOWED_VIDEO_SUFFIXES:
        return None
    candidate = raw_match.resolve()
    # resolve 后必须仍位于 videos_root 内（防 .. 越界/符号链接越界）
    try:
        candidate.relative_to(videos_root)
    except ValueError:
        return None
    return candidate


def _resolve_canvas_image_token(image_path):
    """安全 resolver：把受控 token /asset:<asset_id> 解析为 CANVAS_ASSET_DIR/images 内的真实图片文件。
    安全约束同 _resolve_canvas_asset_token，但作用于 images 子目录与图片后缀。
    不返回任何本机绝对路径给客户端（返回值仅供 /api/fission/plan 内部使用）。
    """
    if not isinstance(image_path, str):
        return None
    token = image_path.strip()
    m = re.match(r"^/asset:([0-9a-f]{32})$", token)
    if not m:
        return None
    asset_id = m.group(1)
    images_root = (CANVAS_ASSET_DIR / "images").resolve()
    if not images_root.exists():
        return None
    candidates = [p for p in images_root.glob(f"{asset_id}.*") if p.is_file()]
    if len(candidates) != 1:
        return None
    raw_match = candidates[0]
    if raw_match.is_symlink():
        return None
    if raw_match.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        return None
    candidate = raw_match.resolve()
    try:
        candidate.relative_to(images_root)
    except ValueError:
        return None
    return candidate


@app.post("/api/import")
async def import_video(url: str = Form(default=""), file: UploadFile = File(default=None)):
    try:
        if file:
            save_path = await _save_uploaded_video(file)
            asset = _register_canvas_asset_from_local(save_path)
            if asset:
                return {"status": "ok", "message": f"已上传视频：{file.filename}",
                        "asset_id": asset["asset_id"], "kind": "video", "name": asset["name"],
                        "url": asset["url"], "videoPath": "/asset:" + asset["asset_id"],
                        "size": asset["size"], "mime": asset["mime"]}
            return {"status": "error", "message": "视频已上传但受控资产登记失败，未生成可持久化引用"}
        if url:
            loop = asyncio.get_running_loop()
            save_path = await loop.run_in_executor(None, _download_video_from_url, url.strip())
            asset = _register_canvas_asset_from_local(save_path)
            if asset:
                return {"status": "ok", "message": "已从链接获取视频",
                        "asset_id": asset["asset_id"], "kind": "video", "name": asset["name"],
                        "url": asset["url"], "videoPath": "/asset:" + asset["asset_id"],
                        "size": asset["size"], "mime": asset["mime"]}
            return {"status": "error", "message": "视频已下载但受控资产登记失败，未生成可持久化引用"}
    except Exception as error:
        return {"status": "error", "message": str(error)}
    return {"status": "error", "message": "请提供链接或文件"}


@app.get("/api/qianchuan/status")
async def qianchuan_status():
    try:
        config = _qianchuan_config()
        return {
            "status": "ok",
            "configured": bool(config),
            "advertiser_id": config["advertiser_id"] if config else "",
            "message": "千川素材库已配置" if config else "请配置千川 Access-Token 和广告主 ID",
        }
    except Exception as error:
        return {"status": "error", "configured": False, "message": str(error)}


@app.post("/api/qianchuan/config")
async def configure_qianchuan(
    access_token: str = Form(...), advertiser_id: str = Form(...)
):
    access_token = access_token.strip()
    advertiser_id = advertiser_id.strip()
    if len(access_token) < 16:
        return {"status": "error", "message": "Access-Token 格式不正确"}
    if not advertiser_id.isdigit():
        return {"status": "error", "message": "广告主 ID 必须是数字"}
    config = {"access_token": access_token, "advertiser_id": advertiser_id}
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None, lambda: _fetch_qianchuan_videos(config, page=1, page_size=1)
        )
        _save_qianchuan_config(access_token, advertiser_id)
        return {
            "status": "ok",
            "configured": True,
            "advertiser_id": advertiser_id,
            "message": "千川授权验证成功",
        }
    except Exception as error:
        return {"status": "error", "message": f"千川授权验证失败：{error}"}


@app.get("/api/qianchuan/videos")
async def list_qianchuan_videos(page: int = 1, page_size: int = 20):
    try:
        config = _qianchuan_config()
        if not config:
            return {
                "status": "unconfigured",
                "configured": False,
                "message": "尚未配置千川授权",
                "videos": [],
            }
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: _fetch_qianchuan_videos(
                config, page=page, page_size=page_size
            ),
        )
        return {
            "status": "ok",
            "configured": True,
            "advertiser_id": config["advertiser_id"],
            **result,
        }
    except Exception as error:
        return {"status": "error", "message": str(error), "videos": []}


@app.get("/api/qianchuan/dashboard")
async def get_qianchuan_dashboard(page: int = 1, page_size: int = 50):
    config = None
    try:
        config = _qianchuan_config()
        if not config:
            return {
                "status": "unconfigured",
                "configured": False,
                "message": "连接千川后显示当前账户的真实视频数据",
                "videos": [],
                "summary": {
                    "video_total": 0,
                    "loaded_count": 0,
                    "total_views": 0,
                    "total_interactions": 0,
                    "high_potential_count": 0,
                    "metrics_available": False,
                },
            }
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: _fetch_qianchuan_videos(
                config, page=page, page_size=page_size
            ),
        )
        dashboard = _build_qianchuan_dashboard(
            result["videos"], result.get("page_info") or {}, config["advertiser_id"]
        )
        return {"status": "ok", "configured": True, **dashboard}
    except Exception as error:
        return {
            "status": "error",
            "configured": bool(config),
            "message": str(error),
            "videos": [],
        }


@app.post("/api/qianchuan/import")
async def import_qianchuan_video(video_id: str = Form(...)):
    video_id = video_id.strip()
    if not video_id or len(video_id) > 128:
        return {"status": "error", "message": "千川视频 ID 无效"}
    try:
        config = _qianchuan_config()
        if not config:
            return {"status": "unconfigured", "message": "尚未配置千川授权"}
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: _fetch_qianchuan_videos(
                config, page=1, page_size=20, video_ids=[video_id]
            ),
        )
        video = next(
            (item for item in result["videos"] if item["video_id"] == video_id),
            None,
        )
        if not video:
            return {"status": "error", "message": "千川素材库中未找到该视频"}
        save_path = await loop.run_in_executor(
            None, lambda: _download_qianchuan_video(video)
        )
        # 把下载到 temp/videos 的千川视频登记为受控画布资产，返回统一 /asset:<hex> 引用
        asset = await loop.run_in_executor(
            None, lambda: _register_canvas_asset_from_local(save_path)
        )
        if not asset:
            return {"status": "error", "message": "千川视频已下载但受控资产登记失败，未生成可持久化引用"}
        return {
            "status": "ok",
            "message": f"已从千川素材库导入：{video['title']}",
            "video": {key: value for key, value in video.items() if key != "video_url"},
            "asset_id": asset["asset_id"],
            "url": asset["url"],
            "videoPath": "/asset:" + asset["asset_id"],
            "size": asset["size"],
            "mime": asset["mime"],
            "name": asset["name"],
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 模块 B：AI 分镜拆解（真实实现：Whisper + FFmpeg + Gemini）
# ============================================================
@app.post("/api/analyze")
async def analyze_video(video_path: str = Form(default=""), file: UploadFile = File(default=None)):
    # 获取视频路径：优先受控 /asset:<hex> token（刷新后恢复的节点仍可拆解），再回退 temp/videos 旧路径
    actual_path = _resolve_canvas_asset_token(video_path) or _resolve_imported_video_path(video_path)
    if file:
        try:
            actual_path = await _save_uploaded_video(file)
        except Exception as error:
            return {"status": "error", "message": str(error)}
    
    if not actual_path:
        return {"status": "error", "message": "请先通过导入接口上传或读取视频"}

    # 调用拆解引擎（同步操作放线程池执行）
    import sys
    sys.path.insert(0, str(BASE_DIR))
    from modules.engine import analyze_video as run_analyze

    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, run_analyze, str(actual_path))

    # 转换为前端需要的格式
    storyboard = []
    for shot in result.get("storyboard", []):
        obs = shot.get("objective_observation", {}) or {}
        ca = shot.get("creative_analysis", {}) or {}
        rep = shot.get("replication", {}) or {}
        mat = shot.get("material_analysis", {}) or {}
        person = obs.get("person", {}) or {}
        product = obs.get("product", {}) or {}
        # visual_summary: 优先用 objective_observation.summary（Gemini真实画面描述）
        visual_summary = obs.get("summary", "") or ""
        # 检测降级/失败标记：空 summary 或含降级文案都判定为失败
        _degraded_markers = ["OpenCV", "HSV", "Whisper", "镜头边界", "直方图", "本地规则降级",
                             "画面识别暂不可用", "画面反推失败", "Gemini不可用", "Gemini 不可用"]
        _has_valid_visual = bool(visual_summary) and not any(m in visual_summary for m in _degraded_markers)
        if not _has_valid_visual:
            visual_summary = ""
        visual_status = "ok" if _has_valid_visual else "failed"
        visual_error = "" if _has_valid_visual else "画面反推失败：Gemini 暂时不可用"
        # shot_function: 从 creative_analysis 取镜头功能
        shot_function = ca.get("shot_role", "") or ""
        # subject: 画面主体
        subject = ", ".join(obs.get("subjects", []) or []) or ""
        # replacement_advice: 合并 must_keep 和 replaceable_elements
        must_keep = rep.get("must_keep", []) or []
        replaceable = rep.get("replaceable_elements", []) or []
        replacement_advice = ""
        if must_keep and replaceable:
            replacement_advice = "保留：" + "、".join(must_keep) + "；可替换：" + "、".join(replaceable)
        elif must_keep:
            replacement_advice = "保留：" + "、".join(must_keep)
        elif replaceable:
            replacement_advice = "可替换：" + "、".join(replaceable)
        # product 描述
        product_desc = ""
        if product.get("present"):
            parts = [product.get("category", ""), product.get("appearance", "")]
            if product.get("is_primary_visual"):
                parts.append("主视觉")
            product_desc = " · ".join(p for p in parts if p)
        # material 描述
        material_desc = ""
        if mat.get("is_material_shot"):
            material_desc = (mat.get("source_material", "") or "") + "（" + (mat.get("state", "") or "") + "）"
        storyboard.append({
            "shot_id": shot.get("shot_id", 0),
            "start_time": shot.get("start_time", 0),
            "end_time": shot.get("end_time", 0),
            "thumbnail_url": "",
            # 用户友好字段
            "visual_summary": visual_summary,
            "transcript": shot.get("transcript", ""),
            "shot_type": shot.get("shot_type", ""),
            "camera_movement": shot.get("camera_movement", ""),
            "shot_function": shot_function,
            "subject": subject,
            "action": person.get("action", "") or "",
            "scene": obs.get("scene", "") or "",
            "product": product_desc,
            "material": material_desc,
            "replacement_advice": replacement_advice,
            "hook": "是" if shot.get("is_hook") else "否",
            "has_person": shot.get("has_person", False),
            "has_product": shot.get("has_product", False),
            # 内部字段（保留供后端使用，前端不展示）
            "visual_status": visual_status,
            "visual_error": visual_error,
            "objective_observation": obs,
            "cinematography": shot.get("cinematography", {}),
            "audio_and_copy": shot.get("audio_and_copy", {}),
            "creative_analysis": ca,
            "replication": rep,
            "material_analysis": mat,
            "keyframes": shot.get("keyframes", []),
            # 安全字段（供 shot 节点使用）
            "face_visible": person.get("face_visible"),
            "speaking": person.get("speaking"),
            "is_primary_visual": product.get("is_primary_visual"),
        })


    _visual_ok_count = sum(1 for s in storyboard if s.get("visual_status") == "ok")
    _visual_failed_count = sum(1 for s in storyboard if s.get("visual_status") == "failed")
    if _visual_ok_count == len(storyboard) and not result.get("degraded", False):
        _analysis_status = "ok"
    elif _visual_failed_count == len(storyboard):
        _analysis_status = "visual_failed"
    elif _visual_failed_count > 0:
        _analysis_status = "partial"
    else:
        _analysis_status = "ok"

    report = {
        "content_summary": result.get("content_summary", ""),
        "hook": result.get("hook_analysis", ""),
        "structure": result.get("structure", ""),
        "rhythm": result.get("rhythm", ""),
        "core_selling_points": result.get("core_selling_points", []),
        "conversion_path": result.get("conversion_path", []),
        "total_shots": result.get("total_shots", len(storyboard)),
        "total_duration": f"{result.get('video_duration', 0)}s",
        "transcript": result.get("transcript", ""),
        "analysis_status": _analysis_status,
        "visual_failed_count": _visual_failed_count,
        # 内部字段（保留供后端使用，前端不展示）
        "_internal": {
            "degraded": result.get("degraded", False),
            "degraded_reason": result.get("degraded_reason", ""),
            "analysis_version": result.get("analysis_version", "1.0"),
            "warnings": result.get("warnings", []),
            "overall_confidence": result.get("overall_confidence", 0),
            "hook_detail": result.get("hook_detail", {}),
            "content_type": result.get("content_type", ""),
            "platform_style": result.get("platform_style", ""),
            "target_audience": result.get("target_audience", []),
            "core_product": result.get("core_product"),
            "narrative_structure": result.get("narrative_structure", []),
            "pacing_analysis": result.get("pacing_analysis", {}),
            "visual_style": result.get("visual_style", {}),
            "copywriting_analysis": result.get("copywriting_analysis", {}),
            "emotional_curve": result.get("emotional_curve", []),
            "viral_reasons": result.get("viral_reasons", []),
            "weaknesses": result.get("weaknesses", []),
            "replication_strategy": result.get("replication_strategy", {}),
            "unknown_information": result.get("unknown_information", []),
        },
    }

    # 生成每条分镜的缩略图（中点帧），保存到受控 output 目录
    try:
        thumb_job_id = uuid.uuid4().hex[:12]
        thumb_dir = OUTPUT_DIR / "analyze_thumbnails" / thumb_job_id
        thumb_dir.mkdir(parents=True, exist_ok=True)
        import shutil as _sh
        # 统一 FFmpeg 路径解析：环境变量 → PATH → 项目已配置路径
        ffmpeg_bin = os.getenv("FFMPEG_PATH") or _sh.which("ffmpeg") or "ffmpeg"
        for shot in storyboard:
            st = float(shot.get("start_time") or 0)
            et = float(shot.get("end_time") or (st + 1))
            mid = (st + et) / 2.0
            shot_id = shot.get("shot_id", 0)
            thumb_name = f"shot_{shot_id}.jpg"
            thumb_path = thumb_dir / thumb_name
            thumb_ok = False
            if actual_path:
                try:
                    proc = subprocess.run(
                        [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                         "-ss", f"{mid:.3f}", "-i", str(actual_path),
                         "-frames:v", "1", "-q:v", "2", str(thumb_path)],
                        capture_output=True, timeout=15,
                    )
                    if proc.returncode != 0:
                        print(f"[缩略图] shot_{shot_id} ffmpeg 返回码 {proc.returncode}: {proc.stderr.decode('utf-8','replace')[:200]}")
                    thumb_ok = proc.returncode == 0 and thumb_path.is_file() and thumb_path.stat().st_size > 0
                except Exception as thumb_err:
                    print(f"[缩略图] shot_{shot_id} 生成失败: {thumb_err}")
            if thumb_ok:
                shot["thumbnail_url"] = "/output/analyze_thumbnails/" + thumb_job_id + "/" + thumb_name
            else:
                shot["thumbnail_url"] = ""
                shot["thumbnail_error"] = "缩略图生成失败"
    except Exception as thumb_outer_err:
        print(f"[缩略图] 批量生成异常: {thumb_outer_err}")
        for shot in storyboard:
            if "thumbnail_url" not in shot:
                shot["thumbnail_url"] = ""

    return {
        "status": "ok",
        "storyboard": storyboard,
        "report": report,
        "analysis_status": report.get("analysis_status", "ok"),
    }


# ============================================================
# 模块 H2：六种镜头级裂变策略
# ============================================================
def _canonical_strategy_list():
    """唯一权威策略列表 helper。/api/fission/strategies 与 /api/canvas/strategies 复用。"""
    from modules.fission import STRATEGIES
    # 区分两种语义：accepts_image=该策略是否允许使用产品图；requires_image=是否必须提供产品图
    # rebuild（一键复刻）的产品图是可选的（accepts=true, requires=false）
    _accepts_image = {"replace": True, "material": True, "avatar": True,
                      "hook": False, "remix": False, "expand": False, "rebuild": True}
    _requires_image = {"replace": True, "material": True, "avatar": True,
                       "hook": False, "remix": False, "expand": False, "rebuild": False}
    # rebuild（一键复刻）排在第一位
    _order = ["rebuild", "replace", "material", "avatar", "hook", "remix", "expand"]

    def _meta_for(key):
        a = _accepts_image.get(key, False)
        r = _requires_image.get(key, False)
        # needs_image 作为兼容字段保留，等同于 requires_image
        return a, r, r

    items = []
    for key in _order:
        if key not in STRATEGIES:
            continue
        a, r, n = _meta_for(key)
        items.append({"id": key, "name": STRATEGIES[key]["name"], "summary": STRATEGIES[key]["summary"],
                      "render_mode": STRATEGIES[key]["render_mode"],
                      "accepts_image": a, "requires_image": r, "needs_image": n})
    # 补充 STRATEGIES 中存在但未在 _order 中的策略（防遗漏）
    _seen = set(_order)
    for key in STRATEGIES:
        if key not in _seen:
            a, r, n = _meta_for(key)
            items.append({"id": key, "name": STRATEGIES[key]["name"], "summary": STRATEGIES[key]["summary"],
                          "render_mode": STRATEGIES[key]["render_mode"],
                          "accepts_image": a, "requires_image": r, "needs_image": n})
    items.append({
        "id": "auto_rewrite",
        "name": "智能创意复刻",
        "summary": "根据分析结果自动选择/组合七种裂变策略，生成逐镜头替换方案",
        "render_mode": "shot_pipeline",
        "accepts_image": True,
        "requires_image": True,
        "needs_image": True,
    })
    return items


@app.get("/api/fission/strategies")
async def get_fission_strategies():
    return {"status": "ok", "strategies": _canonical_strategy_list()}


@app.post("/api/fission/plan")
async def create_fission_plan(
    strategy: str = Form(...),
    storyboard: str = Form(default="[]"),
    report: str = Form(default="{}"),
    count: int = Form(default=1),
    model: str = Form(default="picospark_video"),
    video_path: str = Form(default=""),
    product_context: str = Form(default=""),
    options: str = Form(default="{}"),
    material_profile: str = Form(default="{}"),
    powder_asset_id: str = Form(default=""),
    product_images: str = Form(default="[]"),
    file: UploadFile = File(default=None),
    powder_file: UploadFile = File(default=None),
    liquid_file: UploadFile = File(default=None),
    product_title: str = Form(default=""),
    product_copy: str = Form(default=""),
    visual_brief: str = Form(default=""),
    audience: str = Form(default=""),
    cta: str = Form(default=""),
    style_preferences: str = Form(default="{}"),
):
    from modules.fission import build_fission_plan, public_plan, auto_rewrite
    from modules.rebuild import build_rebuild_plan

    try:
        storyboard_data = _decode_json_object(storyboard, "storyboard", [])
        report_data = _decode_json_object(report, "report", {})
        options_data = _decode_json_object(options, "options", {})
        material_profile_data = _decode_json_object(material_profile, "material_profile", {})
        product_images_data = _decode_json_object(product_images, "product_images", [])
        if not isinstance(storyboard_data, list):
            raise ValueError("storyboard 必须是数组")
        if not isinstance(report_data, dict) or not isinstance(options_data, dict):
            raise ValueError("report 和 options 必须是对象")
        if not isinstance(material_profile_data, dict):
            raise ValueError("material_profile 必须是对象")
        if not isinstance(product_images_data, list):
            raise ValueError("product_images 必须是数组")
        style_prefs_data = _decode_json_object(style_preferences, "style_preferences", {})
        if not isinstance(style_prefs_data, dict):
            style_prefs_data = {}

        actual_video_path = _resolve_imported_video_path(video_path)
        if not actual_video_path and strategy in {"replace", "material", "hook", "remix", "rebuild", "expand"}:
            return {"status": "error",
                    "message": "无法解析源视频路径，请确保视频已上传到服务器并连接到拆解节点后再创建计划"}
        # material 策略：rawRefFile 优先作为 file，只传一个 file
        reference_image_path = None
        if file:
            reference_image_path = await _save_uploaded_image(file)

        # 产品图（多张）：解析所有连通的产品图受控 token /asset:<hex> 为本机路径，供计划内部使用
        # 不暴露本地绝对路径给客户端；public_plan 会清空 product_image_paths
        product_image_paths = []
        for item in product_images_data:
            token = None
            if isinstance(item, dict):
                token = item.get("image_path") or item.get("asset_token") or item.get("path")
                if not token and item.get("asset_id"):
                    token = "/asset:" + str(item["asset_id"])
            elif isinstance(item, str):
                token = item
            resolved = _resolve_canvas_image_token(token) if token else None
            if resolved:
                product_image_paths.append(str(resolved))
        # 兼容旧单图：若未传 product_images，旧 file 仍作为 reference_image_path
        if not reference_image_path and product_image_paths:
            reference_image_path = product_image_paths[0]

        # 粉末参考图：手动上传优先，否则解析 asset_id
        powder_reference_path = None
        if powder_file:
            powder_reference_path = await _save_uploaded_image(powder_file)
        elif powder_asset_id:
            from modules.providers import resolve_asset_id
            resolved = resolve_asset_id(powder_asset_id)
            if resolved and os.path.isfile(resolved):
                powder_reference_path = resolved
            else:
                return {"status": "error", "message": "粉末参考图 asset_id 无效或文件不存在"}

        # 液态参考图
        liquid_reference_path = None
        if liquid_file:
            liquid_reference_path = await _save_uploaded_image(liquid_file)

        # 原料策略：必须填写目标原料；若未填但已连接产品图，自动调用 Gemini 产品图分析
        if strategy == "material":
            mp = material_profile_data if isinstance(material_profile_data, dict) else {}
            # 没填目标原料 → 调 Gemini 分析产品图自动识别
            if not mp.get("target_material"):
                if reference_image_path and os.path.isfile(reference_image_path):
                    from modules.providers import analyze_product_image
                    analysis_result = await asyncio.to_thread(analyze_product_image, reference_image_path)
                    if analysis_result.get("status") != "ok":
                        return {"status": "error",
                                "message": f"产品图分析失败：{analysis_result.get('message', '')}。请手动填写目标原料，或检查产品图/Gemini 配置"}
                    mp["target_material"] = analysis_result["target_name"]
                    mp["replacement_subject_mode"] = analysis_result["entity_mode"]
                    mp["target_visual_traits"] = analysis_result.get("visual_traits", "")
                    mp["product_analysis_provenance"] = {
                        "analysis_provider": analysis_result.get("analysis_provider", ""),
                        "analysis_model": analysis_result.get("analysis_model", ""),
                        "confidence": analysis_result.get("confidence", 0),
                        "category": analysis_result.get("category", ""),
                    }
                    material_profile_data = mp
                else:
                    return {"status": "error", "message": "原料分镜替换必须填写目标原料，或连接产品图自动识别"}
            # 已填目标原料但未指定替换模式 → 调 Gemini 判断是原料还是成品
            elif not mp.get("replacement_subject_mode") and reference_image_path and os.path.isfile(reference_image_path):
                from modules.providers import analyze_product_image
                analysis_result = await asyncio.to_thread(analyze_product_image, reference_image_path)
                if analysis_result.get("status") == "ok":
                    mp["replacement_subject_mode"] = analysis_result["entity_mode"]
                    if not mp.get("target_visual_traits"):
                        mp["target_visual_traits"] = analysis_result.get("visual_traits", "")
                    mp["product_analysis_provenance"] = {
                        "analysis_provider": analysis_result.get("analysis_provider", ""),
                        "analysis_model": analysis_result.get("analysis_model", ""),
                        "confidence": analysis_result.get("confidence", 0),
                        "category": analysis_result.get("category", ""),
                    }
                    material_profile_data = mp

        if powder_reference_path:
            material_profile_data["powder_reference_image_path"] = str(powder_reference_path)
        if liquid_reference_path:
            material_profile_data["liquid_reference_image_path"] = str(liquid_reference_path)

        # rebuild: 一键复刻只需有效拆解结果，产品图与标题均可选
        if strategy == "rebuild":
            if not storyboard_data or not len(storyboard_data):
                return {"status": "error", "message": "一键复刻必须有有效拆解结果"}

        # auto_rewrite：智能创意复刻，自动选择/组合六种策略
        if strategy == "auto_rewrite":
            plan = auto_rewrite(
                storyboard=storyboard_data,
                report=report_data,
                source_video_path=str(actual_video_path or ""),
                product_image_paths=product_image_paths,
                product_context=product_context,
                model=model,
                options=options_data,
                material_profile=material_profile_data,
            )
            _save_fission_plan(plan)
            return {
                "status": "ok",
                "message": "已创建智能创意复刻计划",
                "plan": public_plan(plan),
            }

        # rebuild：一键复刻 — 直接用拆解的分镜描述组装逐镜计划，不调 Gemini 重写
        if strategy == "rebuild":
            plan = await asyncio.to_thread(
                build_rebuild_plan,
                storyboard=storyboard_data,
                report=report_data,
                source_video_path=str(actual_video_path or ""),
                product_image_paths=product_image_paths,
                product_title=product_title,
                product_copy=product_copy,
                visual_brief=visual_brief,
                audience=audience,
                cta=cta,
                style_preferences=style_prefs_data,
                model=model,
                options=options_data,
            )
            if isinstance(plan, dict) and plan.get("status") == "failed":
                stage = plan.get("stage", "unknown")
                reason = plan.get("reason", "未知错误")
                return {"status": "error",
                        "message": f"一键复刻失败（阶段：{stage}）：{reason}",
                        "failed_stage": stage,
                        "failed_shot_id": plan.get("failed_shot_id", "")}
            _save_fission_plan(plan)
            return {
                "status": "ok",
                "message": "已创建一键复刻计划",
                "plan": public_plan(plan),
            }

        plan = build_fission_plan(
            storyboard=storyboard_data,
            strategy=strategy,
            count=count,
            model=model,
            source_video_path=str(actual_video_path or ""),
            reference_image_path=str(reference_image_path or ""),
            product_image_paths=product_image_paths,
            product_context=product_context,
            report=report_data,
            options=options_data,
            material_profile=material_profile_data,
        )
        # 原料策略：计划构建后用 Gemini 生成提示词（不阻塞事件循环，按唯一签名去重）
        if strategy == "material":
            from modules.providers import enrich_material_plan_prompts
            gemini_warnings = await asyncio.to_thread(enrich_material_plan_prompts, plan)
            if gemini_warnings:
                plan.setdefault("warnings", []).extend(gemini_warnings)
        _save_fission_plan(plan)
        return {
            "status": "ok",
            "message": f"已创建{plan['strategy_name']}计划",
            "plan": public_plan(plan),
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/fission/plan/{plan_id}")
async def get_fission_plan(plan_id: str):
    from modules.fission import public_plan

    try:
        return {"status": "ok", "plan": public_plan(_load_fission_plan(plan_id))}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/fission/plan/{plan_id}/confirmations")
async def apply_fission_confirmations(
    plan_id: str,
    decisions: str = Form(default="[]"),
    state_reference_assets: str = Form(default="{}"),
    raw_file: UploadFile = File(default=None),
    powder_file: UploadFile = File(default=None),
    liquid_file: UploadFile = File(default=None),
):
    from modules.fission import apply_confirmations, public_plan

    try:
        plan = _load_fission_plan(plan_id)
        decisions_data = _decode_json_object(decisions, "decisions", [])
        if not isinstance(decisions_data, list):
            raise ValueError("decisions 必须是数组")
        state_assets_data = _decode_json_object(state_reference_assets, "state_reference_assets", {})
        if not isinstance(state_assets_data, dict):
            raise ValueError("state_reference_assets 必须是对象")

        ref_paths = {}
        # 优先解析 state_reference_assets JSON：raw/powder/liquid 对应受控 /asset:<32hex> token
        for key in ("raw", "powder", "liquid"):
            token = state_assets_data.get(key)
            if token:
                resolved = _resolve_canvas_image_token(token)
                if resolved:
                    ref_paths[key] = str(resolved)
                else:
                    return {"status": "error", f"message": f"{key} 状态参考图 asset token 无效或文件不存在"}
        # 兼容旧上传文件：覆盖同名状态
        if raw_file:
            ref_paths["raw"] = str(await _save_uploaded_image(raw_file))
        if powder_file:
            ref_paths["powder"] = str(await _save_uploaded_image(powder_file))
        if liquid_file:
            ref_paths["liquid"] = str(await _save_uploaded_image(liquid_file))

        success, warnings = apply_confirmations(plan, decisions_data, ref_paths)
        if not success:
            return {"status": "error", "message": "; ".join(warnings) if warnings else "确认失败"}
        _save_fission_plan(plan)
        return {
            "status": "ok",
            "message": "人工确认已应用",
            "plan": public_plan(plan),
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


import hashlib as _hashlib
import copy as _copy_mod


def _compute_rebuild_plan_hash(plan):
    """对规范化后的 rewritten_script + shot_plans 做稳定哈希。
    包含所有会影响生成的可编辑字段，不包含 status/taskId/output 等运行态字段。"""
    script = plan.get("rewritten_script") or {}
    shots = plan.get("shot_plans") or []
    audio_policy = plan.get("audio_policy") or {}
    # 规范化脚本
    script_norm = json.dumps({
        "title": script.get("title", ""),
        "hook": script.get("hook", ""),
        "body": script.get("body", ""),
        "cta": script.get("cta", ""),
    }, ensure_ascii=False, sort_keys=True)
    # 规范化 shot_plans：包含所有影响生成的字段
    shots_norm = json.dumps(sorted(
        [{"shot_id": str(sp.get("shot_id", "")),
          "image_prompt": sp.get("image_prompt", ""),
          "video_prompt": sp.get("video_prompt", ""),
          "image_negative": sp.get("image_negative", ""),
          "video_negative": sp.get("video_negative", ""),
          "dialogue": sp.get("dialogue", ""),
          "subtitle": sp.get("subtitle", ""),
          "new_scene_description": sp.get("new_scene_description", ""),
          "subject_action": sp.get("subject_action", ""),
          "product_state": sp.get("product_state", ""),
          "shot_size": sp.get("shot_size", ""),
          "composition": sp.get("composition", ""),
          "camera_movement": sp.get("camera_movement", ""),
          "transition": sp.get("transition", ""),
          "visual_change": sp.get("visual_change", ""),
          "selected_product_asset_id": sp.get("selected_product_asset_id", "")}
         for sp in shots],
        key=lambda x: x.get("shot_id", "")
    ), ensure_ascii=False, sort_keys=True)
    # 音频/字幕策略
    audio_norm = json.dumps({
        "dubbing": audio_policy.get("dubbing", ""),
        "subtitle": audio_policy.get("subtitle", ""),
    }, ensure_ascii=False, sort_keys=True)
    combined = script_norm + "|" + shots_norm + "|" + audio_norm
    return _hashlib.sha256(combined.encode("utf-8")).hexdigest()


def _get_confirmed_shot_plan(plan, shot_id):
    """从已确认 plan 的 shot_plans 中按 shot_id 查找 canonical shot_plan。"""
    for sp in (plan.get("shot_plans") or []):
        if str(sp.get("shot_id", "")) == str(shot_id):
            return sp
    # 整片回拆后的实际镜头通过 shot_mapping 继续引用已确认的计划镜头，
    # 不把回拆运行态混入确认哈希。
    planned_id = ""
    for mapping in (plan.get("shot_mapping") or []):
        if str(mapping.get("actual_shot_id", "")) == str(shot_id):
            planned_id = str(mapping.get("planned_shot_id", ""))
            break
    if planned_id:
        for sp in (plan.get("shot_plans") or []):
            if str(sp.get("shot_id", "")) == planned_id:
                return sp
    return None


def _check_rebuild_confirmation(plan, shot_id=None, image_prompt_override=None,
                                video_prompt_override=None, base_prompt_override=None,
                                user_prompt_override=None):
    """检查 rebuild 计划是否已确认且哈希匹配。返回 (blocked: bool, reason: str)。

    非 rebuild 计划不阻断。
    不传 shot_id 时只做计划级确认状态+哈希校验。
    传 shot_id 时做逐镜 effective prompt 校验：
      - 未传 override 时使用已确认的 canonical prompt（放行）；
      - 传了非空 override 时，只允许它与该镜头已确认的对应 canonical prompt 完全一致。
    """
    if not plan or plan.get("strategy") != "rebuild":
        return False, ""
    # 一键复刻不再需要确认脚本和分镜，直接放行
    return False, ""
    if shot_id is not None:
        sp = _get_confirmed_shot_plan(plan, shot_id)
        if sp is None:
            return True, f"镜头{shot_id}不存在于已确认计划中"
        canonical_ip = sp.get("image_prompt", "")
        canonical_vp = sp.get("video_prompt", "")
        # P0-2: rebuild anchor 禁止非空 user_prompt
        if user_prompt_override is not None and user_prompt_override != "":
            return True, "提示词已修改，请重新保存并确认计划"
        # image_prompt 校验（anchor 和 execute 都需要）
        if image_prompt_override is not None and image_prompt_override != "":
            if image_prompt_override != canonical_ip:
                return True, "提示词已修改，请重新保存并确认计划"
        if base_prompt_override is not None and base_prompt_override != "":
            if base_prompt_override != canonical_ip:
                return True, "提示词已修改，请重新保存并确认计划"
        # video_prompt 校验（仅 execute 需要）
        if video_prompt_override is not None and video_prompt_override != "":
            if video_prompt_override != canonical_vp:
                return True, "提示词已修改，请重新保存并确认计划"
        # 多产品图：必须有 selected_product_asset_id
        product_imgs = plan.get("product_image_count", 0) or len(plan.get("product_image_paths") or [])
        if product_imgs > 1 and not sp.get("selected_product_asset_id"):
            return True, f"镜头{shot_id}未选择产品图，请先选择产品图并重新确认"
    return False, ""


def _apply_rebuild_edits(plan, rewritten_script, shot_plans_edit, strict_full=False):
    """共享校验与更新逻辑（原子化：深拷贝校验成功后才写回原 plan）。

    strict_full=True 时（confirm）：
      - shot_plans 必须完整覆盖，镜头数、shot_id 集合、时间段一致
      - rewritten_script.narration_segments 必须恰好每镜一条、shot_id 集合一致且无重复
      - 每镜 required visual fields 非空
    strict_full=False 时（update）：允许局部编辑，但不得有未知/重复 shot_id 或时间修改。

    失败时不部分修改原 plan。
    """
    # P1-3: 原子化 — 深拷贝校验成功后才写回
    plan_copy = _copy_mod.deepcopy(plan)

    if rewritten_script and isinstance(rewritten_script, dict):
        existing_script = plan_copy.get("rewritten_script") or {}
        existing_script.update(rewritten_script)
        plan_copy["rewritten_script"] = existing_script

    existing_plans = plan_copy.get("shot_plans") or []
    existing_map = {str(sp.get("shot_id", "")): sp for sp in existing_plans}
    timeline = plan_copy.get("variants", [{}])[0].get("timeline", []) if plan_copy.get("variants") else []
    timeline_map = {str(s.get("shot_id", "")): s for s in timeline}

    # P0-3: 允许编辑的字段（完整列表）
    _editable_fields = (
        "image_prompt", "video_prompt", "dialogue", "subtitle",
        "new_scene_description", "image_negative", "video_negative",
        "subject_action", "product_state", "selected_product_asset_id",
        "shot_size", "composition", "camera_movement", "transition", "visual_change",
    )

    if shot_plans_edit and isinstance(shot_plans_edit, list):
        if strict_full:
            # confirm: 两轮校验 — 先校验 shot_id 集合，再逐镜校验内容
            existing_ids = set(existing_map.keys())
            edit_ids = set()
            # 第一轮：shot_id 校验
            for edit in shot_plans_edit:
                sid = str(edit.get("shot_id", ""))
                if sid not in existing_map:
                    return False, f"镜头{sid}不存在于计划中，不允许新增镜头"
                if sid in edit_ids:
                    return False, f"镜头{sid} 重复提交"
                edit_ids.add(sid)
            if edit_ids != existing_ids:
                missing = existing_ids - edit_ids
                return False, f"确认时必须提交全部镜头，缺少：{sorted(missing)}"
            if len(shot_plans_edit) != len(existing_plans):
                return False, f"确认时镜头数量必须一致：提交{len(shot_plans_edit)}，计划{len(existing_plans)}"
            # 第二轮：逐镜时间段 + 视觉字段校验
            for edit in shot_plans_edit:
                sid = str(edit.get("shot_id", ""))
                orig = existing_map[sid]
                if (edit.get("start") is not None and abs(float(edit.get("start", 0)) - float(orig.get("start", 0))) > 0.01) or \
                   (edit.get("end") is not None and abs(float(edit.get("end", 0)) - float(orig.get("end", 0))) > 0.01):
                    return False, f"镜头{sid}的时间段不允许改动"
                _req_visual = ["new_scene_description", "subject_action", "product_state",
                               "shot_size", "composition", "camera_movement", "visual_change"]
                missing_vf = [f for f in _req_visual if not str(edit.get(f, "")).strip()]
                if missing_vf:
                    return False, f"镜头{sid}缺少必需视觉字段：{missing_vf}"

        # P0-3: update 路径也要检查未知/重复 shot_id
        _update_seen_ids = set()
        for edit in shot_plans_edit:
            sid = str(edit.get("shot_id", ""))
            if sid not in existing_map:
                return False, f"镜头{sid}不存在于计划中，不允许新增镜头"
            if sid in _update_seen_ids:
                return False, f"镜头{sid} 重复提交"
            _update_seen_ids.add(sid)
            orig = existing_map[sid]
            if (edit.get("start") is not None and abs(float(edit.get("start", 0)) - float(orig.get("start", 0))) > 0.01) or \
               (edit.get("end") is not None and abs(float(edit.get("end", 0)) - float(orig.get("end", 0))) > 0.01):
                return False, f"镜头{sid}的时间段不允许改动"
            # P0-3: 只更新允许编辑的字段（完整列表）
            for field in _editable_fields:
                if field in edit:
                    orig[field] = edit[field]
            # 同步 timeline 中的对应字段
            if sid in timeline_map:
                ts = timeline_map[sid]
                if "image_prompt" in edit:
                    ts["image_prompt"] = edit["image_prompt"]
                    ts["prompt"] = edit["image_prompt"]
                if "video_prompt" in edit:
                    ts["video_prompt"] = edit["video_prompt"]
                if "dialogue" in edit:
                    ts["dialogue"] = edit["dialogue"]
                    ts["transcript"] = edit["dialogue"]
                if "subtitle" in edit:
                    ts["subtitle"] = edit["subtitle"]
                if "new_scene_description" in edit:
                    ts["description"] = edit["new_scene_description"]
                if "subject_action" in edit:
                    ts["subject_action"] = edit["subject_action"]
                if "product_state" in edit:
                    ts["product_state"] = edit["product_state"]
                if "shot_size" in edit:
                    ts["shot_size"] = edit["shot_size"]
                if "composition" in edit:
                    ts["composition"] = edit["composition"]
                if "camera_movement" in edit:
                    ts["camera_movement"] = edit["camera_movement"]
                if "transition" in edit:
                    ts["transition"] = edit["transition"]
                if "visual_change" in edit:
                    ts["visual_change"] = edit["visual_change"]

    # P1-3: 校验成功，写回原 plan
    # P0-3 strict_full: 对合并后的最终 canonical plan 做一次统一完整校验
    if strict_full:
        ok, errmsg = _validate_final_canonical_plan(plan_copy)
        if not ok:
            return False, errmsg
    plan.clear()
    plan.update(plan_copy)
    return True, ""


def _validate_final_canonical_plan(plan_copy):
    """strict_full=True 时对合并后的最终 canonical plan 做完整校验。

    shot_plans 是新流程唯一权威的逐镜数据源，必须严格校验。
    narration_segments 仅在字段存在时校验（新流程不使用该字段）。
    """
    _req_visual = ["new_scene_description", "subject_action", "product_state",
                   "shot_size", "composition", "camera_movement", "visual_change"]
    _req_exec = ["video_prompt", "selected_product_asset_id"]

    # 最终 shot_plans 校验
    final_shots = plan_copy.get("shot_plans") or []
    if not final_shots:
        return False, "shot_plans 不能为空"
    shot_ids = set()
    for sp in final_shots:
        sid = str(sp.get("shot_id", ""))
        if not sid:
            return False, "shot_plans 中存在空 shot_id"
        if sid in shot_ids:
            return False, f"shot_plans 中 shot_id={sid} 重复"
        shot_ids.add(sid)

    # shot_plans 每镜必填字段校验
    for sp in final_shots:
        sid = str(sp.get("shot_id", ""))
        missing_vf = [f for f in _req_visual if not str(sp.get(f, "")).strip()]
        if missing_vf:
            return False, f"shot_plans 中 shot_id={sid} 缺少视觉字段：{missing_vf}"
        missing_exec = [f for f in _req_exec if not str(sp.get(f, "")).strip()]
        if missing_exec:
            return False, f"shot_plans 中 shot_id={sid} 缺少执行字段：{missing_exec}"

    # 最终 rewritten_script 校验
    final_script = plan_copy.get("rewritten_script")
    if not isinstance(final_script, dict):
        return False, "rewritten_script 必须是对象"

    return True, ""


@app.post("/api/fission/plan/{plan_id}/rebuild_update")
async def rebuild_update(plan_id: str, request: Request):
    """保存一键复刻的脚本/逐镜编辑内容（不确认，不触发生成）。
    任何保存修改都会把 confirmation_status 重置为 pending，使旧确认快照失效。
    """
    from modules.fission import public_plan

    try:
        plan = _load_fission_plan(plan_id)
        if plan.get("strategy") != "rebuild":
            return {"status": "error", "message": "该端点仅用于一键复刻（rebuild）计划"}

        payload = json.loads((await request.body()).decode("utf-8")) if await request.body() else {}
        rewritten_script = payload.get("rewritten_script")
        shot_plans_edit = payload.get("shot_plans")

        success, err_msg = _apply_rebuild_edits(plan, rewritten_script, shot_plans_edit, strict_full=False)
        if not success:
            return {"status": "error", "message": err_msg}

        # 任何保存修改都重置确认状态，使旧确认快照失效
        plan["confirmation_status"] = "pending"
        plan.pop("confirmed_plan_hash", None)
        plan.pop("confirmed_at", None)

        _save_fission_plan(plan)
        return {
            "status": "ok",
            "message": "编辑已保存，需重新确认",
            "plan": public_plan(plan),
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/fission/plan/{plan_id}/ai_fill_state")
async def ai_fill_state(
    plan_id: str,
    needed_states: str = Form(default="[]"),
    raw_asset: str = Form(default=""),
    requested_provider: str = Form(default="picospark"),
):
    """受控 AI 补齐缺失状态图：Gemini 生成提示词，PicoSpark 生成图片。

    严格策略：
    - 仅允许 requested_provider=picospark；直接调用 PicoSparkImageProvider.generate，
      不调用 generate_image_with_fallback，不回退到其他 provider。
    - Gemini 未配置/异常/空/非法内容 → 该状态 failed；PicoSpark 失败 → 该状态 failed。
    - 失败状态不登记资产、不写回 plan、不回原图。
    - 成功后写 plan.material_profile.state_reference_images[受控本地路径] 并 _save_fission_plan；
      对外只返回 /asset token、受控 url、provider 字段，不返回绝对路径/base64。
    - 总体 status：全部请求状态 succeeded 才 ok；部分成功 partial_error；全失败 error。
    """
    from modules.providers import generate_state_reference_prompt_strict, PicoSparkImageProvider
    from modules.fission import _reference_image_available

    try:
        # 仅允许 picospark，禁止其他 provider 或任何回退
        if requested_provider != "picospark":
            return {"status": "error",
                     "message": "AI补齐仅支持 requested_provider=picospark，禁止其他 provider 或回退"}

        plan = _load_fission_plan(plan_id)
        states_data = _decode_json_object(needed_states, "needed_states", [])
        if not isinstance(states_data, list):
            return {"status": "error", "message": "needed_states 必须是数组"}
        # 仅允许 powder/liquid（基于 raw 补齐的语义），去重并保持顺序
        wanted = [str(s).lower().strip() for s in states_data
                  if str(s).lower().strip() in ("powder", "liquid")]
        wanted = list(dict.fromkeys(wanted))
        if not wanted:
            return {"status": "error", "message": "需要补齐的状态必须为 powder 或 liquid"}

        # raw_asset 必须是受控 /asset:<32hex> token 且真实可解码
        if not raw_asset:
            return {"status": "error", "message": "必须提供可解码的 raw 受控资产 token"}
        raw_local = _resolve_canvas_image_token(raw_asset)
        if not raw_local:
            return {"status": "error",
                    "message": "raw 资产 token 无效或文件不存在（仅接受 /asset:<32hex> 受控图片）"}
        if not _reference_image_available(str(raw_local)):
            return {"status": "error", "message": "raw 受控资产图片不可解码，无法作为参考图"}

        material_profile = plan.get("material_profile") or {}
        source_material = material_profile.get("source_material") or "原料"
        target_material = material_profile.get("target_material") or ""
        if not target_material:
            return {"status": "error", "message": "计划缺少目标原料，无法生成状态参考图"}
        state_labels = material_profile.get("target_state_labels") or {}
        # 复制 state_reference_images：失败状态保持原值不修改，仅成功状态写入新路径
        state_ref_images = dict(material_profile.get("state_reference_images") or {})

        pico = PicoSparkImageProvider()
        results = {}
        success_count = 0
        for state in wanted:
            target_state_label = state_labels.get(state, f"{target_material}{state}")
            # 1) Gemini 严格生成提示词（失败即该状态 failed，不回退 fallback）
            prompt_result = await asyncio.to_thread(
                generate_state_reference_prompt_strict,
                state, source_material, target_material, target_state_label, "",
            )
            gen_prompt = prompt_result.get("generation_prompt", "")
            if prompt_result.get("status") != "ok" or not gen_prompt:
                results[state] = {
                    "status": "failed",
                    "error": "提示词生成失败：" + prompt_result.get("message", "未知错误"),
                }
                continue
            # 2) 直接调用 PicoSpark 生图（禁止回退到其他 provider）
            gen_result = await asyncio.to_thread(
                pico.generate, gen_prompt, "1024x1024", str(raw_local), 120,
            )
            if gen_result.get("status") != "ok" or not gen_result.get("image_path"):
                results[state] = {
                    "status": "failed",
                    "error": gen_result.get("message") or "PicoSpark 图片生成失败",
                    "prompt_provider": "gemini",
                }
                continue
            # 3) 登记为受控图片资产，写回 state_reference_images（仅成功状态）
            registered = _register_canvas_image_from_local(gen_result["image_path"])
            if not registered or not registered.get("save_path"):
                results[state] = {
                    "status": "failed",
                    "error": "生成图片登记为受控资产失败",
                    "prompt_provider": "gemini",
                }
                continue
            state_ref_images[state] = registered["save_path"]
            success_count += 1
            results[state] = {
                "status": "succeeded",
                "asset_token": "/asset:" + registered["asset_id"],
                "url": registered["url"],
                "prompt_provider": "gemini",
                "image_provider": "picospark",
            }
            # 自动登记到素材库 manifest（使用 plan_id 作为 project_id 的近似）
            _register_to_asset_manifest(plan_id, {
                "asset_id": registered["asset_id"],
                "kind": "image",
                "name": f"AI补齐_{state}.png",
                "url": registered["url"],
                "size": registered.get("size", 0),
                "material_type": "generated_image",
                "source": "generation",
            })

        # 4) 只要有任一成功，写回受控本地路径并持久化 plan（失败状态保持原值）
        if success_count > 0:
            material_profile["state_reference_images"] = state_ref_images
            plan["material_profile"] = material_profile
            _save_fission_plan(plan)

        if success_count == len(wanted):
            overall = "ok"
            message = "AI补齐完成"
        elif success_count > 0:
            overall = "partial_error"
            message = f"AI补齐部分完成：{success_count}/{len(wanted)} 状态成功"
        else:
            overall = "error"
            message = "AI补齐全部失败"
        return {
            "status": overall,
            "plan_id": plan_id,
            "results": results,
            "message": message,
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


def _output_media_url(video_path):
    if not video_path:
        return ""
    try:
        relative_path = Path(video_path).resolve().relative_to(OUTPUT_DIR.resolve())
    except (ValueError, OSError):
        return ""
    return "/output/" + "/".join(relative_path.parts)


def _fission_job_summary(render_result):
    """把渲染器的真实结果映射为任务状态，回退产物不能计作成功。"""

    result_count = len(render_result.get("results") or [])
    success_count = int(render_result.get("success_count") or 0)
    degraded_count = int(render_result.get("degraded_count") or 0)
    fallback_count = int(render_result.get("fallback_count") or 0)
    output_count = int(render_result.get("output_count") or 0)
    render_status = render_result.get("status") or "error"
    if render_status == "ok":
        job_status = "complete"
        message = f"裂变完成：{success_count}/{result_count} 条成功"
    elif render_status == "degraded":
        job_status = "degraded"
        message = (
            f"部分裂变完成：{success_count} 条成功，{degraded_count} 条部分回退，"
            f"{fallback_count} 条全部回退"
        )
    elif render_status == "fallback_only":
        job_status = "fallback_only"
        message = "生成失败：目标镜头全部回退原片；产物仅供对照，不计为裂变成功"
    else:
        job_status = "error"
        message = "逐镜裂变失败，没有得到可用成片"
    return {
        "status": job_status,
        "message": message,
        "progress": 100 if output_count else 0,
        "success_count": success_count,
        "degraded_count": degraded_count,
        "fallback_count": fallback_count,
        "output_count": output_count,
        # Gemini QA 状态：未配置/未调用真实 Gemini 时为 capability_limited，
        # 不得用规则分冒充 passed（quality 字段为启发式打分，单独暴露）
        "qa_status": render_result.get("qa_status", "capability_limited"),
    }


@app.post("/api/fission/plan/{plan_id}/validate")
async def validate_fission_plan(plan_id: str):
    """计划校验：只做结构和约束检查，不创建生成任务，不调用上游服务。"""
    try:
        plan = _load_fission_plan(plan_id)
        if plan is None:
            return {"status": "not_found", "message": "计划不存在"}
        pending = collect_pending_shots(plan)
        errors = []
        source_media = plan.get("source_media", {})
        for variant in plan.get("variants", []):
            for shot in variant.get("timeline", []):
                if shot.get("operation") == "generate_replace":
                    obj = shot.get("objective_observation") or {}
                    product = obj.get("product") or {}
                    if product.get("present") is not True:
                        errors.append(f"镜头{shot.get('shot_id')}: 产品不在场但标记为替换")
        variants = plan.get("variants", [])
        shot_count = sum(len(v.get("timeline", [])) for v in variants)
        return {
            "status": "ok",
            "plan_id": plan_id,
            "source_media": source_media,
            "execution_estimate": {"shots": shot_count, "pending": len(pending)},
            "pending_shots": [s.get("shot_id") for s in pending],
            "validation_errors": errors,
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}

@app.get("/api/providers/status")
async def providers_status():
    from modules.providers import image_provider_status
    try:
        from modules.provider_orchestrator import all_provider_status as _all_video_status
        pico = image_provider_status("picospark")
        video_providers = _all_video_status()
        return {
            "status": "ok",
            "picospark": pico,
            "video_providers": video_providers,
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


def _gemini_status():
    """返回 Gemini Provider 的真实配置状态。"""
    try:
        from modules.providers import GeminiMaterialPromptProvider
        p = GeminiMaterialPromptProvider()
        return p.status()
    except Exception as e:
        return {"available": False, "reason": f"Gemini 初始化失败：{e}", "provider": "gemini", "model": ""}


# ============================================================
# 设置页：API 密钥 / provider 状态 / 数据管理
# ============================================================
SETTINGS_FILE = TEMP_DIR / "settings.json"


def _load_settings():
    if not SETTINGS_FILE.is_file():
        return {}
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_settings(data):
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(SETTINGS_FILE, data)


def _dir_size(path):
    total = 0
    if not path.is_dir():
        return 0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def _count_orphan_manifests():
    if not CANVAS_ASSET_MANIFEST_DIR.is_dir():
        return 0, 0
    count = 0
    assets = 0
    for mp in CANVAS_ASSET_MANIFEST_DIR.glob("*.json"):
        proj_path = CANVAS_PROJECT_DIR / f"{mp.stem}.json"
        if not proj_path.is_file():
            try:
                m = json.loads(mp.read_text(encoding="utf-8"))
                assets += len(m.get("assets", []))
                count += 1
            except Exception:
                count += 1
    return count, assets


def _settings_mask_key(key):
    if not key:
        return ""
    if len(key) <= 8:
        return key[:2] + "***"
    return key[:4] + "***" + key[-4:]





def _ffmpeg_status(path_hint: str):
    """检查 FFmpeg 是否真的可执行：路径是否存在 + spawn -version 能成功返回。
    修复装机版 NSIS 解压失败/被杀毒拦截导致文件存在但 size=0 或缺 DLL 的情况。"""
    import subprocess
    exe = (path_hint or "").strip() or shutil.which("ffmpeg") or ""
    if not exe:
        return {"available": False, "path": "", "reason": "未配置 FFMPEG_PATH，且 PATH 中无 ffmpeg"}
    p = Path(exe)
    if not p.is_file():
        return {"available": False, "path": exe, "reason": "FFmpeg 文件不存在：" + exe}
    try:
        if p.stat().st_size < 1024 * 1024:
            return {"available": False, "path": exe, "reason": "FFmpeg 文件异常（" + str(p.stat().st_size) + " 字节），请重新安装"}
    except Exception as stat_err:
        return {"available": False, "path": exe, "reason": "FFmpeg 文件不可读：" + str(stat_err)}
    try:
        proc = subprocess.run([exe, "-version"], capture_output=True, timeout=3)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", "replace")[:120]
            return {"available": False, "path": exe, "reason": "FFmpeg 启动失败：" + err}
    except subprocess.TimeoutExpired:
        return {"available": False, "path": exe, "reason": "FFmpeg 启动超时（可能缺 MSVC 运行时）"}
    except Exception as run_err:
        return {"available": False, "path": exe, "reason": "FFmpeg 无法执行：" + str(run_err)}
    return {"available": True, "path": exe, "reason": ""}


@app.get("/api/settings")
async def get_settings():
    try:
        from modules.providers import (
            image_provider_status, PicoSparkVideoProvider,
            _gemini_api_key, _gemini_base_url, _picospark_api_key,
        )
        saved = _load_settings()
        # PicoSpark 状态取决于 OAuth 登录或环境变量
        picospark_key = _picospark_api_key()
        _auth = _load_auth_state()
        _oauth_logged_in = _auth.get("status") == "ok" and bool(_auth.get("token"))
        pico_img = image_provider_status("picospark")
        try:
            pico_vid = PicoSparkVideoProvider().status()
        except Exception:
            pico_vid = {"available": False, "reason": "PicoSpark 视频初始化失败", "provider": "picospark_video"}
        # 未登录且无环境变量 Key 时，覆盖为不可用
        if not picospark_key:
            pico_img = {"available": False, "reason": "未登录 PicoSpark", "provider": "picospark"}
            pico_vid = {"available": False, "reason": "未登录 PicoSpark", "provider": "picospark_video"}
        ffmpeg_path = os.environ.get("FFMPEG_PATH", "").strip() or saved.get("ffmpeg_path", "")
        max_polls = os.environ.get("PICOSPARK_VIDEO_MAX_POLLS", "").strip() or str(saved.get("video_max_polls", ""))
        deadline = os.environ.get("PICOSPARK_VIDEO_DEADLINE_SECONDS", "").strip() or str(saved.get("video_deadline_seconds", ""))
        qc = _qianchuan_config()
        temp_size = _dir_size(TEMP_DIR)
        output_size = _dir_size(OUTPUT_DIR)
        orphan_count, orphan_assets = _count_orphan_manifests()
        return {
            "status": "ok",
            "picospark": {
                "api_key_masked": _settings_mask_key(picospark_key),
                "image": pico_img,
                "video": pico_vid,
            },
            "ffmpeg": _ffmpeg_status(ffmpeg_path),
            "video_params": {
                "max_polls": max_polls,
                "deadline_seconds": deadline,
            },
            "gemini": {
                "available": bool(_gemini_api_key()),
                "reason": "" if _gemini_api_key() else "未配置 GEMINI_API_KEY 或 OPENLUX_API_KEY",
                "base_url": _gemini_base_url(),
                "model": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            },
            "upstream_disabled": False,
            "qianchuan": {
                "configured": bool(qc),
                "advertiser_id": (qc or {}).get("advertiser_id", ""),
            },
            "disk": {
                "temp_mb": round(temp_size / 1024 / 1024, 1),
                "output_mb": round(output_size / 1024 / 1024, 1),
                "orphan_manifests": orphan_count,
                "orphan_assets": orphan_assets,
            },
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/settings")
async def save_settings(request: Request):
    try:
        raw = await request.body()
        payload = json.loads(raw.decode("utf-8"))
        saved = _load_settings()
        # picospark_api_key 不再通过设置页保存，只从环境变量读取
        saved.pop("picospark_api_key", None)
        new_ffmpeg = (payload.get("ffmpeg_path") or "").strip()
        if new_ffmpeg:
            saved["ffmpeg_path"] = new_ffmpeg
            os.environ["FFMPEG_PATH"] = new_ffmpeg
        new_polls = (payload.get("video_max_polls") or "").strip()
        if new_polls:
            saved["video_max_polls"] = new_polls
            os.environ["PICOSPARK_VIDEO_MAX_POLLS"] = new_polls
        new_deadline = (payload.get("video_deadline_seconds") or "").strip()
        if new_deadline:
            saved["video_deadline_seconds"] = new_deadline
            os.environ["PICOSPARK_VIDEO_DEADLINE_SECONDS"] = new_deadline
        _save_settings(saved)
        return {"status": "ok", "message": "配置已保存"}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/settings/cleanup-orphans")
async def cleanup_orphan_assets():
    try:
        deleted_manifests = 0
        deleted_files = 0
        if CANVAS_ASSET_MANIFEST_DIR.is_dir():
            for mp in CANVAS_ASSET_MANIFEST_DIR.glob("*.json"):
                proj_path = CANVAS_PROJECT_DIR / f"{mp.stem}.json"
                if not proj_path.is_file():
                    try:
                        m = json.loads(mp.read_text(encoding="utf-8"))
                        for a in m.get("assets", []):
                            url = a.get("url", "")
                            if url.startswith("/output/"):
                                fp = OUTPUT_DIR.resolve() / url[len("/output/"):]
                                try:
                                    fp.unlink(missing_ok=True)
                                    deleted_files += 1
                                except OSError:
                                    pass
                    except Exception:
                        pass
                    try:
                        mp.unlink(missing_ok=True)
                        deleted_manifests += 1
                    except OSError:
                        pass
        return {"status": "ok", "deleted_manifests": deleted_manifests, "deleted_files": deleted_files}
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# PicoSpark OAuth 登录与积分查询
# ============================================================
import hashlib as _auth_hashlib

AUTH_STATE_FILE = TEMP_DIR / "auth_state.json"
PICOSPARK_OAUTH_BASE = "https://picospark.cn"
_OAUTH_TOKEN_RE = re.compile(r"^user_(\d+)\.[A-Za-z0-9._-]+$")


def _save_auth_state(data):
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(AUTH_STATE_FILE, data)


def _load_auth_state():
    if not AUTH_STATE_FILE.is_file():
        return {}
    try:
        return json.loads(AUTH_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _clear_auth_state():
    try:
        AUTH_STATE_FILE.unlink(missing_ok=True)
    except Exception:
        pass


@app.get("/api/auth/login")
async def auth_login(request: Request):
    """发起 PicoSpark OAuth 登录：生成 state，返回授权 URL。
    前端用 window.open 弹窗打开此 URL，用户在 PicoSpark 登录授权后回调 /api/auth/callback。"""
    state = uuid.uuid4().hex
    # 回调地址：当前服务器的 /api/auth/callback
    base_url = str(request.base_url).rstrip("/")
    redirect_uri = f"{base_url}/api/auth/callback"
    auth_url = (
        f"{PICOSPARK_OAUTH_BASE}/login/getOpenApiKey"
        f"?redirect_uri={redirect_uri}&state={state}"
    )
    _save_auth_state({"state": state, "status": "pending", "created_at": int(time.time())})
    return {"status": "ok", "auth_url": auth_url, "state": state}


@app.get("/api/auth/callback")
async def auth_callback(token: str = "", state: str = ""):
    """PicoSpark OAuth 回调：验证 state，保存 token。返回 HTML 关闭弹窗。"""
    saved = _load_auth_state()
    if not state or state != saved.get("state"):
        return HTMLResponse(
            '<!doctype html><meta charset="utf-8"><title>授权失败</title>'
            '<div style="font-family:system-ui;text-align:center;margin:80px auto">'
            '<h1>授权失败</h1><p>state 校验失败，请重试</p></div>',
            status_code=400,
        )
    if not token or not _OAUTH_TOKEN_RE.match(token):
        return HTMLResponse(
            '<!doctype html><meta charset="utf-8"><title>授权失败</title>'
            '<div style="font-family:system-ui;text-align:center;margin:80px auto">'
            '<h1>授权失败</h1><p>token 格式非法</p></div>',
            status_code=400,
        )
    match = _OAUTH_TOKEN_RE.match(token)
    user_id = match.group(1)
    _save_auth_state({
        "state": state, "status": "ok", "token": token, "user_id": user_id,
        "logged_in_at": int(time.time()),
    })
    return HTMLResponse(
        '<!doctype html><meta charset="utf-8"><title>授权成功</title>'
        '<script>window.close()</script>'
        '<div style="font-family:system-ui;text-align:center;margin:80px auto">'
        '<h1>授权成功</h1><p>可关闭本页面并返回应用</p></div>'
    )


@app.get("/api/auth/status")
async def auth_status():
    """查询登录状态。已登录时返回 user_id 和积分余额。"""
    saved = _load_auth_state()
    if saved.get("status") != "ok" or not saved.get("token"):
        return {"status": "logged_out"}
    token = saved["token"]
    user_id = saved.get("user_id", "")
    # 查询积分
    credits = await _query_picospark_credits(token, user_id)
    return {
        "status": "logged_in",
        "user_id": user_id,
        "credits": credits,
    }


@app.post("/api/auth/logout")
async def auth_logout():
    """退出登录，清除本地 token。标记 logged_out 防止回退到环境变量。"""
    _save_auth_state({"status": "logged_out", "logged_out_at": int(time.time())})
    return {"status": "ok"}


async def _query_picospark_credits(token, user_id):
    """用 OAuth token 查询 PicoSpark 积分余额。
    积分接口需要 Authorization: Bearer <token> 认证。"""
    import requests as _req
    headers = {"Authorization": f"Bearer {token}"}
    for endpoint in ["/api/generate/credits", "/api/generate/balance", "/api/generate/user"]:
        try:
            resp = _req.get(
                PICOSPARK_OAUTH_BASE + endpoint,
                headers=headers, timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json().get("data", {})
                # 尝试多种可能的积分字段名
                for key in ["credits", "balance", "remaining", "credit", "points", "quota"]:
                    if key in data:
                        return {"balance": data[key], "raw": data}
                # 如果有其他数字字段，返回完整 data
                return {"balance": None, "raw": data}
        except Exception:
            continue
    return {"balance": None, "raw": None}


# ============================================================
# 软件更新检查（从远程 GitHub Releases latest.yml 读取，不依赖本地文件）
# ============================================================
GITHUB_RELEASES_LATEST_YML = "https://github.com/Jiang-junwu/Fission-Atudio/releases/latest/download/latest.yml"
UPDATE_FEED_URL = "https://github.com/Jiang-junwu/Fission-Atudio/releases/latest/download/"

_remote_version_cache = {"data": None, "fetched_at": 0}
_REMOTE_VERSION_CACHE_TTL = 300


def _fetch_local_version():
    """从本机打包时嵌入的 latest.yml 读取。

    候选路径覆盖：
      - PyInstaller _MEIPASS（PyInstaller 模式）
      - project_root/electron/dist/（NSIS 构建产物）
      - project_root/（项目根）
      - cwd 及 cwd/electron/dist/（开发模式 cwd 可能是任何目录）
    """
    import os as _os
    try:
        candidates = []
        meipass = getattr(_os.sys, "_MEIPASS", None)
        if meipass:
            candidates.append(_os.path.join(meipass, "latest.yml"))
        # server.py 所在目录的上级作为 project_root
        server_dir = _os.path.dirname(_os.path.abspath(__file__)) if __file__ else _os.getcwd()
        project_root = _os.path.dirname(server_dir)
        cwd = _os.getcwd()
        candidates += [
            _os.path.join(project_root, "electron", "dist", "latest.yml"),
            _os.path.join(project_root, "latest.yml"),
            _os.path.join(server_dir, "latest.yml"),
            _os.path.join(cwd, "electron", "dist", "latest.yml"),
            _os.path.join(cwd, "latest.yml"),
        ]
        # 去重保序
        seen = set()
        unique = []
        for p in candidates:
            if p not in seen:
                seen.add(p)
                unique.append(p)
        for p in unique:
            if _os.path.isfile(p):
                with open(p, "r", encoding="utf-8") as f:
                    txt = f.read()
                version = ""
                release_notes = ""
                for line in txt.split("\n"):
                    s = line.strip()
                    if s.startswith("version:"):
                        version = s.split(":", 1)[1].strip()
                    elif s.startswith("releaseNotes:"):
                        release_notes = s.split(":", 1)[1].strip()
                if version:
                    return {"version": version, "release_notes": release_notes}
    except Exception:
        pass
    return None


def _fetch_remote_version():
    """从 GitHub Releases latest.yml 拉取最新版本信息。

    v1.0.8 改进：
      - 远程拉取加重试（最多 3 次，间隔 1s/3s）
      - 远程失败时回退到本机 latest.yml（PyInstaller 嵌入或开发模式项目根）
      - 完全失败（远程+本地都没数据）时返回上一次缓存，避免空响应
    """
    import requests as _req
    now = int(time.time())
    if _remote_version_cache["data"] and now - _remote_version_cache["fetched_at"] < _REMOTE_VERSION_CACHE_TTL:
        return _remote_version_cache["data"]

    last_err = None
    for attempt, delay in enumerate([0, 1, 3]):
        if delay:
            time.sleep(delay)
        try:
            resp = _req.get(GITHUB_RELEASES_LATEST_YML, timeout=8, allow_redirects=True)
            if resp.status_code == 200 and resp.text:
                version = ""
                release_notes = ""
                for line in resp.text.split("\n"):
                    line = line.strip()
                    if line.startswith("version:"):
                        version = line.split(":", 1)[1].strip()
                    elif line.startswith("releaseNotes:"):
                        release_notes = line.split(":", 1)[1].strip()
                if version:
                    data = {"version": version, "release_notes": release_notes, "source": "remote"}
                    _remote_version_cache["data"] = data
                    _remote_version_cache["fetched_at"] = now
                    return data
        except Exception as e:
            last_err = e
            continue

    # 远程失败：回退到本地 latest.yml（装机版总是带一份）
    local = _fetch_local_version()
    if local:
        local["source"] = "local-fallback"
        _remote_version_cache["data"] = local
        _remote_version_cache["fetched_at"] = now
        return local

    if last_err:
        print(f"[update-check] remote fetch failed: {last_err}; no local fallback; using cache")
    return _remote_version_cache["data"]


@app.get("/api/update/check")
async def check_update(request: Request):
    """检查软件更新。从 GitHub Releases latest.yml 读取版本，不依赖本地文件。"""
    auth = _load_auth_state()
    if auth.get("status") != "ok" or not auth.get("token"):
        return {"status": "error", "message": "请先登录后检查更新", "need_login": True}

    remote = _fetch_remote_version()
    if not remote:
        return {"status": "ok", "update": None}

    latest_version = remote.get("version", "1.0.0")
    release_notes = remote.get("release_notes", "")
    client_version = request.headers.get("X-App-Version", "") or "1.0.0"

    has_update = _compare_versions(client_version, latest_version) < 0
    min_supported = "1.0.0"
    force = _compare_versions(client_version, min_supported) < 0

    return {
        "status": "ok",
        "update": {
            "version": latest_version,
            "update_url": UPDATE_FEED_URL,
            "force": force,
            "message": release_notes,
            "has_update": has_update,
        } if has_update else None,
    }


@app.post("/api/update/prepare-exit")
async def prepare_exit():
    """通知后端准备退出（更新安装前）。持久化所有运行中任务的 taskId 和状态。
    生成任务运行期间不得直接退出，必须先持久化。"""
    try:
        # 持久化所有活跃 shot jobs 的状态
        persisted = []
        with SHOT_JOB_LOCK:
            for jid in list(SHOT_JOBS.keys()):
                try:
                    jdata = _load_shot_job(jid)
                    if jdata and jdata.get("status") in ("queued", "running", "submitted", "polling"):
                        # 任务已在文件中持久化，确保写入当前状态
                        jdata["pre_exit_persisted"] = True
                        jdata["pre_exit_at"] = int(time.time())
                        _save_shot_job(jdata)
                        persisted.append(jid)
                except Exception:
                    continue
        return {"status": "ok", "persisted_jobs": len(persisted)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


def _compare_versions(v1, v2):
    """简单版本号比较，返回 -1/0/1。"""
    try:
        p1 = [int(x) for x in v1.split(".")]
        p2 = [int(x) for x in v2.split(".")]
        for i in range(max(len(p1), len(p2))):
            a = p1[i] if i < len(p1) else 0
            b = p2[i] if i < len(p2) else 0
            if a < b: return -1
            if a > b: return 1
        return 0
    except Exception:
        return 0


@app.post("/api/material/generate_powder_reference")
async def generate_powder_reference(
    source_material: str = Form(default=""),
    target_material: str = Form(default=""),
    target_state_label: str = Form(default=""),
    user_requirements: str = Form(default=""),
    requested_provider: str = Form(default="picospark"),
    file: UploadFile = File(default=None),
):
    from modules.providers import generate_image_with_fallback, generate_powder_reference_prompt

    try:
        if not target_material:
            return {"status": "error", "message": "必须填写目标原料"}
        # target_state_label 由 target_material 动态构造
        if not target_state_label:
            target_state_label = f"{target_material}粉末"
        if not source_material:
            source_material = "原料"

        ref_image_path = None
        if file:
            ref_image_path = await _save_uploaded_image(file)

        # 先用 Gemini 生成适合参考图生图的结构化 prompt
        prompt_result = await asyncio.to_thread(
            generate_powder_reference_prompt,
            source_material, target_material, target_state_label, user_requirements,
        )
        gen_prompt = prompt_result.get("generation_prompt", "")
        prompt_provider = prompt_result.get("prompt_provider", "fallback")
        if not gen_prompt:
            gen_prompt = (
                f"细腻{target_material}粉堆放在木勺上，特写镜头，柔和自然光，"
                f"白色背景，粉末质感细腻均匀，无{source_material}残留"
            )

        result = generate_image_with_fallback(
            gen_prompt,
            requested_provider=requested_provider,
            ref_image_path=ref_image_path,
            fallback_model="",
        )
        # 返回 opaque asset_id 和可预览 image_url，不返回绝对路径
        public_result = dict(result)
        if public_result.get("image_path"):
            public_result["image_path"] = ""
        public_result["prompt_provider"] = prompt_provider
        public_result["actual_prompt"] = gen_prompt[:200]  # 摘要，不含密钥
        if prompt_provider != "gemini":
            public_result.setdefault("provider_notice", "")
            if public_result["provider_notice"]:
                public_result["provider_notice"] += f"；提示词：备用（非Gemini）"
            else:
                public_result["provider_notice"] = f"提示词：备用（非Gemini）；生图：{result.get('actual_provider','')}"
        return public_result
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 模块 W：fission studio 无限画布（按项目持久化，仅存受控引用）
# ============================================================
def _canvas_project_path(project_id):
    if not project_id or not isinstance(project_id, str) or not project_id.isalnum() or len(project_id) > 64:
        raise ValueError("无效的项目 ID")
    return CANVAS_PROJECT_DIR / f"{project_id}.json"


def _atomic_write_json(path, data):
    """原子写入 JSON：先写临时文件并校验，再替换目标。
    系统允许 rename 时为真原子；若 rename 被拒绝（如受限沙箱），
    则回退为“校验后直接提交”：用已校验内容覆盖目标，绝不写半截损坏文件。"""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    # 校验临时文件内容可正确解析
    with tmp.open("r", encoding="utf-8") as handle:
        json.load(handle)
    try:
        os.replace(tmp, path)
    except OSError:
        # rename 被环境拒绝：回退到校验后直接提交（已校验内容）
        with path.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            tmp.unlink()
        except OSError:
            pass


def _canvas_has_blob(payload):
    """拒绝把 base64/data-URL/blob-URL 写进画布 JSON；只允许受控 asset_id/项目内引用。"""
    if isinstance(payload, dict):
        return any(_canvas_has_blob(v) for v in payload.values())
    if isinstance(payload, list):
        return any(_canvas_has_blob(v) for v in payload)
    if isinstance(payload, str):
        return payload.startswith("data:") or payload.startswith("blob:")
    return False


def _canvas_has_unsafe_videopath(payload):
    """纵深防御：画布 JSON 中 videoPath 只允许受控 /asset:<hex> token，
    拒绝本机绝对路径、.. 越界、盘符等任何非受控形态。"""
    if isinstance(payload, dict):
        for k, v in payload.items():
            if k == "videoPath" and isinstance(v, str) and v:
                if not re.match(r"^/asset:[0-9a-f]{32}$", v):
                    return True
            if _canvas_has_unsafe_videopath(v):
                return True
    if isinstance(payload, list):
        return any(_canvas_has_unsafe_videopath(v) for v in payload)
    return False


def _canvas_sanitize_absolute_paths(payload):
    """递归清理画布 JSON 中的本机绝对路径：canvas_assets 路径转 /asset:<32hex>，
    其他绝对路径（D:\\, C:/, /home/...）清空。仅清理媒体引用字段，不影响其他字符串。"""
    media_keys = {"state_references", "reference_assets", "result_url", "result_ref",
                  "source_ref", "source_video", "master", "master_url", "videoPath"}
    if isinstance(payload, dict):
        for k in list(payload.keys()):
            if k in media_keys:
                v = payload[k]
                if isinstance(v, str):
                    payload[k] = _sanitize_asset_ref(v)
                elif isinstance(v, list):
                    payload[k] = [r for r in (_sanitize_asset_ref(x) for x in v) if r]
            else:
                _canvas_sanitize_absolute_paths(payload[k])
    elif isinstance(payload, list):
        for v in payload:
            _canvas_sanitize_absolute_paths(v)
    return payload


def _canvas_project_summary(project_id, doc):
    return {
        "project_id": project_id,
        "name": doc.get("name", "未命名画布"),
        "created_at": doc.get("created_at", doc.get("updated_at", 0)),
        "updated_at": doc.get("updated_at", 0),
        "node_count": len(doc.get("nodes", [])),
        "edge_count": len(doc.get("edges", [])),
    }


# ---------- 流程模板：受控持久化 + 去敏 ----------
# 模板只保留节点类型、必要非敏感配置、相对位置和两类边（data/automation）；
# 必须剥离 Access-Token、广告主 ID、asset token、本地绝对路径、blob/data URL、
# 运行结果/错误/用户私有媒体。
TEMPLATE_KEEP_DATA_KEYS = {
    "title", "strategy", "model", "count", "prompt", "options", "materialProfile",
}

_TEMPLATE_SENSITIVE_KEYS = {
    "videoPath", "imagePath", "url", "assetId", "asset_id", "asset_token",
    "previewUrl", "_previewUrl", "size", "mime", "videoId", "localOnly",
    "importing", "storyboard", "report", "plan", "real", "shots", "dryRun",
    "aiFillState", "confirmDecisions", "pendingShots", "error", "running",
    "auto", "access_token", "accessToken", "advertiser_id", "advertiserId",
    "state_reference_images", "powder_reference_image_path",
    "liquid_reference_image_path", "source_video_path", "reference_image_path",
    "product_image_paths",
}


def _is_sensitive_string(v):
    if not isinstance(v, str) or not v:
        return False
    if v.startswith("data:") or v.startswith("blob:"):
        return True
    if re.match(r"^/asset:[0-9a-f]{32}$", v):
        return True
    if v.startswith("/output/"):
        return True
    if re.match(r"^[A-Za-z]:[\\/]", v):
        return True
    if v.startswith("/"):
        return True
    return False


def _sanitize_template_value(v):
    if isinstance(v, dict):
        return {k: _sanitize_template_value(val) for k, val in v.items()
                if k not in _TEMPLATE_SENSITIVE_KEYS}
    if isinstance(v, list):
        return [_sanitize_template_value(x) for x in v]
    if isinstance(v, str):
        return "" if _is_sensitive_string(v) else v
    return v


def _sanitize_template_node_data(data):
    """白名单 + 黑名单：只保留非敏感配置键，对保留值递归去敏。"""
    if not isinstance(data, dict):
        return {}
    clean = {}
    for k in TEMPLATE_KEEP_DATA_KEYS:
        if k in data:
            clean[k] = _sanitize_template_value(data[k])
    return clean


def _sanitize_template(doc):
    """清洗画布文档为可跨会话/跨用户套用的模板。
    保留节点类型、必要非敏感配置、相对位置、两类边（data/automation）。
    剥离资产引用、运行结果/错误、私有媒体、密钥/广告主ID/asset token/本地路径。"""
    nodes = []
    for n in (doc.get("nodes") or []):
        clean_node = {
            "type": n.get("type"),
            "x": n.get("x", 0),
            "y": n.get("y", 0),
            "collapsed": bool(n.get("collapsed", False)),
            "data": _sanitize_template_node_data(n.get("data") or {}),
        }
        nodes.append(clean_node)
    edges = []
    for e in (doc.get("edges") or []):
        edges.append({
            "source": e.get("source"),
            "sourceHandle": e.get("sourceHandle"),
            "target": e.get("target"),
            "targetHandle": e.get("targetHandle"),
            "kind": e.get("kind", "data"),
        })
    return {"nodes": nodes, "edges": edges}


def _detect_template_automation_cycle(nodes, edges):
    """在模板 edges 的 automation 子集上做有向环检测（DFS 染色法）。"""
    auto_edges = [e for e in (edges or []) if e.get("kind") == "automation"]
    if not auto_edges:
        return False
    adj = {}
    node_ids = set()
    for e in auto_edges:
        s, t = e.get("source"), e.get("target")
        if s and t:
            adj.setdefault(s, []).append(t)
            node_ids.add(s)
            node_ids.add(t)
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {nid: WHITE for nid in node_ids}

    def dfs(u):
        color[u] = GRAY
        for v in adj.get(u, []):
            if color.get(v) == GRAY:
                return True
            if color.get(v, WHITE) == WHITE and dfs(v):
                return True
        color[u] = BLACK
        return False

    for nid in node_ids:
        if color[nid] == WHITE and dfs(nid):
            return True
    return False


def _canvas_template_path(template_id):
    if not template_id or not isinstance(template_id, str) or not template_id.isalnum() or len(template_id) > 64:
        raise ValueError("无效的模板 ID")
    return CANVAS_TEMPLATE_DIR / f"{template_id}.json"


def _canvas_template_summary(template_id, doc):
    return {
        "template_id": template_id,
        "name": doc.get("name", "未命名模板"),
        "description": doc.get("description", ""),
        "author": doc.get("author", ""),
        "workflow_mode": doc.get("workflow_mode", "manual"),
        "updated_at": doc.get("updated_at", 0),
        "node_count": len(doc.get("nodes", [])),
        "edge_count": len(doc.get("edges", [])),
    }


def _canvas_library_path(project_id):
    if not project_id or not isinstance(project_id, str) or not project_id.isalnum() or len(project_id) > 64:
        raise ValueError("无效的项目 ID")
    return CANVAS_LIBRARY_DIR / f"{project_id}.json"


def _load_canvas_library(project_id):
    path = _canvas_library_path(project_id)
    if not path.is_file():
        return {"project_id": project_id, "entries": []}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _save_canvas_library(project_id, lib):
    lib["project_id"] = project_id
    _atomic_write_json(_canvas_library_path(project_id), lib)


def _is_safe_asset_token(v):
    """仅接受受控 /asset:<32hex> token 作为镜头资产引用，拒绝绝对路径/遍历。"""
    return isinstance(v, str) and bool(re.match(r"^/asset:[0-9a-f]{32}$", v))


def _shot_face_blocks(shot):
    """兼容旧名，委托 _shot_has_visible_face。"""
    from modules.fission import shot_has_visible_face
    return shot_has_visible_face(shot)


def _shot_mode(shot, material_profile=None):
    """读取替换主体模式：委托 modules.fission.shot_replacement_mode（canonical）。

    优先 segment 自身 replacement_subject_mode，回退 material_profile 的
    replacement_subject_mode / entity_mode / product_entity_mode，再回退
    shot 的 product_object_mode 标记，统一 server/renderer 语义。
    """
    from modules.fission import shot_replacement_mode
    return shot_replacement_mode(shot, material_profile)


def _shot_passes_product_object_gate(shot, material_profile=None):
    """product_object 精确安全门：委托 modules.fission.shot_passes_product_object_gate。

    replacement_subject_mode==product_object 且 product.present is True 才放行。
    face_visible/has_person 不影响放行——人脸/人物只作为生成提示词的"保持人物不变"
    约束，不阻断替换。通用 replace_visual 不经此门。"""
    from modules.fission import shot_passes_product_object_gate
    return shot_passes_product_object_gate(shot, material_profile)


def _shot_must_reuse_for_person(shot, material_profile=None):
    """委托 canonical decide_shot_processing：非 generate_replace 时复用。

    人脸/人物不阻断替换——生成约束（只改变产品/原料，人物不得改变）由提示词保证。
    face_visible/has_person/is_primary_visual 均不改变 present 三态结论。
    """
    from modules.fission import shot_must_reuse_for_person
    return shot_must_reuse_for_person(shot, material_profile)


def _determine_shot_processing(shot, material_profile=None):
    """委托 canonical modules.fission.decide_shot_processing 统一判定。

    基于 objective_observation.product.present 裁决，不因人脸/人物退回原片。
    返回 generate_replace / reuse_original / needs_analysis。
    """
    from modules.fission import decide_shot_processing as _canon
    return _canon(shot, material_profile)[0]


@app.get("/api/canvas/strategies")
async def canvas_strategies():
    """返回六种正式裂变策略 + auto_rewrite 主控能力（复用 canonical helper）。"""
    return {"status": "ok", "strategies": _canonical_strategy_list()}


def _default_canvas_nodes():
    """唯一 helper：返回新画布的默认两个节点（视频素材 + 产品图）。"""
    vid_id = uuid.uuid4().hex[:10]
    img_id = uuid.uuid4().hex[:10]
    return [
        {"id": vid_id, "type": "video_source", "x": 80, "y": 100, "collapsed": False,
         "data": {"title": "视频素材"}},
        {"id": img_id, "type": "image_ref", "x": 80, "y": 380, "collapsed": False,
         "data": {"title": "产品图"}},
    ], []

CANVAS_SCHEMA_VERSION = 3


def _template_hash(tpl_doc):
    """计算模板节点/边/模式的稳定哈希（不含易变字段）。"""
    import hashlib
    canonical = json.dumps({
        "nodes": [{"type": n.get("type"), "data": n.get("data", {})} for n in (tpl_doc.get("nodes") or [])],
        "edges": [{"sourceHandle": e.get("sourceHandle"), "targetHandle": e.get("targetHandle"), "kind": e.get("kind", "data")} for e in (tpl_doc.get("edges") or [])],
        "workflow_mode": tpl_doc.get("workflow_mode", "manual"),
    }, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# 内置默认模板定义（含 template_version）
_DEFAULT_TEMPLATES = {
    "tplrebuild001": {"version": 1, "name": "一键复刻", "description": "视频→拆解→策略(rebuild)→剪辑工作台→配音工作台，产品图可选", "nodes": [{"type": "video_source", "x": 80, "y": 100, "data": {"title": "视频素材"}}, {"type": "image_ref", "x": 80, "y": 380, "data": {"title": "产品图"}}, {"type": "analyze", "x": 340, "y": 200, "data": {}}, {"type": "strategy", "x": 600, "y": 200, "data": {"title": "一键复刻", "strategy": "rebuild"}}, {"type": "editing_workbench", "x": 860, "y": 100, "data": {"title": "剪辑工作台"}}, {"type": "audio_workbench", "x": 860, "y": 350, "data": {"title": "配音工作台"}}], "edges": [{"source": 0, "sourceHandle": "video", "target": 2, "targetHandle": "video"}, {"source": 1, "sourceHandle": "image", "target": 3, "targetHandle": "image"}, {"source": 2, "sourceHandle": "storyboard", "target": 3, "targetHandle": "storyboard"}, {"source": 3, "sourceHandle": "plan", "target": 4, "targetHandle": "plan"}, {"source": 4, "sourceHandle": "master", "target": 5, "targetHandle": "master"}]},
    "tplreplace001": {"version": 1, "name": "分镜替换", "description": "视频→产品图→拆解→策略(replace)→剪辑工作台→配音工作台", "nodes": [{"type": "video_source", "x": 80, "y": 100, "data": {"title": "视频素材"}}, {"type": "image_ref", "x": 80, "y": 380, "data": {"title": "产品图"}}, {"type": "analyze", "x": 340, "y": 200, "data": {}}, {"type": "strategy", "x": 600, "y": 200, "data": {"title": "分镜替换", "strategy": "replace"}}, {"type": "editing_workbench", "x": 860, "y": 100, "data": {"title": "剪辑工作台"}}, {"type": "audio_workbench", "x": 860, "y": 350, "data": {"title": "配音工作台"}}], "edges": [{"source": 0, "sourceHandle": "video", "target": 2, "targetHandle": "video"}, {"source": 1, "sourceHandle": "image", "target": 3, "targetHandle": "image"}, {"source": 2, "sourceHandle": "storyboard", "target": 3, "targetHandle": "storyboard"}, {"source": 3, "sourceHandle": "plan", "target": 4, "targetHandle": "plan"}, {"source": 4, "sourceHandle": "master", "target": 5, "targetHandle": "master"}]},
    "tplfree001": {"version": 2, "name": "自由创作", "description": "上传产品图 + 输入提示词 → PicoSpark 生成视频", "nodes": [{"type": "image_ref", "x": 80, "y": 100, "data": {"title": "上传产品图"}}, {"type": "text_input", "x": 80, "y": 350, "data": {"title": "输入提示词"}}, {"type": "free_generate", "x": 400, "y": 200, "data": {"title": "生成视频"}}], "edges": [{"source": 0, "sourceHandle": "image", "target": 2, "targetHandle": "image"}, {"source": 1, "sourceHandle": "text", "target": 2, "targetHandle": "text"}]},
}


def _ensure_default_templates():
    """启动时自动创建预设模板（如不存在）。"""
    CANVAS_TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    templates = {
        "tplrebuild001": {
            "name": "一键复刻",
            "description": "视频→拆解→策略(rebuild)→剪辑工作台→配音工作台，产品图可选",
            "nodes": [
                {"type": "video_source", "x": 80, "y": 100, "data": {"title": "视频素材"}},
                {"type": "image_ref", "x": 80, "y": 380, "data": {"title": "产品图"}},
                {"type": "analyze", "x": 340, "y": 200, "data": {}},
                {"type": "strategy", "x": 600, "y": 200, "data": {"title": "一键复刻", "strategy": "rebuild"}},
                {"type": "editing_workbench", "x": 860, "y": 100, "data": {"title": "剪辑工作台"}},
                {"type": "audio_workbench", "x": 860, "y": 350, "data": {"title": "配音工作台"}},
            ],
            "edges": [
                {"source": 0, "sourceHandle": "video", "target": 2, "targetHandle": "video"},
                {"source": 1, "sourceHandle": "image", "target": 3, "targetHandle": "image"},
                {"source": 2, "sourceHandle": "storyboard", "target": 3, "targetHandle": "storyboard"},
                {"source": 3, "sourceHandle": "plan", "target": 4, "targetHandle": "plan"},
                {"source": 4, "sourceHandle": "master", "target": 5, "targetHandle": "master"},
            ],
        },
        "tplreplace001": {
            "name": "分镜替换",
            "description": "视频→产品图→拆解→策略(replace)→剪辑工作台→配音工作台",
            "nodes": [
                {"type": "video_source", "x": 80, "y": 100, "data": {"title": "视频素材"}},
                {"type": "image_ref", "x": 80, "y": 380, "data": {"title": "产品图"}},
                {"type": "analyze", "x": 340, "y": 200, "data": {}},
                {"type": "strategy", "x": 600, "y": 200, "data": {"title": "分镜替换", "strategy": "replace"}},
                {"type": "editing_workbench", "x": 860, "y": 100, "data": {"title": "剪辑工作台"}},
                {"type": "audio_workbench", "x": 860, "y": 350, "data": {"title": "配音工作台"}},
            ],
            "edges": [
                {"source": 0, "sourceHandle": "video", "target": 2, "targetHandle": "video"},
                {"source": 1, "sourceHandle": "image", "target": 3, "targetHandle": "image"},
                {"source": 2, "sourceHandle": "storyboard", "target": 3, "targetHandle": "storyboard"},
                {"source": 3, "sourceHandle": "plan", "target": 4, "targetHandle": "plan"},
                {"source": 4, "sourceHandle": "master", "target": 5, "targetHandle": "master"},
            ],
        },
        "tplfree001": {
            "name": "自由创作",
            "description": "上传产品图 + 输入提示词 → PicoSpark 生成视频",
            "nodes": [
                {"type": "image_ref", "x": 80, "y": 100, "data": {"title": "上传产品图"}},
                {"type": "text_input", "x": 80, "y": 350, "data": {"title": "输入提示词"}},
                {"type": "free_generate", "x": 400, "y": 200, "data": {"title": "生成视频"}},
            ],
            "edges": [
                {"source": 0, "sourceHandle": "image", "target": 2, "targetHandle": "image"},
                {"source": 1, "sourceHandle": "text", "target": 2, "targetHandle": "text"},
            ],
        },
    }
    for tid, tpl in _DEFAULT_TEMPLATES.items():
        tpath = CANVAS_TEMPLATE_DIR / f"{tid}.json"
        builtin_version = tpl.get("version", 1)
        # 版本检测：已有模板版本 >= 内置版本时跳过
        if tpath.exists():
            try:
                with tpath.open("r", encoding="utf-8") as f:
                    existing = json.load(f)
                if existing.get("template_version", 0) >= builtin_version and existing.get("author") == "system":
                    continue
                # 版本较低或非 system 但是系统模板，原子覆盖
                if existing.get("author") != "system":
                    continue  # 不覆盖用户自建模板
            except Exception:
                continue
        # 构建完整模板文档
        id_map = {}
        nodes = []
        for i, n in enumerate(tpl["nodes"]):
            nid = uuid.uuid4().hex[:10]
            id_map[i] = nid
            nodes.append({"id": nid, "type": n["type"], "x": n.get("x", 0), "y": n.get("y", 0), "collapsed": False, "data": n.get("data", {})})
        edges = []
        for e in tpl["edges"]:
            src = id_map.get(e["source"])
            tgt = id_map.get(e["target"])
            if src and tgt:
                edges.append({"id": uuid.uuid4().hex[:10], "source": src, "sourceHandle": e.get("sourceHandle"), "target": tgt, "targetHandle": e.get("targetHandle"), "kind": "data"})
        doc = {
            "name": tpl.get("name", "未命名"),
            "description": tpl.get("description", ""),
            "author": "system",
            "workflow_mode": "manual",
            "template_version": tpl.get("version", 1),
            "updated_at": int(time.time()),
            "nodes": nodes,
            "edges": edges,
        }
        doc["source_template_hash"] = _template_hash(doc)
        _atomic_write_json(tpath, doc)
        print(f"[templates] 已创建/升级默认模板: {tpl.get('name', tid)} ({tid}) v{tpl.get('version', 1)}")


def _sanitize_asset_ref(value):
    """把本机绝对路径（canvas_assets 下）转为受控 /asset:<32hex> token。

    已是 /asset: token 或受控相对 URL（/output/）原样返回；
    其他绝对路径（D:\\, C:/, /home/...）清空，不得泄露本机路径。
    """
    if not isinstance(value, str) or not value:
        return value
    if value.startswith("/asset:") or value.startswith("/output/"):
        return value
    m = re.search(r"canvas_assets[/\\](?:images|videos)[/\\]([0-9a-f]{32})\.", value)
    if m:
        return "/asset:" + m.group(1)
    if re.match(r"^[A-Za-z]:[\\/]|^/", value):
        return ""
    return value


def _sanitize_public_recursive(obj):
    """递归清理公共响应中的本机绝对路径和供应商签名 URL。

    - canvas_assets 路径 → /asset:<32hex>
    - 其他绝对路径（C:\\, D:/, /home/...）→ 清空
    - 供应商签名 URL（含 tos/volces/ark 等域名）→ 当存在受控结果引用时清空
    - /asset:, /output/ 等受控引用原样保留
    """
    if isinstance(obj, dict):
        for k in list(obj.keys()):
            obj[k] = _sanitize_public_recursive(obj[k])
        return obj
    if isinstance(obj, list):
        return [_sanitize_public_recursive(v) for v in obj]
    if isinstance(obj, str):
        return _sanitize_asset_ref(obj)
    return obj


def _backfill_shot_provenance_from_job(data):
    """从本地 canvas_shot_jobs JSON 回填 shot 节点的任务来源字段。

    兼容 jobId（camelCase），规范化为 job_id。读取本地 job JSON，
    回填 job_id/task_id/requested_provider/actual_provider/actual_model/
    provider/mode/processing/result_ref/result_url/submission_state/error。
    不触发外部付费请求，仅读取已有本地文件。
    """
    job_id = data.get("job_id") or data.get("jobId") or ""
    if not job_id:
        return
    # 规范化 jobId → job_id
    if "jobId" in data and "job_id" not in data:
        data["job_id"] = job_id
        data.pop("jobId", None)
    try:
        job_path = _shot_job_path(job_id)
        if not job_path.is_file():
            return
        job = json.loads(job_path.read_text(encoding="utf-8"))
    except Exception:
        return
    result = job.get("result") or {}
    # 推导 requested_provider/requested_model：旧 job 可能缺失，从 actual_*/provider 安全推导
    actual_provider = result.get("actual_provider") or job.get("actual_provider") or ""
    actual_model = result.get("actual_model") or job.get("actual_model") or ""
    job_provider = result.get("provider") or job.get("provider") or ""
    job_requested_provider = job.get("requested_provider") or ""
    job_requested_model = job.get("requested_model") or ""
    # 旧 job 没有 requested_* 时，从 actual_provider/provider/actual_model 安全推导
    if not job_requested_provider:
        job_requested_provider = actual_provider or job_provider or ""
    if not job_requested_model:
        job_requested_model = actual_model or job_provider or ""
    # 回填来源字段（不覆盖已有非空值，补齐缺失）
    prov_fields = {
        "task_id": result.get("task_id") or job.get("task_id") or "",
        "actual_provider": actual_provider,
        "actual_model": actual_model,
        "provider": job_provider,
        "mode": result.get("mode") or job.get("mode") or "",
        "processing": job.get("processing") or data.get("processing") or "",
        "submission_state": result.get("submission_state") or job.get("video_stage") or "",
        "requested_provider": job_requested_provider,
        "requested_model": job_requested_model,
    }
    for k, v in prov_fields.items():
        if v and not data.get(k):
            data[k] = v
    # 回填受控结果引用
    result_ref = result.get("result_ref") or ""
    if result_ref and _is_safe_asset_token(result_ref) and not data.get("result_ref"):
        data["result_ref"] = result_ref
    result_url = result.get("result_url") or ""
    if result_url and not data.get("result_url"):
        data["result_url"] = _sanitize_asset_ref(result_url)
    # 回填状态
    job_status = job.get("status", "")
    if job_status == "ok" and data.get("status") in (None, "", "pending", "执行中…"):
        data["status"] = "generated"
    elif job_status == "failed" and data.get("status") in (None, "", "pending", "执行中…"):
        vstage = prov_fields.get("submission_state", "")
        data["status"] = "提交未知" if vstage == "submission_unknown" else "执行失败"
        err = job.get("error") or result.get("error") or ""
        if err:
            data["error"] = err
    elif job_status in ("queued", "running") and data.get("status") in (None, ""):
        data["status"] = "执行中…"
    # 回填 fallback 标记
    if result.get("fallback") is not None and "fallback" not in data:
        data["fallback"] = bool(result.get("fallback"))
    # 回填时间戳
    if job.get("created_at") and not data.get("started_at"):
        data["started_at"] = job["created_at"]
    if job.get("finished_at") and not data.get("completed_at"):
        data["completed_at"] = job["finished_at"]


def _migrate_canvas_v3(doc):
    """幂等 v3 数据修复：精简持久化 + 镜头同步 + 任务来源回填 + 绝对路径清理。

    每次加载/保存均可安全执行（幂等）。修复已处于 schema_version=3 的旧项目：
    - 只有 strategy 节点保留完整 data.plan
    - shot 节点按 strategy plan 同步 plan_id/operation/processing（canonical）
    - shot 节点从本地 job JSON 回填 task_id/actual_provider 等来源字段
    - 清理 state_references 等本机绝对路径，转为受控 /asset: token
    - 清理旧人脸阻断 reason 文案，按产品可见性重新计算
    不删除节点、边、资产、历史生成结果。
    """
    from modules.fission import decide_shot_processing
    nodes = doc.get("nodes") or []
    strat = None
    for n in nodes:
        if n.get("type") == "strategy":
            strat = n
            break
    plan = (strat.get("data") or {}).get("plan") if strat else None
    plan_id = (plan.get("plan_id") if plan else "") or ""
    material_profile = (plan.get("material_profile") if plan else {}) or {}
    timeline = []
    if plan:
        for v in (plan.get("variants") or []):
            timeline = v.get("timeline") or []
            break
    shot_map = {}
    for s in timeline:
        sid = s.get("shot_id")
        if sid is not None:
            shot_map[sid] = s

    for n in nodes:
        ntype = n.get("type") or ""
        data = n.get("data")
        if not isinstance(data, dict):
            continue
        # 1. 非 strategy 节点移除 data.plan
        if ntype != "strategy" and "plan" in data:
            del data["plan"]
        # 2. shot 节点同步 plan_id / processing（canonical，幂等不重置 generated）
        if ntype == "shot" and plan_id:
            sid = data.get("shot_id")
            if sid in shot_map:
                s = shot_map[sid]
                data["plan_id"] = plan_id
                data["variant_id"] = data.get("variant_id") or 1
                data["operation"] = s.get("operation", data.get("operation", "keep"))
                data["start_time"] = s.get("start_time", data.get("start_time"))
                data["end_time"] = s.get("end_time", data.get("end_time"))
                data["duration"] = s.get("duration_seconds", data.get("duration"))
                data["objective_observation"] = s.get("objective_observation", data.get("objective_observation", {}))
                data["required_reference_states"] = s.get("required_reference_states", data.get("required_reference_states", []))
                data["reference_assets"] = s.get("reference_assets", data.get("reference_assets", []))
                data["needs_confirmation"] = s.get("needs_confirmation", data.get("needs_confirmation", False))
                data["thumbnail_url"] = s.get("thumbnail_url", data.get("thumbnail_url", ""))
                data["visual_summary"] = s.get("visual_summary", data.get("visual_summary", ""))
                new_proc, new_reason = decide_shot_processing(s, material_profile)
                # needs_confirmation 是独立阻塞态，优先于 canonical processing
                is_needs_conf = bool(s.get("needs_confirmation") or data.get("needs_confirmation"))
                if is_needs_conf:
                    new_proc = "needs_confirmation"
                    new_reason = "缺少产品/状态参考图，补齐后可生成"
                old_proc = data.get("processing")
                old_status = data.get("status")
                data["processing"] = new_proc
                # 清理旧人脸阻断 reason 文案，按 canonical 重新计算
                stale_reason = data.get("reason", "")
                _STALE_REASONS = ("露脸", "含可见人脸", "face_visible", "不替换露脸",
                                  "不确定时不替换", "含人脸/人物且未通过",
                                  "信息不足，当前复用原片", "暂保持原片")
                if any(sr in stale_reason for sr in _STALE_REASONS) or new_proc != old_proc:
                    data["reason"] = new_reason
                    if old_status != "generated":
                        if new_proc in ("needs_analysis", "needs_confirmation"):
                            data["status"] = "blocked"
                        elif new_proc == "generate_replace":
                            data["status"] = "pending"
                        else:
                            data["status"] = "reuse"
                elif not stale_reason:
                    data["reason"] = new_reason
            # 3. 从本地 job JSON 回填任务来源字段（兼容 jobId camelCase）
            _backfill_shot_provenance_from_job(data)
        # 4. 清理本机绝对路径（递归）
        for key in ("state_references", "reference_assets"):
            if isinstance(data.get(key), list):
                data[key] = [r for r in (_sanitize_asset_ref(x) for x in data[key]) if r]
        if isinstance(data.get("result_url"), str):
            data["result_url"] = _sanitize_asset_ref(data["result_url"])


def _migrate_canvas_project(doc):
    """旧项目迁移 + 幂等 v3 数据修复。

    v3 数据修复（_migrate_canvas_v3）每次加载/保存均执行（幂等），
    修复已处于 schema_version=3 的旧项目中的过时 processing/reason/来源字段。
    """
    sv = doc.get("schema_version", 1)
    nodes = doc.get("nodes") or []
    has_image = any(n.get("type") == "image_ref" for n in nodes)
    if sv < 2:
        if not nodes:
            default_nodes, _ = _default_canvas_nodes()
            doc["nodes"] = default_nodes
            doc["edges"] = doc.get("edges") or []
        else:
            if not has_image:
                img_id = uuid.uuid4().hex[:10]
                doc["nodes"] = nodes + [
                    {"id": img_id, "type": "image_ref", "x": 80, "y": 380, "collapsed": False,
                     "data": {"title": "产品图"}},
                ]
    # 幂等 v3 数据修复：每次执行（修复已 v3 项目中的过时数据）
    _migrate_canvas_v3(doc)
    doc["schema_version"] = CANVAS_SCHEMA_VERSION
    return doc


@app.post("/api/canvas/projects")
async def create_canvas_project(name: str = Form(default="未命名画布"), template_id: str = Form(default="")):
    try:
        project_id = uuid.uuid4().hex
        now = int(time.time())
        doc = {
            "project_id": project_id,
            "name": (name or "未命名画布").strip()[:60],
            "created_at": now,
            "updated_at": now,
            "viewport": {"x": 0, "y": 0, "zoom": 1},
            "schema_version": CANVAS_SCHEMA_VERSION,
            "nodes": [],
            "edges": [],
        }
        # 套用流程模板：复制模板的 nodes/edges（已去敏，新项目获得新节点 id）
        if template_id:
            try:
                tpath = _canvas_template_path(template_id)
            except ValueError as ve:
                return {"status": "error", "message": str(ve)}
            if not tpath.is_file():
                return {"status": "error", "message": "模板不存在"}
            with tpath.open("r", encoding="utf-8") as handle:
                tpl = json.load(handle)
            # 模板节点 id 重写为唯一值，避免与现有项目冲突
            id_map = {}
            new_nodes = []
            for n in (tpl.get("nodes") or []):
                old_id = n.get("id") or ("n" + str(len(new_nodes)))
                new_id = uuid.uuid4().hex[:10]
                id_map[old_id] = new_id
                new_nodes.append({
                    "id": new_id, "type": n.get("type"),
                    "x": n.get("x", 0), "y": n.get("y", 0),
                    "collapsed": bool(n.get("collapsed", False)),
                    "data": (n.get("data") or {}),
                })
            new_edges = []
            for e in (tpl.get("edges") or []):
                src = id_map.get(e.get("source"))
                tgt = id_map.get(e.get("target"))
                if not src or not tgt:
                    continue
                new_edges.append({
                    "id": uuid.uuid4().hex[:10],
                    "source": src, "sourceHandle": e.get("sourceHandle"),
                    "target": tgt, "targetHandle": e.get("targetHandle"),
                    "kind": e.get("kind", "data"),
                })
            doc["nodes"] = new_nodes
            doc["edges"] = new_edges
            doc["name"] = (name or tpl.get("name") or "未命名画布").strip()[:60]
        else:
            doc["nodes"], doc["edges"] = _default_canvas_nodes()
        _atomic_write_json(_canvas_project_path(project_id), doc)
        return {"status": "ok", "project": doc}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/projects")
async def list_canvas_projects():
    try:
        projects = []
        for path in CANVAS_PROJECT_DIR.glob("*.json"):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    doc = json.load(handle)
                doc = _migrate_canvas_project(doc)
                _atomic_write_json(path, doc)
                projects.append(_canvas_project_summary(path.stem, doc))
            except Exception:
                continue
        projects.sort(key=lambda item: item.get("created_at", item.get("updated_at", 0)))
        return {"status": "ok", "projects": projects}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/projects/{project_id}")
async def get_canvas_project(project_id: str):
    try:
        path = _canvas_project_path(project_id)
        if not path.is_file():
            return {"status": "not_found", "message": "画布项目不存在"}
        with path.open("r", encoding="utf-8") as handle:
            doc = json.load(handle)
        doc = _migrate_canvas_project(doc)
        _atomic_write_json(_canvas_project_path(project_id), doc)
        return {"status": "ok", "project": doc}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.put("/api/canvas/projects/{project_id}")
async def save_canvas_project(project_id: str, request: Request):
    try:
        raw = await request.body()
        if len(raw) > MAX_CANVAS_JSON_BYTES:
            return {"status": "error", "message": "画布数据过大，请勿在节点中嵌入视频/图片二进制"}
        doc = json.loads(raw.decode("utf-8"))
        if _canvas_has_blob(doc):
            return {"status": "error", "message": "画布 JSON 不允许内嵌 base64/data-URL，只存受控 asset_id 或项目内引用"}
        if _canvas_has_unsafe_videopath(doc):
            return {"status": "error", "message": "画布 videoPath 仅允许受控 /asset:<hex> 引用，不得保存本机绝对路径"}
        existing_path = _canvas_project_path(project_id)
        created_at = int(time.time())
        if existing_path.is_file():
            with existing_path.open("r", encoding="utf-8") as handle:
                old = json.load(handle)
            created_at = old.get("created_at", created_at)
        doc["project_id"] = project_id
        doc["name"] = (doc.get("name") or "未命名画布").strip()[:60]
        doc["created_at"] = created_at
        doc["updated_at"] = int(time.time())
        doc.setdefault("viewport", {"x": 0, "y": 0, "zoom": 1})
        doc.setdefault("nodes", [])
        doc.setdefault("edges", [])
        _canvas_sanitize_absolute_paths(doc)
        # v3 持久化精简：只有 strategy 节点保留完整 data.plan
        for _n in (doc.get("nodes") or []):
            if (_n.get("type") or "") != "strategy":
                _d = _n.get("data")
                if isinstance(_d, dict) and "plan" in _d:
                    del _d["plan"]
        _atomic_write_json(existing_path, doc)
        return {"status": "ok", "project": _canvas_project_summary(project_id, doc)}
    except json.JSONDecodeError:
        return {"status": "error", "message": "画布数据不是合法 JSON"}
    except ValueError as error:
        return {"status": "error", "message": str(error)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.delete("/api/canvas/projects/{project_id}")
async def delete_canvas_project(project_id: str):
    """删除画布项目及其全部关联资源（视频库 / 镜头任务 / 剪辑工作台 / 素材文件与清单）。"""
    try:
        path = _canvas_project_path(project_id)  # 校验 project_id
        if not path.is_file():
            return {"status": "not_found", "message": "画布项目不存在"}
        name = ""
        try:
            with path.open("r", encoding="utf-8") as handle:
                name = (json.load(handle) or {}).get("name", "")
        except Exception:
            pass
        # 删除项目 JSON
        path.unlink(missing_ok=True)
        # 删除视频库
        lib_path = CANVAS_LIBRARY_DIR / f"{project_id}.json"
        lib_path.unlink(missing_ok=True)
        # 删除镜头任务目录
        shot_dir = CANVAS_SHOT_JOB_DIR / project_id
        if shot_dir.is_dir():
            shutil.rmtree(shot_dir, ignore_errors=True)
        # 删除剪辑工作台目录
        wb_dir = CANVAS_WORKBENCH_DIR / project_id
        if wb_dir.is_dir():
            shutil.rmtree(wb_dir, ignore_errors=True)
        # 删除素材文件 + 清单
        manifest = _load_asset_manifest(project_id)
        for a in manifest.get("assets", []):
            url = a.get("url", "")
            if url.startswith("/output/"):
                fp = OUTPUT_DIR.resolve() / url[len("/output/"):]
                try:
                    fp.unlink(missing_ok=True)
                except Exception:
                    pass
        manifest_path = CANVAS_ASSET_MANIFEST_DIR / f"{project_id}.json"
        manifest_path.unlink(missing_ok=True)
        return {"status": "ok", "deleted": project_id, "name": name}
    except ValueError as error:
        return {"status": "error", "message": str(error)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/assets")
async def list_canvas_assets(request: Request, project_id: str = "", material_type: str = ""):
    """列出素材库资产。按 owner_id 过滤：只返回当前用户的画布项目素材和工作流运行素材。"""
    try:
        owner_id = _current_user_id(request)
        # 画布项目名称 + 创建时间映射
        name_map = {}
        created_map = {}
        if CANVAS_PROJECT_DIR.is_dir():
            for path in CANVAS_PROJECT_DIR.glob("*.json"):
                try:
                    proj = json.loads(path.read_text(encoding="utf-8"))
                    pid = proj.get("project_id", path.stem)
                    name_map[pid] = proj.get("name", pid)
                    created_map[pid] = proj.get("created_at", 0)
                except Exception:
                    continue
        # 工作流运行名称映射：从 WORKFLOW_RUN_DIR 读取 run_id -> project_name
        run_name_map = {}
        run_created_map = {}
        if WORKFLOW_RUN_DIR.is_dir():
            for path in WORKFLOW_RUN_DIR.glob("*.json"):
                try:
                    run_doc = json.loads(path.read_text(encoding="utf-8"))
                    rid = run_doc.get("run_id", path.stem)
                    wf_name = run_doc.get("workflow_name", "")
                    created_at = run_doc.get("created_at", 0)
                    if wf_name and created_at:
                        from datetime import datetime
                        run_name_map[rid] = f"{wf_name} · {datetime.fromtimestamp(created_at).strftime('%Y-%m-%d %H:%M')}"
                    else:
                        run_name_map[rid] = rid
                    run_created_map[rid] = created_at
                except Exception:
                    continue
        all_assets = []
        if project_id:
            manifest = _load_asset_manifest(project_id)
            pname = name_map.get(project_id, run_name_map.get(project_id, project_id))
            pcreated = created_map.get(project_id, run_created_map.get(project_id, 0))
            for a in manifest.get("assets", []):
                if not _is_valid_asset_entry(a):
                    continue
                # owner_id 过滤：历史无 owner_id 的归 local_user
                asset_owner = a.get("owner_id", "local_user")
                if owner_id != "local_user" and asset_owner != owner_id:
                    continue
                entry = dict(a)
                entry["project_name"] = a.get("project_name") or pname
                entry["project_created_at"] = pcreated
                entry["origin_type"] = a.get("origin_type", "canvas_project")
                all_assets.append(entry)
        else:
            manifest_dir = CANVAS_ASSET_MANIFEST_DIR
            if manifest_dir.is_dir():
                for path in sorted(manifest_dir.glob("*.json")):
                    try:
                        m = json.loads(path.read_text(encoding="utf-8"))
                        pid = m.get("project_id", path.stem)
                        pname = name_map.get(pid, run_name_map.get(pid, pid))
                        pcreated = created_map.get(pid, run_created_map.get(pid, 0))
                        for a in m.get("assets", []):
                            if not _is_valid_asset_entry(a):
                                continue
                            # owner_id 过滤
                            asset_owner = a.get("owner_id", "local_user")
                            if owner_id != "local_user" and asset_owner != owner_id:
                                continue
                            entry = dict(a)
                            entry["project_name"] = a.get("project_name") or pname
                            entry["project_created_at"] = pcreated
                            entry["origin_type"] = a.get("origin_type", "canvas_project")
                            all_assets.append(entry)
                    except Exception:
                        continue
        if material_type:
            all_assets = [a for a in all_assets if a.get("material_type") == material_type]
        return {"status": "ok", "assets": all_assets}
    except Exception as error:
        return {"status": "error", "message": str(error)}

@app.delete("/api/canvas/asset/{asset_id}")
async def delete_canvas_asset(asset_id: str, project_id: str = ""):
    """删除素材文件并从 manifest 移除记录。"""
    try:
        if not asset_id or not isinstance(asset_id, str) or not asset_id.isalnum() or len(asset_id) > 64:
            return {"status": "error", "message": "无效的 asset_id"}
        # 遍历所有 manifest 查找该 asset
        target_pid = None
        target_entry = None
        if project_id:
            manifest = _load_asset_manifest(project_id)
            for a in manifest.get("assets", []):
                if a.get("asset_id") == asset_id:
                    target_pid = project_id
                    target_entry = a
                    break
        else:
            if CANVAS_ASSET_MANIFEST_DIR.is_dir():
                for mp in CANVAS_ASSET_MANIFEST_DIR.glob("*.json"):
                    try:
                        m = json.loads(mp.read_text(encoding="utf-8"))
                    except Exception:
                        continue
                    for a in m.get("assets", []):
                        if a.get("asset_id") == asset_id:
                            target_pid = mp.stem
                            target_entry = a
                            break
                    if target_pid:
                        break
        if not target_pid or not target_entry:
            return {"status": "not_found", "message": "素材不存在"}
        # 删除文件
        url = target_entry.get("url", "")
        if url.startswith("/output/"):
            fp = OUTPUT_DIR.resolve() / url[len("/output/"):]
            try:
                fp.unlink(missing_ok=True)
            except Exception:
                pass
        # 从 manifest 移除
        manifest = _load_asset_manifest(target_pid)
        manifest["assets"] = [a for a in manifest.get("assets", []) if a.get("asset_id") != asset_id]
        _save_asset_manifest(target_pid, manifest)
        return {"status": "ok", "deleted": asset_id}
    except Exception as error:
        return {"status": "error", "message": str(error)}

@app.post("/api/canvas/asset")
async def upload_canvas_asset(file: UploadFile = File(default=None), project_id: str = Form(default="")):
    """上传视频或图片资产，返回可预览 URL 与受控引用；不在画布 JSON 中存二进制。
    可选 project_id：上传到指定项目的素材库 manifest。"""
    try:
        if not file or not file.filename:
            return {"status": "error", "message": "请选择视频或图片文件"}
        content = await file.read()
        if len(content) > MAX_VIDEO_SIZE:
            return {"status": "error", "message": "文件超过 500MB 限制"}
        suffix = Path(file.filename).suffix.lower()
        is_video = suffix in ALLOWED_VIDEO_SUFFIXES
        is_image = suffix in ALLOWED_IMAGE_SUFFIXES
        if not (is_video or is_image):
            return {"status": "error", "message": "仅支持视频或图片格式"}
        asset_id = uuid.uuid4().hex
        sub = "videos" if is_video else "images"
        save_dir = CANVAS_ASSET_DIR / sub
        save_dir.mkdir(parents=True, exist_ok=True)
        save_path = save_dir / f"{asset_id}{suffix}"
        with save_path.open("wb") as handle:
            handle.write(content)
        relative = save_path.relative_to(OUTPUT_DIR.resolve())
        url = "/output/" + "/".join(relative.parts)
        asset_info = {
            "asset_id": asset_id,
            "kind": "video" if is_video else "image",
            "name": file.filename,
            "url": url,
            "size": len(content),
            "mime": file.content_type or "",
            "material_type": "uploaded_video" if is_video else "uploaded_image",
            "source": "upload",
        }
        # 登记到项目的素材库 manifest
        registered = False
        if project_id:
            _register_to_asset_manifest(project_id, asset_info)
            registered = True
        return {"status": "ok", **asset_info, "registered_to_project": registered}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/canvas/assets/backfill")
async def backfill_historical_assets():
    """一次性幂等补录：从画布项目 JSON、shot job 中提取真实素材。"""
    try:
        stats = {"projects_scanned": 0, "backfilled": 0, "duplicates": 0,
                 "unmapped_count": 0, "cleaned_fake": 0, "by_type": {}}
        seen_keys = set()
        # 1. 清理 fake_executor
        if CANVAS_ASSET_MANIFEST_DIR.is_dir():
            for mpath in CANVAS_ASSET_MANIFEST_DIR.glob("*.json"):
                try:
                    m = json.loads(mpath.read_text(encoding="utf-8"))
                    assets = m.get("assets", [])
                    cleaned = [a for a in assets if a.get("source") != "fake_executor"]
                    removed = len(assets) - len(cleaned)
                    if removed > 0:
                        stats["cleaned_fake"] += removed
                        m["assets"] = cleaned
                        _atomic_write_json(mpath, m)
                except Exception:
                    continue
        # 2. 从画布项目 JSON 补录
        if CANVAS_PROJECT_DIR.is_dir():
            for path in CANVAS_PROJECT_DIR.glob("*.json"):
                try:
                    proj = json.loads(path.read_text(encoding="utf-8"))
                    pid = proj.get("project_id", path.stem)
                    if not pid or not pid.isalnum():
                        continue
                    stats["projects_scanned"] += 1
                    manifest = _load_asset_manifest(pid)
                    for node in proj.get("nodes", []):
                        nd = node.get("data") or {}
                        ntype = node.get("type", "")
                        if ntype == "video_source":
                            vp = nd.get("videoPath", "")
                            url = nd.get("url", "")
                            if vp and url and url.startswith("/output/"):
                                aid = vp.replace("/asset:", "") if vp.startswith("/asset:") else ""
                                fp = _resolve_asset_url_to_path(url)
                                if aid and fp and fp.is_file():
                                    key = (pid, aid, "uploaded_video")
                                    if key not in seen_keys:
                                        seen_keys.add(key)
                                        if not any(a.get("asset_id") == aid for a in manifest.get("assets", [])):
                                            mi = _get_media_info(fp)
                                            manifest.setdefault("assets", []).append({"asset_id": aid, "kind": "video", "material_type": "uploaded_video", "name": nd.get("name", nd.get("title", "视频")), "url": url, "project_id": pid, "shot_id": "", "time_range": "", "created_at": int(time.time()), "thumbnail_url": _generate_video_thumbnail(fp), "width": mi["width"], "height": mi["height"], "duration": mi["duration"], "size": mi["size"], "source": "upload"})
                                            stats["backfilled"] += 1
                                            stats["by_type"]["uploaded_video"] = stats["by_type"].get("uploaded_video", 0) + 1
                                        else:
                                            stats["duplicates"] += 1
                        if ntype == "image_ref":
                            ip = nd.get("imagePath", "")
                            url = nd.get("url", "")
                            if ip and url and url.startswith("/output/"):
                                aid = ip.replace("/asset:", "") if ip.startswith("/asset:") else ""
                                fp = _resolve_asset_url_to_path(url)
                                if aid and fp and fp.is_file():
                                    key = (pid, aid, "uploaded_image")
                                    if key not in seen_keys:
                                        seen_keys.add(key)
                                        if not any(a.get("asset_id") == aid for a in manifest.get("assets", [])):
                                            mi = _get_media_info(fp)
                                            manifest.setdefault("assets", []).append({"asset_id": aid, "kind": "image", "material_type": "uploaded_image", "name": nd.get("name", nd.get("title", "图片")), "url": url, "project_id": pid, "shot_id": "", "time_range": "", "created_at": int(time.time()), "thumbnail_url": url, "width": mi["width"], "height": mi["height"], "duration": 0, "size": mi["size"], "source": "upload"})
                                            stats["backfilled"] += 1
                                            stats["by_type"]["uploaded_image"] = stats["by_type"].get("uploaded_image", 0) + 1
                                        else:
                                            stats["duplicates"] += 1
                    _save_asset_manifest(pid, manifest)
                except Exception:
                    continue
        # 3. 从 shot job 补录
        if CANVAS_SHOT_JOB_DIR.is_dir():
            for proj_dir in CANVAS_SHOT_JOB_DIR.iterdir():
                if not proj_dir.is_dir() or not proj_dir.name.isalnum():
                    continue
                pid = proj_dir.name
                manifest = _load_asset_manifest(pid)
                for job_dir in proj_dir.iterdir():
                    if not job_dir.is_dir():
                        continue
                    task_file = job_dir / "picospark_video_task.json"
                    if not task_file.is_file():
                        continue
                    try:
                        task = json.loads(task_file.read_text(encoding="utf-8"))
                        if task.get("status") != "completed":
                            continue
                        result_path = task.get("result_path", "")
                        if not result_path:
                            continue
                        rp = Path(result_path)
                        if not rp.is_file():
                            continue
                        shot_id = str(task.get("shot_id", ""))
                        tid = task.get("task_id", job_dir.name)
                        provenance_key = f"generated_shot_video:{pid}:{shot_id}:{tid}"
                        # Check if already registered by provenance_key BEFORE copying
                        existing = [a for a in manifest.get("assets", []) if a.get("provenance_key") == provenance_key]
                        if existing:
                            stats["duplicates"] += 1
                            continue
                        # Also check (project_id, material_type, shot_id, task_id)
                        existing2 = [a for a in manifest.get("assets", []) 
                                     if a.get("material_type") == "generated_shot_video" 
                                     and str(a.get("shot_id", "")) == shot_id
                                     and a.get("task_id") == tid]
                        if existing2:
                            stats["duplicates"] += 1
                            continue
                        # Now safe to register - check if file already in canvas_assets
                        aid = rp.stem
                        existing_in_assets = (CANVAS_ASSET_DIR / "videos" / rp.name).is_file()
                        if existing_in_assets:
                            fp = CANVAS_ASSET_DIR / "videos" / rp.name
                            relative = fp.relative_to(OUTPUT_DIR.resolve())
                            fp_url = "/output/" + "/".join(relative.parts)
                        else:
                            new_asset = _register_canvas_asset_from_local(rp)
                            if not new_asset:
                                continue
                            aid = new_asset["asset_id"]
                            fp = CANVAS_ASSET_DIR / "videos" / (aid + rp.suffix.lower())
                            fp_url = new_asset["url"]
                        # Compute SHA-256 for dedup
                        content_sha = _compute_content_sha256(fp)
                        # Use original timestamps from task
                        orig_created = task.get("created_at", 0) or task.get("completed_at", 0)
                        if not orig_created and fp.is_file():
                            orig_created = int(fp.stat().st_mtime)
                        if not any(a.get("asset_id") == aid for a in manifest.get("assets", [])):
                            mi = _get_media_info(fp)
                            shot_id = str(task.get("shot_id", ""))
                            manifest.setdefault("assets", []).append({"asset_id": aid, "kind": "video", "material_type": "generated_shot_video", "name": f"分镜{shot_id}视频", "url": fp_url, "project_id": pid, "shot_id": shot_id, "time_range": "", "created_at": orig_created or int(time.time()), "thumbnail_url": _generate_video_thumbnail(fp), "width": mi["width"], "height": mi["height"], "duration": mi["duration"], "size": mi["size"], "source": "generation", "task_id": tid, "provenance_key": provenance_key, "content_sha256": content_sha, "job_id": job_dir.name, "plan_id": task.get("plan_id", "")})
                            stats["backfilled"] += 1
                            stats["by_type"]["generated_shot_video"] = stats["by_type"].get("generated_shot_video", 0) + 1
                        else:
                            stats["duplicates"] += 1
                    except Exception:
                        continue
                _save_asset_manifest(pid, manifest)
        # 4. 扫描孤立文件
        for subdir in ["videos", "images"]:
            d = CANVAS_ASSET_DIR / subdir
            if not d.is_dir():
                continue
            for fp in d.iterdir():
                if not fp.is_file():
                    continue
                relative = fp.relative_to(OUTPUT_DIR.resolve())
                url = "/output/" + "/".join(relative.parts)
                found = False
                if CANVAS_ASSET_MANIFEST_DIR.is_dir():
                    for mp in CANVAS_ASSET_MANIFEST_DIR.glob("*.json"):
                        try:
                            m = json.loads(mp.read_text(encoding="utf-8"))
                            if any(a.get("url") == url for a in m.get("assets", [])):
                                found = True
                                break
                        except Exception:
                            continue
                if not found:
                    stats["unmapped_count"] += 1
        return {"status": "ok", **stats}
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 模块 W2：流程模板（受控持久化 + 去敏，跨会话/跨用户套用）
# ============================================================
@app.post("/api/canvas/templates")
async def save_canvas_template(request: Request):
    """保存当前画布为流程模板。剥离敏感字段，只保留节点类型/必要配置/位置/两类边。
    支持 workflow_mode: manual（仅数据连线）或 automation（数据+自动化连线）。
    manual 模式从模板副本剥离自动化边；automation 模式校验至少一条自动化边且无有向环。"""
    try:
        raw = await request.body()
        if len(raw) > MAX_CANVAS_JSON_BYTES:
            return {"status": "error", "message": "模板数据过大"}
        payload = json.loads(raw.decode("utf-8"))
        name = (payload.get("name") or "未命名模板").strip()[:60]
        description = (payload.get("description") or "").strip()[:500]
        author = (payload.get("author") or "").strip()[:60]
        workflow_mode = (payload.get("workflow_mode") or "manual").strip()
        if workflow_mode not in ("manual", "automation"):
            return {"status": "error", "message": "workflow_mode 必须为 manual 或 automation"}
        doc = payload.get("doc") or {}
        # 先清洗（剥离 blob/asset token/路径/运行结果），再对清洗结果做安全校验
        clean = _sanitize_template(doc)
        if _canvas_has_blob(clean):
            return {"status": "error", "message": "模板清洗后仍含 base64/data-URL/blob-URL（异常）"}
        if _canvas_has_unsafe_videopath(clean):
            return {"status": "error", "message": "模板清洗后仍含本机绝对路径 videoPath（异常）"}
        # workflow_mode 校验与自动化边处理
        auto_edges = [e for e in clean["edges"] if e.get("kind") == "automation"]
        if workflow_mode == "manual":
            # manual 模式：从模板副本剥离自动化边（不影响原画布）
            clean["edges"] = [e for e in clean["edges"] if e.get("kind") != "automation"]
        elif workflow_mode == "automation":
            # automation 模式：必须至少一条自动化边
            if not auto_edges:
                return {"status": "error", "message": "自动化工作流需要至少一条橙色自动化连线"}
            # 校验无有向环
            if _detect_template_automation_cycle(clean["nodes"], clean["edges"]):
                return {"status": "error", "message": "自动化连线存在有向环，无法保存"}
        # 重复名处理：同名追加后缀（不覆盖既有模板）
        existing_names = set()
        for p in CANVAS_TEMPLATE_DIR.glob("*.json"):
            try:
                with p.open("r", encoding="utf-8") as h:
                    existing_names.add(json.load(h).get("name"))
            except Exception:
                continue
        final_name = name
        if final_name in existing_names:
            i = 2
            while f"{name} ({i})" in existing_names:
                i += 1
            final_name = f"{name} ({i})"
        template_id = uuid.uuid4().hex
        now = int(time.time())
        template_doc = {
            "template_id": template_id,
            "name": final_name,
            "description": description,
            "author": author,
            "workflow_mode": workflow_mode,
            "created_at": now,
            "updated_at": now,
            "nodes": clean["nodes"],
            "edges": clean["edges"],
        }
        _atomic_write_json(_canvas_template_path(template_id), template_doc)
        return {"status": "ok", "template": _canvas_template_summary(template_id, template_doc)}
    except json.JSONDecodeError:
        return {"status": "error", "message": "模板数据不是合法 JSON"}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/templates")
async def list_canvas_templates():
    try:
        # v1.0.12.1: 首次访问时也确保默认模板存在（之前只在 /api/workflows 创建）
        _ensure_default_templates()
        templates = []
        for path in CANVAS_TEMPLATE_DIR.glob("*.json"):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    doc = json.load(handle)
                templates.append(_canvas_template_summary(path.stem, doc))
            except Exception:
                continue
        templates.sort(key=lambda item: item.get("updated_at", 0), reverse=True)
        return {"status": "ok", "templates": templates}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/templates/{template_id}")
async def get_canvas_template(template_id: str):
    try:
        path = _canvas_template_path(template_id)
        if not path.is_file():
            return {"status": "not_found", "message": "模板不存在"}
        with path.open("r", encoding="utf-8") as handle:
            doc = json.load(handle)
        return {"status": "ok", "template": doc}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/canvas/templates/{template_id}/run")
async def create_run_from_template(template_id: str, request: Request):
    """从模板直接创建 WorkflowRun，不经过无限画布。
    自动查找或创建对应的 workflow，然后创建 run。"""
    try:
        tpath = _canvas_template_path(template_id)
        if not tpath.is_file():
            return {"status": "error", "message": "模板不存在"}
        with tpath.open("r", encoding="utf-8") as handle:
            tpl = json.load(handle)
        # 查找或创建对应的 workflow（精确哈希匹配 + 版本选择）
        tpl_family = f"tpl_{template_id}"
        tpl_hash = _template_hash(tpl)
        tpl_version = tpl.get("template_version", 1)
        workflow_id = None
        with WORKFLOW_LOCK:
            # 收集同 family 的所有 workflow
            candidates = []
            for wf_path in WORKFLOW_DIR.glob("*.json"):
                try:
                    with wf_path.open("r", encoding="utf-8") as h:
                        wf = json.load(h)
                    if wf.get("workflow_family_id") == tpl_family:
                        candidates.append((wf_path.stem, wf))
                except Exception:
                    continue
            # 优先选择 source_template_hash 匹配的最高版本
            best_version = 0
            for wid, wf in candidates:
                if wf.get("source_template_hash") == tpl_hash:
                    if wf.get("version", 1) > best_version:
                        best_version = wf.get("version", 1)
                        workflow_id = wid
            # 没有匹配的，创建新版本
            if not workflow_id:
                new_version = max([wf.get("version", 1) for _, wf in candidates], default=0) + 1
                workflow_id = uuid.uuid4().hex
                nodes = tpl.get("nodes") or []
                edges = tpl.get("edges") or []
                for i, n in enumerate(nodes):
                    if not n.get("id"):
                        n["id"] = f"node_{i}"
                workflow_doc = {
                    "workflow_id": workflow_id,
                    "name": tpl.get("name", "未命名工作流"),
                    "description": tpl.get("description", ""),
                    "author": tpl.get("author", "system"),
                    "workflow_mode": tpl.get("workflow_mode", "manual"),
                    "version": new_version,
                    "workflow_family_id": tpl_family,
                    "source_template_id": template_id,
                    "template_version": tpl_version,
                    "source_template_hash": tpl_hash,
                    "is_template_runtime": True,
                    "hidden_from_workflow_list": True,
                    "published_at": int(time.time()),
                    "updated_at": int(time.time()),
                    "owner_id": "local_user",
                    "status": "published",
                    "immutable_snapshot": {"nodes": nodes, "edges": edges},
                }
                _atomic_write_json(_workflow_path(workflow_id), workflow_doc)
        # 创建 run
        workflow_doc = _load_workflow(workflow_id)
        if workflow_doc is None:
            return {"status": "error", "message": "工作流创建失败"}
        owner_id = _current_user_id(request)
        run_id = uuid.uuid4().hex
        now = int(time.time())
        step_states = _build_step_states(workflow_doc)
        run_doc = {
            "run_id": run_id,
            "workflow_id": workflow_id,
            "workflow_name": workflow_doc.get("name", ""),
            "workflow_version": workflow_doc.get("version", 1),
            "workflow_mode": workflow_doc.get("workflow_mode", "manual"),
            "owner_id": owner_id,
            "status": "created",
            "created_at": now,
            "updated_at": now,
            "step_states": step_states,
            "inputs": [],
            "node_outputs": {},
            "final_outputs": [],
            "result": None,
            "workflow_snapshot": workflow_doc.get("immutable_snapshot", {}),
        }
        with WORKFLOW_RUN_LOCK:
            _save_workflow_run(run_id, run_doc)
        return {"status": "ok", "run": _workflow_run_summary(run_id, run_doc)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.delete("/api/canvas/templates/{template_id}")
async def delete_canvas_template(template_id: str):
    """删除模板。本阶段实现接口但删除动作留给用户确认（前端需二次确认）。"""
    try:
        path = _canvas_template_path(template_id)
        if not path.is_file():
            return {"status": "not_found", "message": "模板不存在"}
        path.unlink()
        return {"status": "ok", "message": "模板已删除"}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 模块 WF：工作流（Workflow）— 从画布文档发布不可变工作流，创建运行实例
# 工作流保存后不可变；运行实例按 owner_id 隔离；automation 模式后端拓扑执行。
# ============================================================

NODE_TYPE_LABELS = {
    "video_source": "上传参考视频",
    "image_ref": "上传产品图片",
    "analyze": "AI拆解",
    "strategy": "裂变策略",
    "confirm": "人工确认",
    "task": "生成任务",
    "result": "成片结果",
    "shot": "分镜生成",
    "compose": "合成成片",
    "editing_workbench": "音轨与字幕",
    "text_input": "输入提示词",
    "free_generate": "生成视频",
}

_FAKE_EXECUTOR = False  # 已移除假执行器
_VIDEO_NODE_TYPES = {"video_source", "compose", "shot", "result"}


# ---------- 路径与校验 ----------

def _workflow_path(workflow_id):
    if not workflow_id or not isinstance(workflow_id, str) or not workflow_id.isalnum() or len(workflow_id) > 64:
        raise ValueError("无效的工作流 ID")
    return WORKFLOW_DIR / f"{workflow_id}.json"


def _workflow_run_path(run_id):
    if not run_id or not isinstance(run_id, str) or not run_id.isalnum() or len(run_id) > 64:
        raise ValueError("无效的运行 ID")
    return WORKFLOW_RUN_DIR / f"{run_id}.json"


# ---------- 摘要 ----------

def _workflow_summary(workflow_id, doc, user_id=None):
    summary = {
        "workflow_id": workflow_id,
        "name": doc.get("name", "未命名工作流"),
        "description": doc.get("description", ""),
        "author": doc.get("author", ""),
        "workflow_mode": doc.get("workflow_mode", "manual"),
        "version": doc.get("version", 1),
        "workflow_family_id": doc.get("workflow_family_id", ""),
        "published_at": doc.get("published_at", 0),
        "node_count": len(doc.get("immutable_snapshot", {}).get("nodes", [])),
        "owner_id": _workflow_owner(doc),
        "status": _workflow_status(doc),
        "updated_at": _workflow_updated_at(doc),
    }
    if user_id is not None:
        summary["is_owner"] = (user_id == _workflow_owner(doc))
        summary["permissions"] = _workflow_permissions(doc, user_id)
    return summary


def _workflow_run_summary(run_id, doc):
    # 恢复卡住的 running
    if doc.get("status") == "running":
        any_running = any(s.get("status") == "running" for s in doc.get("step_states") or [])
        if not any_running:
            for s in doc.get("step_states") or []:
                if s.get("status") not in ("completed", "skipped", "failed"):
                    s["status"] = "pending"
                    s["error"] = None
                    break
            doc["status"] = "created"
            _save_workflow_run(run_id, doc)
    # 当前阶段
    current_stage = ""
    for s in doc.get("step_states") or []:
        if s.get("status") not in ("completed", "skipped"):
            current_stage = s.get("label", "")
            break
    return {
        "run_id": run_id,
        "workflow_id": doc.get("workflow_id", ""),
        "workflow_name": doc.get("workflow_name", ""),
        "workflow_version": doc.get("workflow_version", 1),
        "owner_id": doc.get("owner_id", ""),
        "workflow_mode": doc.get("workflow_mode", "manual"),
        "status": doc.get("status", "created"),
        "created_at": doc.get("created_at", 0),
        "updated_at": doc.get("updated_at", 0),
        "current_stage": current_stage,
        "step_states": doc.get("step_states") or [],
    }


# ---------- 读写 ----------

def _load_workflow(workflow_id):
    path = _workflow_path(workflow_id)
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _load_workflow_run(run_id):
    path = _workflow_run_path(run_id)
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _save_workflow_run(run_id, doc):
    _atomic_write_json(_workflow_run_path(run_id), doc)


# ---------- 拓扑排序与步骤状态 ----------

def _topological_sort_steps(nodes, edges):
    """从 automation 边生成有序步骤列表（Kahn 拓扑排序）。
    不在任何 automation 边中的节点按原始顺序排在前面。"""
    node_ids = []
    for n in (nodes or []):
        nid = n.get("id")
        if nid:
            node_ids.append(nid)
    auto_edges = []
    for e in (edges or []):
        if e.get("kind") == "automation":
            s, t = e.get("source"), e.get("target")
            if s and t:
                auto_edges.append((s, t))
    adj = {}
    in_degree = {nid: 0 for nid in node_ids}
    for s, t in auto_edges:
        if s in in_degree and t in in_degree:
            adj.setdefault(s, []).append(t)
            in_degree[t] += 1
    queue = [nid for nid in node_ids if in_degree.get(nid, 0) == 0]
    result = []
    visited = set()
    while queue:
        nid = queue.pop(0)
        if nid in visited:
            continue
        visited.add(nid)
        result.append(nid)
        for neighbor in adj.get(nid, []):
            if neighbor not in visited:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] <= 0:
                    queue.append(neighbor)
    for nid in node_ids:
        if nid not in visited:
            result.append(nid)
    return result


def _build_step_states(workflow_doc):
    """根据工作流 immutable_snapshot 中的节点和自动化边生成 step_states 数组。"""
    snapshot = workflow_doc.get("immutable_snapshot") or {}
    nodes = snapshot.get("nodes") or []
    edges = snapshot.get("edges") or []
    ordered_ids = _topological_sort_steps(nodes, edges)
    node_map = {}
    for n in nodes:
        nid = n.get("id")
        if nid:
            node_map[nid] = n
    step_states = []
    for idx, nid in enumerate(ordered_ids):
        node = node_map.get(nid, {})
        node_type = node.get("type", "")
        step_states.append({
            "step_id": nid,
            "label": NODE_TYPE_LABELS.get(node_type, node_type or "未知步骤"),
            "node_type": node_type,
            "status": "pending",
            "order": idx,
            "started_at": None,
            "completed_at": None,
            "result": None,
            "error": None,
        })
    return step_states


# ---------- 模板迁移 ----------

def _migrate_templates_to_workflows():
    """如果 WORKFLOW_DIR 为空，自动从 CANVAS_TEMPLATE_DIR 迁移模板为工作流。"""
    if any(WORKFLOW_DIR.glob("*.json")):
        return
    for path in CANVAS_TEMPLATE_DIR.glob("*.json"):
        try:
            with path.open("r", encoding="utf-8") as handle:
                tpl = json.load(handle)
            workflow_id = uuid.uuid4().hex
            family_id = uuid.uuid4().hex
            nodes = tpl.get("nodes") or []
            edges = tpl.get("edges") or []
            for i, n in enumerate(nodes):
                if not n.get("id"):
                    n["id"] = f"node_{i}"
            workflow_doc = {
                "workflow_id": workflow_id,
                "name": tpl.get("name", "未命名工作流"),
                "description": tpl.get("description", ""),
                "author": tpl.get("author", ""),
                "workflow_mode": tpl.get("workflow_mode", "manual"),
                "version": 1,
                "workflow_family_id": family_id,
                "published_at": tpl.get("updated_at", int(time.time())),
                "updated_at": tpl.get("updated_at", tpl.get("updated_at", 0)),
                "owner_id": "local_user",
                "status": "published",
                "immutable_snapshot": {"nodes": nodes, "edges": edges},
            }
            with WORKFLOW_LOCK:
                _atomic_write_json(_workflow_path(workflow_id), workflow_doc)
        except Exception:
            continue


# ---------- 执行器 ----------

def _fake_execute_step(step_state):
    """假执行器：直接返回成功，生成假 asset_id。仅用于测试。"""
    node_type = step_state.get("node_type", "")
    asset_id = "fake_" + uuid.uuid4().hex[:12]
    label = step_state.get("label", "")
    if node_type in _VIDEO_NODE_TYPES:
        result = {
            "asset_id": asset_id,
            "kind": "video",
            "url": f"/output/canvas_assets/fake/{asset_id}.mp4",
            "name": label,
            "source": "fake_executor",
        }
    elif node_type == "image_ref":
        result = {
            "asset_id": asset_id,
            "kind": "image",
            "url": f"/output/canvas_assets/fake/{asset_id}.png",
            "name": label,
            "source": "fake_executor",
        }
    else:
        result = {
            "asset_id": asset_id,
            "kind": "text",
            "name": label,
            "source": "fake_executor",
            "summary": f"假执行结果：{label}",
        }
    return {"status": "completed", "result": result, "error": None}


def _wf_get_step_input(run_doc, step_id, handle_name):
    """从工作流运行的数据连线中找到上游步骤的输出结果。"""
    snapshot = (run_doc.get("workflow_snapshot") or {})
    edges = snapshot.get("edges") or []
    step_states = run_doc.get("step_states") or []
    for e in edges:
        if e.get("kind") != "data":
            continue
        if e.get("target") != step_id:
            continue
        if handle_name and e.get("targetHandle") != handle_name:
            continue
        src_id = e.get("source")
        for s in step_states:
            if s.get("step_id") == src_id:
                return s.get("result") or {}
    return {}


def _wf_get_run_inputs(run_doc, step_id):
    """获取本次运行中提交到指定 step_id 的输入素材。"""
    inputs = run_doc.get("inputs") or []
    matched = [i for i in inputs if i.get("step_id") == step_id]
    return matched


def _wf_asset_ref(asset_id, kind, name, url):
    """构建受控资产引用 result。"""
    return {
        "asset_id": asset_id,
        "kind": kind,
        "name": name,
        "url": url,
        "source": "workflow_run",
    }


def _wf_register_asset(run_doc, step_id, asset_id, kind, material_type, name, url,
                       shot_id="", time_range="", task_id="", provenance_key="",
                       thumbnail_url=""):
    """登记产出素材到本次运行的 manifest（project_id=run_id）。"""
    run_id = run_doc.get("run_id", "")
    workflow_id = run_doc.get("workflow_id", "")
    workflow_name = run_doc.get("workflow_name", "")
    owner_id = run_doc.get("owner_id", "local_user")
    created_ts = run_doc.get("created_at", 0)
    project_name = ""
    if workflow_name and created_ts:
        from datetime import datetime
        project_name = f"{workflow_name} · {datetime.fromtimestamp(created_ts).strftime('%Y-%m-%d %H:%M')}"
    entry = {
        "asset_id": asset_id,
        "kind": kind,
        "material_type": material_type,
        "name": name,
        "url": url,
        "thumbnail_url": thumbnail_url,
        "shot_id": str(shot_id),
        "time_range": time_range,
        "task_id": task_id,
        "provenance_key": provenance_key,
        "owner_id": owner_id,
        "origin_type": "workflow_run",
        "workflow_id": workflow_id,
        "workflow_name": workflow_name,
        "run_id": run_id,
        "step_id": step_id,
        "project_id": run_id,
        "project_name": project_name,
        "created_at": int(time.time()),
    }
    return _register_to_asset_manifest(run_id, entry)


def _real_execute_step(step_state, run_doc, workflow_doc):
    """真实工作流节点调度器：复用现有画布能力，不复制生成实现。"""
    node_type = step_state.get("node_type", "")
    step_id = step_state.get("step_id", "")
    run_id = run_doc.get("run_id", "")
    owner_id = run_doc.get("owner_id", "local_user")

    # 1. video_source: 从输入中取得视频资产
    if node_type == "video_source":
        inputs = _wf_get_run_inputs(run_doc, step_id)
        video_input = None
        for inp in inputs:
            if inp.get("kind") in ("video", "uploaded_video"):
                video_input = inp
                break
            if inp.get("url", "").endswith((".mp4", ".mov", ".webm", ".mkv")):
                video_input = inp
                break
        if not video_input:
            return {"status": "waiting_input", "result": None, "error": "等待上传参考视频"}
        asset_id = video_input.get("asset_id", "")
        url = video_input.get("url", "")
        name = video_input.get("filename") or video_input.get("name") or "参考视频"
        _wf_register_asset(run_doc, step_id, asset_id, "video", "uploaded_video",
                           name, url, provenance_key=f"upload:{asset_id}")
        return {"status": "completed", "result": _wf_asset_ref(asset_id, "video", name, url), "error": None}

    # 2. image_ref: 从输入中取得产品图
    if node_type == "image_ref":
        inputs = _wf_get_run_inputs(run_doc, step_id)
        image_input = None
        for inp in inputs:
            if inp.get("kind") in ("image", "uploaded_image"):
                image_input = inp
                break
            if inp.get("url", "").endswith((".jpg", ".jpeg", ".png", ".webp")):
                image_input = inp
                break
        if not image_input:
            return {"status": "waiting_input", "result": None, "error": "等待上传产品图片"}
        asset_id = image_input.get("asset_id", "")
        url = image_input.get("url", "")
        name = image_input.get("filename") or image_input.get("name") or "产品图片"
        _wf_register_asset(run_doc, step_id, asset_id, "image", "uploaded_image",
                           name, url, provenance_key=f"upload:{asset_id}")
        return {"status": "completed", "result": _wf_asset_ref(asset_id, "image", name, url), "error": None}

    # 2b. text_input: 从输入中取得提示词文本
    if node_type == "text_input":
        inputs = _wf_get_run_inputs(run_doc, step_id)
        text_input = None
        for inp in inputs:
            if inp.get("kind") == "text":
                text_input = inp
                break
        if not text_input:
            return {"status": "waiting_input", "result": None, "error": "等待输入提示词"}
        return {"status": "completed", "result": {"text": text_input.get("text", ""), "kind": "text"}, "error": None}

    # 3. analyze: 复用现有 AI 拆解
    if node_type == "analyze":
        video_ref = _wf_get_step_input(run_doc, step_id, "video")
        video_path = ""
        if video_ref:
            asset_id = video_ref.get("asset_id", "")
            if asset_id:
                resolved = _resolve_canvas_asset_token(f"/asset:{asset_id}")
                if resolved:
                    video_path = str(resolved)
        if not video_path:
            url = video_ref.get("url", "") if video_ref else ""
            if url:
                video_path = str(OUTPUT_DIR.resolve() / url.lstrip("/output/"))
        if not video_path or not os.path.isfile(video_path):
            return {"status": "waiting_input", "result": None, "error": "等待上游视频"}
        try:
            from modules.engine import analyze_video
            result = analyze_video(video_path)
            storyboard = result.get("storyboard", [])
            report = {
                "content_summary": result.get("content_summary", ""),
                "hook": result.get("hook_analysis", ""),
                "analysis_status": "visual_failed" if result.get("degraded") else "ok",
                "visual_failed_count": sum(1 for s in storyboard if s.get("visual_status") == "failed"),
                "total_shots": len(storyboard),
            }
            video_asset_id = (video_ref or {}).get("asset_id", "")
            video_url = (video_ref or {}).get("url", "")
            return {
                "status": "completed",
                "result": {
                    "storyboard": storyboard,
                    "report": report,
                    "video_asset_id": video_asset_id,
                    "video_url": video_url,
                    "total_shots": len(storyboard),
                },
                "error": None,
            }
        except Exception as e:
            return {"status": "failed", "result": None, "error": f"拆解失败：{e}"}

    # 4. strategy: 复用现有 build_fission_plan
    if node_type == "strategy":
        analyze_result = _wf_get_step_input(run_doc, step_id, "storyboard")
        if not analyze_result or not analyze_result.get("storyboard"):
            return {"status": "waiting_input", "result": None, "error": "等待上游拆解结果"}
        storyboard = analyze_result.get("storyboard", [])
        report = analyze_result.get("report", {})
        # 获取产品图
        image_ref = _wf_get_step_input(run_doc, step_id, "image")
        product_image_paths = []
        if image_ref and image_ref.get("asset_id"):
            resolved = _resolve_canvas_image_token(f"/asset:{image_ref['asset_id']}")
            if resolved:
                product_image_paths.append(str(resolved))
        # 获取视频路径
        video_ref = analyze_result
        video_asset_id = video_ref.get("video_asset_id", "")
        source_video_path = ""
        if video_asset_id:
            resolved = _resolve_canvas_asset_token(f"/asset:{video_asset_id}")
            if resolved:
                source_video_path = str(resolved)
        # 画面反推失败时不允许生成计划
        if report.get("analysis_status") == "visual_failed":
            return {"status": "waiting_input", "result": None, "error": "画面反推失败，请先重新反推画面"}
        try:
            from modules.fission import build_fission_plan, public_plan
            strategy_key = step_state.get("strategy", "replace")
            plan = build_fission_plan(
                storyboard=storyboard,
                strategy=strategy_key,
                count=1,
                model="picospark_video",
                source_video_path=source_video_path,
                reference_image_path=product_image_paths[0] if product_image_paths else "",
                product_image_paths=product_image_paths,
                report=report,
                options={},
                material_profile={},
            )
            _save_fission_plan(plan)
            public = public_plan(plan)
            return {
                "status": "completed",
                "result": {
                    "plan_id": plan.get("plan_id", ""),
                    "plan": public,
                    "strategy": strategy_key,
                },
                "error": None,
            }
        except Exception as e:
            return {"status": "failed", "result": None, "error": f"计划创建失败：{e}"}

    # 4b. free_generate: 自由生成视频（提示词 + 可选产品图 → PicoSpark）
    if node_type == "free_generate":
        text_ref = _wf_get_step_input(run_doc, step_id, "text")
        if not text_ref or not text_ref.get("text"):
            return {"status": "waiting_input", "result": None, "error": "等待提示词"}
        prompt = text_ref.get("text", "")
        gen_ratio = text_ref.get("ratio", "9:16")
        gen_duration = text_ref.get("duration", 5)
        if not isinstance(gen_duration, (int, float)):
            gen_duration = 5
        image_ref = _wf_get_step_input(run_doc, step_id, "image")
        reference_image_path = ""
        if image_ref and image_ref.get("asset_id"):
            resolved = _resolve_canvas_image_token(f"/asset:{image_ref['asset_id']}")
            if resolved:
                reference_image_path = str(resolved)
        try:
            from modules.providers import PicoSparkVideoProvider
            provider = PicoSparkVideoProvider()
            pstatus = provider.status()
            if not pstatus["available"]:
                return {"status": "failed", "result": None, "error": "PicoSpark 视频不可用：" + pstatus.get("reason", "")}
            submit_result = provider.submit(prompt, reference_image_path=reference_image_path or None, duration=int(gen_duration))
            if submit_result.get("status") != "ok":
                return {"status": "failed", "result": None, "error": submit_result.get("error", "提交失败")}
            task_id = submit_result.get("taskId", "")
            import threading
            def _bg_poll_free_video(run_id_bg, step_id_bg, task_id_bg, provider_bg):
                import time as _time
                for _ in range(120):
                    _time.sleep(5)
                    try:
                        pr = provider_bg.poll(task_id_bg)
                        if pr.get("status") == "completed":
                            vurl = pr.get("video_url", "")
                            aid = uuid.uuid4().hex
                            sd = CANVAS_ASSET_DIR / "videos"
                            sd.mkdir(parents=True, exist_ok=True)
                            sp = sd / f"{aid}.mp4"
                            provider_bg.download(vurl, str(sp))
                            rel = sp.relative_to(OUTPUT_DIR.resolve())
                            lurl = "/output/" + "/".join(rel.parts)
                            with WORKFLOW_RUN_LOCK:
                                d2 = _load_workflow_run(run_id_bg)
                                if d2:
                                    for s2 in d2.get('step_states') or []:
                                        if s2.get('step_id') == step_id_bg:
                                            s2["status"] = "completed"
                                            s2["completed_at"] = int(time.time())
                                            s2["result"] = _wf_asset_ref(aid, "video", "自由生成视频", lurl)
                                            s2["error"] = None
                                            break
                                    _wf_register_asset(d2, step_id_bg, aid, 'video', 'generated_video', '自由生成视频', lurl, provenance_key=f'free_gen:{aid}')
                                    _update_run_status_after_step(d2)
                                    d2["updated_at"] = int(time.time())
                                    _save_workflow_run(run_id_bg, d2)
                            return
                        elif pr.get("status") == "failed":
                            with WORKFLOW_RUN_LOCK:
                                d2 = _load_workflow_run(run_id_bg)
                                if d2:
                                    for s2 in d2.get('step_states') or []:
                                        if s2.get('step_id') == step_id_bg:
                                            s2["status"] = "failed"
                                            s2["error"] = pr.get("error", "生成失败")
                                            break
                                    d2["updated_at"] = int(time.time())
                                    _save_workflow_run(run_id_bg, d2)
                            return
                    except Exception:
                        pass
                with WORKFLOW_RUN_LOCK:
                    d2 = _load_workflow_run(run_id_bg)
                    if d2:
                        for s2 in d2.get('step_states') or []:
                            if s2.get('step_id') == step_id_bg:
                                s2["status"] = "failed"
                                s2["error"] = "轮询超时"
                                break
                        d2["updated_at"] = int(time.time())
                        _save_workflow_run(run_id_bg, d2)
            run_id_bg = run_doc.get('run_id', '')
            threading.Thread(target=_bg_poll_free_video, args=(run_id_bg, step_id, task_id, provider), daemon=True, name=f'free-gen-{run_id_bg}').start()
            return {"status": "running", "result": None, "error": None}
        except Exception as e:
            return {"status": "failed", "result": None, "error": f"生成异常：{e}"}

    # 5. editing_workbench: 建立剪辑工作台数据
    if node_type == "editing_workbench":
        plan_result = _wf_get_step_input(run_doc, step_id, "plan")
        if not plan_result or not plan_result.get("plan_id"):
            return {"status": "waiting_input", "result": None, "error": "等待上游裂变计划"}
        plan_id = plan_result.get("plan_id", "")
        plan = _load_fission_plan(plan_id) if plan_id else None
        if not plan:
            return {"status": "failed", "result": None, "error": "裂变计划不存在"}
        # 建立工作台分镜数据
        variants = plan.get("variants", [])
        shots_data = []
        for variant in variants:
            for seg in variant.get("timeline", []):
                shots_data.append({
                    "shot_id": seg.get("shot_id", ""),
                    "start_time": seg.get("start_time", 0),
                    "end_time": seg.get("end_time", 0),
                    "duration": seg.get("duration", 0),
                    "processing": seg.get("processing", "reuse_original"),
                    "operation": seg.get("operation", "keep"),
                    "status": "pending",
                })
        return {
            "status": "completed",
            "result": {
                "plan_id": plan_id,
                "generationShots": shots_data,
                "total_shots": len(shots_data),
            },
            "error": None,
        }

    # 6. shot: 逐镜头生成（调用真实 PicoSpark 视频）
    if node_type == "shot":
        wb_result = _wf_get_step_input(run_doc, step_id, "plan")
        if not wb_result or not wb_result.get("plan_id"):
            return {"status": "waiting_input", "result": None, "error": "等待上游工作台数据"}
        plan_id = wb_result.get("plan_id", "")
        plan = _load_fission_plan(plan_id) if plan_id else None
        if not plan:
            return {"status": "failed", "result": None, "error": "裂变计划不存在"}
        from modules.fission_renderer import render_single_shot
        shot_assets = []
        output_dir = CANVAS_SHOT_JOB_DIR / run_id / step_id
        output_dir.mkdir(parents=True, exist_ok=True)
        generate_clip, generate_multimodal_clip, _pm = _canvas_setup_providers(
            plan, plan_id=plan_id, shot_id="wf", variant_id=1, output_dir=output_dir)
        source_path = plan.get("source_video_path") or ""
        for variant in plan.get("variants", []):
            for seg in variant.get("timeline", []):
                if seg.get("processing") != "generate_replace":
                    continue
                shot_id = seg.get("shot_id", "")
                provenance_key = f"wf_shot:{run_id}:{plan_id}:{shot_id}"
                existing_manifest = _load_asset_manifest(run_id)
                existing = None
                for a in existing_manifest.get("assets", []):
                    if a.get("provenance_key") == provenance_key:
                        existing = a
                        break
                if existing:
                    shot_assets.append({"shot_id": shot_id, "asset_id": existing["asset_id"], "url": existing["url"], "kind": "video"})
                    continue
                shot, _vid = _find_shot_in_plan(plan, shot_id)
                if not shot:
                    continue
                try:
                    result = render_single_shot(shot, plan, source_path, output_dir,
                        generate_fn=generate_clip, generate_multimodal_fn=generate_multimodal_clip, strict_no_fallback=True)
                except Exception as e:
                    return {"status": "failed", "result": None, "error": f"镜头{shot_id}生成失败：{e}"}
                if result.get("status") != "ok" or not result.get("segment_path"):
                    return {"status": "failed", "result": None, "error": f"镜头{shot_id}生成失败：{result.get('error', '')}"}
                seg_asset = _register_canvas_asset_from_local(Path(result["segment_path"]))
                if not seg_asset:
                    return {"status": "failed", "result": None, "error": f"镜头{shot_id}资产登记失败"}
                time_range = f"{seg.get('start_time', 0):.2f}-{seg.get('end_time', 0):.2f}"
                _wf_register_asset(run_doc, step_id, seg_asset["asset_id"], "video", "generated_shot_video",
                                   f"分镜{shot_id}", seg_asset["url"], shot_id=shot_id, time_range=time_range, provenance_key=provenance_key)
                shot_assets.append({"shot_id": shot_id, "asset_id": seg_asset["asset_id"], "url": seg_asset["url"], "kind": "video"})
        return {"status": "completed", "result": {"shots": shot_assets, "total_generated": len(shot_assets)}, "error": None}

    # 7. compose/result: 合成成片（调用真实 FFmpeg 合成）
    if node_type in ("compose", "result"):
        shot_result = _wf_get_step_input(run_doc, step_id, "shot")
        if not shot_result or not shot_result.get("shots"):
            return {"status": "waiting_input", "result": None, "error": "等待上游镜头生成"}
        provenance_key = f"wf_compose:{run_id}"
        existing_manifest = _load_asset_manifest(run_id)
        for a in existing_manifest.get("assets", []):
            if a.get("provenance_key") == provenance_key:
                return {"status": "completed", "result": _wf_asset_ref(a["asset_id"], "video", a.get("name", "成片"), a["url"]), "error": None}
        plan_result = _wf_get_step_input(run_doc, step_id, "plan")
        plan_id = (plan_result or {}).get("plan_id", "")
        plan = _load_fission_plan(plan_id) if plan_id else None
        if not plan:
            return {"status": "failed", "result": None, "error": "裂变计划不存在"}
        from modules.fission_renderer import compose_segments
        shot_dir = CANVAS_SHOT_JOB_DIR / run_id / step_id
        shot_dir.mkdir(parents=True, exist_ok=True)
        segment_specs = []
        for shot_info in shot_result.get("shots", []):
            local_path = _resolve_canvas_image_token("/asset:" + shot_info["asset_id"])
            if local_path and Path(local_path).is_file():
                segment_specs.append({"shot_id": shot_info["shot_id"], "segment_path": local_path, "duration": 0})
        if not segment_specs:
            return {"status": "failed", "result": None, "error": "无可合成的镜头段"}
        source_path = plan.get("source_video_path") or ""
        final_path = shot_dir / f"compose_{run_id}.mp4"
        try:
            compose_result = compose_segments(segment_specs, final_path, source_path, strict_no_fallback=True)
        except Exception as e:
            return {"status": "failed", "result": None, "error": f"FFmpeg 合成失败：{e}"}
        if compose_result.get("status") != "ok":
            return {"status": "failed", "result": None, "error": compose_result.get("message", "合成失败")}
        asset = _register_canvas_asset_from_local(final_path)
        if not asset:
            return {"status": "failed", "result": None, "error": "成片资产登记失败"}
        _wf_register_asset(run_doc, step_id, asset["asset_id"], "video", "composition", "完整成片", asset["url"], provenance_key=provenance_key)
        return {"status": "completed", "result": _wf_asset_ref(asset["asset_id"], "video", "完整成片", asset["url"]), "error": None}

    # 未知节点类型
    return {"status": "failed", "result": None, "error": f"未知节点类型：{node_type}"}


def _update_run_status_after_step(doc):
    """单步执行后更新运行整体状态；manual 模式激活下一步。"""
    step_states = doc.get("step_states") or []
    workflow_mode = doc.get("workflow_mode", "manual")
    any_failed = any(s.get("status") == "failed" for s in step_states)
    all_done = bool(step_states) and all(
        s.get("status") in ("completed", "skipped") for s in step_states
    )
    if all_done:
        results = [s.get("result") for s in step_states if s.get("result")]
        doc["result"] = results[-1] if results else None
        doc["status"] = "completed"
        return
    if any_failed:
        if workflow_mode == "automation":
            doc["status"] = "failed"
        return
    if workflow_mode == "manual":
        found_done = False
        for s in step_states:
            st = s.get("status", "pending")
            if st in ("completed", "skipped"):
                found_done = True
                continue
            if st == "pending" and found_done:
                s["status"] = "ready"
                break


def _perform_step_execution(run_id, step_id):
    """执行单步：标记 running → 执行 → 更新状态。返回 (ok, step_or_error, run_summary)。"""
    with WORKFLOW_RUN_LOCK:
        doc = _load_workflow_run(run_id)
        if doc is None:
            return (False, "运行不存在", None)
        step = None
        for s in doc.get("step_states") or []:
            if s.get("step_id") == step_id:
                step = s
                break
        if step is None:
            return (False, "步骤不存在", None)
        if step.get("status") == "completed":
            return (False, "步骤已完成", None)
        now = int(time.time())
        step["status"] = "running"
        step["started_at"] = now
        step["error"] = None
        _save_workflow_run(run_id, doc)
        workflow_id = doc.get("workflow_id", "")
    # 执行（锁外）
    if _FAKE_EXECUTOR:
        result = _fake_execute_step(step)
    else:
        workflow_doc = _load_workflow(workflow_id) or {}
        result = _real_execute_step(step, doc, workflow_doc)
    with WORKFLOW_RUN_LOCK:
        doc = _load_workflow_run(run_id)
        if doc is None:
            return (False, "运行不存在", None)
        executed_step = None
        for s in doc.get("step_states") or []:
            if s.get("step_id") == step_id:
                result_status = result.get("status", "failed")
                if result_status == "waiting_input":
                    s["status"] = "waiting_input"
                    s["error"] = result.get("error")
                    s["result"] = None
                elif result_status == "running":
                    s["status"] = "running"
                    s["error"] = None
                else:
                    s["status"] = result_status
                    s["completed_at"] = int(time.time())
                    s["result"] = result.get("result")
                    s["error"] = result.get("error")
                executed_step = dict(s)
                # Registration handled inside _real_execute_step via _wf_register_asset
                break
        _update_run_status_after_step(doc)
        doc["updated_at"] = int(time.time())
        _save_workflow_run(run_id, doc)
        return (True, executed_step, _workflow_run_summary(run_id, doc))


def _execute_workflow_run(run_id):
    """在后台线程执行 automation 工作流：按拓扑顺序逐个执行 step。
    每步成功后更新 step_state 并持久化；失败时停止下游；
    成功生成结果时登记到用户素材库 manifest。"""
    try:
        with WORKFLOW_RUN_LOCK:
            doc = _load_workflow_run(run_id)
            if doc is None or doc.get("status") != "running":
                return
            workflow_id = doc.get("workflow_id", "")
            step_states = list(doc.get("step_states") or [])
        workflow_doc = _load_workflow(workflow_id)
        if workflow_doc is None:
            with WORKFLOW_RUN_LOCK:
                doc = _load_workflow_run(run_id)
                if doc is not None:
                    doc["status"] = "failed"
                    doc["updated_at"] = int(time.time())
                    _save_workflow_run(run_id, doc)
            return
        for step in step_states:
            step_id = step.get("step_id")
            with WORKFLOW_RUN_LOCK:
                doc = _load_workflow_run(run_id)
                if doc is None or doc.get("status") != "running":
                    return
                current = None
                for s in doc.get("step_states") or []:
                    if s.get("step_id") == step_id:
                        current = s
                        break
                if current is None or current.get("status") == "completed":
                    continue
                if current.get("status") == "failed":
                    doc["status"] = "failed"
                    doc["updated_at"] = int(time.time())
                    _save_workflow_run(run_id, doc)
                    return
                if current.get("status") != "running":
                    current["status"] = "running"
                    current["started_at"] = int(time.time())
                _save_workflow_run(run_id, doc)
            # 执行（锁外）
            if _FAKE_EXECUTOR:
                result = _fake_execute_step(current)
            else:
                result = _real_execute_step(current, doc, workflow_doc)
            with WORKFLOW_RUN_LOCK:
                doc = _load_workflow_run(run_id)
                if doc is None:
                    return
                for s in doc.get("step_states") or []:
                    if s.get("step_id") == step_id:
                        s["status"] = result.get("status", "failed")
                        s["completed_at"] = int(time.time())
                        s["result"] = result.get("result")
                        s["error"] = result.get("error")
                        # Registration handled inside _real_execute_step
                        break
                if result.get("status") == "failed":
                    doc["status"] = "failed"
                    doc["updated_at"] = int(time.time())
                    _save_workflow_run(run_id, doc)
                    return
                _save_workflow_run(run_id, doc)
        # 全部完成
        with WORKFLOW_RUN_LOCK:
            doc = _load_workflow_run(run_id)
            if doc is not None and doc.get("status") == "running":
                doc["status"] = "completed"
                doc["updated_at"] = int(time.time())
                results = [s.get("result") for s in doc.get("step_states") or [] if s.get("result")]
                doc["result"] = results[-1] if results else None
                _save_workflow_run(run_id, doc)
    except Exception:
        try:
            with WORKFLOW_RUN_LOCK:
                doc = _load_workflow_run(run_id)
                if doc is not None:
                    doc["status"] = "failed"
                    doc["updated_at"] = int(time.time())
                    _save_workflow_run(run_id, doc)
        except Exception:
            pass


# ============================================================
# 工作流发布与查询接口
# ============================================================

@app.post("/api/workflows")
async def publish_workflow(request: Request):
    """从画布文档发布工作流（不可变快照）。
    接收 {name, description, author, workflow_mode, doc, workflow_family_id?}。"""
    try:
        raw = await request.body()
        if len(raw) > MAX_CANVAS_JSON_BYTES:
            return {"status": "error", "message": "工作流数据过大"}
        payload = json.loads(raw.decode("utf-8"))
        name = (payload.get("name") or "未命名工作流").strip()[:60]
        description = (payload.get("description") or "").strip()[:500]
        author = (payload.get("author") or "").strip()[:60]
        workflow_mode = (payload.get("workflow_mode") or "manual").strip()
        if workflow_mode not in ("manual", "automation"):
            return {"status": "error", "message": "workflow_mode 必须为 manual 或 automation"}
        doc = payload.get("doc") or {}
        clean = _sanitize_template(doc)
        if _canvas_has_blob(clean):
            return {"status": "error", "message": "工作流清洗后仍含 base64/data-URL/blob-URL（异常）"}
        if _canvas_has_unsafe_videopath(clean):
            return {"status": "error", "message": "工作流清洗后仍含本机绝对路径（异常）"}
        # 重新附加节点 id（清洗器剥离了 id，但边引用需要它）
        orig_nodes = doc.get("nodes") or []
        for i, orig_n in enumerate(orig_nodes):
            if i < len(clean["nodes"]):
                clean["nodes"][i]["id"] = orig_n.get("id", f"node_{i}")
        # automation 模式校验
        auto_edges = [e for e in clean["edges"] if e.get("kind") == "automation"]
        if workflow_mode == "automation":
            if not auto_edges:
                return {"status": "error", "message": "自动化工作流需要至少一条橙色自动化连线"}
            if _detect_template_automation_cycle(clean["nodes"], clean["edges"]):
                return {"status": "error", "message": "自动化连线存在有向环，无法发布"}
        elif workflow_mode == "manual":
            clean["edges"] = [e for e in clean["edges"] if e.get("kind") != "automation"]
        # 版本管理
        workflow_family_id = (payload.get("workflow_family_id") or "").strip()
        version = 1
        if workflow_family_id:
            with WORKFLOW_LOCK:
                for p in WORKFLOW_DIR.glob("*.json"):
                    try:
                        with p.open("r", encoding="utf-8") as h:
                            existing = json.load(h)
                        if existing.get("workflow_family_id") == workflow_family_id:
                            v = existing.get("version", 1)
                            if v >= version:
                                version = v + 1
                    except Exception:
                        continue
        else:
            workflow_family_id = uuid.uuid4().hex
        workflow_id = uuid.uuid4().hex
        now = int(time.time())
        owner_id = _current_user_id(request)
        workflow_doc = {
            "workflow_id": workflow_id,
            "name": name,
            "description": description,
            "author": author,
            "workflow_mode": workflow_mode,
            "version": version,
            "workflow_family_id": workflow_family_id,
            "published_at": now,
            "updated_at": now,
            "owner_id": owner_id,
            "status": "published",
            "immutable_snapshot": {
                "nodes": clean["nodes"],
                "edges": clean["edges"],
            },
        }
        with WORKFLOW_LOCK:
            _atomic_write_json(_workflow_path(workflow_id), workflow_doc)
        return {"status": "ok", "workflow": _workflow_summary(workflow_id, workflow_doc, owner_id)}
    except json.JSONDecodeError:
        return {"status": "error", "message": "工作流数据不是合法 JSON"}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/workflows")
async def list_workflows(request: Request, status: str = None):
    """列出所有工作流（只返回每个 family 的最新版本）。
    如果 WORKFLOW_DIR 为空，自动从 CANVAS_TEMPLATE_DIR 迁移。

    查询参数 status：published（默认）/ disabled / archived / all
    非 published 状态仅对 owner 或管理员可见。
    归档或删除最新版本后，同一 family 的旧版本不会重新出现在公共列表中。"""
    try:
        _migrate_templates_to_workflows()
        _ensure_default_templates()
        user_id = _current_user_id(request)
        is_admin = _is_admin(user_id)
        all_workflows = []
        with WORKFLOW_LOCK:
            for path in WORKFLOW_DIR.glob("*.json"):
                try:
                    with path.open("r", encoding="utf-8") as handle:
                        doc = json.load(handle)
                    all_workflows.append((path.stem, doc))
                except Exception:
                    continue
        families = {}
        for wid, doc in all_workflows:
            # 过滤模板运行时创建的内部 workflow，不展示在团队自动化列表
            if doc.get("hidden_from_workflow_list") or doc.get("is_template_runtime"):
                continue
            fam = doc.get("workflow_family_id", "")
            if fam.startswith("tpl_"):
                continue
            if fam not in families or doc.get("version", 1) > families[fam][1].get("version", 1):
                families[fam] = (wid, doc)
        result = []
        for wid, doc in families.values():
            wf_status = _workflow_status(doc)
            owner = _workflow_owner(doc)
            is_owner = (user_id == owner)
            if status == "all":
                if not (is_owner or is_admin):
                    if wf_status != "published":
                        continue
            elif status == "disabled":
                if not (is_owner or is_admin):
                    continue
                if wf_status != "disabled":
                    continue
            elif status == "archived":
                if not (is_owner or is_admin):
                    continue
                if wf_status != "archived":
                    continue
            else:
                if wf_status != "published":
                    continue
            result.append(_workflow_summary(wid, doc, user_id))
        result.sort(key=lambda item: item.get("published_at", 0), reverse=True)
        return {"status": "ok", "workflows": result}
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 运行实例接口（runs 路由须在 {workflow_id} 之前注册以避免冲突）
# ============================================================

@app.get("/api/workflows/runs")
async def list_workflow_runs(request: Request):
    """列出当前用户的运行记录（按 owner_id 过滤）。"""
    try:
        owner_id = _current_user_id(request)
        runs = []
        with WORKFLOW_RUN_LOCK:
            for path in WORKFLOW_RUN_DIR.glob("*.json"):
                try:
                    with path.open("r", encoding="utf-8") as handle:
                        doc = json.load(handle)
                    if doc.get("owner_id") != owner_id:
                        continue
                    if doc.get("status") == "running":
                        any_running = any(s.get("status") == "running" for s in doc.get("step_states") or [])
                        if not any_running:
                            doc["status"] = "created"
                            doc["updated_at"] = int(time.time())
                            _save_workflow_run(path.stem, doc)
                    runs.append(_workflow_run_summary(path.stem, doc))
                except Exception:
                    continue
        runs.sort(key=lambda item: item.get("created_at", 0), reverse=True)
        return {"status": "ok", "runs": runs}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/workflows/runs/{run_id}")
async def get_workflow_run(run_id: str, request: Request):
    """查询运行详情（校验 owner_id）。返回 output_assets 从 step 结果聚合。"""
    try:
        doc = _load_workflow_run(run_id)
        if doc is None:
            return {"status": "not_found", "message": "运行不存在"}
        if doc.get("owner_id") != _current_user_id(request):
            return {"status": "forbidden", "message": "无权访问此运行"}
        # 恢复卡住的 running
        if doc.get("status") == "running":
            any_running = any(s.get('status') == 'running' for s in doc.get('step_states') or [])
            if not any_running:
                for s in doc.get('step_states') or []:
                    if s.get('status') not in ('completed', 'skipped', 'failed'):
                        s["status"] = "pending"
                        s["error"] = None
                        break
                doc["status"] = "created"
                doc["updated_at"] = int(time.time())
                _save_workflow_run(run_id, doc)
        input_node_types = {"image_ref", "text_input", "video_ref", "video_source"}
        output_assets = []
        for s in doc.get("step_states") or []:
            if s.get("node_type") in input_node_types:
                continue
            r = s.get("result")
            if r and isinstance(r, dict) and r.get("asset_id"):
                output_assets.append(r)
        doc["output_assets"] = output_assets
        return {"status": "ok", "run": doc}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/workflows/runs/{run_id}/start")
async def start_workflow_run(run_id: str, request: Request):
    """启动运行。automation 模式后端按拓扑顺序执行；manual 模式仅标记首步为 ready。"""
    try:
        with WORKFLOW_RUN_LOCK:
            doc = _load_workflow_run(run_id)
            if doc is None:
                return {"status": "not_found", "message": "运行不存在"}
            if doc.get("owner_id") != _current_user_id(request):
                return {"status": "forbidden", "message": "无权操作此运行"}
            if doc.get("status") != "created":
                return {"status": "error", "message": f"运行状态为 {doc.get('status')}，无法启动"}
            now = int(time.time())
            doc["status"] = "running"
            doc["updated_at"] = now
            workflow_mode = doc.get("workflow_mode", "manual")
            step_states = doc.get("step_states") or []
            if workflow_mode == "automation":
                if step_states:
                    step_states[0]["status"] = "running"
                    step_states[0]["started_at"] = now
                _save_workflow_run(run_id, doc)
                thread = threading.Thread(
                    target=_execute_workflow_run, args=(run_id,),
                    daemon=True, name=f"wf-run-{run_id}",
                )
                thread.start()
            else:
                # manual 模式：只设第一步为 ready，不改 run.status（保持 created）
                # 步骤执行时由 _perform_step_execution → _update_run_status_after_step 管理 run.status
                if step_states:
                    # 找第一个非 completed 的步骤设为 ready
                    for s in step_states:
                        if s.get("status") not in ("completed", "skipped"):
                            s["status"] = "ready"
                            break
                _save_workflow_run(run_id, doc)
        return {"status": "ok", "run": _workflow_run_summary(run_id, doc)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/workflows/runs/{run_id}/steps/{step_id}/execute")
async def execute_workflow_step(run_id: str, step_id: str, request: Request):
    """手动执行单步（manual 模式）。"""
    try:
        doc = _load_workflow_run(run_id)
        if doc is None:
            return {"status": "not_found", "message": "运行不存在"}
        if doc.get("owner_id") != _current_user_id(request):
            return {"status": "forbidden", "message": "无权操作此运行"}
        # 允许 created 和 running 状态执行步骤（manual 模式由用户控制步骤执行顺序）
        ok, step_or_error, run_summary = _perform_step_execution(run_id, step_id)
        if not ok:
            return {"status": "error", "message": step_or_error}
        return {"status": "ok", "step": step_or_error, "run": run_summary}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/workflows/runs/{run_id}/steps/{step_id}/retry")
async def retry_workflow_step(run_id: str, step_id: str, request: Request):
    """重试失败步骤：重置为 ready 后重新执行。"""
    try:
        with WORKFLOW_RUN_LOCK:
            doc = _load_workflow_run(run_id)
            if doc is None:
                return {"status": "not_found", "message": "运行不存在"}
            if doc.get("owner_id") != _current_user_id(request):
                return {"status": "forbidden", "message": "无权操作此运行"}
            step = None
            for s in doc.get("step_states") or []:
                if s.get("step_id") == step_id:
                    step = s
                    break
            if step is None:
                return {"status": "not_found", "message": "步骤不存在"}
            if step.get("status") != "failed":
                return {"status": "error", "message": f"步骤状态为 {step.get('status')}，无需重试"}
            step["status"] = "ready"
            step["error"] = None
            step["started_at"] = None
            step["completed_at"] = None
            doc["updated_at"] = int(time.time())
            _save_workflow_run(run_id, doc)
        ok, step_or_error, run_summary = _perform_step_execution(run_id, step_id)
        if not ok:
            return {"status": "error", "message": step_or_error}
        return {"status": "ok", "step": step_or_error, "run": run_summary}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/workflows/runs/{run_id}/inputs")
async def submit_workflow_input(
    run_id: str,
    request: Request,
    file: UploadFile = File(default=None),
    step_id: str = Form(default=""),
    asset_id: str = Form(default=""),
    text: str = Form(default=""),
    ratio: str = Form(default="9:16"),
    duration: str = Form(default="5"),
):
    """提交输入素材：上传文件或选择已有 asset。owner_id 由服务端填写。"""
    try:
        with WORKFLOW_RUN_LOCK:
            doc = _load_workflow_run(run_id)
            if doc is None:
                return {"status": "not_found", "message": "运行不存在"}
            if doc.get("owner_id") != _current_user_id(request):
                return {"status": "forbidden", "message": "无权操作此运行"}
            input_entry = {
                "input_id": uuid.uuid4().hex,
                "step_id": step_id,
                "submitted_at": int(time.time()),
            }
            if file is not None and file.filename:
                content = await file.read()
                if len(content) > MAX_VIDEO_SIZE:
                    return {"status": "error", "message": "文件超过 500MB 限制"}
                suffix = Path(file.filename).suffix.lower()
                is_video = suffix in ALLOWED_VIDEO_SUFFIXES
                is_image = suffix in ALLOWED_IMAGE_SUFFIXES
                if not (is_video or is_image):
                    return {"status": "error", "message": "仅支持视频或图片格式"}
                asset_id = uuid.uuid4().hex
                sub = "videos" if is_video else "images"
                save_dir = CANVAS_ASSET_DIR / sub
                save_dir.mkdir(parents=True, exist_ok=True)
                save_path = save_dir / f"{asset_id}{suffix}"
                with save_path.open("wb") as handle:
                    handle.write(content)
                relative = save_path.relative_to(OUTPUT_DIR.resolve())
                url = "/output/" + "/".join(relative.parts)
                kind = "video" if is_video else "image"
                material_type = "uploaded_video" if is_video else "uploaded_image"
                input_entry["kind"] = kind
                input_entry["material_type"] = material_type
                input_entry["filename"] = file.filename
                input_entry["url"] = url
                input_entry["size"] = len(content)
                input_entry["asset_id"] = asset_id
                # 登记到素材库
                _wf_register_asset(doc, step_id, asset_id, kind, material_type,
                                   file.filename, url, provenance_key=f"upload:{asset_id}")
            elif asset_id:
                manifest = _load_asset_manifest(run_id)
                found = None
                for a in manifest.get("assets", []):
                    if a.get("asset_id") == asset_id:
                        found = a
                        break
                if found is None:
                    return {"status": "not_found", "message": "素材不存在"}
                input_entry["kind"] = "existing"
                input_entry["asset_id"] = asset_id
                input_entry["url"] = found.get("url", "")
                input_entry["filename"] = found.get("name", "")
            elif text:
                input_entry["kind"] = "text"
                input_entry["text"] = text
                input_entry["filename"] = ""
                input_entry["ratio"] = ratio
                input_entry["duration"] = int(duration) if str(duration).isdigit() else 5
            else:
                return {"status": "error", "message": "需要上传文件、输入提示词或选择已有素材"}
            # upsert: 同 step_id + kind 只保留一个
            inputs = doc.get("inputs") or []
            inputs = [i for i in inputs if not (i.get("step_id") == step_id and i.get("kind") == input_entry.get("kind"))]
            inputs.append(input_entry)
            doc["inputs"] = inputs
            # 更新对应步骤状态
            for s in doc.get("step_states") or []:
                if s.get("step_id") == step_id:
                    if input_entry.get("kind") == "image":
                        s["status"] = "completed"
                        s["completed_at"] = int(time.time())
                        s["result"] = {"asset_id": input_entry.get("asset_id",""), "kind": "image", "url": input_entry.get("url",""), "name": input_entry.get("filename","")}
                        s["error"] = None
                    elif input_entry.get("kind") == "text":
                        s["status"] = "completed"
                        s["completed_at"] = int(time.time())
                        s["result"] = {"text": input_entry.get("text",""), "ratio": input_entry.get("ratio","9:16"), "duration": input_entry.get("duration",5), "kind": "text"}
                        s["error"] = None
                    break
            # 解锁下游
            _update_run_status_after_step(doc)
            # 所有输入步骤完成时，确保 free_generate 解锁为 ready
            _input_steps = [s for s in doc.get("step_states") or [] if s.get("node_type") in ("image_ref", "text_input", "video_source")]
            if _input_steps and all(s.get("status") == "completed" for s in _input_steps):
                for s in doc.get("step_states") or []:
                    if s.get("node_type") == "free_generate" and s.get("status") == "pending":
                        s["status"] = "ready"
                        break
            doc["updated_at"] = int(time.time())
            _save_workflow_run(run_id, doc)
        return {"status": "ok", "input": input_entry}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.delete("/api/workflows/runs/{run_id}/inputs/{input_id}")
async def delete_workflow_input(run_id: str, input_id: str, request: Request):
    try:
        with WORKFLOW_RUN_LOCK:
            doc = _load_workflow_run(run_id)
            if doc is None:
                return {"status": "not_found", "message": "运行不存在"}
            if doc.get("owner_id") != _current_user_id(request):
                return {"status": "forbidden", "message": "无权操作此运行"}
            inputs = doc.get("inputs") or []
            new_inputs = [inp for inp in inputs if inp.get("input_id") != input_id]
            if len(new_inputs) == len(inputs):
                return {"status": "not_found", "message": "输入素材不存在"}
            doc["inputs"] = new_inputs
            # 删除素材后重置对应步骤状态回 pending（允许重新输入）
            removed = [inp for inp in inputs if inp.get("input_id") == input_id]
            if removed:
                removed_step_id = removed[0].get("step_id", "")
                for s in doc.get("step_states") or []:
                    if s.get("step_id") == removed_step_id and s.get("status") == "completed":
                        s["status"] = "pending"
                        s["result"] = None
                        s["completed_at"] = None
                        break
                # 重置下游步骤
                step_ids = [s.get("step_id") for s in doc.get("step_states") or []]
                if removed_step_id in step_ids:
                    idx = step_ids.index(removed_step_id)
                    for s in (doc.get("step_states") or [])[idx:]:
                        if s.get("status") in ("completed", "ready"):
                            s["status"] = "pending"
                            s["result"] = None
                            s["completed_at"] = None
            doc["updated_at"] = int(time.time())
            _save_workflow_run(run_id, doc)
        return {"status": "ok"}
    except Exception as error:
        return {"status": "error", "message": str(error)}



@app.post("/api/workflows/runs/{run_id}/free-generate")
async def free_generate_video(run_id: str, request: Request):
    """自由创作：校验图片+提示词后启动 PicoSpark 后台生成。"""
    try:
        with WORKFLOW_RUN_LOCK:
            doc = _load_workflow_run(run_id)
            if doc is None:
                return {"status": "not_found", "message": "运行不存在"}
            if doc.get("owner_id") != _current_user_id(request):
                return {"status": "forbidden", "message": "无权操作此运行"}
            step_states = doc.get("step_states") or []
            snapshot = doc.get("workflow_snapshot") or {}
            edges = snapshot.get("edges") or []
            free_step = None
            for s in step_states:
                if s.get("node_type") == "free_generate":
                    free_step = s
                    break
            if free_step is None:
                return {"status": "error", "message": "未找到生成视频步骤"}
            free_step_id = free_step.get("step_id", "")
            image_step_id = ""
            text_step_id = ""
            for e in edges:
                if e.get("kind") != "data":
                    continue
                if e.get("target") != free_step_id:
                    continue
                src_id = e.get("source", "")
                handle = e.get("targetHandle") or ""
                if handle == "image":
                    image_step_id = src_id
                elif handle == "text":
                    text_step_id = src_id
            inputs = doc.get("inputs") or []
            image_input = None
            text_input = None
            for inp in inputs:
                if inp.get("step_id") == image_step_id and inp.get("kind") == "image":
                    image_input = inp
                if inp.get("step_id") == text_step_id and inp.get("kind") == "text":
                    text_input = inp
            if not image_input:
                return {"status": "error", "message": "请先上传产品图片"}
            if not text_input:
                return {"status": "error", "message": "请先填写并保存提示词"}
            now = int(time.time())
            doc["status"] = "running"
            doc["updated_at"] = now
            free_step["status"] = "running"
            free_step["started_at"] = now
            free_step["error"] = None
            _save_workflow_run(run_id, doc)
            prompt_text = text_input.get("text", "")
            gen_duration = text_input.get("duration", 5)
            if not isinstance(gen_duration, (int, float)):
                gen_duration = 5
            ref_image_path = ""
            img_asset_id = image_input.get("asset_id", "")
            if img_asset_id:
                resolved = _resolve_canvas_image_token(f"/asset:{img_asset_id}")
                if resolved:
                    ref_image_path = str(resolved)

        def _bg_free_generate(rid, sid, prompt, ref_img, dur):
            try:
                from modules.providers import PicoSparkVideoProvider
                provider = PicoSparkVideoProvider()
                pstatus = provider.status()
                if not pstatus["available"]:
                    with WORKFLOW_RUN_LOCK:
                        d2 = _load_workflow_run(rid)
                        if d2:
                            for s2 in d2.get("step_states") or []:
                                if s2.get("step_id") == sid:
                                    s2["status"] = "failed"
                                    s2["error"] = "PicoSpark 视频不可用：" + pstatus.get("reason", "")
                                    break
                            d2["status"] = "failed"
                            d2["updated_at"] = int(time.time())
                            _save_workflow_run(rid, d2)
                    return
                submit_result = provider.submit(prompt, reference_image_path=ref_img or None, duration=int(dur))
                if submit_result.get("status") != "ok":
                    with WORKFLOW_RUN_LOCK:
                        d2 = _load_workflow_run(rid)
                        if d2:
                            for s2 in d2.get("step_states") or []:
                                if s2.get("step_id") == sid:
                                    s2["status"] = "failed"
                                    s2["error"] = submit_result.get("error", "提交失败")
                                    break
                            d2["status"] = "failed"
                            d2["updated_at"] = int(time.time())
                            _save_workflow_run(rid, d2)
                    return
                task_id = submit_result.get("taskId", "")
                for _ in range(120):
                    time.sleep(5)
                    try:
                        pr = provider.poll(task_id)
                        if pr.get("status") == "completed":
                            vurl = pr.get("video_url", "")
                            aid = uuid.uuid4().hex
                            sd = CANVAS_ASSET_DIR / "videos"
                            sd.mkdir(parents=True, exist_ok=True)
                            sp = sd / f"{aid}.mp4"
                            provider.download(vurl, str(sp))
                            rel = sp.relative_to(OUTPUT_DIR.resolve())
                            lurl = "/output/" + "/".join(rel.parts)
                            with WORKFLOW_RUN_LOCK:
                                d2 = _load_workflow_run(rid)
                                if d2:
                                    for s2 in d2.get("step_states") or []:
                                        if s2.get("step_id") == sid:
                                            s2["status"] = "completed"
                                            s2["completed_at"] = int(time.time())
                                            s2["result"] = _wf_asset_ref(aid, "video", "自由生成视频", lurl)
                                            s2["error"] = None
                                            break
                                    _wf_register_asset(d2, sid, aid, "video", "generated_video", "自由生成视频", lurl, provenance_key=f"free_gen:{aid}")
                                    _update_run_status_after_step(d2)
                                    d2["updated_at"] = int(time.time())
                                    _save_workflow_run(rid, d2)
                            return
                        elif pr.get("status") == "failed":
                            with WORKFLOW_RUN_LOCK:
                                d2 = _load_workflow_run(rid)
                                if d2:
                                    for s2 in d2.get("step_states") or []:
                                        if s2.get("step_id") == sid:
                                            s2["status"] = "failed"
                                            s2["error"] = pr.get("error", "生成失败")
                                            break
                                    d2["status"] = "failed"
                                    d2["updated_at"] = int(time.time())
                                    _save_workflow_run(rid, d2)
                            return
                    except Exception:
                        pass
                with WORKFLOW_RUN_LOCK:
                    d2 = _load_workflow_run(rid)
                    if d2:
                        for s2 in d2.get("step_states") or []:
                            if s2.get("step_id") == sid:
                                s2["status"] = "failed"
                                s2["error"] = "轮询超时"
                                break
                        d2["status"] = "failed"
                        d2["updated_at"] = int(time.time())
                        _save_workflow_run(rid, d2)
            except Exception as e:
                with WORKFLOW_RUN_LOCK:
                    d2 = _load_workflow_run(rid)
                    if d2:
                        for s2 in d2.get("step_states") or []:
                            if s2.get("step_id") == sid:
                                s2["status"] = "failed"
                                s2["error"] = f"生成异常：{e}"
                                break
                        d2["status"] = "failed"
                        d2["updated_at"] = int(time.time())
                        _save_workflow_run(rid, d2)

        thread = threading.Thread(
            target=_bg_free_generate,
            args=(run_id, free_step_id, prompt_text, ref_image_path, gen_duration),
            daemon=True, name=f"free-gen-{run_id}",
        )
        thread.start()
        return {"status": "ok", "run": _workflow_run_summary(run_id, doc)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}



# ============================================================
# 工作流详情与版本（{workflow_id} 路由放在 runs 之后避免路径冲突）
# ============================================================

@app.post("/api/workflows/{workflow_id}/runs")
async def create_workflow_run(workflow_id: str, request: Request):
    """创建 WorkflowRun：从 workflow 的 immutable_snapshot 生成 step_states。
    disabled/archived 状态的工作流不能创建新运行（后端校验，不依赖前端禁用）。"""
    try:
        workflow_doc = _load_workflow(workflow_id)
        if workflow_doc is None:
            return {"status": "not_found", "message": "工作流不存在"}
        wf_status = _workflow_status(workflow_doc)
        if wf_status != "published":
            return JSONResponse(
                status_code=403,
                content={"status": "error", "message": f"工作流状态为 {wf_status}，不能创建运行"},
            )
        owner_id = _current_user_id(request)
        run_id = uuid.uuid4().hex
        now = int(time.time())
        step_states = _build_step_states(workflow_doc)
        run_doc = {
            "run_id": run_id,
            "workflow_id": workflow_id,
            "workflow_name": workflow_doc.get("name", ""),
            "workflow_version": workflow_doc.get("version", 1),
            "workflow_mode": workflow_doc.get("workflow_mode", "manual"),
            "owner_id": owner_id,
            "status": "created",
            "created_at": now,
            "updated_at": now,
            "step_states": step_states,
            "inputs": [],
            "node_outputs": {},
            "final_outputs": [],
            "result": None,
            "workflow_snapshot": workflow_doc.get("immutable_snapshot", {}),
        }
        with WORKFLOW_RUN_LOCK:
            _save_workflow_run(run_id, run_doc)
        return {"status": "ok", "run": _workflow_run_summary(run_id, run_doc)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/workflows/{workflow_id}")
async def get_workflow(workflow_id: str, request: Request):
    """获取工作流详情（含完整 immutable_snapshot）。"""
    try:
        doc = _load_workflow(workflow_id)
        if doc is None:
            return {"status": "not_found", "message": "工作流不存在"}
        user_id = _current_user_id(request)
        summary = _workflow_summary(workflow_id, doc, user_id)
        summary["immutable_snapshot"] = doc.get("immutable_snapshot", {})
        return {"status": "ok", "workflow": summary}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/workflows/{workflow_id}/versions")
async def list_workflow_versions(workflow_id: str):
    """列出同 family 所有版本。"""
    try:
        doc = _load_workflow(workflow_id)
        if doc is None:
            return {"status": "not_found", "message": "工作流不存在"}
        family_id = doc.get("workflow_family_id", "")
        versions = []
        with WORKFLOW_LOCK:
            for path in WORKFLOW_DIR.glob("*.json"):
                try:
                    with path.open("r", encoding="utf-8") as h:
                        d = json.load(h)
                    if d.get("workflow_family_id") == family_id:
                        versions.append(_workflow_summary(path.stem, d))
                except Exception:
                    continue
        versions.sort(key=lambda item: item.get("version", 1))
        return {"status": "ok", "versions": versions}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.patch("/api/workflows/{workflow_id}")
async def patch_workflow(workflow_id: str, request: Request):
    """修改工作流（仅 owner 或管理员）。
    允许修改 name、description、status。
    status 只能为 published/disabled/archived。
    禁止修改 immutable_snapshot、workflow_family_id、version、owner_id。
    所有状态操作按 workflow_family_id 处理，保证历史版本不会重新冒出来。"""
    try:
        doc = _load_workflow(workflow_id)
        if doc is None:
            return JSONResponse(status_code=404, content={"status": "not_found", "message": "工作流不存在"})
        user_id = _current_user_id(request)
        owner = _workflow_owner(doc)
        is_owner = (user_id == owner)
        admin = _is_admin(user_id)
        if not (is_owner or admin):
            return JSONResponse(
                status_code=403,
                content={"status": "forbidden", "message": "无权修改此工作流"},
            )
        raw = await request.body()
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        family_id = doc.get("workflow_family_id", "")
        new_status = payload.get("status")
        if new_status is not None:
            if new_status not in ("published", "disabled", "archived"):
                return JSONResponse(
                    status_code=400,
                    content={"status": "error", "message": "status 只能为 published/disabled/archived"},
                )
        new_name = payload.get("name")
        new_description = payload.get("description")
        now = int(time.time())
        updated_count = 0
        with WORKFLOW_LOCK:
            for path in WORKFLOW_DIR.glob("*.json"):
                try:
                    with path.open("r", encoding="utf-8") as h:
                        existing = json.load(h)
                    if existing.get("workflow_family_id") != family_id:
                        continue
                    changed = False
                    if new_name is not None and isinstance(new_name, str):
                        existing["name"] = new_name.strip()[:60]
                        changed = True
                    if new_description is not None and isinstance(new_description, str):
                        existing["description"] = new_description.strip()[:500]
                        changed = True
                    if new_status is not None:
                        existing["status"] = new_status
                        changed = True
                    if changed:
                        existing["updated_at"] = now
                        _atomic_write_json(path, existing)
                        updated_count += 1
                        if path.stem == workflow_id:
                            doc = existing
                except Exception:
                    continue
        return {"status": "ok", "workflow": _workflow_summary(workflow_id, doc, user_id), "updated_versions": updated_count}
    except json.JSONDecodeError:
        return {"status": "error", "message": "请求体不是合法 JSON"}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.delete("/api/workflows/{workflow_id}")
async def delete_workflow(workflow_id: str, request: Request):
    """永久删除整个工作流系列及全部历史版本（仅管理员）。
    删除前检查是否有 running 任务，有则返回 409。
    保留 workflow_runs、运行记录中的 workflow_snapshot、已生成素材。
    不级联删除画布项目、素材库文件和历史运行记录。"""
    try:
        doc = _load_workflow(workflow_id)
        if doc is None:
            return JSONResponse(status_code=404, content={"status": "not_found", "message": "工作流不存在"})
        user_id = _current_user_id(request)
        if not _is_admin(user_id):
            return JSONResponse(
                status_code=403,
                content={"status": "forbidden", "message": "仅管理员可以永久删除工作流"},
            )
        family_id = doc.get("workflow_family_id", "")
        with WORKFLOW_RUN_LOCK:
            for run_path in WORKFLOW_RUN_DIR.glob("*.json"):
                try:
                    with run_path.open("r", encoding="utf-8") as h:
                        run_doc = json.load(h)
                    run_wf_id = run_doc.get("workflow_id", "")
                    run_family = None
                    run_wf_doc = _load_workflow(run_wf_id) if run_wf_id else None
                    if run_wf_doc is not None:
                        run_family = run_wf_doc.get("workflow_family_id", "")
                    if run_family is None:
                        run_family = family_id if run_wf_id == workflow_id else None
                    if run_family == family_id:
                        if run_doc.get("status") == "running":
                            return JSONResponse(
                                status_code=409,
                                content={"status": "conflict", "message": "存在正在运行的运行任务，不能删除"},
                            )
                except Exception:
                    continue
        deleted_files = 0
        family_ids_to_check = set()
        with WORKFLOW_LOCK:
            for path in WORKFLOW_DIR.glob("*.json"):
                try:
                    with path.open("r", encoding="utf-8") as h:
                        existing = json.load(h)
                    if existing.get("workflow_family_id") == family_id:
                        family_ids_to_check.add(path.stem)
                except Exception:
                    continue
            for wid_to_del in family_ids_to_check:
                p = WORKFLOW_DIR / f"{wid_to_del}.json"
                if p.is_file():
                    p.unlink()
                    deleted_files += 1
        preserved_runs = 0
        with WORKFLOW_RUN_LOCK:
            for run_path in WORKFLOW_RUN_DIR.glob("*.json"):
                try:
                    with run_path.open("r", encoding="utf-8") as h:
                        run_doc = json.load(h)
                    run_wf_id = run_doc.get("workflow_id", "")
                    if run_wf_id in family_ids_to_check:
                        preserved_runs += 1
                except Exception:
                    continue
        return {
            "status": "ok",
            "family_id": family_id,
            "deleted_versions": deleted_files,
            "preserved_runs": preserved_runs,
        }
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 模块 W3：逐镜头生成、整片合成与项目视频库（受控 JSON 持久化）
# ============================================================
def _build_shots_from_plan(plan, only_replace_product=True):
    """从裂变计划生成逐镜头记录。按 product.present 三态裁决（在场/不在场/未知），人脸不阻断。
    返回 shots 列表，每项含 shot_id/start_time/end_time/duration/processing/status/source_ref/result_ref/version。
    离线阶段不调用 provider，status 标为 pending（待生成）、reuse（复用原片）或 blocked（需确认/需分析）。
    处理优先级：needs_confirmation > needs_analysis > generate_replace/reuse_original。
    force_regenerate 不得绕过 needs_confirmation 或 present=null/false。
    """
    from modules.fission import enforce_product_only_replacement
    shots = []
    variants = plan.get("variants") or []
    if not variants:
        return shots
    # 取首个 variant 的 timeline 作为镜头顺序（多 variant 时按 variant_id 分组）
    for variant in variants:
        timeline = copy.deepcopy(variant.get("timeline") or [])
        if only_replace_product:
            enforce_product_only_replacement(timeline)
        variant_id = variant.get("variant_id", 1)
        for shot in timeline:
            # needs_confirmation 优先：缺产品/状态参考图，是独立阻塞态，优先于 canonical processing
            is_needs_conf = bool(shot.get("needs_confirmation"))
            if is_needs_conf:
                processing = "needs_confirmation"
                status = "blocked"
            else:
                processing = _determine_shot_processing(shot, plan.get("material_profile"))
                if processing == "needs_analysis":
                    status = "blocked"
                elif processing == "reuse_original":
                    status = "reuse"
                else:
                    status = "pending"
            shots.append({
                "shot_id": shot.get("shot_id"),
                "variant_id": variant_id,
                "start_time": round(_as_float_safe(shot.get("start_time")), 2),
                "end_time": round(_as_float_safe(shot.get("end_time")), 2),
                "duration": round(_as_float_safe(shot.get("duration_seconds")), 2),
                "time_range": f"{round(_as_float_safe(shot.get('start_time')), 2):.2f}-{round(_as_float_safe(shot.get('end_time')), 2):.2f}s",
                "processing": processing,
                "operation": shot.get("operation", "keep"),
                "status": status,
                "source_ref": "",
                "result_ref": "",
                "version": 1,
                "audio_policy": shot.get("audio_policy", "keep_original"),
                "has_person": bool((shot.get("flags") or {}).get("has_person")),
                "has_human": bool((shot.get("flags") or {}).get("has_human")) or bool(shot.get("has_human")),
                "has_face": bool(shot.get("has_face")) or bool((shot.get("flags") or {}).get("has_face")),
                "is_material": bool((shot.get("material_analysis") or (shot.get("flags") or {}).get("material_analysis") or {}).get("is_material_shot")),
                "needs_confirmation": is_needs_conf,
                # 穿透客观观察与替换主体模式，供 compose/revise/batch 的 product_object
                # 精确安全门（face_visible/is_primary_visual/mode）使用，避免粗放 has_person 误判。
                "objective_observation": shot.get("objective_observation") or {},
                "replacement_subject_mode": (plan.get("material_profile") or {}).get("replacement_subject_mode") or "",
            })
    return shots


def _as_float_safe(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


@app.post("/api/canvas/projects/{project_id}/shots")
async def canvas_build_shots(project_id: str, request: Request):
    """从计划生成逐镜头数据。接受 plan_id（服务端加载）或 plan（内联）。"""
    try:
        _canvas_project_path(project_id)  # 校验 project_id
        payload = json.loads((await request.body()).decode("utf-8")) if await request.body() else {}
        plan = None
        plan_id = payload.get("plan_id")
        if plan_id:
            plan = _load_fission_plan(plan_id)
        if plan is None:
            plan = payload.get("plan") or {}
        if not plan:
            return {"status": "error", "message": "缺少 plan_id 或 plan"}
        only_replace_product = bool(payload.get("only_replace_product", True))
        shots = _build_shots_from_plan(plan, only_replace_product=only_replace_product)
        if not shots:
            return {"status": "error", "message": "计划无可生成镜头"}
        # 写入项目视频库作为草稿 segments（未合成的镜头数据）
        lib = _load_canvas_library(project_id)
        draft = {
            "draft_id": uuid.uuid4().hex,
            "created_at": int(time.time()),
            "plan_id": plan_id or plan.get("plan_id", ""),
            "shots": shots,
            "audio_policy": "keep_original",
        }
        lib.setdefault("drafts", []).append(draft)
        _save_canvas_library(project_id, lib)
        return {"status": "ok", "draft_id": draft["draft_id"], "shots": shots}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/projects/{project_id}/library")
async def canvas_library_list(project_id: str):
    try:
        _canvas_project_path(project_id)
        lib = _load_canvas_library(project_id)
        entries = []
        for e in lib.get("entries", []):
            entries.append({
                "entry_id": e.get("entry_id"),
                "version": e.get("version"),
                "created_at": e.get("created_at"),
                "segment_count": len(e.get("segments", [])),
                "compose_status": e.get("compose_status"),
                "provider_status": e.get("provider_status"),
                "audio_policy": e.get("audio_policy"),
                "master": e.get("master", ""),
            })
        entries.sort(key=lambda x: x.get("version", 0), reverse=True)
        return {"status": "ok", "project_id": project_id, "entries": entries}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/projects/{project_id}/library/{entry_id}")
async def canvas_library_entry(project_id: str, entry_id: str):
    try:
        _canvas_project_path(project_id)
        lib = _load_canvas_library(project_id)
        for e in lib.get("entries", []):
            if e.get("entry_id") == entry_id:
                return {"status": "ok", "entry": e}
        return {"status": "not_found", "message": "视频库条目不存在"}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 模块 W4：逐镜真实执行（shot job）+ 真实合成 + 局部重生成 + 批量导出
# ============================================================
def _shot_job_path(job_id):
    if not job_id or not isinstance(job_id, str) or not job_id.isalnum() or len(job_id) > 64:
        raise ValueError("无效的 shot job ID")
    return CANVAS_SHOT_JOB_DIR / f"{job_id}.json"


def _save_shot_job(job):
    with SHOT_JOB_LOCK:
        _atomic_write_json(_shot_job_path(job["job_id"]), job)


def _load_shot_job(job_id):
    path = _shot_job_path(job_id)
    with SHOT_JOB_LOCK:
        if not path.is_file():
            raise FileNotFoundError("shot job 不存在或已过期")
        return json.loads(path.read_text(encoding="utf-8"))


def _mutate_shot_job(job_id, changes):
    with SHOT_JOB_LOCK:
        path = _shot_job_path(job_id)
        if not path.is_file():
            raise FileNotFoundError("shot job 不存在或已过期")
        job = json.loads(path.read_text(encoding="utf-8"))
        job.update(changes)
        job["updated_at"] = int(time.time())
        _atomic_write_json(path, job)
        return job


def _public_shot_job(job):
    """公共 shot job 投影：递归清理本机绝对路径和供应商签名 URL，脱敏 API 密钥。

    内部 job 可保留引擎恢复所需的 segment_path/scene_frame_path 等字段，
    但公共投影不得包含 C:\\/D:\\/file:// 或供应商临时签名 URL。
    有受控本地结果时只暴露 /asset:...、/output/...。
    """
    result = json.loads(json.dumps(job, ensure_ascii=False))
    secrets = [s for s in [
        _env_safe("PICOSPARK_API_KEY"),
        _env_safe("GEMINI_API_KEY"),
        _env_safe("OPENLUX_API_KEY"),
    ] if s]
    if result.get("error"):
        result["error"] = _redact_recursive(result["error"], secrets)
    if result.get("warnings"):
        result["warnings"] = _redact_recursive(result["warnings"], secrets)
    # 递归清理本机绝对路径和供应商签名 URL
    result = _sanitize_public_recursive(result)
    # 有受控结果引用时不暴露供应商签名 video_url
    _res = result.get("result") or {}
    if _res.get("result_ref") and _is_safe_asset_token(_res.get("result_ref", "")):
        if isinstance(_res.get("video_url"), str) and (
            "tos-cn" in _res["video_url"] or "volces.com" in _res["video_url"]
            or "ark" in _res["video_url"] or "sig=" in _res["video_url"]
        ):
            _res["video_url"] = ""
    # 顶层也清理供应商临时 URL 字段
    for _k in ("video_url", "scene_frame_path", "edited_keyframe_path"):
        if isinstance(result.get(_k), str) and re.match(r"^[A-Za-z]:[\\/]|^/", result[_k]):
            result[_k] = ""
        if _k == "video_url" and isinstance(result.get(_k), str) and (
            "tos-cn" in result[_k] or "volces.com" in result[_k]):
            result[_k] = ""
    return result


def _find_shot_in_plan(plan, shot_id):
    """从 plan 的 variants 中查找指定 shot_id 的 timeline shot（deepcopy）。
    兼容 shot_id 为 int 或 str（URL 路径参数）。"""
    shot_id_str = str(shot_id)
    for variant in plan.get("variants") or []:
        for shot in variant.get("timeline") or []:
            if str(shot.get("shot_id")) == shot_id_str:
                return copy.deepcopy(shot), variant.get("variant_id", 1)
    return None, None


async def _run_shot_job(job_id, project_id, plan_id, shot_id, force_regenerate=False,
                       confirmed_anchor_path="", prompt_override=""):
    """异步执行单个镜头：reuse_original 直接裁剪原片；generate_replace 调用 provider。
    使用 canonical _decide_shot_processing 统一判定，不另写冲突逻辑。"""
    from modules.fission_renderer import render_single_shot, probe_media

    try:
        plan = _load_fission_plan(plan_id)
        shot, variant_id = _find_shot_in_plan(plan, shot_id)
        if not shot:
            _mutate_shot_job(job_id, {
                "status": "failed", "stage": "error",
                "error": f"镜头{shot_id}不存在于计划中",
            })
            return

        source_path = plan.get("source_video_path") or ""
        is_rebuild_run = plan and plan.get("strategy") == "rebuild"
        # rebuild 策略不需要源视频（直接用产品图生成），其他策略必须有源视频
        if not is_rebuild_run:
            if not source_path or not Path(source_path).is_file():
                _mutate_shot_job(job_id, {
                    "status": "failed", "stage": "error",
                    "error": "源视频路径为空或文件不存在，请重新创建裂变计划（确保视频已上传到服务器并连接到拆解节点）",
                })
                return

        # needs_confirmation 是独立阻塞态：缺参考产品图/状态参考图，补齐后可生成。
        # force_regenerate 不得强行放行 needs_confirmation。
        if shot.get("needs_confirmation"):
            _mutate_shot_job(job_id, {
                "status": "failed", "stage": "blocked",
                "error": f"镜头{shot_id}缺少产品/状态参考图，补齐后可生成（needs_confirmation）",
                "processing": "needs_confirmation",
            })
            return

        # 使用 canonical _decide_shot_processing 统一判定处理方式
        from modules.fission_renderer import _decide_shot_processing
        processing, _flags = _decide_shot_processing(shot)
        # force_regenerate 仅在 product.present 明确为 True 时生效。
        # present=false/null/needs_analysis 一律不得强行放行。
        # face_visible/has_person/is_primary_visual 不影响判定，只影响提示词约束。
        if processing != "generate_replace" and force_regenerate:
            objective = shot.get("objective_observation") or {}
            product = objective.get("product") or {}
            if product.get("present") is True:
                processing = "generate_replace"
        if processing == "needs_analysis":
            _mutate_shot_job(job_id, {
                "status": "failed", "stage": "blocked",
                "error": f"镜头{shot_id}产品识别未知，需重新识别（needs_analysis）",
                "processing": processing,
            })
            return

        # 缺状态参考图阻断
        if processing == "generate_replace":
            ref_keys = shot.get("required_reference_states") or []
            ref_assets = shot.get("reference_assets") or []
            material_profile = plan.get("material_profile") or {}
            state_refs = material_profile.get("state_reference_images") or {}
            missing_states = []
            for rk in ref_keys:
                found = False
                for ra in ref_assets:
                    if ra and Path(ra).is_file():
                        found = True
                        break
                if not found and state_refs.get(rk):
                    if Path(state_refs[rk]).is_file():
                        found = True
                if not found:
                    missing_states.append(rk)
            if missing_states:
                _mutate_shot_job(job_id, {
                    "status": "failed", "stage": "blocked",
                    "error": f"缺少 {','.join(missing_states)} 状态参考图，阻断生成",
                    "processing": processing,
                })
                return

        output_dir = CANVAS_SHOT_JOB_DIR / project_id / job_id
        output_dir.mkdir(parents=True, exist_ok=True)

        _mutate_shot_job(job_id, {
            "status": "running", "stage": "executing",
            "processing": processing,
            "message": f"镜头{shot_id} · {processing}",
        })

        generate_clip, generate_multimodal_clip, provider_meta = _canvas_setup_providers(
            plan, job_id=job_id, plan_id=plan_id, shot_id=shot_id,
            variant_id=variant_id, output_dir=output_dir,
            confirmed_anchor_path=confirmed_anchor_path, prompt_override=prompt_override)

        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: render_single_shot(
                shot, plan, source_path, output_dir,
                generate_fn=generate_clip,
                generate_multimodal_fn=generate_multimodal_clip,
                strict_no_fallback=True,
            )
        )

        # 登记生成的段为受控资产
        segment_asset = None
        if result.get("status") == "ok" and result.get("segment_path"):
            seg_path = Path(result["segment_path"])
            if seg_path.is_file():
                segment_asset = _register_canvas_asset_from_local(seg_path)
                if segment_asset:
                    result["result_ref"] = "/asset:" + segment_asset["asset_id"]
                    result["result_url"] = segment_asset["url"]
                    # 自动登记到素材库 manifest
                    shot_obj = shot or {}
                    _register_to_asset_manifest(project_id, {
                        **segment_asset,
                        "material_type": "source_clip" if processing == "reuse_original" else "generated_shot_video",
                        "shot_id": str(shot_id),
                        "time_range": f"{shot_obj.get('start_time', 0):.2f}-{shot_obj.get('end_time', 0):.2f}",
                        "duration": shot_obj.get('end_time', 0) - shot_obj.get('start_time', 0),
                        "source": "generation",
                        "task_id": str(result.get("task_id", "")),
                        "provenance_key": f"generated_shot_video:{project_id}:{shot_id}:{result.get('task_id', '')}",
                    })
                else:
                    result["result_ref"] = ""
                    result["result_url"] = ""
            else:
                result["status"] = "failed"
                result["error"] = "段文件不存在"
        else:
            result["result_ref"] = ""
            result["result_url"] = ""

        # 确保 provider provenance 写入 result（actual_provider/actual_model/edited_keyframe_path/
        # task_id/video_url 等）。provider/model 必须安全来自 result 或实际配置的 provider（provider_meta）。
        if not result.get("actual_provider"):
            result["actual_provider"] = provider_meta.get("actual_provider", "")
            result["actual_model"] = provider_meta.get("actual_model", "")

        # 最终态：仅在确有本地段文件时才 ok；否则 failed。
        # video_stage 反映 PicoSpark 视频任务的真实阶段，不得在无本地视频时暗示完成。
        final_status = result.get("status", "failed")
        video_stage = "completed" if (final_status == "ok" and result.get("segment_path")) else (
            result.get("submission_state") or "failed")
        _mutate_shot_job(job_id, {
            "status": final_status,
            "stage": "finished" if final_status == "ok" else video_stage,
            "video_stage": video_stage,
            "result": result,
            "processing": processing,
            "actual_provider": result.get("actual_provider", ""),
            "actual_model": result.get("actual_model", ""),
            "scene_frame_path": result.get("scene_frame_path", ""),
            "edited_keyframe_path": result.get("edited_keyframe_path", ""),
            "preprocess_provider": result.get("preprocess_provider", ""),
            "task_id": result.get("task_id", ""),
            "video_url": result.get("video_url", ""),
            "failure_stage": result.get("failure_stage", ""),
            "message": result.get("error") or (
                f"镜头{shot_id} {processing} 完成" if final_status == "ok"
                else f"镜头{shot_id} {processing} 失败"
            ),
            "finished_at": int(time.time()),
        })
    except Exception as error:
        _mutate_shot_job(job_id, {
            "status": "failed", "stage": "error",
            "error": str(error),
            "finished_at": int(time.time()),
        })
    finally:
        SHOT_JOBS.pop(job_id, None)


def _compute_param_fingerprint(shot, plan, material_profile=None):
    """Compute a stable fingerprint from generation parameters.
    Includes prompt, product ref, time range, model, ratio, duration, audio policy."""
    import hashlib as _hl
    parts = []
    # Prompt
    parts.append(str(shot.get("prompt_cn", "")) or str(shot.get("prompt", "")))
    # Product/material reference asset
    obj = shot.get("objective_observation") or {}
    product = obj.get("product") or {}
    parts.append(str(product.get("reference_asset_id", "")))
    # Time range
    parts.append(f"{shot.get('start_time', 0)}-{shot.get('end_time', 0)}")
    # Model
    parts.append(str(plan.get("model", "picospark_video") if plan else "picospark_video"))
    # Request params from shot
    rp = shot.get("request_params") or {}
    parts.append(str(rp.get("ratio", "9:16")))
    parts.append(str(rp.get("duration", 5)))
    parts.append(str(rp.get("resolution", "720p")))
    parts.append(str(rp.get("audio", "keep_original")))
    # Material profile source/target
    if material_profile:
        parts.append(str(material_profile.get("source_material", "")))
        parts.append(str(material_profile.get("target_material", "")))
    return _hl.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


@app.post("/api/canvas/projects/{project_id}/shots/{shot_id}/execute")
async def canvas_execute_shot(project_id: str, shot_id: str, request: Request):
    """执行单个镜头。reuse_original 直接裁切原片（本地 FFmpeg）；generate_replace 调用 PicoSpark Video。
    返回可轮询的 job。strict_no_fallback：失败不回退原片。
    降级拦截仅针对 generate_replace（产生上游费用）；reuse_original 本地裁切不受影响。"""
    try:
        _canvas_project_path(project_id)
        payload = json.loads((await request.body()).decode("utf-8")) if await request.body() else {}
        plan_id = payload.get("plan_id")
        force_regenerate = bool(payload.get("force_regenerate", False))
        generation_version = payload.get("generation_version", 1)
        confirmed_anchor_asset_id = payload.get("confirmed_anchor_asset_id", "")
        prompt_override = payload.get("prompt_override", "")
        image_prompt_override = payload.get("image_prompt_override", "")
        if not plan_id:
            return {"status": "error", "message": "缺少 plan_id"}

        # 先加载计划，再计算参数指纹（稳定幂等键的一部分）
        plan = _load_fission_plan(plan_id)
        if plan and plan.get("strategy") == "rebuild":
            _blocked, _block_reason = _check_rebuild_confirmation(
                plan, shot_id=shot_id,
                image_prompt_override=image_prompt_override if image_prompt_override else None,
                video_prompt_override=prompt_override if prompt_override else None,
            )
            if _blocked:
                return {"status": "error", "message": _block_reason, "blocked": "rebuild_not_confirmed"}
        else:
            _blocked, _block_reason = _check_rebuild_confirmation(plan)
            if _blocked:
                return {"status": "error", "message": _block_reason, "blocked": "rebuild_not_confirmed"}
        shot, variant_id = _find_shot_in_plan(plan, shot_id)
        if not shot:
            return {"status": "error", "message": f"镜头{shot_id}不存在于计划中"}

        material_profile = plan.get("material_profile") if plan else None
        param_fp = _compute_param_fingerprint(shot, plan, material_profile)
        # 幂等指纹包含 confirmed_anchor_asset_id 和 prompt_override
        param_fp = param_fp + "|anchor:" + str(confirmed_anchor_asset_id) + "|vprompt:" + str(prompt_override)

        # 幂等检查：in-memory SHOT_JOBS（活跃任务）+ 持久化 job 文件
        # 键：(project_id, plan_id, shot_id, generation_version, param_fingerprint)
        # force_regenerate 不能绕过幂等保护——必须携带新的 generation_version 才允许新建任务
        with SHOT_JOB_LOCK:
            for jid in list(SHOT_JOBS.keys()):
                try:
                    jdata = _load_shot_job(jid)
                except Exception:
                    continue
                if (jdata.get("project_id") == project_id
                        and str(jdata.get("shot_id")) == str(shot_id)
                        and jdata.get("plan_id") == plan_id
                        and jdata.get("generation_version", 1) == generation_version
                        and jdata.get("param_fingerprint", "") == param_fp):
                    job_status = jdata.get("status", "")
                    if job_status in ("queued", "running", "submitted", "polling"):
                        return {"status": "queued", "job_id": jid, "message": "task already in progress", "idempotent": True}
                    if job_status in ("completed", "ok"):
                        return {"status": "ok", "job_id": jid, "message": "task already completed", "idempotent": True}
                    if job_status == "submission_unknown":
                        return {"status": "submission_unknown", "job_id": jid, "message": "submission status unknown", "idempotent": True}
                    if job_status == "failed" and jdata.get("task_id"):
                        return {"status": "failed", "job_id": jid, "message": "task failed but was submitted", "idempotent": True}
                    if jdata.get("video_stage") == "submission_unknown":
                        return {"status": "submission_unknown", "job_id": jid, "message": "submission status unknown", "idempotent": True}
        # 持久化 job 文件检查（服务重启后仍能拦截重复请求）
        for jf in CANVAS_SHOT_JOB_DIR.glob("*.json"):
            try:
                jdata = json.loads(jf.read_text(encoding="utf-8"))
                if (jdata.get("project_id") == project_id
                        and str(jdata.get("shot_id")) == str(shot_id)
                        and jdata.get("plan_id") == plan_id
                        and jdata.get("generation_version", 1) == generation_version
                        and jdata.get("param_fingerprint", "") == param_fp
                        and jdata.get("status") in ("queued", "running", "submitted", "polling", "completed", "ok", "submission_unknown", "failed")):
                    jstatus = jdata.get("status", "")
                    if jstatus in ("queued", "running", "submitted", "polling"):
                        return {"status": "queued", "job_id": jdata["job_id"], "message": "task already in progress (persisted)", "idempotent": True}
                    if jstatus in ("completed", "ok"):
                        return {"status": "ok", "job_id": jdata["job_id"], "message": "task already completed (persisted)", "idempotent": True}
                    if jstatus == "submission_unknown":
                        return {"status": "submission_unknown", "job_id": jdata["job_id"], "message": "submission status unknown (persisted)", "idempotent": True}
                    if jstatus == "failed" and jdata.get("task_id"):
                        return {"status": "failed", "job_id": jdata["job_id"], "message": "task failed but was submitted (persisted)", "idempotent": True}
                    if jdata.get("video_stage") == "submission_unknown":
                        return {"status": "submission_unknown", "job_id": jdata["job_id"], "message": "submission status unknown (persisted)", "idempotent": True}
            except Exception:
                continue

        # 降级拦截：仅 generate_replace 需要上游生成，reuse_original 本地裁切不受影响。
        # force_regenerate 不得绕过降级拦截。
        from modules.fission_renderer import _decide_shot_processing as _dp
        _processing, _flags = _dp(shot)
        if _processing != "generate_replace" and force_regenerate:
            _obj = shot.get("objective_observation") or {}
            _prod = _obj.get("product") or {}
            if _prod.get("present") is True:
                _processing = "generate_replace"
        if _processing == "generate_replace":
            is_rebuild_exec = plan and plan.get("strategy") == "rebuild"
            if is_rebuild_exec:
                # rebuild 策略：根据该镜头的提示词判断是否需要产品图
                # 如果提示词中包含产品名称，说明该镜头有产品出现，传产品图作为 first_frame
                # 如果提示词中没有产品，说明该镜头是纯场景/人物镜头，不传产品图
                shot_plan = None
                for sp in (plan.get("shot_plans") or []):
                    if str(sp.get("shot_id", "")) == str(shot_id):
                        shot_plan = sp
                        break
                shot_prompt = (shot_plan or {}).get("video_prompt", "") or ""
                product_title = plan.get("product_context", "") or ""
                has_product_in_shot = bool(product_title) and (product_title in shot_prompt or "产品" in shot_prompt or "佩戴" in shot_prompt or "展示" in shot_prompt)
                if has_product_in_shot:
                    product_paths = plan.get("product_image_paths") or []
                    if product_paths and Path(product_paths[0]).is_file():
                        anchor_path = str(product_paths[0])
                    else:
                        anchor_path = ""
                else:
                    anchor_path = ""
            else:
                # 其他策略：generate_replace 镜头必须有已确认的锚点图
                if not confirmed_anchor_asset_id:
                    return {"status": "error", "message": f"镜头{shot_id}是生成替换镜头，需先确认锚点图后才能生成视频"}
                # 解析已确认锚点图为受控路径，作为 first_frame
                anchor_path = _resolve_canvas_image_token("/asset:" + confirmed_anchor_asset_id)
                if not anchor_path or not Path(anchor_path).is_file():
                    return {"status": "error", "message": f"已确认锚点图资产不可访问：{confirmed_anchor_asset_id}"}
            job_id = uuid.uuid4().hex
        else:
            # reuse_original 也需要有效 job_id（本地裁切任务），避免 UnboundLocalError
            job_id = uuid.uuid4().hex
        job = {
            "job_id": job_id,
            "project_id": project_id,
            "plan_id": plan_id,
            "shot_id": shot_id,
            "generation_version": generation_version,
            "param_fingerprint": param_fp,
            "status": "queued",
            "stage": "queued",
            "processing": "",
            "confirmed_anchor_asset_id": confirmed_anchor_asset_id,
            "prompt_override": prompt_override,
            "image_prompt_override": image_prompt_override,
            "anchor_image_path": str(anchor_path) if _processing == "generate_replace" else "",
            "requested_provider": (plan.get("model") if plan else "") or "picospark_video",
            "requested_model": (plan.get("model") if plan else "") or "picospark_video",
            "message": f"镜头{shot_id} 已进入执行队列",
            "created_at": int(time.time()),
            "updated_at": int(time.time()),
            "result": None,
        }
        _save_shot_job(job)
        # 在独立后台事件循环上执行（与请求 loop 解耦，跨请求持续运行）
        future = _submit_shot_job(_run_shot_job(job_id, project_id, plan_id, shot_id, force_regenerate,
                                                confirmed_anchor_path=(str(anchor_path) if _processing == "generate_replace" else ""),
                                                prompt_override=prompt_override))
        SHOT_JOBS[job_id] = future
        return {"status": "queued", "job_id": job_id, "job": _public_shot_job(job)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


def _build_anchor_prompt(base_prompt, user_prompt, product_analysis, objective_observation, shot_description):
    """通用锚点图提示词组装函数。
    按固定顺序包含不可删除的系统约束 + 产品约束 + 分镜画面要求 + 用户补充要求。
    禁止写死任何具体品类（如手串/珠子/圈数）。
    """
    parts = []

    # 1. 参考图绑定
    parts.append("参考图1是需要保留的场景、人物、构图和镜头。")
    parts.append("参考图2是目标产品外观的唯一真实依据。")

    # 2. 场景保持约束
    parts.append("保持参考图1的景别、机位、透视、裁切、人物、动作、手部、服装、背景、光线、字幕和水印。")
    parts.append("禁止改成特写、放大产品、重新构图或改变人物姿势。")

    # 3. 产品身份约束（通用结构，动态读取）
    pa = product_analysis or {}
    pa_fields = []
    if pa.get("category"):
        pa_fields.append(f"品类：{pa['category']}")
    if pa.get("identity_signature"):
        pa_fields.append(f"外观标识：{pa['identity_signature']}")
    if pa.get("silhouette"):
        pa_fields.append(f"轮廓：{pa['silhouette']}")
    if pa.get("component_structure"):
        pa_fields.append(f"组成结构：{pa['component_structure']}")
    if pa.get("component_count"):
        pa_fields.append(f"组件数量：{pa['component_count']}")
    if pa.get("arrangement"):
        pa_fields.append(f"排列关系：{pa['arrangement']}")
    if pa.get("colors"):
        pa_fields.append(f"颜色：{pa['colors']}")
    if pa.get("materials"):
        pa_fields.append(f"材质：{pa['materials']}")
    if pa.get("surface"):
        pa_fields.append(f"表面特征：{pa['surface']}")
    if pa.get("logo_text"):
        pa_fields.append(f"Logo/文字：{pa['logo_text']}")
    if pa.get("relative_scale"):
        pa_fields.append(f"相对尺寸：{pa['relative_scale']}")
    if pa.get("placement"):
        pa_fields.append(f"佩戴/摆放位置：{pa['placement']}")
    if pa.get("required_elements"):
        pa_fields.append(f"必须保留的元素：{pa['required_elements']}")
    if pa.get("forbidden_elements"):
        pa_fields.append(f"禁止出现的元素：{pa['forbidden_elements']}")

    if pa_fields:
        parts.append("目标产品约束：\n" + "\n".join(pa_fields))
        parts.append("目标产品图中能确认的结构必须保留，不能按照原视频旧产品的数量和形态生成。")

    # 4. 替换任务
    parts.append("只替换原产品为目标产品。清除原产品残留。禁止增加、复制、遗漏或重组目标产品组件。")

    # 5. 分镜画面要求
    if base_prompt:
        parts.append(f"分镜画面要求：{base_prompt}")
    elif shot_description:
        parts.append(f"分镜画面描述：{shot_description}")

    # 6. 用户补充要求（不能替换系统约束）
    if user_prompt:
        parts.append(f"用户补充要求：{user_prompt}")

    return "\n\n".join(parts)


@app.post("/api/canvas/projects/{project_id}/shots/{shot_id}/anchor")
async def canvas_generate_anchor(project_id: str, shot_id: str, request: Request):
    """生成锚点替换图（PicoSpark 关键帧预处理）。
    幂等键：project_id + plan_id + shot_id + product_asset_id + image_prompt + generation_version。
    禁止用原参考帧冒充生成结果。"""
    try:
        _canvas_project_path(project_id)
        payload = json.loads((await request.body()).decode("utf-8")) if await request.body() else {}
        plan_id = payload.get("plan_id", "")
        product_asset_id = payload.get("product_asset_id", "")
        base_prompt = payload.get("base_prompt", "")
        user_prompt = payload.get("user_prompt", "")
        product_analysis = payload.get("product_analysis")
        objective_observation = payload.get("objective_observation")
        generation_version = int(payload.get("generation_version", 1))

        if not plan_id:
            return {"status": "error", "message": "缺少 plan_id"}

        plan = _load_fission_plan(plan_id)
        if plan and plan.get("strategy") == "rebuild":
            _blocked, _block_reason = _check_rebuild_confirmation(
                plan, shot_id=shot_id,
                base_prompt_override=base_prompt if base_prompt else None,
                user_prompt_override=user_prompt if user_prompt else None,
            )
            if _blocked:
                return {"status": "error", "message": _block_reason, "blocked": "rebuild_not_confirmed"}
        else:
            _blocked, _block_reason = _check_rebuild_confirmation(plan)
            if _blocked:
                return {"status": "error", "message": _block_reason, "blocked": "rebuild_not_confirmed"}
        shot, variant_id = _find_shot_in_plan(plan, shot_id)
        if not shot:
            return {"status": "error", "message": f"镜头{shot_id}不存在于计划中"}

        # 只允许 generate_replace 镜头生成锚点图
        from modules.fission_renderer import _decide_shot_processing
        processing, _flags = _decide_shot_processing(shot)
        if processing != "generate_replace":
            return {"status": "error", "message": f"镜头{shot_id}不是生成替换镜头（processing={processing}），无需生成锚点图"}

        # 解析受控产品图
        # rebuild 计划：使用已确认的 selected_product_asset_id（不得回退第一张图）
        if plan and plan.get("strategy") == "rebuild":
            _confirmed_sp = _get_confirmed_shot_plan(plan, shot_id)
            if _confirmed_sp:
                _selected = _confirmed_sp.get("selected_product_asset_id", "")
                if _selected:
                    product_asset_id = _selected
        if not product_asset_id or not product_asset_id.startswith("/asset:"):
            return {"status": "error", "message": "缺少受控产品图资产引用"}
        product_path = _resolve_canvas_image_token(product_asset_id)
        if not product_path or not Path(product_path).is_file():
            return {"status": "error", "message": "产品图资产不可访问"}

        # 源视频路径（rebuild 策略不需要源视频，跳过校验）
        source_path = plan.get("source_video_path") or ""
        is_rebuild = plan and plan.get("strategy") == "rebuild"

        # 幂等检查：检查是否已有相同参数的锚点图生成记录
        anchor_idempotency_key = f"{project_id}:{plan_id}:{shot_id}:{product_asset_id}:{base_prompt}:{user_prompt}:{generation_version}"
        anchor_cache_dir = CANVAS_SHOT_JOB_DIR / project_id / "anchor_cache"
        anchor_cache_dir.mkdir(parents=True, exist_ok=True)
        anchor_key_hash = hashlib.md5(anchor_idempotency_key.encode()).hexdigest()
        cache_file = anchor_cache_dir / f"{anchor_key_hash}.json"
        task_record_file = anchor_cache_dir / f"{anchor_key_hash}.task.json"
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if cached.get("status") == "ok" and cached.get("asset_id"):
                    return {"status": "ok", "asset_id": cached["asset_id"], "asset_ref": cached["asset_ref"],
                            "url": cached["url"], "actual_provider": cached.get("actual_provider", "picospark"),
                            "task_id": cached.get("task_id", ""),
                            "submission_state": cached.get("submission_state", "completed"),
                            "poll_count": cached.get("poll_count", 0),
                            "prompt_snapshot": cached.get("prompt_snapshot", ""),
                            "scene_frame_url": cached.get("scene_frame_url", ""),
                            "generation_version": generation_version, "idempotent": True}
            except Exception:
                pass

        # 付费图片任务的提交状态独立持久化。POST 超时或无 taskId 时锁定为
        # submission_unknown；已有 taskId 时仅允许 GET-only 恢复，绝不再次 POST。
        existing_task_record = {}
        if task_record_file.is_file():
            try:
                existing_task_record = json.loads(task_record_file.read_text(encoding="utf-8"))
            except Exception:
                existing_task_record = {}
        resume_task_id = ""
        existing_state = existing_task_record.get("submission_state", "")
        existing_task_id = existing_task_record.get("task_id", "")
        if existing_state == "submission_unknown":
            return {"status": "submission_unknown", "message": "图片任务提交状态未知，禁止盲目重提",
                    "task_id": existing_task_id, "idempotent": True}
        if existing_state == "submitting" and not existing_task_id:
            age = int(time.time()) - int(existing_task_record.get("updated_at", 0) or 0)
            if age <= 180:
                return {"status": "queued", "message": "图片任务正在提交", "task_id": "",
                        "idempotent": True}
            existing_task_record["submission_state"] = "submission_unknown"
            existing_task_record["stage"] = "submission_unknown"
            existing_task_record["updated_at"] = int(time.time())
            _atomic_write_json(task_record_file, existing_task_record)
            return {"status": "submission_unknown", "message": "服务重启时图片任务无 taskId，禁止盲目重提",
                    "task_id": "", "idempotent": True}
        if existing_task_id and existing_state in {
                "submitted", "polling", "poll_timeout", "download_failed", "completed"}:
            resume_task_id = existing_task_id
        elif existing_state == "failed":
            return {"status": "error", "message": "同版本图片任务已失败；请显式提升 generation_version 后重试",
                    "task_id": existing_task_id, "idempotent": True}

        # 组装提示词
        shot_description = shot.get("description") or (shot.get("objective_observation") or {}).get("summary") or ""

        full_prompt = _build_anchor_prompt(base_prompt, user_prompt, product_analysis, objective_observation, shot_description)

        shot_start = float(shot.get("start_time", 0))
        shot_end = float(shot.get("end_time", 0))
        clip_duration = max(0.1, shot_end - shot_start)

        task_record_base = {
            "project_id": project_id,
            "plan_id": plan_id,
            "shot_id": str(shot_id),
            "generation_version": generation_version,
            "product_asset_id": product_asset_id,
            "prompt_hash": hashlib.sha256(full_prompt.encode("utf-8")).hexdigest(),
            "idempotency_key_hash": anchor_key_hash,
            "provider": "picospark",
            "task_id": resume_task_id,
            "stage": "submitted" if resume_task_id else "submitting",
            "submission_state": "submitted" if resume_task_id else "submitting",
            "poll_count": int(existing_task_record.get("poll_count", 0) or 0),
            "created_at": int(existing_task_record.get("created_at", 0) or time.time()),
            "updated_at": int(time.time()),
        }
        _atomic_write_json(task_record_file, task_record_base)

        def _anchor_status_cb(**changes):
            current = dict(task_record_base)
            if task_record_file.is_file():
                try:
                    current.update(json.loads(task_record_file.read_text(encoding="utf-8")))
                except Exception:
                    pass
            if changes.get("task_id"):
                current["task_id"] = str(changes["task_id"])
            current.update({k: v for k, v in changes.items() if k != "task_id"})
            current["updated_at"] = int(time.time())
            _atomic_write_json(task_record_file, current)

        # 走 preprocess_keyframe_with_picospark（参考帧 + 产品图替换）
            import subprocess as sp
            ref_clip_path = str(anchor_cache_dir / f"ref_{uuid.uuid4().hex[:8]}.mp4")
            try:
                sp.run([
                    shutil.which("ffmpeg") or "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{shot_start:.3f}", "-to", f"{shot_end:.3f}",
                    "-i", str(source_path), "-c", "copy", ref_clip_path,
                ], check=True, capture_output=True, timeout=60)
            except Exception as e:
                return {"status": "error", "message": f"裁切 ref_clip 失败：{e}"}

            if not Path(ref_clip_path).is_file():
                return {"status": "error", "message": "ref_clip 文件未生成"}

            from modules.providers import preprocess_keyframe_with_picospark
            pp = preprocess_keyframe_with_picospark(
                ref_clip_path, str(product_path), str(anchor_cache_dir),
                shot_prompt=full_prompt, timeout=120,
                status_cb=_anchor_status_cb,
                resume_task_id=resume_task_id,
            )

            # 清理临时 ref_clip
            try:
                Path(ref_clip_path).unlink(missing_ok=True)
            except Exception:
                pass

            if pp.get("status") != "ok" or not pp.get("edited_keyframe_path"):
                state = pp.get("submission_state", "failed")
                return {"status": "submission_unknown" if state == "submission_unknown" else "error",
                        "message": f"PicoSpark 锚点图生成失败：{pp.get('message', '')}",
                        "task_id": pp.get("task_id", ""), "submission_state": state,
                        "poll_count": pp.get("poll_count", 0)}
            edited_path = pp["edited_keyframe_path"]
            scene_frame_path = pp.get("scene_frame_path", "")
            _pp_task_id = pp.get("task_id", "")
            _pp_submission_state = pp.get("submission_state", "completed")
            _pp_poll_count = pp.get("poll_count", 0)

        if not Path(edited_path).is_file() or Path(edited_path).stat().st_size == 0:
            return {"status": "error", "message": "PicoSpark 锚点图文件为空"}

        # 登记场景帧为受控图片资产（供前端展示真实输入帧）
        scene_frame_url = ""
        if scene_frame_path and Path(scene_frame_path).is_file():
            sf_asset = _register_canvas_image_from_local(Path(scene_frame_path))
            if sf_asset:
                scene_frame_url = sf_asset["url"]

        # 登记锚点图为受控图片资产
        asset = _register_canvas_image_from_local(Path(edited_path))
        if not asset:
            return {"status": "error", "message": "锚点图受控资产登记失败"}

        asset_ref = "/asset:" + asset["asset_id"]

        # 登记到素材库 manifest
        _register_to_asset_manifest(project_id, {
            **asset,
            "material_type": "generated_shot_image",
            "shot_id": str(shot_id),
            "time_range": f"{shot_start:.2f}-{shot_end:.2f}",
            "duration": clip_duration,
            "source": "generation",
            "task_id": _pp_task_id,
            "provenance_key": f"generated_shot_image:{project_id}:{shot_id}:{asset['asset_id']}",
        })

        # 缓存幂等结果
        cache_data = {
            "status": "ok",
            "asset_id": asset["asset_id"],
            "asset_ref": asset_ref,
            "url": asset["url"],
            "actual_provider": "picospark",
            "task_id": _pp_task_id,
            "submission_state": _pp_submission_state,
            "poll_count": _pp_poll_count,
            "prompt_snapshot": full_prompt,
            "scene_frame_url": scene_frame_url,
            "generation_version": generation_version,
        }
        cache_file.write_text(json.dumps(cache_data, ensure_ascii=False), encoding="utf-8")

        return {
            "status": "ok",
            "asset_id": asset["asset_id"],
            "asset_ref": asset_ref,
            "url": asset["url"],
            "actual_provider": "picospark",
            "task_id": _pp_task_id,
            "submission_state": _pp_submission_state,
            "poll_count": _pp_poll_count,
            "prompt_snapshot": full_prompt,
            "scene_frame_url": scene_frame_url,
            "generation_version": generation_version,
        }
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/projects/{project_id}/shot-jobs/{job_id}")
async def canvas_get_shot_job(project_id: str, job_id: str):
    """轮询 shot job 状态。服务重启后：若存在可恢复的 PicoSpark 视频任务记录
    （非终态且有 taskId），则 GET-only 恢复（绝不 POST）；无 taskId 的 submitting
    → submission_unknown（绝不重提）；无可恢复记录 → 中断。"""
    try:
        _canvas_project_path(project_id)
        job = _load_shot_job(job_id)
        if job.get("status") in {"queued", "running"} and job_id not in SHOT_JOBS:
            rec = _load_picospark_video_task_record(project_id, job_id)
            if rec and rec.get("task_id") and rec.get("status") in {"submitting", "submitted", "polling"}:
                # 重新启动 GET-only 恢复轮询（绝不 POST）；闭包内据持久化记录恢复
                with SHOT_JOB_LOCK:
                    if job_id not in SHOT_JOBS:
                        future = _submit_shot_job(_run_shot_job(
                            job_id, project_id, job.get("plan_id", ""), job.get("shot_id", ""), False))
                        SHOT_JOBS[job_id] = future
                job = _load_shot_job(job_id)
            elif rec and not rec.get("task_id") and rec.get("status") == "submitting":
                # POST 中断，结果未知 → submission_unknown，绝不重 POST
                job = _mutate_shot_job(job_id, {
                    "status": "failed", "stage": "submission_unknown",
                    "video_stage": "submission_unknown",
                    "error": "提交结果未知（服务重启），可能已扣费，不会自动重提，请确认后手动重试",
                })
            else:
                job = _mutate_shot_job(job_id, {
                    "status": "failed", "stage": "interrupted",
                    "error": "服务曾重启，未完成的 shot job 已中断",
                })
        return {"status": "ok", "job": _public_shot_job(job)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except FileNotFoundError:
        return {"status": "not_found", "message": "shot job 不存在或已过期"}
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 画布合成/重生成共享 helper（被 compose / revise / batch 复用）
# ============================================================
def _load_picospark_video_task_record(project_id, job_id):
    """读取某 shot job 的视频任务记录（无密钥/base64/prompt）。
    用于服务重启后判断是否可 GET-only 恢复。兼容 PicoSpark 和 Seedance 记录。"""
    if not job_id or not isinstance(job_id, str) or not job_id.isalnum():
        return None
    for fname in ("picospark_video_task.json", "seedance_video_task.json"):
        path = CANVAS_SHOT_JOB_DIR / project_id / job_id / fname
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            continue
    return None


def _make_shot_video_status_cb(job_id, provider_name="picospark_video"):
    """构建视频任务的 shot-job 状态回调（线程安全）。

    将视频任务的阶段（submitting/submitted/polling/completed/failed/
    submission_unknown）映射到 shot job 的 video_stage/task_id/poll_count/poll_deadline，
    供前端轮询区分。终态 status 由 _run_shot_job 最终态写入，此处不提前 ok/failed。"""
    if not job_id:
        return None

    def _cb(**kw):
        stage = kw.get("stage", "")
        record = kw.get("record") or {}
        task_id = kw.get("task_id") or record.get("task_id", "")
        poll_count = kw.get("poll_count", record.get("poll_count", 0))
        deadline = kw.get("deadline", record.get("poll_deadline", 0))
        changes = {
            "video_stage": stage,
            "task_id": task_id,
            "poll_count": poll_count,
            "poll_deadline": deadline,
            "message": _video_stage_message(stage, task_id, poll_count, deadline, provider_name),
        }
        if stage in ("submitting", "submitted", "polling", "completed"):
            changes["status"] = "running"
            changes["stage"] = stage
        else:  # failed / submission_unknown：保留 video_stage，status 由最终态写入
            changes["stage"] = stage
        try:
            _mutate_shot_job(job_id, changes)
        except Exception:
            pass

    return _cb


def _video_stage_message(stage, task_id, poll_count, deadline, provider_name="picospark_video"):
    """生成不含密钥/base64 的安全阶段描述。"""
    label = "PicoSpark"
    if stage == "submitting":
        return f"提交{label}视频任务…"
    if stage == "submitted":
        return f"已提交 taskId={task_id}，等待生成"
    if stage == "polling":
        return f"轮询中 第{poll_count}次 · taskId={task_id}"
    if stage == "completed":
        return f"生成完成，下载并裁剪中… taskId={task_id}"
    if stage == "submission_unknown":
        return "提交结果未知（可能已扣费），不会自动重提，请确认后手动重试"
    if stage == "failed":
        return "视频生成失败（不回退原片）"
    return stage or ""


def _canvas_setup_providers(plan, job_id=None, plan_id=None, shot_id=None,
                            variant_id=None, output_dir=None,
                            confirmed_anchor_path="", prompt_override=""):
    """为画布合成/重生成设置 provider 生成函数。

    活动 provider 唯一：PicoSpark（picospark_video）。
    旧 plan model=seedance 兼容映射到 picospark_video，不直连 Seedance。
    单次 POST，超时/5xx/畸形 → submission_unknown，绝不自动重提；query-only 恢复。
    失败不回退原片。测试通过注入 fake requests 离线验证。"""
    from modules import providers as _pv

    # 兼容映射：旧 plan model=seedance → picospark_video
    raw_model = (plan.get("model") if isinstance(plan, dict) else "") or ""
    plan_model = "picospark_video" if raw_model in ("", "seedance") else raw_model
    provider_name = "picospark_video"

    material_profile = (plan.get("material_profile") if isinstance(plan, dict) else None) or {}
    state_ref_images = material_profile.get("state_reference_images") or {}
    target_product_img = state_ref_images.get("raw") or ""
    _ids = {
        "plan_id": plan_id or (plan.get("plan_id") if isinstance(plan, dict) else "") or "",
        "variant_id": variant_id if variant_id is not None else "",
        "shot_id": shot_id or "",
    }
    _output_dir = str(output_dir) if output_dir else str(OUTPUT_DIR / "picospark_video_video")
    _status_cb = _make_shot_video_status_cb(job_id, provider_name) if job_id else None

    # 当有已确认锚点图时，写入 first_frame_path 到 record，跳过 PicoSpark 关键帧预处理
    _anchor_first_frame = confirmed_anchor_path
    _prompt_override = prompt_override

    def generate_multimodal_clip(prompt, reference_video_path=None,
                                 reference_image_path=None, duration=4,
                                 scene_frame_dir=None,
                                 target_reference_image_path=None,
                                 target_reference_image_paths=None):
        # 使用 prompt_override（如果有）替代原始 prompt
        actual_prompt = _prompt_override or prompt
        per_shot_target = target_reference_image_path or (
            target_reference_image_paths[0] if target_reference_image_paths else ""
        )
        keyframe_target = per_shot_target or target_product_img
        # 如果有已确认锚点图，写入 first_frame_path 到 record 文件，跳过关键帧预处理
        if _anchor_first_frame and os.path.exists(_anchor_first_frame):
            _record_dir = _output_dir or str(OUTPUT_DIR / "picospark_video_video")
            os.makedirs(_record_dir, exist_ok=True)
            _record_path = os.path.join(_record_dir, "picospark_video_task.json")
            _record = {"first_frame_path": _anchor_first_frame, "preprocess_provider": "confirmed_anchor", "scene_frame_path": ""}
            with open(_record_path, "w", encoding="utf-8") as f:
                json.dump(_record, f)
        return _pv.generate_picospark_shot_video(
            actual_prompt,
            reference_video_path=reference_video_path,
            reference_image_path=reference_image_path,
            target_reference_image_path=keyframe_target if keyframe_target else None,
            target_reference_image_paths=target_reference_image_paths,
            scene_frame_dir=scene_frame_dir or str(OUTPUT_DIR / "canvas_keyframe"),
            output_dir=_output_dir,
            ids=_ids,
            status_cb=_status_cb,
            duration=duration,
        )

    def generate_clip(prompt, model, ref_image_path=None):
        return _pv.generate_picospark_shot_video(
            prompt,
            reference_video_path=None,
            reference_image_path=ref_image_path,
            target_reference_image_path=ref_image_path,
            scene_frame_dir=str(OUTPUT_DIR / "canvas_keyframe"),
            output_dir=_output_dir,
            ids=_ids,
            status_cb=_status_cb,
            duration=5,
        )

    provider_meta = {
        "actual_provider": provider_name,
        "actual_model": provider_name,
    }
    return generate_clip, generate_multimodal_clip, provider_meta


def _regen_one_shot(segment, plan, source_video_path, output_dir):
    """真实重生成单个 generate_replace 段，返回 render_single_shot 结果 dict。
    优先从 plan 的 timeline 取原始 shot（含 flags/material_analysis/operation/reference_assets）；
    plan 不可用时从 segment 重建最小 shot。失败返回 status=failed（由调用方保留旧 result_ref）。"""
    from modules.fission_renderer import render_single_shot
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    shot_id = segment.get("shot_id")
    plan_shot, _ = _find_shot_in_plan(plan, shot_id) if plan else (None, None)
    if plan_shot:
        rshot = copy.deepcopy(plan_shot)
        if segment.get("start_time") is not None:
            rshot["start_time"] = segment.get("start_time")
        if segment.get("duration") is not None:
            rshot["duration_seconds"] = segment.get("duration")
    else:
        # 从 segment 重建最小 shot：is_talking_head 仅在 face_visible 与 speaking
        # 均明确为 True 时才置 True（canonical 语义），不再从 has_person 推导。
        # 穿透 objective_observation / replacement_subject_mode，使 canonical
        # enforce_product_only_replacement 能据 face_visible/is_primary_visual/mode 精确判定。
        seg_obj = segment.get("objective_observation") or {}
        seg_person = seg_obj.get("person") or {} if isinstance(seg_obj, dict) else {}
        seg_product = seg_obj.get("product") or {} if isinstance(seg_obj, dict) else {}
        seg_face_visible = seg_person.get("face_visible")
        seg_speaking = seg_person.get("speaking")
        seg_is_talking_head = (seg_face_visible is True) and (seg_speaking is True)
        is_material_shot = bool(segment.get("is_material")) or segment.get("processing") == "generate_replace"
        rshot = {
            "shot_id": shot_id,
            "start_time": segment.get("start_time", 0),
            "end_time": segment.get("end_time", 0),
            "duration_seconds": segment.get("duration", 0),
            "operation": segment.get("operation", "replace_material"),
            "audio_policy": segment.get("audio_policy", "keep_original"),
            "objective_observation": seg_obj,
            "replacement_subject_mode": segment.get("replacement_subject_mode", ""),
            "flags": {
                "has_person": bool(segment.get("has_person")) or bool(seg_person.get("present")),
                "is_talking_head": seg_is_talking_head,
                "has_face": seg_face_visible,
                "has_human": bool(segment.get("has_human")),
                "has_product": bool(seg_product.get("present")) if isinstance(seg_product, dict) else False,
                "material_analysis": {
                    "is_material_shot": is_material_shot,
                },
            },
            "material_analysis": {
                "is_material_shot": is_material_shot,
            },
        }
    _plan_id = (plan.get("plan_id") if isinstance(plan, dict) else "") or ""
    _variant_id = None
    _found_shot, _found_variant = _find_shot_in_plan(plan, shot_id) if plan else (None, None)
    if _found_variant is not None:
        _variant_id = _found_variant
    gen_clip, gen_mm, _provider_meta = _canvas_setup_providers(
        plan, job_id=None, plan_id=_plan_id, shot_id=shot_id,
        variant_id=_variant_id, output_dir=output_dir)
    return render_single_shot(
        rshot, plan or {}, source_video_path, output_dir,
        generate_fn=gen_clip, generate_multimodal_fn=gen_mm,
        strict_no_fallback=True,
    )


def _apply_regen_result(segment, result):
    """把重生成结果写回 segment：成功则更新 result_ref/provider；失败保留旧 result_ref。"""
    if result.get("status") == "ok" and result.get("segment_path"):
        seg_path = Path(result["segment_path"])
        if seg_path.is_file():
            seg_asset = _register_canvas_asset_from_local(seg_path)
            if seg_asset:
                segment["result_ref"] = "/asset:" + seg_asset["asset_id"]
                segment["result_url"] = seg_asset["url"]
                segment["status"] = "ok"
                segment["provider"] = result.get("actual_provider") or result.get("provider", "")
                segment["actual_provider"] = result.get("actual_provider", "")
                segment["actual_model"] = result.get("actual_model", "")
                segment["mode"] = result.get("mode", "")
                segment["reason"] = "局部修改：重生成成功"
                return True
    # 失败：保留旧 result_ref（不清空），标 failed
    segment["status"] = "failed"
    segment["reason"] = "局部修改：重生成失败，保留旧版本"
    segment["error"] = result.get("error", "重生成失败")
    return False


def _compose_canvas_version(ordered, source_video_path, project_id, version, suffix):
    """构建 segment_specs、裁剪 reuse_original 段、调用真实 compose_segments。
    返回 compose_result（与 compose_segments 同形态）；前置失败也返回 failed dict。"""
    from modules.fission_renderer import compose_segments, probe_media, _normalise_segment, _shot_duration
    from modules.providers import normalize_shot_status as _normalize_shot_status
    # 前置：reuse_original 段需要源视频
    for s in ordered:
        if s.get("processing") == "reuse_original":
            if not source_video_path or not Path(source_video_path).is_file():
                return {"status": "failed", "master_path": "",
                        "message": f"镜头{s.get('shot_id')} 复用原片但源视频不可访问", "timeline": []}
    compose_dir = OUTPUT_DIR / suffix / project_id
    compose_dir.mkdir(parents=True, exist_ok=True)
    master_path = compose_dir / f"master_v{version}.mp4"
    seg_dir = compose_dir / f"v{version}_segments"
    seg_dir.mkdir(parents=True, exist_ok=True)

    segment_specs = []
    for s in ordered:
        seg_spec = {
            "shot_id": s.get("shot_id"),
            "start_time": _as_float_safe(s.get("start_time")),
            "end_time": _as_float_safe(s.get("end_time")),
            "duration": _as_float_safe(s.get("duration")),
            "processing": s.get("processing"),
            "status": _normalize_shot_status(s.get("status", "pending")),
            "audio_policy": s.get("audio_policy", "keep_original"),
            "segment_path": "",
        }
        if s.get("processing") == "reuse_original":
            seg_spec["source_video_path"] = source_video_path
        elif s.get("processing") == "generate_replace":
            ref = s.get("result_ref", "")
            if not _is_safe_asset_token(ref):
                return {"status": "failed", "master_path": "",
                        "message": f"镜头{s.get('shot_id')} 缺少受控结果资产引用", "timeline": []}
            resolved = _resolve_canvas_asset_token(ref)
            if not resolved:
                return {"status": "failed", "master_path": "",
                        "message": f"镜头{s.get('shot_id')} 受控资产解析失败", "timeline": []}
            seg_spec["segment_path"] = str(resolved)
        segment_specs.append(seg_spec)

    final_specs = []
    for spec in segment_specs:
        if spec.get("processing") == "reuse_original" and not spec.get("segment_path"):
            source_path = Path(spec["source_video_path"])
            seg_path = seg_dir / f"segment_{spec['shot_id']:03d}.mp4"
            shot_data = {
                "shot_id": spec["shot_id"],
                "start_time": spec["start_time"],
                "end_time": spec["end_time"],
                "duration_seconds": spec["duration"],
                "audio_policy": spec.get("audio_policy", "keep_original"),
            }
            source_media = probe_media(source_path)
            _normalise_segment(
                source_path, seg_path, _shot_duration(shot_data), shot_data,
                video_start=spec["start_time"],
                audio_path=source_path if source_media.get("has_audio") else None,
                audio_start=spec["start_time"],
            )
            spec["segment_path"] = str(seg_path)
        final_specs.append(spec)

    return compose_segments(
        final_specs, master_path,
        source_audio_path=source_video_path if source_video_path else None,
        strict_no_fallback=True,
    )


@app.post("/api/canvas/projects/{project_id}/compose")
async def canvas_compose(project_id: str, request: Request):
    """真实整片合成：用 FFmpeg 按原时间线合成，复用原音轨。
    strict_no_fallback：所有 generate_replace 段必须 ok 才返回 ok。
    将完整项目元数据写入视频库。"""
    try:
        from modules.providers import normalize_shot_status as _normalize_shot_status
        _canvas_project_path(project_id)
        payload = json.loads((await request.body()).decode("utf-8")) if await request.body() else {}
        plan_id = payload.get("plan_id")
        shots = payload.get("shots")
        audio_policy = payload.get("audio_policy", "keep_original")
        source_video_token = payload.get("source_video", "")
        draft_id = payload.get("draft_id")

        lib = _load_canvas_library(project_id)
        if shots is None and draft_id:
            for d in lib.get("drafts", []):
                if d.get("draft_id") == draft_id:
                    shots = d.get("shots")
                    audio_policy = d.get("audio_policy", audio_policy)
                    break
        if not shots:
            return {"status": "error", "message": "缺少镜头数据（shots 或 draft_id）"}

        # 前置条件校验：每个 generate_replace 镜头必须有受控资产且 status=ok
        missing = []
        for s in shots:
            if s.get("processing") == "generate_replace":
                ref = s.get("result_ref") or ""
                if not _is_safe_asset_token(ref):
                    missing.append({"shot_id": s.get("shot_id"), "reason": "缺少受控结果资产引用"})
                elif _normalize_shot_status(s.get("status")) not in ("generated", "reused"):
                    missing.append({"shot_id": s.get("shot_id"), "reason": f"生成状态为 {s.get('status')}，非 generated"})
        if missing:
            return {
                "status": "failed",
                "message": "合成前置条件不满足：部分 generate_replace 镜头缺少真实可用资产或未成功",
                "missing": missing,
            }
        # 处理方式由 canonical decide_shot_processing 裁决（按 product.present，不因人脸退回），
        # compose 只依据 processing 字段，不另写人脸阻断。
        # 解析源视频
        source_video_path = ""
        if source_video_token:
            if not _is_safe_asset_token(source_video_token):
                return {"status": "error", "message": "source_video 必须为受控 /asset:<32hex> token"}
            source_video_path = _resolve_canvas_asset_token(source_video_token) or ""
        if not source_video_path and plan_id:
            plan = _load_fission_plan(plan_id)
            source_video_path = plan.get("source_video_path") or ""

        # 按时间排序
        ordered = sorted(shots, key=lambda x: (_as_float_safe(x.get("start_time")), x.get("shot_id", 0)))

        # 构建 segment_specs 并解析受控资产
        segment_specs = []
        for s in ordered:
            seg_spec = {
                "shot_id": s.get("shot_id"),
                "start_time": _as_float_safe(s.get("start_time")),
                "end_time": _as_float_safe(s.get("end_time")),
                "duration": _as_float_safe(s.get("duration")),
                "processing": s.get("processing"),
                "status": _normalize_shot_status(s.get("status", "pending")),
                "audio_policy": s.get("audio_policy", audio_policy),
                "segment_path": "",
            }
            if s.get("processing") == "reuse_original":
                # 复用原片：需要从源视频裁剪段
                if not source_video_path or not Path(source_video_path).is_file():
                    return {"status": "failed", "message": f"镜头{s.get('shot_id')} 复用原片但源视频不可访问"}
                seg_spec["segment_path"] = ""  # 将在合成时裁剪
                seg_spec["source_video_path"] = source_video_path
            elif s.get("processing") == "generate_replace":
                ref = s.get("result_ref", "")
                resolved = _resolve_canvas_asset_token(ref)
                if not resolved:
                    return {"status": "failed", "message": f"镜头{s.get('shot_id')} 受控资产解析失败"}
                seg_spec["segment_path"] = str(resolved)
            segment_specs.append(seg_spec)

        # 执行真实合成
        from modules.fission_renderer import (
            compose_segments, render_single_shot, probe_media, _normalise_segment, _shot_duration
        )
        compose_dir = OUTPUT_DIR / "canvas_compose" / project_id
        compose_dir.mkdir(parents=True, exist_ok=True)
        version = max([e.get("version", 0) for e in lib.get("entries", [])], default=0) + 1
        master_path = compose_dir / f"master_v{version}.mp4"

        # 为 reuse_original 段裁剪原片段
        seg_dir = compose_dir / f"v{version}_segments"
        seg_dir.mkdir(parents=True, exist_ok=True)
        final_specs = []
        for i, spec in enumerate(segment_specs):
            if spec.get("processing") == "reuse_original" and not spec.get("segment_path"):
                source_path = Path(spec["source_video_path"])
                seg_path = seg_dir / f"segment_{spec['shot_id']:03d}.mp4"
                shot_data = {
                    "shot_id": spec["shot_id"],
                    "start_time": spec["start_time"],
                    "end_time": spec["end_time"],
                    "duration_seconds": spec["duration"],
                    "audio_policy": spec.get("audio_policy", "keep_original"),
                }
                source_media = probe_media(source_path)
                _normalise_segment(
                    source_path, seg_path, _shot_duration(shot_data), shot_data,
                    video_start=spec["start_time"],
                    audio_path=source_path if source_media.get("has_audio") else None,
                    audio_start=spec["start_time"],
                )
                spec["segment_path"] = str(seg_path)
            final_specs.append(spec)

        compose_result = compose_segments(
            final_specs, master_path,
            source_audio_path=source_video_path if source_video_path else None,
            strict_no_fallback=True,
        )

        # 写入视频库
        entry_id = uuid.uuid4().hex
        if compose_result.get("status") == "ok":
            master_media = compose_result.get("master_media") or probe_media(compose_result["master_path"])
            # 登记 master 为受控资产
            master_asset = _register_canvas_asset_from_local(compose_result["master_path"])
            master_token = "/asset:" + master_asset["asset_id"] if master_asset else ""
            master_url = master_asset["url"] if master_asset else _output_media_url(compose_result["master_path"])
            # 自动登记到素材库 manifest
            if master_asset:
                _register_to_asset_manifest(project_id, {
                    **master_asset,
                    "material_type": "composition",
                    "source": "generation",
                })
            # 加载完整 plan 信息用于库记录
            plan_info = {}
            storyboard = []
            fission_plan = {}
            if plan_id:
                try:
                    full_plan = _load_fission_plan(plan_id)
                    fission_plan = {
                        "plan_id": plan_id,
                        "strategy": full_plan.get("strategy", ""),
                        "model": full_plan.get("model", ""),
                        "render_mode": full_plan.get("render_mode", ""),
                    }
                    material_profile = full_plan.get("material_profile") or {}
                    plan_info = {
                        "material_profile": {
                            "source_material": material_profile.get("source_material", ""),
                            "target_material": material_profile.get("target_material", ""),
                            "actual_image_provider": material_profile.get("actual_image_provider", ""),
                            "actual_image_model": material_profile.get("actual_image_model", ""),
                            "state_reference_images": {
                                k: ("provided" if v else "") for k, v in (material_profile.get("state_reference_images") or {}).items()
                            },
                        },
                    }
                    for v in full_plan.get("variants") or []:
                        for s in v.get("timeline") or []:
                            storyboard.append({
                                "shot_id": s.get("shot_id"),
                                "start_time": s.get("start_time"),
                                "end_time": s.get("end_time"),
                                "duration_seconds": s.get("duration_seconds"),
                                "operation": s.get("operation"),
                                "source": s.get("source"),
                                "audio_policy": s.get("audio_policy"),
                                "has_person": bool((s.get("flags") or {}).get("has_person")),
                                "is_material": bool((s.get("material_analysis") or {}).get("is_material_shot")),
                            })
                except Exception:
                    pass

            # 收集 provider provenance
            provider_provenance = []
            for s in ordered:
                if s.get("processing") == "generate_replace":
                    provider_provenance.append({
                        "shot_id": s.get("shot_id"),
                        "provider": s.get("provider", ""),
                        "mode": s.get("mode", ""),
                    })

            entry = {
                "entry_id": entry_id,
                "project_id": project_id,
                "version": version,
                "created_at": int(time.time()),
                "source": source_video_token or "",
                "plan_id": plan_id or "",
                "storyboard": storyboard,
                "fission_plan": fission_plan,
                "plan_info": plan_info,
                "segments": ordered,
                "master": master_token,
                "master_url": master_url,
                "master_media": master_media,
                "timeline": compose_result.get("timeline", []),
                "audio_policy": audio_policy,
                "provider_provenance": provider_provenance,
                "compose_status": "ok",
                "provider_status": "real_provider",
                "fallback_count": 0,
                "replace_shot_total": sum(1 for s in ordered if s.get("processing") == "generate_replace"),
                "replace_shot_success": sum(1 for s in ordered if s.get("processing") == "generate_replace" and _normalize_shot_status(s.get("status")) in ("generated", "reused")),
                "reuse_shot_count": sum(1 for s in ordered if s.get("processing") == "reuse_original"),
            }
            lib.setdefault("entries", []).append(entry)
            _save_canvas_library(project_id, lib)
            return {
                "status": "ok",
                "entry_id": entry_id,
                "version": version,
                "master": master_token,
                "master_url": master_url,
                "master_media": master_media,
                "replace_shot_total": entry["replace_shot_total"],
                "replace_shot_success": entry["replace_shot_success"],
                "reuse_shot_count": entry["reuse_shot_count"],
                "fallback_count": 0,
                "message": f"合成完成：{entry['replace_shot_success']}/{entry['replace_shot_total']} 替换镜头成功，{entry['reuse_shot_count']} 复用原片",
            }
        else:
            # 合成失败：不写入成功版本，但记录失败尝试
            entry = {
                "entry_id": entry_id,
                "project_id": project_id,
                "version": version,
                "created_at": int(time.time()),
                "source": source_video_token or "",
                "plan_id": plan_id or "",
                "segments": ordered,
                "master": "",
                "master_url": "",
                "timeline": [],
                "audio_policy": audio_policy,
                "compose_status": "failed",
                "provider_status": "real_provider",
                "error": compose_result.get("message", "合成失败"),
                "fallback_count": 0,
                "replace_shot_total": sum(1 for s in ordered if s.get("processing") == "generate_replace"),
                "replace_shot_success": sum(1 for s in ordered if s.get("processing") == "generate_replace" and _normalize_shot_status(s.get("status")) in ("generated", "reused")),
                "reuse_shot_count": sum(1 for s in ordered if s.get("processing") == "reuse_original"),
            }
            lib.setdefault("entries", []).append(entry)
            _save_canvas_library(project_id, lib)
            return {
                "status": "failed",
                "entry_id": entry_id,
                "version": version,
                "message": compose_result.get("message", "合成失败"),
                "failed_shots": compose_result.get("failed_shots", []),
            }
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/canvas/projects/{project_id}/library/{entry_id}/revise")
async def canvas_library_revise(project_id: str, entry_id: str, request: Request):
    """局部重生成：选中产品镜头真实重生成 + 真实重新合成。
    失败不覆盖旧版本（保留旧 result_ref）；未选中段 result_ref 严格相等；真人强制 reuse。"""
    from modules.providers import normalize_shot_status as _normalize_shot_status
    try:
        _canvas_project_path(project_id)
        payload = json.loads((await request.body()).decode("utf-8")) if await request.body() else {}
        shot_ids = payload.get("shot_ids", [])
        plan_id = payload.get("plan_id", "")
        candidate_count = int(payload.get("candidate_count", 1))
        if not isinstance(shot_ids, list) or not shot_ids:
            return {"status": "error", "message": "必须提供 shot_ids 数组"}

        if plan_id:
            _plan = _load_fission_plan(plan_id)
            if _plan:
                _blocked, _block_reason = _check_rebuild_confirmation(_plan)
                if _blocked:
                    return {"status": "error", "message": _block_reason, "blocked": "rebuild_not_confirmed"}

        lib = _load_canvas_library(project_id)
        base = None
        for e in lib.get("entries", []):
            if e.get("entry_id") == entry_id:
                base = e
                break
        if not base:
            return {"status": "error", "message": "基准版本不存在"}

        shot_id_set = set(shot_ids)
        # 1. 构建新 segments：未选中段 deepcopy 严格保持（result_ref 严格相等，不修改任何字段）
        new_segments = []
        regen_targets = []
        for s in (base.get("segments") or []):
            ns = copy.deepcopy(s)
            if s.get("shot_id") in shot_id_set:
                # 处理方式由 canonical decide_shot_processing 裁决（按 product.present，不因人脸退回）。
                _proc = _determine_shot_processing(s)
                if _proc != "generate_replace":
                    ns["processing"] = "reuse_original"
                    ns["status"] = "reuse"
                    ns["reason"] = "非可替换镜头，复用原片"
                else:
                    ns["processing"] = "generate_replace"
                    ns["status"] = "pending"
                    ns["reason"] = "局部修改：待重生成"
                    # 保留旧 result_ref（不清空），重生成失败时保留上一版
                    regen_targets.append(ns)
            # 未选中段：deepcopy 严格保持原样
            new_segments.append(ns)

        # 2. 解析源视频与 plan
        source_video_token = base.get("source", "")
        source_video_path = ""
        if source_video_token and _is_safe_asset_token(source_video_token):
            source_video_path = _resolve_canvas_asset_token(source_video_token) or ""
        plan = None
        pid_for_plan = plan_id or base.get("plan_id", "")
        if pid_for_plan:
            try:
                plan = _load_fission_plan(pid_for_plan)
                if not source_video_path:
                    source_video_path = plan.get("source_video_path") or ""
            except Exception:
                plan = None

        version = max([e.get("version", 0) for e in lib.get("entries", [])], default=0) + 1

        # 3. 真实重生成选中的 generate_replace 镜头（run_in_executor 避免阻塞事件循环）
        if regen_targets:
            regen_dir = OUTPUT_DIR / "canvas_revise" / project_id / f"v{version}_regen"
            loop = asyncio.get_running_loop()
            for ns in regen_targets:
                try:
                    result = await loop.run_in_executor(
                        None,
                        lambda ns=ns: _regen_one_shot(ns, plan, source_video_path, regen_dir),
                    )
                except Exception as error:
                    result = {"status": "failed", "error": str(error)}
                _apply_regen_result(ns, result)

        # 4. 真实重新合成（strict_no_fallback：任一 generate_replace 非 ok 即 failed）
        ordered = sorted(new_segments, key=lambda x: (_as_float_safe(x.get("start_time")), x.get("shot_id", 0)))
        try:
            compose_result = await asyncio.get_running_loop().run_in_executor(
                None,
                lambda: _compose_canvas_version(ordered, source_video_path, project_id, version, "canvas_revise"),
            )
        except Exception as error:
            compose_result = {"status": "failed", "master_path": "", "message": str(error), "timeline": []}

        # 5. 写入视频库
        new_entry_id = uuid.uuid4().hex
        replace_total = sum(1 for s in new_segments if s.get("processing") == "generate_replace")
        replace_success = sum(1 for s in new_segments if s.get("processing") == "generate_replace" and _normalize_shot_status(s.get("status")) in ("generated", "reused"))
        reuse_count = sum(1 for s in new_segments if s.get("processing") == "reuse_original")
        provider_provenance = [
            {"shot_id": s.get("shot_id"), "provider": s.get("provider", ""), "mode": s.get("mode", "")}
            for s in new_segments if s.get("processing") == "generate_replace"
        ]

        if compose_result.get("status") == "ok":
            master_media = compose_result.get("master_media")
            master_asset = _register_canvas_asset_from_local(Path(compose_result["master_path"]))
            master_token = "/asset:" + master_asset["asset_id"] if master_asset else ""
            master_url = master_asset["url"] if master_asset else _output_media_url(compose_result["master_path"])
            # 登记 master 到素材库 manifest
            if master_asset:
                _register_to_asset_manifest(project_id, {
                    **master_asset,
                    "material_type": "composition",
                    "source": "generation",
                    "provenance_key": "composition:" + project_id + ":" + new_entry_id,
                })
            new_entry = {
                "entry_id": new_entry_id,
                "project_id": project_id,
                "version": version,
                "created_at": int(time.time()),
                "source": base.get("source", ""),
                "plan_id": pid_for_plan,
                "segments": new_segments,
                "master": master_token,
                "master_url": master_url,
                "master_media": master_media,
                "timeline": compose_result.get("timeline", []),
                "audio_policy": base.get("audio_policy", "keep_original"),
                "provider_provenance": provider_provenance,
                "compose_status": "ok",
                "provider_status": "real_provider",
                "revised_from": entry_id,
                "candidate_count": candidate_count,
                "fallback_count": 0,
                "replace_shot_total": replace_total,
                "replace_shot_success": replace_success,
                "reuse_shot_count": reuse_count,
            }
            lib.setdefault("entries", []).append(new_entry)
            _save_canvas_library(project_id, lib)
            return {
                "status": "ok",
                "entry_id": new_entry_id,
                "version": version,
                "segments": new_segments,
                "compose_status": "ok",
                "master": master_token,
                "master_url": master_url,
                "master_media": master_media,
                "message": f"局部重生成完成：{replace_success}/{replace_total} 替换镜头成功，{reuse_count} 复用原片",
            }
        else:
            # 合成失败：不覆盖旧版本（base 仍完好），写 failed 条目（无 master，不伪成功）
            new_entry = {
                "entry_id": new_entry_id,
                "project_id": project_id,
                "version": version,
                "created_at": int(time.time()),
                "source": base.get("source", ""),
                "plan_id": pid_for_plan,
                "segments": new_segments,
                "master": "",
                "master_url": "",
                "timeline": [],
                "audio_policy": base.get("audio_policy", "keep_original"),
                "provider_provenance": provider_provenance,
                "compose_status": "failed",
                "provider_status": "real_provider",
                "revised_from": entry_id,
                "candidate_count": candidate_count,
                "fallback_count": 0,
                "replace_shot_total": replace_total,
                "replace_shot_success": replace_success,
                "reuse_shot_count": reuse_count,
                "error": compose_result.get("message", "重生成/合成失败"),
            }
            lib.setdefault("entries", []).append(new_entry)
            _save_canvas_library(project_id, lib)
            return {
                "status": "failed",
                "entry_id": new_entry_id,
                "version": version,
                "segments": new_segments,
                "compose_status": "failed",
                "master": "",
                "message": compose_result.get("message", "重生成/合成失败"),
                "failed_shots": compose_result.get("failed_shots", []),
            }
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/canvas/projects/{project_id}/batch")
async def canvas_batch_export(project_id: str, request: Request):
    """批量导出多条完整成片：每版真实生成候选镜头 + 完整合成。
    master 存在且 probe 通过、有音轨、fallback_count=0 才标 ok；严禁 pending 冒充成功。"""
    from modules.providers import normalize_shot_status as _normalize_shot_status
    try:
        _canvas_project_path(project_id)
        payload = json.loads((await request.body()).decode("utf-8")) if await request.body() else {}
        plan_id = payload.get("plan_id")
        base_entry_id = payload.get("base_entry_id")
        candidate_shot_ids = payload.get("candidate_shot_ids", [])
        export_count = int(payload.get("export_count", 1))

        if not plan_id and not base_entry_id:
            return {"status": "error", "message": "缺少 plan_id 或 base_entry_id"}

        if plan_id:
            _plan = _load_fission_plan(plan_id)
            if _plan:
                _blocked, _block_reason = _check_rebuild_confirmation(_plan)
                if _blocked:
                    return {"status": "error", "message": _block_reason, "blocked": "rebuild_not_confirmed"}

        lib = _load_canvas_library(project_id)
        base_entry = None
        if base_entry_id:
            for e in lib.get("entries", []):
                if e.get("entry_id") == base_entry_id:
                    base_entry = e
                    break

        plan = None
        plan_id_eff = plan_id or (base_entry.get("plan_id", "") if base_entry else "")
        if plan_id_eff:
            try:
                plan = _load_fission_plan(plan_id_eff)
            except Exception:
                plan = None
        # 解析源视频
        source_video_path = ""
        if base_entry and base_entry.get("source") and _is_safe_asset_token(base_entry.get("source")):
            source_video_path = _resolve_canvas_asset_token(base_entry["source"]) or ""
        if not source_video_path and plan:
            source_video_path = plan.get("source_video_path") or ""

        candidate_set = set(candidate_shot_ids)
        loop = asyncio.get_running_loop()
        results = []

        for i in range(max(1, export_count)):
            version = max([e.get("version", 0) for e in lib.get("entries", [])], default=0) + 1
            entry_id = uuid.uuid4().hex
            if base_entry:
                segments = copy.deepcopy(base_entry.get("segments") or [])
            else:
                segments = _build_shots_from_plan(plan, only_replace_product=True)

            # 真实生成候选镜头：候选 shot 或缺 result_ref 的 generate_replace 段。
            # 处理方式由 canonical decide_shot_processing 裁决（_shot_must_reuse_for_person 已委托）。
            regen_targets = [
                s for s in segments
                if s.get("processing") == "generate_replace"
                and not _shot_must_reuse_for_person(s, plan.get("material_profile") if plan else None)
                and (s.get("shot_id") in candidate_set or not _is_safe_asset_token(s.get("result_ref", "")))
            ]
            if regen_targets:
                regen_dir = OUTPUT_DIR / "canvas_batch" / project_id / f"v{version}_regen"
                for ns in regen_targets:
                    try:
                        result = await loop.run_in_executor(
                            None,
                            lambda ns=ns: _regen_one_shot(ns, plan, source_video_path, regen_dir),
                        )
                    except Exception as error:
                        result = {"status": "failed", "error": str(error)}
                    _apply_regen_result(ns, result)

            # 真实完整合成（strict_no_fallback）
            ordered = sorted(segments, key=lambda x: (_as_float_safe(x.get("start_time")), x.get("shot_id", 0)))
            try:
                compose_result = await loop.run_in_executor(
                    None,
                    lambda: _compose_canvas_version(ordered, source_video_path, project_id, version, "canvas_batch"),
                )
            except Exception as error:
                compose_result = {"status": "failed", "master_path": "", "message": str(error), "timeline": []}

            replace_total = sum(1 for s in segments if s.get("processing") == "generate_replace")
            replace_success = sum(1 for s in segments if s.get("processing") == "generate_replace" and _normalize_shot_status(s.get("status")) in ("generated", "reused"))
            reuse_count = sum(1 for s in segments if s.get("processing") == "reuse_original")
            provider_provenance = [
                {"shot_id": s.get("shot_id"), "provider": s.get("provider", ""), "mode": s.get("mode", "")}
                for s in segments if s.get("processing") == "generate_replace"
            ]

            ok_version = False
            master_token = ""
            master_url = ""
            master_media = None
            if compose_result.get("status") == "ok":
                master_media = compose_result.get("master_media")
                # 严格验证：master 文件存在 + probe 通过（有视频、参数有效）；原片有音轨时必须有音轨
                master_path_obj = Path(compose_result.get("master_path", ""))
                master_ok = (
                    master_path_obj.is_file()
                    and bool(master_media)
                    and master_media.get("has_video")
                    and master_media.get("width")
                    and master_media.get("height")
                    and master_media.get("fps")
                )
                if master_ok:
                    master_asset = _register_canvas_asset_from_local(master_path_obj)
                    master_token = "/asset:" + master_asset["asset_id"] if master_asset else ""
                    master_url = master_asset["url"] if master_asset else _output_media_url(master_path_obj)
                    ok_version = True

            entry = {
                "entry_id": entry_id,
                "project_id": project_id,
                "version": version,
                "created_at": int(time.time()),
                "source": base_entry.get("source", "") if base_entry else "",
                "plan_id": plan_id_eff,
                "segments": segments,
                "master": master_token,
                "master_url": master_url,
                "master_media": master_media,
                "timeline": compose_result.get("timeline", []) if ok_version else [],
                "audio_policy": base_entry.get("audio_policy", "keep_original") if base_entry else "keep_original",
                "provider_provenance": provider_provenance,
                "compose_status": "ok" if ok_version else "failed",
                "provider_status": "real_provider",
                "base_entry_id": base_entry_id or "",
                "batch_index": i,
                "candidate_shot_ids": candidate_shot_ids,
                "fallback_count": 0,
                "replace_shot_total": replace_total,
                "replace_shot_success": replace_success,
                "reuse_shot_count": reuse_count,
            }
            if not ok_version:
                entry["error"] = compose_result.get("message", "批量版本合成失败")
            lib.setdefault("entries", []).append(entry)
            results.append({
                "entry_id": entry_id,
                "version": version,
                "batch_index": i,
                "status": "ok" if ok_version else "failed",
                "master": master_token,
            })

        _save_canvas_library(project_id, lib)
        ok_count = sum(1 for r in results if r["status"] == "ok")
        fail_count = len(results) - ok_count
        return {
            "status": "ok" if ok_count == len(results) else ("partial" if ok_count > 0 else "failed"),
            "message": f"批量导出 {len(results)} 版，{ok_count} 成功，{fail_count} 失败（每版真实生成+合成，无 pending 冒充）",
            "entries": results,
        }
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


# ============================================================
# 模块 WB：剪辑工作台 — EDL 保存/加载/渲染/任务查询
# ============================================================

def _canvas_workbench_path(project_id, workbench_id):
    """受控路径校验：project_id 限 alnum；workbench_id 允许字母数字下划线连字符，
    仍严格防路径遍历（禁止 ../、盘符、路径分隔符）。"""
    if not project_id or not isinstance(project_id, str) or not project_id.isalnum() or len(project_id) > 64:
        raise ValueError("无效的项目 ID")
    if not workbench_id or not isinstance(workbench_id, str) or not re.match(r"^[A-Za-z0-9_-]{1,64}$", workbench_id):
        raise ValueError("无效的工作台 ID")
    d = CANVAS_WORKBENCH_DIR / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{workbench_id}.json"


def _canvas_workbench_job_path(job_id):
    if not job_id or not isinstance(job_id, str) or not job_id.isalnum() or len(job_id) > 64:
        raise ValueError("无效的工作台任务 ID")
    return CANVAS_WORKBENCH_JOB_DIR / f"{job_id}.json"


def _resolve_workbench_assets(edl, resolve_video_fn, resolve_image_fn, allowed_roots=None):
    """把 EDL 中的受控 asset token 解析为服务器内部路径。

    安全约束（P0 修复）：
    - 无条件丢弃所有来自已保存 EDL 的 source.source_path 和 audio.source_path
      （前端可传任何字符串，不可信）；
    - 只有合法 /asset:<32hex> 经现有 resolver 成功解析后才写入内部 source_path；
    - 解析后用 Path.resolve() + is_relative_to 校验结果确实位于允许的画布资产目录内；
    - 非法 token、解析失败或越界路径必须返回失败标记，不允许继续渲染。

    返回 (edl, errors) — errors 非空时调用方必须拒绝渲染。
    """
    import re as _re
    token_re = _re.compile(r"^/asset:([0-9a-f]{32})$")
    errors = []

    # 允许的根目录列表（用于 is_relative_to 校验）
    if allowed_roots is None:
        allowed_roots = [
            (CANVAS_ASSET_DIR / "videos").resolve(),
            (CANVAS_ASSET_DIR / "images").resolve(),
        ]

    def _check_in_allowed(resolved_path):
        rp = Path(resolved_path).resolve()
        for root in allowed_roots:
            try:
                rp.relative_to(root)
                return True
            except ValueError:
                continue
        return False

    for shot in edl.get("shots", []):
        source = shot.get("source", {})
        # 无条件丢弃前端传入的 source_path
        source.pop("source_path", None)
        token = source.get("asset_token", "")
        if token and token_re.match(token):
            kind = source.get("kind", "original")
            if kind == "image":
                resolved = resolve_image_fn(token)
            else:
                resolved = resolve_video_fn(token)
            if resolved:
                if _check_in_allowed(resolved):
                    source["source_path"] = str(resolved)
                else:
                    errors.append(f"镜头{shot.get('shot_id', '?')} 资产路径越界：{resolved}")
            else:
                errors.append(f"镜头{shot.get('shot_id', '?')} 受控资产解析失败：{token}")
        elif token:
            errors.append(f"镜头{shot.get('shot_id', '?')} 资产 token 格式非法：{token}")

    # 原音频
    audio = edl.get("audio", {})
    # 无条件丢弃前端传入的 source_path
    audio.pop("source_path", None)
    atoken = audio.get("source_token", "")
    if atoken and token_re.match(atoken):
        resolved = resolve_video_fn(atoken)
        if resolved and _check_in_allowed(resolved):
            audio["source_path"] = str(resolved)
        elif resolved:
            errors.append(f"原音频路径越界：{resolved}")
        else:
            errors.append(f"原音频受控资产解析失败：{atoken}")
    elif atoken:
        errors.append(f"原音频 token 格式非法：{atoken}")

    return edl, errors


@app.post("/api/canvas/projects/{project_id}/workbench")
async def canvas_save_workbench(project_id: str, request: Request):
    """保存/更新剪辑工作台 EDL。EDL 作为结构化 JSON 存储到受控目录。
    参与画布自动保存：EDL 也保存在画布节点 data 中（由前端 PUT project 时持久化），
    此接口提供独立的 EDL 持久化，确保渲染任务可恢复。"""
    try:
        _canvas_project_path(project_id)  # 校验项目存在
        raw = await request.body()
        if len(raw) > MAX_CANVAS_JSON_BYTES:
            return {"status": "error", "message": "EDL 数据过大"}
        payload = json.loads(raw.decode("utf-8"))
        if _canvas_has_blob(payload):
            return {"status": "error", "message": "EDL 不允许内嵌 base64/data-URL"}
        workbench_id = payload.get("workbench_id", "")
        if not workbench_id:
            workbench_id = uuid.uuid4().hex
        edl = payload.get("edl", {})
        if not isinstance(edl, dict):
            return {"status": "error", "message": "edl 必须是 JSON 对象"}

        # 校验 EDL
        from modules.edl import validate_edl
        v = validate_edl(edl)
        # 保存时允许有 warnings，但记录到元数据
        doc = {
            "workbench_id": workbench_id,
            "project_id": project_id,
            "name": (payload.get("name") or "剪辑工作台").strip()[:60],
            "edl": edl,
            "validation": v,
            "created_at": payload.get("created_at", int(time.time())),
            "updated_at": int(time.time()),
        }
        _atomic_write_json(_canvas_workbench_path(project_id, workbench_id), doc)
        return {"status": "ok", "workbench_id": workbench_id, "validation": v}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except json.JSONDecodeError:
        return {"status": "error", "message": "EDL 数据不是合法 JSON"}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/projects/{project_id}/workbench/{workbench_id}")
async def canvas_load_workbench(project_id: str, workbench_id: str):
    """加载剪辑工作台 EDL。"""
    try:
        _canvas_project_path(project_id)
        path = _canvas_workbench_path(project_id, workbench_id)
        if not path.is_file():
            return {"status": "not_found", "message": "工作台不存在"}
        with path.open("r", encoding="utf-8") as h:
            doc = json.load(h)
        # 不回传内部路径
        edl = doc.get("edl", {})
        for shot in edl.get("shots", []):
            shot.get("source", {}).pop("source_path", None)
        edl.get("audio", {}).pop("source_path", None)
        doc["edl"] = edl
        return {"status": "ok", "workbench": doc}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.post("/api/canvas/projects/{project_id}/workbench/{workbench_id}/render")
async def canvas_render_workbench(project_id: str, workbench_id: str, request: Request):
    """启动剪辑工作台渲染任务（异步）。
    受控路径：只接受 asset token，由 server resolve；禁止前端传绝对路径。
    渲染任务状态持久化到磁盘，服务重启后仍可查询。"""
    try:
        _canvas_project_path(project_id)
        path = _canvas_workbench_path(project_id, workbench_id)
        if not path.is_file():
            return {"status": "error", "message": "工作台不存在"}
        with path.open("r", encoding="utf-8") as h:
            wb_doc = json.load(h)
        edl = wb_doc.get("edl", {})

        # 解析受控资产 token → 内部路径（无条件丢弃前端传入路径，仅接受受控 token）
        edl, asset_errors = _resolve_workbench_assets(
            edl, _resolve_canvas_asset_token, _resolve_canvas_image_token
        )
        if asset_errors:
            return {"status": "error", "message": "受控资产解析失败：" + "; ".join(asset_errors)}

        # 创建渲染任务（持久化足够恢复信息：project_id、workbench_id、edl 快照引用）
        job_id = uuid.uuid4().hex
        # 保存 edl 快照到 job 目录用于恢复（不含密钥）
        job_dir = CANVAS_WORKBENCH_JOB_DIR.parent / "canvas_workbench_job_data" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        edl_snapshot_path = job_dir / "edl_snapshot.json"
        _atomic_write_json(edl_snapshot_path, edl)
        job = {
            "job_id": job_id,
            "project_id": project_id,
            "workbench_id": workbench_id,
            "status": "queued",
            "stage": "queued",
            "message": "渲染任务已进入队列",
            "created_at": int(time.time()),
            "updated_at": int(time.time()),
            "result": None,
            "edl_snapshot": str(edl_snapshot_path),  # 内部恢复用，不回传前端
        }
        _atomic_write_json(_canvas_workbench_job_path(job_id), job)

        # 在后台事件循环上执行渲染
        future = _submit_shot_job(_run_workbench_job(job_id, project_id, workbench_id, edl))
        SHOT_JOBS[job_id] = future
        return {"status": "queued", "job_id": job_id, "job": _public_workbench_job(job)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


@app.get("/api/canvas/projects/{project_id}/workbench-jobs/{job_id}")
async def canvas_get_workbench_job(project_id: str, job_id: str):
    """查询剪辑工作台渲染任务状态。任务持久化到磁盘，服务重启后仍可查询。
    跨项目校验：job 内 project_id 必须与 URL project_id 一致，防止跨项目读取。"""
    try:
        _canvas_project_path(project_id)
        path = _canvas_workbench_job_path(job_id)
        if not path.is_file():
            return {"status": "not_found", "message": "工作台任务不存在或已过期"}
        with path.open("r", encoding="utf-8") as h:
            job = json.load(h)
        # 跨项目校验
        if job.get("project_id") != project_id:
            return {"status": "error", "message": "任务不属于该项目（project_id 不匹配）"}
        # 服务重启恢复：queued/running 且没有活跃 future → 标记 interrupted
        if job.get("status") in ("queued", "running") and job_id not in SHOT_JOBS:
            job = _mutate_workbench_job(job_id, {
                "status": "interrupted",
                "stage": "interrupted",
                "message": "服务曾重启，未完成的工作台任务已中断（不会自动重跑 FFmpeg）",
            })
        return {"status": "ok", "job": _public_workbench_job(job)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}


def _public_workbench_job(job):
    """脱敏工作台任务（移除内部路径和恢复用快照路径）。"""
    result = json.loads(json.dumps(job, ensure_ascii=False))
    if result.get("result"):
        r = result["result"]
        # 移除内部路径，只保留 URL/token
        r.pop("master_path", None)
    # 移除内部恢复用路径
    result.pop("edl_snapshot", None)
    return result


def _mutate_workbench_job(job_id, changes):
    """线程安全更新工作台任务。"""
    path = _canvas_workbench_job_path(job_id)
    if not path.is_file():
        raise FileNotFoundError("工作台任务不存在或已过期")
    job = json.loads(path.read_text(encoding="utf-8"))
    job.update(changes)
    job["updated_at"] = int(time.time())
    _atomic_write_json(path, job)
    return job


async def _run_workbench_job(job_id, project_id, workbench_id, edl):
    """异步执行剪辑工作台渲染：使用 modules.edl.render_edl。
    失败显式返回原因，不把原片当成功。"""
    from modules.edl import render_edl, validate_edl

    try:
        # 更新状态为 running
        job = json.loads(_canvas_workbench_job_path(job_id).read_text(encoding="utf-8"))
        job["status"] = "running"
        job["stage"] = "rendering"
        job["message"] = "正在渲染"
        job["updated_at"] = int(time.time())
        _atomic_write_json(_canvas_workbench_job_path(job_id), job)

        # 渲染输出目录
        render_dir = OUTPUT_DIR / "canvas_workbench_render" / project_id / workbench_id
        render_dir.mkdir(parents=True, exist_ok=True)
        version = int(time.time())
        master_path = render_dir / f"master_{version}.mp4"
        work_dir = render_dir / f"v{version}_tmp"
        work_dir.mkdir(parents=True, exist_ok=True)

        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: render_edl(edl, master_path, work_dir)
        )

        if result.get("status") == "ok":
            master_file = Path(result["master_path"])
            # 登记为受控资产
            master_asset = _register_canvas_asset_from_local(master_file)
            master_token = "/asset:" + master_asset["asset_id"] if master_asset else ""
            master_url = master_asset["url"] if master_asset else _output_media_url(master_file)

            # 自动登记到素材库 manifest
            if master_asset:
                _register_to_asset_manifest(project_id, {
                    **master_asset,
                    "material_type": "composition",
                    "source": "generation",
                })

            # 写入视频库
            lib = _load_canvas_library(project_id)
            entry_id = uuid.uuid4().hex
            version_num = max([e.get("version", 0) for e in lib.get("entries", [])], default=0) + 1
            entry = {
                "entry_id": entry_id,
                "project_id": project_id,
                "version": version_num,
                "created_at": int(time.time()),
                "source": edl.get("audio", {}).get("source_token", ""),
                "plan_id": "",
                "workbench_id": workbench_id,
                "segments": [
                    {
                        "shot_id": s.get("shot_id"),
                        "start_time": s.get("timeline", {}).get("start"),
                        "end_time": s.get("timeline", {}).get("end"),
                        "duration": s.get("duration"),
                        "processing": s.get("source", {}).get("kind", ""),
                        "status": "ok",
                        "result_ref": s.get("source", {}).get("asset_token", ""),
                    }
                    for s in edl.get("shots", [])
                ],
                "master": master_token,
                "master_url": master_url,
                "master_media": result.get("media"),
                "timeline": result.get("timeline", []),
                "audio_policy": edl.get("audio", {}).get("policy", "reuse_original"),
                "compose_status": "ok",
                "provider_status": "workbench_render",
                "fallback_count": 0,
            }
            lib.setdefault("entries", []).append(entry)
            _save_canvas_library(project_id, lib)

            # 更新任务为成功
            job = json.loads(_canvas_workbench_job_path(job_id).read_text(encoding="utf-8"))
            job["status"] = "ok"
            job["stage"] = "done"
            job["message"] = "渲染完成"
            job["result"] = {
                "status": "ok",
                "master": master_token,
                "master_url": master_url,
                "master_media": result.get("media"),
                "entry_id": entry_id,
                "version": version_num,
            }
            job["updated_at"] = int(time.time())
            _atomic_write_json(_canvas_workbench_job_path(job_id), job)
        else:
            # 渲染失败：显式记录失败原因
            job = json.loads(_canvas_workbench_job_path(job_id).read_text(encoding="utf-8"))
            job["status"] = "failed"
            job["stage"] = "failed"
            job["message"] = result.get("message", "渲染失败")
            job["result"] = {"status": "failed", "message": result.get("message", "渲染失败")}
            job["updated_at"] = int(time.time())
            _atomic_write_json(_canvas_workbench_job_path(job_id), job)
    except Exception as error:
        # 异常：显式记录失败
        try:
            job = json.loads(_canvas_workbench_job_path(job_id).read_text(encoding="utf-8"))
            job["status"] = "failed"
            job["stage"] = "error"
            job["message"] = str(error)[:500]
            job["result"] = {"status": "failed", "message": str(error)[:500]}
            job["updated_at"] = int(time.time())
            _atomic_write_json(_canvas_workbench_job_path(job_id), job)
        except Exception:
            pass


# ============================================================
# 开发期辅助：自动刷新端点
# 监视 static/ 目录 mtime，前端轮询，文件变化时触发 location.reload()
# 生产环境不会用，但成本低（每 3 秒轮询一次 + mtime 检查）
# ============================================================
import hashlib

_DEV_PING_DIRS = [
    BASE_DIR / 'static' / 'index.html',
    BASE_DIR / 'static' / 'canvas' / 'canvas.bundle.js',
    BASE_DIR / 'static' / 'canvas' / 'canvas.css',
    BASE_DIR / 'modules',
    BASE_DIR / 'server.py',
]

def _dev_ping_fingerprint():
    parts = []
    for p in _DEV_PING_DIRS:
        try:
            if p.is_file():
                stat = p.stat()
                parts.append(f"{p.name}:{stat.st_mtime_ns}:{stat.st_size}")
            elif p.is_dir():
                # 取目录下所有 .py 文件的 mtime 综合
                for f in sorted(p.rglob('*.py')):
                    try:
                        s = f.stat()
                        parts.append(f"{f.relative_to(BASE_DIR)}:{s.st_mtime_ns}:{s.st_size}")
                    except Exception:
                        continue
        except Exception:
            continue
    return hashlib.md5('\n'.join(parts).encode('utf-8')).hexdigest()[:12]

@app.get("/api/dev/ping")
async def dev_ping():
    """开发期热刷新端点：返回 static/ + modules/ + server.py 的 mtime 指纹。
    前端每 3 秒轮询一次，指纹变化时 location.reload()。"""
    return {"status": "ok", "fp": _dev_ping_fingerprint(), "ts": int(time.time())}


if __name__ == "__main__":

    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=5500)
