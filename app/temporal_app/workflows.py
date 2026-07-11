from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

SHORT_ACTIVITY_TIMEOUT = timedelta(seconds=30)
GRAPH_ACTIVITY_TIMEOUT = timedelta(minutes=5)
SHORT_RETRY = RetryPolicy(maximum_attempts=5)
GRAPH_RETRY = RetryPolicy(maximum_attempts=3)


@workflow.defn
class TaskWorkflow:
    @workflow.run
    async def run(self, task_id: str) -> dict:
        try:
            await workflow.execute_activity(
                "mark_task_running",
                task_id,
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            plan = await workflow.execute_activity(
                "plan_task_execution",
                task_id,
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            if plan.get("mode") == "pipeline":
                results = []
                for step in plan.get("steps", []):
                    started = await workflow.execute_activity(
                        "start_pipeline_step",
                        args=[task_id, step["step_order"], results],
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    result = await workflow.execute_activity(
                        "run_task_graph_for_workflow_run",
                        args=[task_id, started["workflow_run_id"]],
                        start_to_close_timeout=GRAPH_ACTIVITY_TIMEOUT,
                        retry_policy=GRAPH_RETRY,
                    )
                    result = await workflow.execute_activity(
                        "complete_pipeline_step",
                        result,
                        start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                        retry_policy=SHORT_RETRY,
                    )
                    results.append(result)
                return await workflow.execute_activity(
                    "finalize_pipeline_task",
                    args=[task_id, results],
                    start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                    retry_policy=SHORT_RETRY,
                )

            result = await workflow.execute_activity(
                "run_task_graph",
                task_id,
                start_to_close_timeout=GRAPH_ACTIVITY_TIMEOUT,
                retry_policy=GRAPH_RETRY,
            )
            await workflow.execute_activity(
                "finalize_task",
                result,
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            return result
        except Exception as exc:
            await workflow.execute_activity(
                "mark_task_failed",
                args=[task_id, str(exc)],
                start_to_close_timeout=SHORT_ACTIVITY_TIMEOUT,
                retry_policy=SHORT_RETRY,
            )
            raise
