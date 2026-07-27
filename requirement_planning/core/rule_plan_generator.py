from typing import Any

from .localization import PlanningMessages, planning_messages, resolve_planning_language
from .predictions import AUTOMATION_IMPACT_HINTS_KEY, AUTOMATION_IMPACT_HINTS_SCHEMA_VERSION
from .strategy_selector import select_strategy
from .types import (
    ComplexityAssessment,
    DeliveryPhaseDraft,
    HumanGateDraft,
    PlanDecomposition,
    PlanDraft,
    PlanStepDraft,
    ProcessPhaseDraft,
    RequirementAnalysis,
    RequirementInput,
)


def _criteria(analysis: RequirementAnalysis, messages: PlanningMessages) -> list[str]:
    return list(analysis.acceptance_criteria or [messages.default_acceptance_criteria])


def _step(
    index: int,
    title: str,
    description: str,
    expected_output: str,
    analysis: RequirementAnalysis,
    messages: PlanningMessages,
    *,
    delivery_phase_id: str | None = None,
    process_phase_id: str | None = None,
    dependencies: list[str] | None = None,
    risk_level: str = "low",
    human_gate_required: bool = False,
    metadata: dict[str, object] | None = None,
) -> PlanStepDraft:
    return PlanStepDraft(
        id=f"step-{index}",
        title=title,
        description=description,
        order=index,
        expected_output=expected_output,
        acceptance_criteria=_criteria(analysis, messages),
        dependencies=list(dependencies or []),
        delivery_phase_id=delivery_phase_id,
        process_phase_id=process_phase_id,
        affected_areas=list(analysis.suggested_context_needs),
        verification_strategy=[messages.default_verification_strategy],
        risk_level=risk_level,  # type: ignore[arg-type]
        human_gate_required=human_gate_required,
        metadata=dict(metadata or {}),
    )


def _process_phases(
    messages: PlanningMessages,
    delivery_phase_id: str | None = None,
    *,
    start: int = 1,
) -> list[ProcessPhaseDraft]:
    return [
        ProcessPhaseDraft(
            id=f"process-{start + index}",
            delivery_phase_id=delivery_phase_id,
            name=name,
            order=index + 1,
            goal=messages.process_phase_goal_template.format(name=name),
        )
        for index, name in enumerate(messages.process_phase_names)
    ]


def _xs_steps(analysis: RequirementAnalysis, messages: PlanningMessages) -> list[PlanStepDraft]:
    return [
        _step(
            1,
            messages.xs_title,
            analysis.normalized_goal,
            messages.xs_expected_output,
            analysis,
            messages,
        )
    ]


def _s_steps(analysis: RequirementAnalysis, messages: PlanningMessages) -> list[PlanStepDraft]:
    return [
        _step(
            1,
            messages.s_confirm_title,
            messages.s_confirm_description,
            messages.s_confirm_expected_output,
            analysis,
            messages,
        ),
        _step(
            2,
            messages.s_implement_title,
            messages.s_implement_description,
            messages.s_implement_expected_output,
            analysis,
            messages,
            dependencies=["step-1"],
        ),
        _step(
            3,
            messages.s_verify_title,
            messages.s_verify_description,
            messages.s_verify_expected_output,
            analysis,
            messages,
            dependencies=["step-2"],
        ),
    ]


_FRONTEND_TERMS = (
    "frontend",
    "front-end",
    "ui",
    "browser",
    "page",
    "component",
    "route shell",
    "renderer",
    "前端",
    "页面",
    "组件",
    "按钮",
)

_FRONTEND_MANIFESTS = (
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/yarn.lock",
    "frontend/pnpm-lock.yaml",
)


def _analysis_text(analysis: RequirementAnalysis) -> str:
    parts = [
        analysis.normalized_goal,
        *analysis.in_scope,
        *analysis.acceptance_criteria,
        *analysis.risk_signals,
        *analysis.suggested_context_needs,
    ]
    return "\n".join(str(part) for part in parts if part).lower()


def _is_frontend_requirement(analysis: RequirementAnalysis) -> bool:
    text = _analysis_text(analysis)
    return any(term in text for term in _FRONTEND_TERMS)


def _hint_path(path: str, *, area: str = "frontend", reason: str = "Medium frontend contract-first decomposition.") -> dict[str, Any]:
    return {
        "path": path,
        "area": area,
        "source": "rule_generator",
        "confidence": 0.75,
        "reason": reason,
    }


