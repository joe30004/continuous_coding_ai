import ast
import importlib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = PROJECT_ROOT / "DOCS" / "tasks" / "requirement-planning-architecture-contract.md"
PHASE_00_PATH = (
    PROJECT_ROOT / "DOCS" / "tasks" / "requirement-planning-phase-00-architecture-boundary.md"
)


def _iter_python_files(path: Path):
    if path.is_file():
        yield path
        return
    if not path.exists():
        return
    yield from path.rglob("*.py")


def _imports_in(path: Path) -> list[str]:
    imports: list[str] = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    return imports


def _assert_no_forbidden_imports(path: Path, forbidden_prefixes: tuple[str, ...]) -> None:
    violations: list[str] = []
    for python_file in _iter_python_files(path):
        for import_name in _imports_in(python_file):
            if import_name.startswith(forbidden_prefixes):
                violations.append(f"{python_file.relative_to(PROJECT_ROOT)} imports {import_name}")
    assert not violations


def test_requirement_planning_namespaces_import():
    modules = (
        "requirement_planning",
        "requirement_planning.core",
        "requirement_planning.agents",
        "requirement_planning.adapters",
        "requirement_planning.adapters.claude_cli",
        "app.integrations",
        "app.integrations.requirement_planning",
    )

    for module in modules:
        assert importlib.import_module(module) is not None


def test_architecture_contract_documents_exist_and_define_core_terms():
    assert PHASE_00_PATH.exists()
    assert CONTRACT_PATH.exists()

    contract = CONTRACT_PATH.read_text(encoding="utf-8")
    required_terms = (
        "Requirement / WorkItem",
        "PlanDraft",
        "FinalPlan",
        "ApprovedPlan",
        "Task",
        "TaskPipelineStep",
        "requirement_planning.core",
        "app.integrations.requirement_planning",
    )
    missing_terms = [term for term in required_terms if term not in contract]
    assert not missing_terms


def test_core_package_does_not_import_execution_systems():
    _assert_no_forbidden_imports(
        PROJECT_ROOT / "requirement_planning" / "core",
        (
            "app",
            "sqlite3",
            "temporalio",
            "langgraph",
            "anthropic",
            "subprocess",
            "fastapi",
        ),
    )


def test_agent_runtime_port_does_not_import_concrete_runtimes_or_app():
    _assert_no_forbidden_imports(
        PROJECT_ROOT / "requirement_planning" / "agents",
        (
            "app",
            "anthropic",
            "subprocess",
            "temporalio",
            "sqlite3",
        ),
    )


def test_claude_cli_adapter_does_not_import_task_manager_execution_systems():
    _assert_no_forbidden_imports(
        PROJECT_ROOT / "requirement_planning" / "adapters" / "claude_cli",
        (
            "app.db",
            "app.temporal_app",
            "app.services",
            "app.workflows",
            "app.platform_nodes",
            "sqlite3",
        ),
    )


def test_phase_07_integration_namespace_only_exposes_context_provider_without_execution_imports():
    integration_path = PROJECT_ROOT / "app" / "integrations" / "requirement_planning"
    python_files = sorted(path.name for path in integration_path.glob("*.py"))

    assert python_files == ["__init__.py", "context_provider.py"]
    _assert_no_forbidden_imports(
        integration_path,
        (
            "app.db",
            "app.api",
            "app.services",
            "app.temporal_app",
            "app.workflows",
            "app.platform_nodes",
            "sqlite3",
            "temporalio",
        ),
    )
