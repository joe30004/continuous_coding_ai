from dataclasses import replace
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
    affected_areas: list[str] | None = None,
    verification_strategy: list[str] | None = None,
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
        affected_areas=list(affected_areas or []),
        verification_strategy=list(
            verification_strategy or [messages.default_verification_strategy]
        ),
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


def _is_three_d_game(analysis: RequirementAnalysis) -> bool:
    signals = set(analysis.risk_signals)
    return "three_d_game" in signals and "broad_product_creation" in signals


def _three_d_game_decomposition(
    analysis: RequirementAnalysis,
    messages: PlanningMessages,
    *,
    strategy: str,
) -> PlanDecomposition:
    zh = messages.default_acceptance_criteria.startswith("已")
    phases = _process_phases(messages)

    def text(zh_value: str, en_value: str) -> str:
        return zh_value if zh else en_value

    steps = [
        _step(
            1,
            text("检查仓库与技术基线", "Inspect repository and technical baseline"),
            text("检查现有项目结构、运行方式、依赖和可复用组件，并记录不得臆造的技术边界。", "Inspect the project structure, runtime, dependencies, reusable components, and technical boundaries."),
            text("形成仓库基线、可复用能力和待确认技术约束清单。", "Repository baseline, reusable capabilities, and unresolved technical constraints."),
            analysis,
            messages,
            process_phase_id="process-1",
            affected_areas=["project_baseline", "runtime"],
            metadata={"workPackageRole": "discovery"},
        ),
        _step(
            2,
            text("确认平台、渲染方案与产品范围", "Confirm platform, rendering approach, and product scope"),
            text("关闭未决问题，确定目标平台、项目技术栈、3D 渲染方案、首版玩法、验证方式和交付物。", "Resolve open questions for the target platform, project stack, 3D rendering approach, initial gameplay, validation, and deliverables."),
            text("形成可执行的产品与技术契约，明确未回答问题对后续实现的约束。", "An actionable product and technical contract that records constraints from unresolved questions."),
            analysis,
            messages,
            process_phase_id="process-2",
            dependencies=["step-1"],
            affected_areas=["product_scope", "rendering_architecture"],
            human_gate_required=bool(analysis.unclear_points),
            metadata={"workPackageRole": "contract"},
        ),
        _step(
            3,
            text("构建 3D 场景与渲染循环", "Build the 3D scene and rendering loop"),
            text("实现游戏场景、相机、光照、渲染循环和基础模型/材质资源。", "Implement the game scene, camera, lighting, rendering loop, and baseline model/material assets."),
            text("可稳定渲染并更新的 3D 游戏场景。", "A stable, updating 3D game scene."),
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-2"],
            risk_level="medium",
            affected_areas=["rendering_scene", "assets"],
            verification_strategy=[text("运行渲染烟雾检查并检查场景、相机和光照。", "Run a rendering smoke check of the scene, camera, and lighting.")],
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            4,
            text("实现移动、增长与碰撞", "Implement movement, growth, and collision"),
            text("实现蛇的定时移动、转向约束、身体增长以及边界和自身碰撞。", "Implement timed snake movement, turning constraints, body growth, and boundary/self collision."),
            text("具有确定性规则且可测试的核心移动与碰撞逻辑。", "Deterministic and testable core movement and collision logic."),
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-2"],
            risk_level="medium",
            affected_areas=["gameplay_state", "collision"],
            verification_strategy=[text("用单元测试覆盖移动、转向、增长和碰撞边界。", "Cover movement, turning, growth, and collision boundaries with unit tests.")],
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            5,
            text("实现食物、计分与游戏生命周期", "Implement food, scoring, and game lifecycle"),
            text("实现食物生成、得分、失败状态和重新开始流程，并与核心玩法状态集成。", "Implement food spawning, scoring, failure state, and restart flow integrated with gameplay state."),
            text("可完整开始、游玩、失败并重启的一局游戏。", "A complete game session that can start, play, fail, and restart."),
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-4"],
            affected_areas=["gameplay_state", "scoring"],
            verification_strategy=[text("测试食物生成、计分、失败和重启状态转换。", "Test food spawning, scoring, failure, and restart state transitions.")],
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            6,
            text("添加输入、HUD 与可用性", "Add input, HUD, and usability"),
            text("接入目标平台输入，显示分数和游戏状态，并处理暂停、重启和基础可用性反馈。", "Connect target-platform input, display score and game state, and handle pause, restart, and basic usability feedback."),
            text("输入响应稳定且游戏状态清晰可见的交互界面。", "A responsive input layer and UI with clearly visible game state."),
            analysis,
            messages,
            process_phase_id="process-3",
            dependencies=["step-2"],
            affected_areas=["input", "hud_ui"],
            verification_strategy=[text("手工验证键盘/控制输入、HUD 和重启流程。", "Manually verify controls, HUD, and restart flow.")],
            metadata={"workPackageRole": "implementation"},
        ),
        _step(
            7,
            text("执行自动化与运行渲染验证", "Run automated and runtime rendering validation"),
            text("集成场景、玩法和界面，运行自动化检查，并手工验证帧循环、视觉结果和完整游戏流程。", "Integrate scene, gameplay, and UI; run automated checks and manually validate the frame loop, visuals, and full game flow."),
            text("自动化结果和可复现的运行/渲染验证证据。", "Automated results and reproducible runtime/rendering validation evidence."),
            analysis,
            messages,
            process_phase_id="process-4",
            dependencies=["step-3", "step-5", "step-6"],
            risk_level="medium",
            affected_areas=["runtime_verification", "rendering_scene", "gameplay_state", "hud_ui"],
            verification_strategy=[text("运行测试、启动应用并完成一局 3D 贪吃蛇手工验收。", "Run tests, launch the application, and complete a manual 3D Snake acceptance session.")],
            metadata={"workPackageRole": "integration"},
        ),
        _step(
            8,
            text("整理运行与交付说明", "Document runtime and delivery"),
            text("记录环境、安装、启动、控制方式、验证步骤、已知限制和交付物位置。", "Document environment, installation, startup, controls, validation steps, known limitations, and deliverable locations."),
            text("可由他人复现运行和验证的交付说明。", "Delivery instructions that another person can use to reproduce runtime and validation."),
            analysis,
            messages,
            process_phase_id="process-4",
            dependencies=["step-7"],
            affected_areas=["delivery_documentation"],
            metadata={"workPackageRole": "delivery"},
        ),
    ]
    return PlanDecomposition(
        strategy=strategy,  # type: ignore[arg-type]
        process_phases=phases,
        steps=steps,
    )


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
    if _is_three_d_game(analysis):
        decomposition = _three_d_game_decomposition(
            analysis,
            messages,
            strategy="clarification_first" if strategy == "clarification_first" else "process_phase",
        )
        if complexity.size in {"L", "XL"}:
            decomposition = PlanDecomposition(
                strategy=(
                    "clarification_first"
                    if strategy == "clarification_first"
                    else "delivery_then_process_phase"
                ),
                delivery_phases=[
                    DeliveryPhaseDraft(
                        "delivery-1",
                        messages.l_mvp_name,
                        1,
                        messages.l_mvp_goal,
                        _criteria(analysis, messages),
                    )
                ],
                process_phases=[
                    ProcessPhaseDraft(
                        phase.id,
                        phase.name,
                        phase.order,
                        phase.goal,
                        "delivery-1",
                    )
                    for phase in decomposition.process_phases
                ],
                steps=[
                    replace(step, delivery_phase_id="delivery-1")
                    for step in decomposition.steps
                ],
            )
        if strategy == "clarification_first":
            human_gates = [
                HumanGateDraft(True, messages.unclear_acceptance_reason, "before_plan_acceptance")
            ]
    elif strategy == "direct_task":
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
        if complexity.size in {"L", "XL"}:
            sized_decomposition = (
                _xl_decomposition(analysis, messages)
                if complexity.size == "XL"
                else _l_decomposition(analysis, messages)
            )
            decomposition = PlanDecomposition(
                strategy="clarification_first",
                delivery_phases=sized_decomposition.delivery_phases,
                process_phases=sized_decomposition.process_phases,
                steps=sized_decomposition.steps,
            )
        elif complexity.size == "M":
            sized_decomposition = _m_decomposition(analysis, messages)
            decomposition = PlanDecomposition(
                strategy="clarification_first",
                process_phases=sized_decomposition.process_phases,
                steps=sized_decomposition.steps,
            )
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
