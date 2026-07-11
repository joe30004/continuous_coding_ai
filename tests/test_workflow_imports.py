import ast
from pathlib import Path


def test_workflow_module_does_not_import_db_or_langgraph():
    workflow_path = Path("app/temporal_app/workflows.py")
    tree = ast.parse(workflow_path.read_text())

    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)

    forbidden_prefixes = ("app.db", "app.graph", "sqlite3", "langgraph")
    assert not [name for name in imports if name.startswith(forbidden_prefixes)]


def test_workflow_module_imports():
    import app.temporal_app.workflows as workflows

    assert workflows.TaskWorkflow is not None
    assert workflows.ProjectAgentWorkflow is not None
