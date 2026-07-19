from app.graph import task_graph
from app.platform_nodes.builtins import agent, generic, platform
from app.platform_nodes.registry import EmptyNodeConfig, NodeRegistry


def _legacy_node(node_fn):
    def wrapped(state, _config: EmptyNodeConfig, _runtime: dict):
        return node_fn(state)

    return wrapped


def register_current_graph_nodes(registry: NodeRegistry) -> None:
    registry.register(
        key="builtin:intake",
        stage="INTAKE",
        artifact_type="INTAKE_SUMMARY",
        node_fn=_legacy_node(task_graph.intake),
        output_artifacts=("INTAKE_SUMMARY",),
        title="Intake",
        description="Capture the task requirement and project context.",
        category="Current Graph",
    )
    registry.register(
        key="builtin:explore",
        stage="EXPLORE",
        artifact_type="EXPLORE_REPORT",
        node_fn=_legacy_node(task_graph.explore),
        output_artifacts=("EXPLORE_REPORT",),
        title="Explore",
        description="Record exploration notes for the current task.",
        category="Current Graph",
    )
    registry.register(
        key="builtin:plan",
        stage="PLAN",
        artifact_type="IMPLEMENT_PLAN",
        node_fn=_legacy_node(task_graph.plan),
        output_artifacts=("IMPLEMENT_PLAN",),
        title="Plan",
        description="Create an implementation plan artifact.",
        category="Current Graph",
    )
    registry.register(
        key="builtin:verify",
        stage="VERIFY",
        artifact_type="VERIFY_RESULT",
        node_fn=_legacy_node(task_graph.verify),
        output_artifacts=("VERIFY_RESULT",),
        title="Verify",
        description="Run the project verification command when configured.",
        category="Current Graph",
    )
    registry.register(
        key="builtin:deliver",
        stage="DELIVER",
        artifact_type="DELIVERY_REPORT",
        node_fn=_legacy_node(task_graph.deliver),
        output_artifacts=("DELIVERY_REPORT",),
        title="Deliver",
        description="Summarize the final task graph status.",
        category="Current Graph",
    )
    registry.register(
        key="builtin:write_files",
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        node_fn=generic.write_files,
        config_schema=generic.WriteFilesConfig,
        capabilities=("filesystem.write",),
        side_effect_level="write",
        output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
        title="Write files",
        description="Write project files after permission and diff-preview checks.",
        category="Artifacts",
    )
    registry.register(
        key="builtin:apply_patch",
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        node_fn=generic.apply_patch,
        config_schema=generic.ApplyPatchConfig,
        capabilities=("filesystem.write",),
        side_effect_level="write",
        output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
        title="Apply patch",
        description="Apply a unified diff to permitted project files.",
        category="Artifacts",
    )
    registry.register(
        key="builtin:run_command",
        stage="VERIFY",
        artifact_type="COMMAND_OUTPUT",
        node_fn=generic.run_command,
        config_schema=generic.RunCommandConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("COMMAND_OUTPUT",),
        title="Run command",
        description="Run an allowlisted command with captured output.",
        category="Verification",
    )
    registry.register(
        key="builtin:agent_implement",
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        node_fn=agent.agent_implement,
        config_schema=agent.AgentImplementConfig,
        capabilities=("llm.call",),
        side_effect_level="external",
        output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
        title="Agent implement",
        description="Ask the configured agent backend for a patch proposal without writing files.",
        category="Agent",
    )
    registry.register(
        key="builtin:agent_implement_cli",
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        node_fn=agent.agent_implement_cli,
        config_schema=agent.AgentImplementCliConfig,
        capabilities=("llm.call", "process.exec"),
        side_effect_level="external",
        output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
        title="Agent implement CLI",
        description="Ask a local agent CLI for a patch proposal without writing files.",
        category="Agent",
    )
    registry.register(
        key="builtin:requirement_breakdown",
        stage="PLAN",
        artifact_type="REQUIREMENT_PACKAGE",
        node_fn=agent.requirement_breakdown,
        config_schema=agent.RequirementBreakdownConfig,
        capabilities=("llm.call",),
        side_effect_level="external",
        output_artifacts=("REQUIREMENT_PACKAGE",),
        title="Requirement breakdown",
        description="Ask the configured agent backend to turn a request into a requirement package.",
        category="Agent",
    )
    registry.register(
        key="builtin:agent_plan",
        stage="PLAN",
        artifact_type="IMPLEMENTATION_PLAN",
        node_fn=agent.agent_plan,
        config_schema=agent.AgentPlanConfig,
        capabilities=("llm.call",),
        side_effect_level="external",
        output_artifacts=("IMPLEMENTATION_PLAN",),
        title="Agent plan",
        description="Ask the configured agent backend to produce a reviewable implementation plan.",
        category="Agent",
    )
    registry.register(
        key="builtin:agent_implement_in_worktree",
        stage="IMPLEMENT",
        artifact_type="IMPLEMENT_RESULT",
        node_fn=agent.agent_implement_in_worktree,
        config_schema=agent.AgentImplementInWorktreeConfig,
        capabilities=("llm.call", "filesystem.write"),
        side_effect_level="external",
        output_artifacts=("DIFF_PREVIEW", "IMPLEMENT_RESULT"),
        title="Agent implement in worktree",
        description="Ask the configured agent backend for a patch and apply it inside an isolated worktree.",
        category="Agent",
    )
    registry.register(
        key="builtin:diff_summary",
        stage="IMPLEMENT",
        artifact_type="DIFF_SUMMARY",
        node_fn=agent.diff_summary,
        config_schema=agent.DiffSummaryConfig,
        output_artifacts=("DIFF_SUMMARY",),
        title="Diff summary",
        description="Summarize agent implementation diff for verification and review stages.",
        category="Agent",
    )
    registry.register(
        key="builtin:diff_review_package",
        stage="VERIFY",
        artifact_type="DIFF_REVIEW_PACKAGE",
        node_fn=platform.diff_review_package,
        config_schema=platform.DiffReviewPackageConfig,
        output_artifacts=("DIFF_REVIEW_PACKAGE",),
        title="Diff review package",
        description="Build a human-reviewable package from diff and verification artifacts.",
        category="Verification",
    )
    registry.register(
        key="builtin:patch_set",
        stage="IMPLEMENT",
        artifact_type="PATCH_SET",
        node_fn=platform.patch_set,
        config_schema=platform.PatchSetConfig,
        output_artifacts=("PATCH_SET",),
        title="PatchSet",
        description="Package implementation diff, affected paths, verification, and spec references for integration.",
        category="Artifacts",
    )
    registry.register(
        key="builtin:integration_arbiter",
        stage="VERIFY",
        artifact_type="INTEGRATION_ARBITER_REPORT",
        node_fn=platform.integration_arbiter,
        config_schema=platform.IntegrationArbiterConfig,
        output_artifacts=("INTEGRATION_ARBITER_REPORT",),
        title="Integration Arbiter",
        description="Validate upstream PatchSets and produce semi-automatic integration guidance.",
        category="Integration",
    )
    registry.register(
        key="builtin:delivery_report",
        stage="DELIVER",
        artifact_type="DELIVERY_REPORT",
        node_fn=platform.delivery_report,
        config_schema=platform.DeliveryReportConfig,
        output_artifacts=("DELIVERY_REPORT",),
        title="Delivery report",
        description="Summarize requirements, implementation, verification, approvals, and delivery results.",
        category="Delivery",
    )
    registry.register(
        key="builtin:noop",
        stage="PLAN",
        artifact_type="NOOP_RESULT",
        node_fn=platform.noop,
        config_schema=platform.NoopConfig,
        output_artifacts=("NOOP_RESULT",),
        title="No-op",
        description="Record a no-op checkpoint artifact.",
        category="Control",
    )
    registry.register(
        key="builtin:switch",
        stage="PLAN",
        artifact_type="SWITCH_RESULT",
        node_fn=platform.switch,
        config_schema=platform.SwitchConfig,
        output_artifacts=("SWITCH_RESULT",),
        title="Switch checkpoint",
        description="Record switch intent without changing serial execution.",
        category="Control",
    )
    registry.register(
        key="builtin:join",
        stage="PLAN",
        artifact_type="JOIN_RESULT",
        node_fn=platform.join,
        config_schema=platform.JoinConfig,
        output_artifacts=("JOIN_RESULT",),
        title="Join checkpoint",
        description="Record join intent without fan-in execution.",
        category="Control",
    )
    registry.register(
        key="builtin:map",
        stage="PLAN",
        artifact_type="MAP_RESULT",
        node_fn=platform.map_items,
        config_schema=platform.MapConfig,
        output_artifacts=("MAP_RESULT",),
        title="Map checkpoint",
        description="Record map intent without dynamic fan-out.",
        category="Control",
    )
    registry.register(
        key="builtin:suspend",
        stage="PLAN",
        artifact_type="SUSPEND_REQUEST",
        node_fn=platform.suspend,
        config_schema=platform.SuspendConfig,
        output_artifacts=("SUSPEND_REQUEST",),
        title="Suspend request",
        description="Record a suspend request without pausing execution.",
        category="Control",
    )
    registry.register(
        key="builtin:manual_approval",
        stage="PLAN",
        artifact_type="MANUAL_APPROVAL_REQUEST",
        node_fn=platform.manual_approval,
        config_schema=platform.ManualApprovalConfig,
        output_artifacts=("MANUAL_APPROVAL_REQUEST",),
        title="Manual approval",
        description="Record an approval checkpoint; approved=false fails the node.",
        category="Control",
    )
    registry.register(
        key="builtin:human_gate",
        stage="PLAN",
        artifact_type="HUMAN_GATE_REQUEST",
        node_fn=platform.human_gate,
        config_schema=platform.HumanGateConfig,
        output_artifacts=("HUMAN_GATE_REQUEST",),
        title="Human gate",
        description="Record a blocking human decision request for the task workflow.",
        category="Control",
    )
    registry.register(
        key="builtin:debug",
        stage="VERIFY",
        artifact_type="DEBUG_INFO",
        node_fn=platform.debug,
        config_schema=platform.DebugConfig,
        output_artifacts=("DEBUG_INFO",),
        title="Debug info",
        description="Emit a redacted task and artifact snapshot.",
        category="Verification",
    )
    registry.register(
        key="builtin:http_request",
        stage="IMPLEMENT",
        artifact_type="HTTP_RESPONSE",
        node_fn=platform.http_request,
        config_schema=platform.HttpRequestConfig,
        capabilities=("network.http",),
        side_effect_level="external",
        output_artifacts=("HTTP_RESPONSE",),
        title="HTTP request",
        description="Make a permission-gated HTTP request and record the response.",
        category="Network",
    )
    registry.register(
        key="builtin:git_checkout",
        stage="IMPLEMENT",
        artifact_type="GIT_CHECKOUT_RESULT",
        node_fn=platform.git_checkout,
        config_schema=platform.GitCheckoutConfig,
        capabilities=("process.exec", "filesystem.write"),
        side_effect_level="command",
        output_artifacts=("GIT_CHECKOUT_RESULT",),
        title="Git checkout",
        description="Checkout selected paths from a git ref using an allowlisted command.",
        category="Git",
    )
    registry.register(
        key="builtin:git_worktree_create",
        stage="IMPLEMENT",
        artifact_type="WORKTREE_CREATED",
        node_fn=platform.git_worktree_create,
        config_schema=platform.GitWorktreeCreateConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("WORKTREE_CREATED",),
        title="Git worktree create",
        description="Create an isolated Git worktree and feature branch for the task.",
        category="Git",
    )
    registry.register(
        key="builtin:git_merge_worktree_branch",
        stage="DELIVER",
        artifact_type="MERGE_RESULT",
        node_fn=platform.git_merge_worktree_branch,
        config_schema=platform.GitMergeWorktreeBranchConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("MERGE_RESULT",),
        title="Git merge worktree branch",
        description="Merge a committed worktree feature branch into the target branch.",
        category="Git",
    )
    registry.register(
        key="builtin:git_commit",
        stage="DELIVER",
        artifact_type="GIT_COMMIT_CREATED",
        node_fn=platform.git_commit,
        config_schema=platform.GitCommitConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("GIT_COMMIT_CREATED",),
        title="Git commit",
        description="Commit changes in the selected repository or worktree.",
        category="Git",
    )
    registry.register(
        key="builtin:create_pr",
        stage="DELIVER",
        artifact_type="PR_RESULT",
        node_fn=platform.create_pr,
        config_schema=platform.CreatePrConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("PR_RESULT",),
        title="Create PR",
        description="Create a pull request from the current branch and emit a PR link.",
        category="Git",
    )
    registry.register(
        key="builtin:upload_artifact",
        stage="IMPLEMENT",
        artifact_type="ARTIFACT_UPLOAD_RESULT",
        node_fn=platform.upload_artifact,
        config_schema=platform.UploadArtifactConfig,
        capabilities=("filesystem.read",),
        side_effect_level="read",
        output_artifacts=("ARTIFACT_UPLOAD_RESULT",),
        title="Upload artifact",
        description="Read a permitted project file into a workflow artifact.",
        category="Artifacts",
    )
    registry.register(
        key="builtin:download_artifact",
        stage="IMPLEMENT",
        artifact_type="ARTIFACT_DOWNLOAD_RESULT",
        node_fn=platform.download_artifact,
        config_schema=platform.DownloadArtifactConfig,
        capabilities=("filesystem.write",),
        side_effect_level="write",
        output_artifacts=("ARTIFACT_DOWNLOAD_RESULT",),
        title="Download artifact",
        description="Write selected artifact payload data to a permitted project file.",
        category="Artifacts",
    )
    registry.register(
        key="builtin:run_verify",
        stage="VERIFY",
        artifact_type="VERIFY_RESULT",
        node_fn=platform.run_verify,
        config_schema=platform.RunVerifyConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("VERIFY_RESULT",),
        title="Run verify",
        description="Run the project verification command.",
        category="Verification",
    )
    registry.register(
        key="builtin:run_tests",
        stage="VERIFY",
        artifact_type="TEST_RESULT",
        node_fn=platform.run_tests,
        config_schema=platform.RunTestsConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("TEST_RESULT",),
        title="Run tests",
        description="Run the configured or default test command.",
        category="Verification",
    )
    registry.register(
        key="builtin:run_lint",
        stage="VERIFY",
        artifact_type="LINT_RESULT",
        node_fn=platform.run_lint,
        config_schema=platform.RunLintConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("LINT_RESULT",),
        title="Run lint",
        description="Run the configured or default lint command.",
        category="Verification",
    )
    registry.register(
        key="builtin:run_typecheck",
        stage="VERIFY",
        artifact_type="TYPECHECK_RESULT",
        node_fn=platform.run_typecheck,
        config_schema=platform.RunTypecheckConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=("TYPECHECK_RESULT",),
        title="Run typecheck",
        description="Run the configured or default typecheck command.",
        category="Verification",
    )
    registry.register(
        key="builtin:verification_autofix",
        stage="VERIFY",
        artifact_type="VERIFY_RESULT",
        node_fn=platform.verification_autofix,
        config_schema=platform.VerificationAutofixConfig,
        capabilities=("process.exec",),
        side_effect_level="command",
        output_artifacts=(
            "VERIFY_RESULT",
            "FAILURE_ANALYSIS",
            "FIX_ATTEMPT_LOG",
            "HUMAN_GATE_REQUEST",
        ),
        title="Verification autofix",
        description="Run verification and request human intervention when it fails.",
        category="Verification",
    )
    registry.register(
        key="builtin:agent_review",
        stage="VERIFY",
        artifact_type="AGENT_REVIEW_RESULT",
        node_fn=agent.agent_review,
        config_schema=agent.AgentReviewConfig,
        capabilities=("llm.call",),
        side_effect_level="external",
        output_artifacts=("AGENT_REVIEW_RESULT",),
        title="Agent review",
        description="Ask the configured agent backend for a read-only review report.",
        category="Agent",
    )


def build_default_registry() -> NodeRegistry:
    registry = NodeRegistry()
    register_current_graph_nodes(registry)
    return registry
