from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

PLAN_GENERATION_STATUS_QUEUED = "queued"
PLAN_GENERATION_STATUS_RUNNING = "running"
PLAN_GENERATION_STATUS_SUCCEEDED = "succeeded"
PLAN_GENERATION_STATUS_FAILED = "failed"
PLAN_GENERATION_TERMINAL_STATUSES = {
    PLAN_GENERATION_STATUS_SUCCEEDED,
    PLAN_GENERATION_STATUS_FAILED,
}

ProgressCallback = Callable[[str, dict[str, Any]], None]
StreamUrlFactory = Callable[[str], str]


@dataclass(frozen=True)
class PlanGenerationJobContext:
    job_id: str
    project_id: str
    work_item_id: str


PlanGenerationRunner = Callable[[ProgressCallback, PlanGenerationJobContext], dict[str, Any]]


@dataclass(frozen=True)
class PlanGenerationEvent:
    id: int
    type: str
    message: str
    data: dict[str, Any]
    created_at: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "message": self.message,
            "data": self.data,
            "created_at": self.created_at,
        }


@dataclass
class PlanGenerationJob:
    id: str
    project_id: str
    work_item_id: str
    stream_url: str
    status: str = PLAN_GENERATION_STATUS_QUEUED
    events: list[PlanGenerationEvent] = field(default_factory=list)
    subscribers: set[asyncio.Queue[PlanGenerationEvent]] = field(default_factory=set)
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    next_event_id: int = 1

    @property
    def is_terminal(self) -> bool:
        return self.status in PLAN_GENERATION_TERMINAL_STATUSES


