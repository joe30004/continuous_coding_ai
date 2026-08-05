from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DEFAULT_PLANNING_LANGUAGE = "zh-CN"
SUPPORTED_PLANNING_LANGUAGES = frozenset({"zh-CN", "en-US"})


@dataclass(frozen=True)
class PlanningMessages:
    default_acceptance_criteria: str
    description_scope_assumption: str
    title_only_assumption: str
    detailed_requirement_description: str
    state_data_context: str
    workflow_context: str
    verification_context: str
    unclear_requirement: str
    product_platform_question: str
    project_baseline_question: str
    rendering_stack_question: str
    feature_scope_question: str
    verification_question: str
    deliverables_question: str
    clarification_assumption_template: str
    clarification_acceptance: str
    product_context: str
    unresolved_acceptance: str
    affected_area_prefix: str
    constraint_prefix: str
    out_of_scope_core_planning: str
    default_verification_strategy: str
    process_phase_names: tuple[str, str, str, str]
    process_phase_goal_template: str
    xs_title: str
    xs_expected_output: str
    s_confirm_title: str
    s_confirm_description: str
    s_confirm_expected_output: str
    s_implement_title: str
    s_implement_description: str
    s_implement_expected_output: str
    s_verify_title: str
    s_verify_description: str
    s_verify_expected_output: str
    m_analyze_title: str
    m_analyze_description: str
    m_analyze_expected_output: str
    m_design_title: str
    m_design_description: str
    m_design_expected_output: str
    m_implement_title: str
    m_implement_description: str
    m_implement_expected_output: str
    m_verify_title: str
    m_verify_description: str
    m_verify_expected_output: str
    l_mvp_name: str
    l_mvp_goal: str
    l_enhancement_name: str
    l_enhancement_goal: str
    l_analyze_mvp_title: str
    l_analyze_mvp_description: str
    l_analyze_mvp_expected_output: str
    l_implement_mvp_title: str
    l_implement_mvp_description: str
    l_implement_mvp_expected_output: str
    l_verify_mvp_title: str
    l_verify_mvp_description: str
    l_verify_mvp_expected_output: str
    l_enhance_title: str
    l_enhance_description: str
    l_enhance_expected_output: str
    l_verify_delivery_title: str
    l_verify_delivery_description: str
    l_verify_delivery_expected_output: str
    xl_delivery_names: tuple[str, ...]
    xl_delivery_goal_template: str
    xl_deliver_title_template: str
    xl_deliver_expected_output_template: str
    xl_acceptance_reason: str
    xl_materialization_reason: str
    unclear_acceptance_reason: str
    human_gate_m_unresolved_questions: str
    human_gate_size_acceptance_template: str
    human_gate_size_materialization_template: str
    human_gate_complexity_review: str
    human_gate_materialization: str
    human_gate_rule_fallback_template: str
    human_gate_normalizer_fixes_prefix: str
    human_gate_step_required: str
    human_gate_high_risk: str
    human_gate_data_risk: str
    human_gate_external_side_effect: str


