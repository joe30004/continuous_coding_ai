import asyncio

from temporalio.worker import Worker

from app.config import get_settings
from app.db.schema import init_db
from app.temporal_app.activities import (
    finalize_task,
    mark_task_failed,
    mark_task_running,
    run_task_graph,
)
from app.temporal_app.client import get_temporal_client
from app.temporal_app.workflows import TaskWorkflow


async def main() -> None:
    settings = get_settings()
    init_db(settings.sqlite_path)
    client = await get_temporal_client()
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
        workflows=[TaskWorkflow],
        activities=[mark_task_running, run_task_graph, finalize_task, mark_task_failed],
    )
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
