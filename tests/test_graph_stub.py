import json

from app.graph.task_graph import run_task_graph


def test_graph_stub_returns_succeeded_with_expected_artifacts():
    result = run_task_graph(
        task_id="task-1",
        title="Demo task",
        description="Run the stub graph",
    )

    assert result.status == "SUCCEEDED"
    assert [artifact.type for artifact in result.artifacts] == [
        "INTAKE_SUMMARY",
        "EXPLORE_REPORT",
        "IMPLEMENT_PLAN",
        "VERIFY_RESULT",
        "DELIVERY_REPORT",
    ]
    for artifact in result.artifacts:
        json.dumps(artifact.payload)