def _metadata_language(metadata: dict[str, Any] | None) -> str | None:
    if not metadata:
        return None
    for key in ("planningLanguage", "language"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip() in SUPPORTED_PLANNING_LANGUAGES:
            return value.strip()
    return None


def resolve_planning_language(
    requirement_metadata: dict[str, Any] | None = None,
    context_metadata: dict[str, Any] | None = None,
) -> str:
    return (
        _metadata_language(requirement_metadata)
        or _metadata_language(context_metadata)
        or DEFAULT_PLANNING_LANGUAGE
    )


_ZH_CN_MESSAGES = PlanningMessages(
    default_acceptance_criteria="已实现并验证请求的需求。",
    description_scope_assumption="需求描述提供了预期的实现范围。",
    title_only_assumption="当前仅提供了需求标题。",
    detailed_requirement_description="详细需求描述",
    state_data_context="状态、数据、迁移或锁约束",
    workflow_context="Workflow、调度器、API 或持久化上下文",
    verification_context="验证和回归预期",
    unclear_requirement="需求包含不明确、待定或需要确认的细节。",
    product_platform_question="目标运行平台是什么（浏览器、桌面、移动端或其他）？",
    project_baseline_question="应复用现有项目技术栈，还是创建独立项目？",
    rendering_stack_question="3D 引擎或渲染方案是什么？",
    feature_scope_question="首版需要包含哪些玩法、界面、音频和资源范围？",
    verification_question="需要哪些自动化检查和手工运行/渲染验证？",
    deliverables_question="预期交付物是什么（源代码、资源、构建产物和运行说明）？",
    clarification_assumption_template="澄清：{question} -> {answer}",
    clarification_acceptance="先前已回答的澄清问题已纳入计划。",
    product_context="目标平台、技术栈、功能范围、验证方式和交付物",
    unresolved_acceptance="执行前已解决阻塞性不明确点。",
    affected_area_prefix="影响区域",
    constraint_prefix="约束",
    out_of_scope_core_planning="执行、持久化、审批和物化不属于核心规划范围。",
    default_verification_strategy="对照验收标准验证该步骤输出。",
    process_phase_names=("分析", "设计", "实现", "验证"),
    process_phase_goal_template="完成计划需求的{name}工作。",
    xs_title="完成需求",
    xs_expected_output="已实现并验证需求结果。",
    s_confirm_title="确认范围",
    s_confirm_description="定位并确认请求变更的范围。",
    s_confirm_expected_output="已确认范围和实现目标。",
    s_implement_title="实现变更",
    s_implement_description="完成请求的实现变更。",
    s_implement_expected_output="已更新实现并匹配需求。",
    s_verify_title="验证结果",
    s_verify_description="验证实现满足验收标准。",
    s_verify_expected_output="请求变更的验证结果。",
    m_analyze_title="分析需求",
    m_analyze_description="分析范围、约束和风险。",
    m_analyze_expected_output="需求分析摘要。",
    m_design_title="设计实现方案",
    m_design_description="设计实现方案。",
    m_design_expected_output="实现设计方案。",
    m_implement_title="执行实现计划",
    m_implement_description="实现已设计的变更。",
    m_implement_expected_output="已实现的变更。",
    m_verify_title="验证计划结果",
    m_verify_description="验证行为和回归风险。",
    m_verify_expected_output="验证证据。",
    l_mvp_name="最小可用版本",
    l_mvp_goal="交付最小可用的规划能力。",
    l_enhancement_name="增强",
    l_enhancement_goal="完善并加固规划能力。",
    l_analyze_mvp_title="分析最小可用版本",
    l_analyze_mvp_description="分析最小可用版本的范围和约束。",
    l_analyze_mvp_expected_output="最小可用版本分析。",
    l_implement_mvp_title="实现最小可用版本",
    l_implement_mvp_description="实现最小可用能力。",
    l_implement_mvp_expected_output="最小可用版本实现。",
    l_verify_mvp_title="验证最小可用版本",
    l_verify_mvp_description="验证最小可用版本行为。",
    l_verify_mvp_expected_output="最小可用版本验证。",
    l_enhance_title="增强方案",
    l_enhance_description="完成增强阶段工作。",
    l_enhance_expected_output="增强后的方案。",
    l_verify_delivery_title="验证交付",
    l_verify_delivery_description="执行最终交付验证。",
    l_verify_delivery_expected_output="交付验证证据。",
    xl_delivery_names=("发现", "最小可用版本", "多任务物化", "自动化", "可观测性", "优化"),
    xl_delivery_goal_template="完成{name}交付范围。",
    xl_deliver_title_template="交付{name}",
    xl_deliver_expected_output_template="{name}交付产物。",
    xl_acceptance_reason="XL 计划在接受前需要人工审查。",
    xl_materialization_reason="XL 计划在物化前需要人工审查。",
    unclear_acceptance_reason="必须先解决不明确点，才能接受计划。",
    human_gate_m_unresolved_questions="M 计划存在未解决问题，接受前需要人工审查。",
    human_gate_size_acceptance_template="{size} 计划在接受前需要人工审查。",
    human_gate_size_materialization_template="{size} 计划在物化前需要人工审查。",
    human_gate_complexity_review="复杂度评估要求在接受计划前进行人工审查。",
    human_gate_materialization="物化为任务或流水线记录的计划在物化前需要人工审查。",
    human_gate_rule_fallback_template="{size} 计划回退到 RuleOnly，需要人工审查{suffix}。",
    human_gate_normalizer_fixes_prefix="计划规范化器应用了关键结构修复：",
    human_gate_step_required="一个或多个计划步骤在执行前需要人工审批。",
    human_gate_high_risk="高风险计划步骤在执行前需要人工审批。",
    human_gate_data_risk="计划风险信号包含数据、权限、迁移、并发或发布相关问题。",
    human_gate_external_side_effect="计划风险信号包含外部副作用。",
)

_EN_US_MESSAGES = PlanningMessages(
    default_acceptance_criteria="The requested requirement is implemented and verified.",
    description_scope_assumption="The description provides the intended implementation scope.",
    title_only_assumption="Only the requirement title is available.",
    detailed_requirement_description="Detailed requirement description",
    state_data_context="State, data, migration, or lock constraints",
    workflow_context="Workflow, scheduler, API, or persistence context",
    verification_context="Verification and regression expectations",
    unclear_requirement="Requirement includes unclear, pending, or confirmation-needed details.",
    product_platform_question="What is the target runtime platform (browser, desktop, mobile, or other)?",
    project_baseline_question="Should this reuse the existing project stack or create a standalone project?",
    rendering_stack_question="Which 3D engine or rendering approach should be used?",
    feature_scope_question="Which gameplay, UI, audio, and asset scope is required for the first version?",
    verification_question="Which automated checks and manual runtime/rendering validation are required?",
    deliverables_question="What deliverables are expected (source, assets, build output, and run instructions)?",
    clarification_assumption_template="Clarification: {question} -> {answer}",
    clarification_acceptance="Previously answered clarification questions are incorporated into the plan.",
    product_context="Target platform, technical stack, feature scope, verification, and deliverables",
    unresolved_acceptance="Blocking unclear points are resolved before execution.",
    affected_area_prefix="Affected area",
    constraint_prefix="Constraint",
    out_of_scope_core_planning="Execution, persistence, approval, and materialization are outside core planning.",
    default_verification_strategy="Verify the step output against its acceptance criteria.",
    process_phase_names=("Analysis", "Design", "Implementation", "Verification"),
    process_phase_goal_template="{name} work for the planned requirement.",
    xs_title="Complete the requirement",
    xs_expected_output="Implemented and verified requirement result.",
    s_confirm_title="Confirm scope",
    s_confirm_description="Locate and confirm the requested change scope.",
    s_confirm_expected_output="Confirmed scope and implementation target.",
    s_implement_title="Implement change",
    s_implement_description="Make the requested implementation change.",
    s_implement_expected_output="Updated implementation matching the requirement.",
    s_verify_title="Verify result",
    s_verify_description="Verify the implementation satisfies acceptance criteria.",
    s_verify_expected_output="Verification result for the requested change.",
    m_analyze_title="Analyze requirement",
    m_analyze_description="Analyze scope, constraints, and risks.",
    m_analyze_expected_output="Requirement analysis summary.",
    m_design_title="Design implementation",
    m_design_description="Design the implementation approach.",
    m_design_expected_output="Implementation design.",
    m_implement_title="Implement plan",
    m_implement_description="Implement the designed change.",
    m_implement_expected_output="Implemented change.",
    m_verify_title="Verify plan",
    m_verify_description="Verify behavior and regressions.",
    m_verify_expected_output="Verification evidence.",
    l_mvp_name="MVP",
    l_mvp_goal="Deliver the minimum useful planning capability.",
    l_enhancement_name="Enhancement",
    l_enhancement_goal="Refine and harden the planning capability.",
    l_analyze_mvp_title="Analyze MVP",
    l_analyze_mvp_description="Analyze MVP scope and constraints.",
    l_analyze_mvp_expected_output="MVP analysis.",
    l_implement_mvp_title="Implement MVP",
    l_implement_mvp_description="Implement MVP capability.",
    l_implement_mvp_expected_output="MVP implementation.",
    l_verify_mvp_title="Verify MVP",
    l_verify_mvp_description="Verify MVP behavior.",
    l_verify_mvp_expected_output="MVP verification.",
    l_enhance_title="Enhance solution",
    l_enhance_description="Implement enhancement phase work.",
    l_enhance_expected_output="Enhanced solution.",
    l_verify_delivery_title="Verify delivery",
    l_verify_delivery_description="Run final delivery verification.",
    l_verify_delivery_expected_output="Delivery verification evidence.",
    xl_delivery_names=("Discovery", "MVP", "Multi-task Materialization", "Automation", "Observability", "Optimization"),
    xl_delivery_goal_template="Complete {name} delivery scope.",
    xl_deliver_title_template="Deliver {name}",
    xl_deliver_expected_output_template="{name} delivery output.",
    xl_acceptance_reason="XL plans require human review before acceptance.",
    xl_materialization_reason="XL plans require human review before materialization.",
    unclear_acceptance_reason="Unclear points must be resolved before plan acceptance.",
    human_gate_m_unresolved_questions="M plans with unresolved questions require human review before acceptance.",
    human_gate_size_acceptance_template="{size} plans require human review before acceptance.",
    human_gate_size_materialization_template="{size} plans require human review before materialization.",
    human_gate_complexity_review="Complexity assessment requires human review before plan acceptance.",
    human_gate_materialization="Plans that materialize into task or pipeline records require human review before materialization.",
    human_gate_rule_fallback_template="Agent fallback to RuleOnly for {size} plan requires human review{suffix}.",
    human_gate_normalizer_fixes_prefix="Plan normalizer applied critical structural fixes: ",
    human_gate_step_required="One or more plan steps require human approval before execution.",
    human_gate_high_risk="High-risk plan steps require human approval before execution.",
    human_gate_data_risk="Plan risk signals include data, permission, migration, concurrency, or release concerns.",
    human_gate_external_side_effect="Plan risk signals include external side effects.",
)


def planning_messages(language: str | None = None) -> PlanningMessages:
    if language == "en-US":
        return _EN_US_MESSAGES
    return _ZH_CN_MESSAGES


def planning_prompt_language_instruction(language: str | None = None) -> str:
    resolved = language if language in SUPPORTED_PLANNING_LANGUAGES else DEFAULT_PLANNING_LANGUAGE
    if resolved == "en-US":
        language_instruction = "Output all human-readable content in English (en-US)."
    else:
        language_instruction = "Output all human-readable content in Simplified Chinese (zh-CN)."
    return (
        f"{language_instruction} This includes summaries, analysis text, complexity reasons, phase names and goals, "
        "step titles, descriptions, expected outputs, acceptance criteria, verification strategies, risks, open questions, "
        "review issues and suggestions, and human-gate reasons. Keep JSON keys, ids, dependency ids, enum values, "
        "risk levels, strategy names, stage values, metadata keys, and prediction-hint code values exactly as required by the schema."
    )
