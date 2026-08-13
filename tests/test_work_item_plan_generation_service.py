import asyncio
import threading

import pytest

from app.services.work_item_plan_generation import WorkItemPlanGenerationService
from requirement_planning.agents import (
    PlanningAgentCancelledError,
    PlanningAgentDeadlineExceededError,
)


@pytest.mark.asyncio
async def test_watchdog_finalizes_once_and_ignores_late_progress():
    service = WorkItemPlanGenerationService(heartbeat_seconds=0.005)
    started = threading.Event()
    release = threading.Event()
    contexts = []
    finalizer_calls = []

    def runner(progress, context):
        contexts.append(context)
        progress("context_started", {})
        started.set()
        assert release.wait(2)
        progress("persistence_completed", {"plan_id": "late-plan"})
        return {"plan": {"id": "late-plan"}}

    def finalizer(job_id, code, stage, reason):
        finalizer_calls.append((job_id, code, stage, reason))
        return True

    job = service.start_job(
        project_id="project",
        work_item_id="work-item",
        stream_url_factory=lambda job_id: f"/jobs/{job_id}/events",
        runner=runner,
        total_timeout_seconds=0.03,
        cleanup_allowance_seconds=0,
        durable_finalizer=finalizer,
    )

    assert await asyncio.to_thread(started.wait, 1)
    assert job.task is not None
    await job.task
    assert job.status == "failed"
    assert job.outcome == "timed_out"
    assert job.budget.cancellation_reason is None
    assert len(finalizer_calls) == 1
    assert finalizer_calls[0][0] == job.id
    assert finalizer_calls[0][1] == "total_deadline_exceeded"
    assert [event.type for event in job.events].count("job_failed") == 1
    assert not [event for event in job.events if event.type == "plan_completed"]
    heartbeat = next(event for event in job.events if event.type == "heartbeat")
    assert {"status", "stage", "elapsed_seconds", "remaining_seconds", "deadline_at"} <= heartbeat.data.keys()

    release.set()
    assert job.worker_task is not None
    await job.worker_task
    await asyncio.sleep(0)
    assert job.status == "failed"
    assert [event.type for event in job.events].count("job_failed") == 1
    assert not [event for event in job.events if event.type in {"plan_completed", "persistence_completed"}]
    assert contexts[0].budget is job.budget


@pytest.mark.asyncio
async def test_total_deadline_cleanup_allows_degraded_fallback_result():
    service = WorkItemPlanGenerationService(heartbeat_seconds=1)
    started = threading.Event()
    observed_deadline = []

    def runner(_progress, context):
        started.set()
        while context.budget.remaining_seconds() > 0:
            pass
        try:
            context.budget.raise_if_stopped()
        except PlanningAgentDeadlineExceededError as exc:
            observed_deadline.append(str(exc))
        except PlanningAgentCancelledError as exc:  # pragma: no cover - assertion path
            pytest.fail(f"deadline path cancelled budget: {exc}")
        return {
            "generation_outcome": "degraded_fallback",
            "detail": {"plan": {"id": "deadline-fallback-plan"}},
        }

    job = service.start_job(
        project_id="project",
        work_item_id="work-item",
        stream_url_factory=lambda job_id: f"/jobs/{job_id}/events",
        runner=runner,
        total_timeout_seconds=0.03,
        cleanup_allowance_seconds=0.2,
    )

    assert await asyncio.to_thread(started.wait, 1)
    assert job.task is not None
    await job.task
    assert observed_deadline == ["planning job exceeded its total execution deadline"]
    assert job.budget.cancellation_reason is None
    assert job.status == "succeeded"
    assert job.stage == "degraded"
    assert job.outcome == "degraded_fallback"
    assert job.result == {"plan": {"id": "deadline-fallback-plan"}}
    assert [event.type for event in job.events].count("plan_degraded") == 1
    assert not [event for event in job.events if event.type == "job_failed"]


@pytest.mark.asyncio
async def test_worker_success_during_cleanup_wins_over_watchdog_failure():
    service = WorkItemPlanGenerationService(heartbeat_seconds=1)
    started = threading.Event()

    def runner(_progress, context):
        started.set()
        while context.budget.remaining_seconds() > 0:
            pass
        return {"plan": {"id": "committed-plan"}}

    finalizer_calls = []

    def finalizer(*args):
        finalizer_calls.append(args)
        return False

    job = service.start_job(
        project_id="project",
        work_item_id="work-item",
        stream_url_factory=lambda job_id: f"/jobs/{job_id}/events",
        runner=runner,
        total_timeout_seconds=0.03,
        cleanup_allowance_seconds=0.2,
        durable_finalizer=finalizer,
    )

    assert await asyncio.to_thread(started.wait, 1)
    assert job.task is not None
    await job.task
    assert job.status == "succeeded"
    assert job.result == {"plan": {"id": "committed-plan"}}
    assert [event.type for event in job.events].count("plan_completed") == 1
    assert not [event for event in job.events if event.type == "job_failed"]
    assert finalizer_calls == []


@pytest.mark.asyncio
async def test_degraded_result_emits_terminal_plan_degraded_event():
    service = WorkItemPlanGenerationService(heartbeat_seconds=1)

    def runner(_progress, _context):
        return {
            "generation_outcome": "degraded_fallback",
            "detail": {"plan": {"id": "degraded-plan"}},
        }

    job = service.start_job(
        project_id="project",
        work_item_id="work-item",
        stream_url_factory=lambda job_id: f"/jobs/{job_id}/events",
        runner=runner,
    )

    assert job.task is not None
    await job.task
    assert job.status == "succeeded"
    assert job.stage == "degraded"
    assert job.outcome == "degraded_fallback"
    assert job.result == {"plan": {"id": "degraded-plan"}}
    assert [event.type for event in job.events].count("plan_degraded") == 1
    assert not [event for event in job.events if event.type == "plan_completed"]
    terminal = job.events[-1]
    assert terminal.data["outcome"] == "degraded_fallback"
    assert terminal.data["plan_id"] == "degraded-plan"


@pytest.mark.asyncio
async def test_runner_failure_uses_durable_finalizer():
    service = WorkItemPlanGenerationService(heartbeat_seconds=1)
    finalizer_calls = []

    def runner(_progress, _context):
        raise RuntimeError("generation broke")

    def finalizer(job_id, code, stage, reason):
        finalizer_calls.append((job_id, code, stage, reason))
        return True

    job = service.start_job(
        project_id="project",
        work_item_id="work-item",
        stream_url_factory=lambda job_id: f"/jobs/{job_id}/events",
        runner=runner,
        durable_finalizer=finalizer,
    )

    assert job.task is not None
    await job.task
    assert job.status == "failed"
    assert job.error == "generation broke"
    assert job.outcome == "failed"
    assert len(finalizer_calls) == 1
    assert finalizer_calls[0][1:] == ("generation_failed", "running", "generation broke")
    assert [event.type for event in job.events].count("job_failed") == 1