def _frontend_automation_hints(
    *,
    role: str,
    affected_paths: list[str],
    owned_paths: list[str] | None = None,
    read_only_paths: list[str] | None = None,
    must_not_modify: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "schemaVersion": AUTOMATION_IMPACT_HINTS_SCHEMA_VERSION,
        "taskSplit": {
            "recommended": True,
            "reason": "Medium frontend work is decomposed into contract-first parallel packages.",
            "max_parallel_tasks": 4,
            "maxParallelTasks": 4,
            "suggested_task_type": "multi_task",
            "suggestedTaskType": "multi_task",
            "source": "rule_generator",
            "confidence": 0.75,
        },
        "affectedAreas": [
            {
                "area": "frontend",
                "source": "rule_generator",
                "confidence": 0.75,
                "reason": "Medium frontend contract-first decomposition.",
            }
        ],
        "affectedPaths": [_hint_path(path) for path in affected_paths],
        "ownedPaths": list(owned_paths or []),
        "readOnlyPaths": list(read_only_paths or []),
        "mustNotModify": list(must_not_modify or _FRONTEND_MANIFESTS),
        "resourceLockHints": [],
        "requiredCapabilities": [],
        "verificationStrategy": [],
        "verificationHints": [],
        "conflicts": [],
        "requiresHumanReview": False,
        "sources": ["rule_generator"],
        "parallelizable": role in {"implementation", "verification"},
        "parallelizationRationale": "Contract-first frontend package with explicit path ownership boundaries.",
    }


def _frontend_metadata(
    role: str,
    *,
    affected_paths: list[str],
    owned_paths: list[str] | None = None,
    read_only_paths: list[str] | None = None,
    must_not_modify: list[str] | None = None,
) -> dict[str, object]:
    return {
        "workPackageRole": role,
        AUTOMATION_IMPACT_HINTS_KEY: _frontend_automation_hints(
            role=role,
            affected_paths=affected_paths,
            owned_paths=owned_paths,
            read_only_paths=read_only_paths,
            must_not_modify=must_not_modify,
        ),
    }


def _m_frontend_parallel_decomposition(analysis: RequirementAnalysis, messages: PlanningMessages) -> PlanDecomposition:
    phases = _process_phases(messages)
    implementation_step_ids = ["step-2", "step-3", "step-4", "step-5"]
    steps = [
        _step(
            1,
            "冻结前端共享契约" if messages.default_acceptance_criteria.startswith("已") else "Freeze frontend shared contract",
            "定义验收边界、接口草图、状态模型和并行实现包之间的 owned/read-only 路径边界。",
            "已形成可供 route shell、状态逻辑、渲染组件和测试骨架并行使用的共享契约。",
            analysis,
            messages,
            process_phase_id="process-2",
            metadata=_frontend_metadata(
                "contract",
                affected_paths=["DOCS/implementation-contracts/frontend-workitem.md", "frontend/src/**"],
                owned_paths=["DOCS/implementation-contracts/frontend-workitem.md"],
                read_only_paths=["frontend/src/**"],
            ),
        ),
        _step(
            2,
            "实现前端路由与页面外壳" if messages.default_acceptance_criteria.startswith("已") else "Implement frontend route and page shell",
            "搭建页面/路由外壳和入口组件，遵守共享契约，不修改状态引擎、渲染细节或依赖清单。",
            "页面外壳可挂载并暴露约定的 contract integration points。",
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-1"],
            risk_level="medium",
            metadata=_frontend_metadata(
                "implementation",
                affected_paths=["frontend/src/routes/**", "frontend/src/pages/**", "frontend/src/app/**"],
                owned_paths=["frontend/src/routes/**", "frontend/src/pages/**", "frontend/src/app/**"],
                read_only_paths=["DOCS/implementation-contracts/frontend-workitem.md", "frontend/src/components/**", "frontend/src/state/**"],
            ),
        ),
        _step(
            3,
            "实现前端状态与交互逻辑" if messages.default_acceptance_criteria.startswith("已") else "Implement frontend state and interaction logic",
            "实现客户端状态、hooks、交互模型和数据适配，遵守共享契约，不依赖其他实现包完成。",
            "状态和交互逻辑按契约提供稳定接口，可被页面和渲染组件集成。",
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-1"],
            risk_level="medium",
            metadata=_frontend_metadata(
                "implementation",
                affected_paths=["frontend/src/state/**", "frontend/src/hooks/**", "frontend/src/lib/**"],
                owned_paths=["frontend/src/state/**", "frontend/src/hooks/**", "frontend/src/lib/**"],
                read_only_paths=["DOCS/implementation-contracts/frontend-workitem.md", "frontend/src/routes/**", "frontend/src/components/**"],
            ),
        ),
        _step(
            4,
            "实现前端组件与渲染骨架" if messages.default_acceptance_criteria.startswith("已") else "Implement frontend components and renderer scaffold",
            "实现组件、渲染骨架和展示层结构，遵守共享契约，不修改路由外壳、状态引擎或依赖清单。",
            "组件和渲染骨架可通过契约接入页面与状态逻辑。",
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-1"],
            risk_level="medium",
            metadata=_frontend_metadata(
                "implementation",
                affected_paths=["frontend/src/components/**", "frontend/src/renderers/**", "frontend/src/styles/**"],
                owned_paths=["frontend/src/components/**", "frontend/src/renderers/**", "frontend/src/styles/**"],
                read_only_paths=["DOCS/implementation-contracts/frontend-workitem.md", "frontend/src/routes/**", "frontend/src/state/**"],
            ),
        ),
        _step(
            5,
            "补充前端测试骨架" if messages.default_acceptance_criteria.startswith("已") else "Add frontend test skeleton",
            "根据共享契约补充单元、组件或端到端测试骨架，可与实现包并行准备。",
            "测试骨架覆盖契约中的关键验收路径，并等待最终集成验证。",
            analysis,
            messages,
            process_phase_id="process-4",
            dependencies=["step-1"],
            metadata=_frontend_metadata(
                "verification",
                affected_paths=["frontend/src/**/*.test.*", "frontend/tests/**", "frontend/e2e/**"],
                owned_paths=["frontend/src/**/*.test.*", "frontend/tests/**", "frontend/e2e/**"],
                read_only_paths=["DOCS/implementation-contracts/frontend-workitem.md", "frontend/src/routes/**", "frontend/src/state/**", "frontend/src/components/**"],
            ),
        ),
        _step(
            6,
            "集成并验证前端交付" if messages.default_acceptance_criteria.startswith("已") else "Integrate and verify frontend delivery",
            "集成并验证并行实现包，确认路由、状态、渲染组件和测试骨架协同满足验收标准。",
            "前端交付完成最终集成和验证，必要的修复已回流到对应 owned path。",
            analysis,
            messages,
            process_phase_id="process-4",
            dependencies=implementation_step_ids,
            metadata=_frontend_metadata(
                "integration",
                affected_paths=["frontend/src/**", "frontend/tests/**", "frontend/e2e/**"],
                owned_paths=[],
                read_only_paths=["frontend/src/**", "frontend/tests/**", "frontend/e2e/**", "DOCS/implementation-contracts/frontend-workitem.md"],
            ),
        ),
    ]
    return PlanDecomposition(strategy="process_phase", process_phases=phases, steps=steps)