class WorkItemPlanGenerationService:
    def __init__(
        self,
        *,
        event_history_limit: int = 200,
        terminal_ttl_seconds: int = 30 * 60,
        heartbeat_seconds: float = 5.0,
    ) -> None:
        self._jobs: dict[str, PlanGenerationJob] = {}
        self._active_by_work_item: dict[tuple[str, str], str] = {}
        self._event_history_limit = event_history_limit
        self._terminal_ttl = timedelta(seconds=terminal_ttl_seconds)
        self._heartbeat_seconds = heartbeat_seconds

    def start_job(
        self,
        *,
        project_id: str,
        work_item_id: str,
        stream_url_factory: StreamUrlFactory,
        runner: PlanGenerationRunner,
    ) -> PlanGenerationJob:
        self._cleanup_terminal_jobs()
        active_key = (project_id, work_item_id)
        active_job_id = self._active_by_work_item.get(active_key)
        if active_job_id is not None:
            active_job = self._jobs.get(active_job_id)
            if active_job is not None and not active_job.is_terminal:
                return active_job

        job_id = str(uuid4())
        job = PlanGenerationJob(
            id=job_id,
            project_id=project_id,
            work_item_id=work_item_id,
            stream_url=stream_url_factory(job_id),
        )
        self._jobs[job.id] = job
        self._active_by_work_item[active_key] = job.id
        loop = asyncio.get_running_loop()
        asyncio.create_task(self._run_job(job.id, runner, loop))
        return job

    def get_job(self, job_id: str) -> PlanGenerationJob | None:
        self._cleanup_terminal_jobs()
        return self._jobs.get(job_id)

    def job_response(self, job: PlanGenerationJob) -> dict[str, Any]:
        return {
            "job_id": job.id,
            "status": job.status,
            "stream_url": job.stream_url,
        }

    def job_status_response(self, job: PlanGenerationJob) -> dict[str, Any]:
        return {
            "job_id": job.id,
            "status": job.status,
            "stream_url": job.stream_url,
            "result": job.result,
            "error": job.error,
        }

    async def stream_events(
        self,
        job_id: str,
        *,
        last_event_id: int | None = None,
    ):
        job = self._jobs[job_id]
        after_id = last_event_id or 0
        queue: asyncio.Queue[PlanGenerationEvent] = asyncio.Queue()
        job.subscribers.add(queue)
        try:
            for event in [event for event in job.events if event.id > after_id]:
                yield self.format_sse(event)
                after_id = event.id
            if job.is_terminal:
                return

            while True:
                event = await queue.get()
                if event.id <= after_id:
                    continue
                yield self.format_sse(event)
                after_id = event.id
                if event.type in {"plan_completed", "job_failed"}:
                    return
        finally:
            job.subscribers.discard(queue)

    @staticmethod
    def format_sse(event: PlanGenerationEvent) -> str:
        payload = json.dumps(event.as_dict(), ensure_ascii=False, separators=(",", ":"))
        return f"id: {event.id}\nevent: {event.type}\ndata: {payload}\n\n"

    async def _run_job(
        self,
        job_id: str,
        runner: PlanGenerationRunner,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        self._emit(job, "job_started", "Plan 生成任务已提交。", {"status": PLAN_GENERATION_STATUS_RUNNING})
        heartbeat_task = asyncio.create_task(self._heartbeat(job_id))

        def progress_callback(event_type: str, data: dict[str, Any]) -> None:
            message = str(data.get("message") or self._default_message(event_type))
            loop.call_soon_threadsafe(self._emit_by_id, job_id, event_type, message, data)

        context = PlanGenerationJobContext(
            job_id=job.id,
            project_id=job.project_id,
            work_item_id=job.work_item_id,
        )
        try:
            result = await asyncio.to_thread(runner, progress_callback, context)
        except Exception as exc:
            job.error = str(exc)
            self._emit(
                job,
                "job_failed",
                "Plan 生成失败。",
                {"status": PLAN_GENERATION_STATUS_FAILED, "error": str(exc)},
            )
        else:
            job.result = result
            plan_id = (result.get("plan") or {}).get("id")
            self._emit(
                job,
                "plan_completed",
                "Plan 已生成。",
                {"status": PLAN_GENERATION_STATUS_SUCCEEDED, "plan_id": plan_id, "detail": result},
            )
        finally:
            heartbeat_task.cancel()
            active_key = (job.project_id, job.work_item_id)
            if self._active_by_work_item.get(active_key) == job.id:
                self._active_by_work_item.pop(active_key, None)

    async def _heartbeat(self, job_id: str) -> None:
        try:
            while True:
                await asyncio.sleep(self._heartbeat_seconds)
                job = self._jobs.get(job_id)
                if job is None or job.is_terminal:
                    return
                elapsed = max(0, int((datetime.now(UTC) - job.created_at).total_seconds()))
                self._emit(
                    job,
                    "heartbeat",
                    f"Plan 仍在生成中，已等待 {elapsed} 秒。",
                    {"status": job.status, "elapsed_seconds": elapsed},
                )
        except asyncio.CancelledError:
            return

    def _emit_by_id(
        self,
        job_id: str,
        event_type: str,
        message: str,
        data: dict[str, Any],
    ) -> None:
        job = self._jobs.get(job_id)
        if job is None or job.is_terminal:
            return
        self._emit(job, event_type, message, data)

    def _emit(
        self,
        job: PlanGenerationJob,
        event_type: str,
        message: str,
        data: dict[str, Any],
    ) -> None:
        if event_type == "job_started":
            job.status = PLAN_GENERATION_STATUS_RUNNING
        elif event_type == "plan_completed":
            job.status = PLAN_GENERATION_STATUS_SUCCEEDED
        elif event_type == "job_failed":
            job.status = PLAN_GENERATION_STATUS_FAILED
        job.updated_at = datetime.now(UTC)
        payload = dict(data)
        payload.setdefault("status", job.status)
        event = PlanGenerationEvent(
            id=job.next_event_id,
            type=event_type,
            message=message,
            data=payload,
            created_at=job.updated_at.isoformat(),
        )
        job.next_event_id += 1
        job.events.append(event)
        if len(job.events) > self._event_history_limit:
            del job.events[: len(job.events) - self._event_history_limit]
        for subscriber in list(job.subscribers):
            subscriber.put_nowait(event)

    def _cleanup_terminal_jobs(self) -> None:
        if not self._jobs:
            return
        cutoff = datetime.now(UTC) - self._terminal_ttl
        for job_id, job in list(self._jobs.items()):
            if not job.is_terminal or job.updated_at >= cutoff:
                continue
            self._jobs.pop(job_id, None)
            active_key = (job.project_id, job.work_item_id)
            if self._active_by_work_item.get(active_key) == job_id:
                self._active_by_work_item.pop(active_key, None)

    @staticmethod
    def _default_message(event_type: str) -> str:
        labels = {
            "work_item_loaded": "已加载 WorkItem。",
            "status_updated": "WorkItem 已进入 planning 状态。",
            "context_started": "正在构建规划上下文。",
            "context_completed": "规划上下文已构建。",
            "rule_analysis_started": "正在执行规则分析和复杂度评分。",
            "rule_analysis_completed": "规则分析和复杂度评分已完成。",
            "complexity_started": "正在调用 Claude CLI 复杂度判断。",
            "complexity_completed": "Claude CLI 复杂度判断已完成。",
            "complexity_failed": "Claude CLI 复杂度判断失败，正在回退到规则规划。",
            "plan_generation_started": "正在调用 Claude CLI 生成拆分 Plan。",
            "plan_generation_completed": "Claude CLI Plan 草稿已返回。",
            "plan_generation_failed": "Claude CLI Plan 生成失败，正在回退到规则规划。",
            "validation_started": "正在校验 Plan。",
            "validation_completed": "Plan 校验完成。",
            "persistence_started": "正在保存 Plan、步骤和审批记录。",
            "persistence_completed": "Plan 已保存。",
        }
        return labels.get(event_type, "Plan 生成状态已更新。")
