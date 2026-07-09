from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@workflow.defn
class TaskWorkflow:
    @workflow.run
    async def run(self, task_id: str) -> dict:
        try:
            await workflow.execute_activity(
                "mark_task_running",
                task_id,
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            result = await workflow.execute_activity(
                "run_task_graph",
                task_id,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            await workflow.execute_activity(
                "finalize_task",
                result,
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            return result
        except Exception as exc:
            await workflow.execute_activity(
                "mark_task_failed",
                args=[task_id, str(exc)],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            raise