def _m_decomposition(analysis: RequirementAnalysis, messages: PlanningMessages) -> PlanDecomposition:
    phases = _process_phases(messages)
    steps = [
        _step(
            1,
            messages.m_analyze_title,
            messages.m_analyze_description,
            messages.m_analyze_expected_output,
            analysis,
            messages,
            process_phase_id="process-1",
            metadata={"workPackageRole": "contract"},
        ),
        _step(
            2,
            messages.m_implement_title,
            messages.m_implement_description,
            messages.m_implement_expected_output,
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-1"],
            risk_level="medium",
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            3,
            messages.m_verify_title,
            messages.m_verify_description,
            messages.m_verify_expected_output,
            analysis,
            messages,
            process_phase_id="process-4",
            dependencies=["step-1"],
            metadata={"workPackageRole": "verification"},
        ),
        _step(
            4,
            messages.l_verify_delivery_title,
            messages.l_verify_delivery_description,
            messages.l_verify_delivery_expected_output,
            analysis,
            messages,
            process_phase_id="process-4",
            dependencies=["step-2", "step-3"],
            metadata={"workPackageRole": "integration"},
        ),
    ]
    return PlanDecomposition(strategy="process_phase", process_phases=phases, steps=steps)


def _l_decomposition(analysis: RequirementAnalysis, messages: PlanningMessages) -> PlanDecomposition:
    delivery = [
        DeliveryPhaseDraft("delivery-1", messages.l_mvp_name, 1, messages.l_mvp_goal, _criteria(analysis, messages)),
        DeliveryPhaseDraft("delivery-2", messages.l_enhancement_name, 2, messages.l_enhancement_goal, _criteria(analysis, messages)),
    ]
    phases = _process_phases(messages, "delivery-1", start=1) + _process_phases(messages, "delivery-2", start=5)
    steps = [
        _step(
            1,
            messages.l_analyze_mvp_title,
            messages.l_analyze_mvp_description,
            messages.l_analyze_mvp_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-1",
            process_phase_id="process-1",
            metadata={"workPackageRole": "contract"},
        ),
        _step(
            2,
            messages.l_implement_mvp_title,
            messages.l_implement_mvp_description,
            messages.l_implement_mvp_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-1",
            process_phase_id="process-3",
            dependencies=["step-1"],
            risk_level="medium",
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            3,
            messages.l_verify_mvp_title,
            messages.l_verify_mvp_description,
            messages.l_verify_mvp_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-1",
            process_phase_id="process-4",
            dependencies=["step-1"],
            metadata={"workPackageRole": "verification"},
        ),
        _step(
            4,
            messages.l_enhance_title,
            messages.l_enhance_description,
            messages.l_enhance_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-2",
            process_phase_id="process-7",
            dependencies=["step-1"],
            risk_level="medium",
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            5,
            messages.l_verify_delivery_title,
            messages.l_verify_delivery_description,
            messages.l_verify_delivery_expected_output,
            analysis,
            messages,
            delivery_phase_id="delivery-2",
            process_phase_id="process-8",
            dependencies=["step-2", "step-3", "step-4"],
            metadata={"workPackageRole": "integration"},
        ),
    ]
    return PlanDecomposition(
        strategy="delivery_then_process_phase",
        delivery_phases=delivery,
        process_phases=phases,
        steps=steps,
    )


