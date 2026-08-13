from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from requirement_planning.agents import PlanningExecutionBudget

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
DurableFinalizer = Callable[[str, str, str, str], object]


@dataclass(frozen=True)
class PlanGenerationJobContext:
    job_id: str
    project_id: str
    work_item_id: str
    budget: PlanningExecutionBudget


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
    budget: PlanningExecutionBudget
    cleanup_allowance_seconds: float
    durable_finalizer: DurableFinalizer | None = None
    status: str = PLAN_GENERATION_STATUS_QUEUED
    stage: str = "queued"
    events: list[PlanGenerationEvent] = field(default_factory=list)
    subscribers: set[asyncio.Queue[PlanGenerationEvent]] = field(default_factory=set)
    result: dict[str, Any] | None = None
    outcome: str | None = None
    error: str | None = None
    task: asyncio.Task[None] | None = None
    worker_task: asyncio.Task[dict[str, Any]] | None = None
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
        total_timeout_seconds: float = 240,
        cleanup_allowance_seconds: float = 13,
        durable_finalizer: DurableFinalizer | None = None,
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
            budget=PlanningExecutionBudget(total_timeout_seconds),
            cleanup_allowance_seconds=max(0.0, float(cleanup_allowance_seconds)),
            durable_finalizer=durable_finalizer,
        )
        self._jobs[job.id] = job
        self._active_by_work_item[active_key] = job.id
        loop = asyncio.get_running_loop()
        job.task = asyncio.create_task(self._run_job(job.id, runner, loop))
        return job

    def get_job(self, job_id: str) -> PlanGenerationJob | None:
        self._cleanup_terminal_jobs()
        return self._jobs.get(job_id)

    def job_response(self, job: PlanGenerationJob) -> dict[str, Any]:
        return {
            "job_id": job.id,
            "status": job.status,
            "stream_url": job.stream_url,
            "outcome": job.outcome,
        }

    def job_status_response(self, job: PlanGenerationJob) -> dict[str, Any]:
        return {
            "job_id": job.id,
            "status": job.status,
            "stream_url": job.stream_url,
            "outcome": job.outcome,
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
                if event.type in {"plan_completed", "plan_degraded", "job_failed"}:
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
        self._emit(
            job,
            "job_started",
            "Plan 生成任务已提交。",
            {**self._budget_data(job), "stage": "running"},
        )
        heartbeat_task = asyncio.create_task(self._heartbeat(job_id))

        def progress_callback(event_type: str, data: dict[str, Any]) -> None:
            message = str(data.get("message") or self._default_message(event_type))
            loop.call_soon_threadsafe(self._emit_by_id, job_id, event_type, message, data)

        context = PlanGenerationJobContext(
            job_id=job.id,
            project_id=job.project_id,
            work_item_id=job.work_item_id,
            budget=job.budget,
        )
        job.worker_task = asyncio.create_task(
            asyncio.to_thread(runner, progress_callback, context)
        )
        try:
            done, _pending = await asyncio.wait(
                {job.worker_task},
                timeout=job.budget.remaining_seconds(),
            )
            if not done:
                await self._stop_job(
                    job,
                    code="total_deadline_exceeded",
                    stage=job.stage,
                    reason="Plan generation exceeded its total execution deadline",
                )
                return
            try:
                result = job.worker_task.result()
            except Exception as exc:
                reason = str(exc) or type(exc).__name__
                await self._run_finalizer(
                    job,
                    code="generation_failed",
                    stage=job.stage,
                    reason=reason,
                )
                self._finish_failed(
                    job,
                    code="generation_failed",
                    stage=job.stage,
                    reason=reason,
                )
            else:
                self._finish_succeeded(job, result)
        except asyncio.CancelledError:
            await self._stop_job(
                job,
                code="service_cancelled",
                stage=job.stage,
                reason="Plan generation service task was cancelled",
            )
            raise
        finally:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task
            active_key = (job.project_id, job.work_item_id)
            if self._active_by_work_item.get(active_key) == job.id:
                self._active_by_work_item.pop(active_key, None)

    async def _stop_job(
        self,
        job: PlanGenerationJob,
        *,
        code: str,
        stage: str,
        reason: str,
    ) -> None:
        if code != "total_deadline_exceeded":
            job.budget.cancel(reason)
        worker_task = job.worker_task
        if worker_task is not None and not worker_task.done():
            done, _pending = await asyncio.wait(
                {worker_task},
                timeout=job.cleanup_allowance_seconds,
            )
            if done:
                try:
                    result = worker_task.result()
                except Exception:
                    pass
                else:
                    self._finish_succeeded(job, result)
                    return
            else:
                worker_task.add_done_callback(self._consume_worker_result)
        finalized = await self._run_finalizer(job, code=code, stage=stage, reason=reason)
        if finalized is False and worker_task is not None and worker_task.done():
            try:
                result = worker_task.result()
            except Exception:
                pass
            else:
                self._finish_succeeded(job, result)
                return
        self._finish_failed(job, code=code, stage=stage, reason=reason)

    async def _run_finalizer(
        self,
        job: PlanGenerationJob,
        *,
        code: str,
        stage: str,
        reason: str,
    ) -> bool | None:
        if job.durable_finalizer is None:
            return None
        try:
            return bool(
                await asyncio.to_thread(
                    job.durable_finalizer,
                    job.id,
                    code,
                    stage,
                    reason,
                )
            )
        except Exception:
            return None

    @staticmethod
    def _consume_worker_result(task: asyncio.Task[dict[str, Any]]) -> None:
        with suppress(Exception, asyncio.CancelledError):
            task.result()

    async def _heartbeat(self, job_id: str) -> None:
        try:
            while True:
                await asyncio.sleep(self._heartbeat_seconds)
                job = self._jobs.get(job_id)
                if job is None or job.is_terminal:
                    return
                elapsed = max(0, int(job.budget.elapsed_seconds()))
                self._emit(
                    job,
                    "heartbeat",
                    f"Plan 仍在生成中，已等待 {elapsed} 秒。",
                    self._budget_data(job),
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
        job.stage = event_type
        payload = {**data, **self._budget_data(job)}
        self._emit(job, event_type, message, payload)

    def _finish_succeeded(self, job: PlanGenerationJob, result: dict[str, Any]) -> bool:
        if job.is_terminal:
            return False
        detail = result.get("detail") if isinstance(result.get("detail"), dict) else result
        job.result = detail
        job.outcome = str(result.get("generation_outcome") or "") or None
        plan_id = (detail.get("plan") or {}).get("id")
        degraded = job.outcome in {"degraded_fallback", "degraded_rule_only"}
        self._emit(
            job,
            "plan_degraded" if degraded else "plan_completed",
            (
                "Plan 已降级保存，请重新生成后再审批。"
                if degraded
                else "Plan 已生成。"
            ),
            {
                **self._budget_data(job),
                "stage": "degraded" if degraded else "completed",
                "plan_id": plan_id,
                "outcome": job.outcome,
                "detail": detail,
            },
        )
        return True

    def _finish_failed(
        self,
        job: PlanGenerationJob,
        *,
        code: str,
        stage: str,
        reason: str,
    ) -> bool:
        if job.is_terminal:
            return False
        if code == "total_deadline_exceeded":
            job.outcome = "timed_out"
        elif code == "service_cancelled":
            job.outcome = "cancelled"
        else:
            job.outcome = "failed"
        job.error = reason
        self._emit(
            job,
            "job_failed",
            "Plan 生成失败。",
            {
                **self._budget_data(job),
                "code": code,
                "stage": stage,
                "outcome": job.outcome,
                "error": reason,
            },
        )
        return True

    @staticmethod
    def _budget_data(job: PlanGenerationJob) -> dict[str, Any]:
        return {
            "status": job.status,
            "stage": job.stage,
            "elapsed_seconds": round(job.budget.elapsed_seconds(), 3),
            "remaining_seconds": round(job.budget.remaining_seconds(), 3),
            "deadline_at": job.budget.deadline_at_iso,
        }

    def _emit(
        self,
        job: PlanGenerationJob,
        event_type: str,
        message: str,
        data: dict[str, Any],
    ) -> None:
        if job.is_terminal:
            return
        if event_type == "job_started":
            job.status = PLAN_GENERATION_STATUS_RUNNING
            job.stage = "running"
        elif event_type in {"plan_completed", "plan_degraded"}:
            job.status = PLAN_GENERATION_STATUS_SUCCEEDED
            job.stage = "degraded" if event_type == "plan_degraded" else "completed"
        elif event_type == "job_failed":
            job.status = PLAN_GENERATION_STATUS_FAILED
            job.stage = str(data.get("stage") or job.stage)
        job.updated_at = datetime.now(UTC)
        payload = dict(data)
        payload["status"] = job.status
        payload.setdefault("stage", job.stage)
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
