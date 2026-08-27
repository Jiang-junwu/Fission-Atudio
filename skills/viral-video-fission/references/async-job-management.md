# 异步任务管理

## 定位

异步任务管理是公共执行能力之一，负责提交/轮询/恢复/幂等。

## 幂等键

统一幂等键至少包含：
```
run_id + plan_version + shot_id + prompt_hash + refs_hash + provider + params_hash
```

- 相同幂等键的重复请求返回现有 job/task/result
- "重新生成"才创建新版本（需要新的 generation_version）

## 提交

1. `taskId` 与 `client_request_id` 在提交后**立即持久化**
2. POST 超时后**先恢复/查询，不盲目重提**
3. POST 是单次尝试，**绝不重试**

## 轮询

- 有轮询间隔（默认5秒）
- 有最大轮询次数（默认120次）
- 有最长时间（默认900秒）
- 服务重启后可恢复（从持久化记录读取）

## 恢复

`recover_job()` 逻辑：
- terminal `completed` → 返回缓存结果
- terminal `failed` → 返回失败信息
- `submitting` 无 taskId → `submission_unknown`（等待用户显式重提）
- `submitted`/`polling` 有 taskId → GET-only 恢复轮询

## 提交锁

- 前端单镜生成与批量生成必须共享提交锁
- 同一镜头并发点击、重复请求、批量与单镜同时执行，只创建一个后端 job

## 失败处理

- **失败不得回退成原片并标记成功**
- 失败必须有明确的 `failure_reason` 和 `failure_stage`
- 状态为 `failed` / `submission_unknown` / `analysis_failed`