def _xl_decomposition(analysis: RequirementAnalysis, messages: PlanningMessages) -> PlanDecomposition:
    delivery = [
        DeliveryPhaseDraft(
            id=f"delivery-{index + 1}",
            name=name,
            order=index + 1,
            goal=messages.xl_delivery_goal_template.format(name=name),
            acceptance_criteria=_criteria(analysis, messages),
        )
        for index, name in enumerate(messages.xl_delivery_names)
    ]
    steps: list[PlanStepDraft] = []
    final_index = len(delivery)
    for index, phase in enumerate(delivery, start=1):
        if index == 1:
            dependencies: list[str] = []
        elif index == final_index:
            dependencies = [f"step-{dependency_index}" for dependency_index in range(2, final_index)] or ["step-1"]
        else:
            dependencies = ["step-1"]
        role = "contract" if index == 1 else "integration" if index == final_index else "implementation"
        steps.append(
            _step(
                index,
                messages.xl_deliver_title_template.format(name=phase.name),
                phase.goal,
                messages.xl_deliver_expected_output_template.format(name=phase.name),
                analysis,
                messages,
                delivery_phase_id=phase.id,
                dependencies=dependencies,
                risk_level="high" if index >= 3 else "medium",
                human_gate_required=index in (1, 3),
                metadata={"workPackageRole": role},
            )
        )
    return PlanDecomposition(strategy="multi_delivery_phase", delivery_phases=delivery, steps=steps)


def generate_rule_plan(
    input: RequirementInput,
    analysis: RequirementAnalysis,
    complexity: ComplexityAssessment,
    *,
    language: str | None = None,
) -> PlanDraft:
    resolved_language = language or resolve_planning_language(input.metadata)
    messages = planning_messages(resolved_language)
    strategy = select_strategy(complexity, analysis=analysis)
    human_gates: list[HumanGateDraft] = []
    if strategy == "direct_task":
        decomposition = PlanDecomposition(strategy=strategy, steps=_xs_steps(analysis, messages))
    elif strategy == "steps_only":
        decomposition = PlanDecomposition(strategy=strategy, steps=_s_steps(analysis, messages))
    elif strategy == "process_phase":
        decomposition = _m_frontend_parallel_decomposition(analysis, messages) if _is_frontend_requirement(analysis) else _m_decomposition(analysis, messages)
    elif strategy == "delivery_then_process_phase":
        decomposition = _l_decomposition(analysis, messages)
    elif strategy == "multi_delivery_phase":
        decomposition = _xl_decomposition(analysis, messages)
        human_gates = [
            HumanGateDraft(True, messages.xl_acceptance_reason, "before_plan_acceptance"),
            HumanGateDraft(True, messages.xl_materialization_reason, "before_materialization"),
        ]
    else:
        decomposition = PlanDecomposition(strategy="clarification_first", steps=_xs_steps(analysis, messages))
        human_gates = [
            HumanGateDraft(True, messages.unclear_acceptance_reason, "before_plan_acceptance")
        ]

    return PlanDraft(
        requirement_summary=input.title,
        complexity=complexity,
        decomposition=decomposition,
        open_questions=list(analysis.unclear_points),
        risks=list(analysis.risk_signals),
        human_gates=human_gates,
    )
