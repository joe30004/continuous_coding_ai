# One-sentence requirement to product workflow

本文档记录“一句话需求开发成品”的 workflow 设计分析，以及它在当前系统中的推荐落地方式。

## 背景

目标流程是：

```text
用户提出一句话需求
  ↓
系统理解并拆分需求
  ↓
在当前项目下创建 Git worktree / feature branch
  ↓
在 worktree 中开发
  ↓
自测
  ↓
提交 feature branch
  ↓
合并回主分支
  ↓
如有冲突则处理冲突
  ↓
合并后再次测试
  ↓
测试通过后结束
```

这个方向可行，但不建议让“一句话需求”直接进入开发流程。推荐先增加一层需求理解与任务拆分，再进入开发实现和集成合并。

## 推荐的三段式业务流程

业务上建议拆成三个阶段：

```text
Workflow A: 需求理解与任务拆分
Workflow B: 开发实现
Workflow C: 集成合并
```

### Workflow A: 需求理解与任务拆分

输入：

```text
用户的一句话需求
```

输出：结构化的 requirement package。

典型内容包括：

```json
{
  "requirement": "给任务管理系统增加任务优先级功能",
  "summary": "为任务增加优先级字段，并支持展示、编辑和筛选。",
  "assumptions": [
    "任务实体目前可能没有 priority 字段",
    "优先级可使用 low、medium、high 三档"
  ],
  "acceptanceCriteria": [
    "用户创建任务时可以选择优先级",
    "用户编辑任务时可以修改优先级",
    "任务列表显示优先级",
    "任务列表可以按优先级筛选",
    "没有优先级的历史任务有默认值",
    "现有测试不回退"
  ],
  "tasks": [
    {
      "id": "T1",
      "title": "分析任务数据模型",
      "description": "确认任务实体、接口和存储层是否已有 priority 字段。",
      "dependencies": [],
      "risk": "low",
      "doneCriteria": "明确 priority 字段是否存在，以及需要修改哪些层。"
    },
    {
      "id": "T2",
      "title": "增加任务优先级字段",
      "description": "在任务模型、默认值和相关接口中增加 priority 支持。",
      "dependencies": ["T1"],
      "risk": "medium",
      "doneCriteria": "任务数据可以保存和读取 priority。"
    }
  ],
  "testPlan": [
    "运行单元测试",
    "运行类型检查",
    "运行 lint",
    "运行构建"
  ],
  "mergePolicy": {
    "default": "ask_before_merge",
    "autoResolveConflicts": "simple_only"
  }
}
```

这一阶段的核心职责不是简单拆列表，而是：

```text
- 理解用户真实目标
- 生成验收标准
- 拆出可实现任务
- 判断任务依赖顺序
- 判断风险等级
- 生成测试计划
- 判断是否需要用户确认
```

如果需求过于抽象，例如“优化任务管理体验”，这一阶段应该先请求澄清，而不是直接开发。

### Workflow B: 开发实现

输入：Workflow A 产出的 requirement package。

推荐流程：

```text
接收 requirement package
  ↓
创建 Git worktree + feature branch
  ↓
按任务依赖顺序开发
  ↓
补充或更新测试
  ↓
运行 worktree 内验证
  ↓
修复失败
  ↓
代码 review
  ↓
提交 feature branch
```

默认策略应是：

```text
一个用户需求
  ↓
拆成一批任务
  ↓
创建一个需求级 worktree
  ↓
在同一个 worktree 中完成全部任务
```

不要默认把每个拆分任务都单独跑一遍完整开发 workflow，因为小任务之间通常共享上下文、文件和数据模型，拆成多个 worktree 会显著增加冲突和集成成本。

只有在任务彼此独立、修改文件重叠很少、可以独立测试时，才考虑多个 worktree 并行开发。

### Workflow C: 集成合并

输入：Workflow B 产出的 feature branch、commit、测试结果。

推荐流程：

```text
确认 feature branch 已提交且测试通过
  ↓
确认目标分支干净
  ↓
合并 feature branch 到默认分支
  ↓
如有冲突，尝试处理简单冲突
  ↓
复杂冲突进入人工处理
  ↓
合并后运行完整测试
  ↓
测试通过后交付
```

合并主分支属于高风险操作。默认策略应是：

```text
开发和测试可以自动化
合并主分支前应请求用户确认
```

除非用户显式开启全自动模式，否则不建议自动合并。

## 当前系统中的实现方式

当前项目的运行模型更接近：

```text
一个 Task
  ↓
绑定一个 WorkflowDefinition
  ↓
启动一个 Temporal TaskWorkflow
  ↓
执行该 WorkflowDefinition 对应的 LangGraph 节点图
```

也就是说，当前系统中：

```text
Task : WorkflowDefinition ≈ 1 : 1
```

创建任务时可以指定 workflow：

```text
workflow_id
workflow_version
```

如果不指定，则使用默认 workflow。

Temporal 层的 `TaskWorkflow` 主要负责：

```text
mark_task_running
  ↓
run_task_graph
  ↓
finalize_task
```

真正的业务节点执行发生在 `run_task_graph` 中：

```text
读取 Task
  ↓
读取 Task 绑定的 WorkflowDefinition
  ↓
解析 YAML
  ↓
编译为 LangGraph
  ↓
执行节点
  ↓
记录 node runs / artifacts / events
```

因此，虽然业务上可以描述为三个 workflow，但在当前系统中，推荐先实现为一个复合 WorkflowDefinition。

## 推荐短期实现：一个复合 WorkflowDefinition

短期不要直接实现三个独立 WorkflowDefinition 串联，而是新增一个 workflow：

```text
one_sentence_to_product
```

它内部用多个节点表达三个阶段：

```text
Task
  └── WorkflowRun: one_sentence_to_product
        ├── NodeRun: intake
        ├── NodeRun: requirement_breakdown
        ├── NodeRun: create_worktree
        ├── NodeRun: implement
        ├── NodeRun: verify_in_worktree
        ├── NodeRun: review
        ├── NodeRun: commit_feature_branch
        ├── NodeRun: merge_to_main
        ├── NodeRun: verify_after_merge
        └── NodeRun: deliver
```

这样对用户展示时仍然可以是三段：

```text
1. 需求理解
2. 开发实现
3. 集成合并
```

但系统内部仍保持：

```text
一个 Task → 一个 WorkflowDefinition → 一个节点图
```

这最贴合当前架构，改动最小。

## 目标 YAML 形态示例

下面是目标形态示例，不代表当前所有节点都已经实现：

```yaml
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: one_sentence_to_product
  version: 1
  name: One sentence to product
  description: Turn a one-line request into implemented, tested, merged code.
spec:
  entrypoint: intake
  nodes:
    - id: intake
      uses: builtin:intake

    - id: requirement_breakdown
      uses: builtin:requirement_breakdown
      needs: [intake]
      with:
        instruction: |
          Analyze the user's one-line requirement.
          Produce a structured requirement package with:
          - normalized requirement
          - assumptions
          - acceptance criteria
          - implementation tasks
          - risk level
          - test plan

    - id: create_worktree
      uses: builtin:git_worktree_create
      needs: [requirement_breakdown]
      with:
        branch_prefix: feature
        base_branch: "{{ project.default_branch }}"

    - id: implement
      uses: builtin:agent_implement_in_worktree
      needs: [create_worktree]
      with:
        instruction: |
          Implement the requirement package in the created worktree.
          Follow the task list and acceptance criteria.
          Add or update tests.

    - id: verify_in_worktree
      uses: builtin:run_verify
      needs: [implement]
      with:
        cwd: "{{ artifacts.create_worktree.worktree_path }}"

    - id: review
      uses: builtin:agent_review
      needs: [verify_in_worktree]
      with:
        instruction: |
          Review the implementation for correctness, missing acceptance criteria,
          test coverage, and merge risk.

    - id: commit_feature_branch
      uses: builtin:git_commit
      needs: [review]
      with:
        cwd: "{{ artifacts.create_worktree.worktree_path }}"
        message: "Implement {{ task.title }}"

    - id: merge_to_main
      uses: builtin:git_merge_worktree_branch
      needs: [commit_feature_branch]
      with:
        target_branch: "{{ project.default_branch }}"

    - id: verify_after_merge
      uses: builtin:run_verify
      needs: [merge_to_main]

    - id: deliver
      uses: builtin:deliver
      needs: [verify_after_merge]
```

## 当前系统需要补齐的能力

### 1. 需求拆分节点

建议新增：

```text
builtin:requirement_breakdown
```

输出 artifact：

```json
{
  "type": "REQUIREMENT_PACKAGE",
  "normalized_requirement": "...",
  "acceptance_criteria": [],
  "tasks": [],
  "risk_level": "low | medium | high",
  "test_plan": [],
  "requires_human_approval": true
}
```

短期也可以临时用 `builtin:agent_review` 生成文本，但长期应使用结构化 JSON，方便后续节点稳定消费。

### 2. Git worktree 节点

建议新增：

```text
builtin:git_worktree_create
```

职责：

```text
- 检查 repo 是否存在
- 检查 base branch
- 检查主工作区是否干净
- 生成 branch name
- 创建 git worktree
- 返回 worktree path / branch name / base branch
```

输出 artifact：

```json
{
  "type": "WORKTREE_CREATED",
  "repo_path": ".",
  "worktree_path": ".task-manager/worktrees/feature-priority-filter",
  "branch_name": "feature/priority-filter",
  "base_branch": "master"
}
```

### 3. worktree 内实现节点

当前系统已有 agent implement 类节点，但更适合生成 patch 或建议。若要“自动开发成品”，建议新增：

```text
builtin:agent_implement_in_worktree
```

它应接收：

```text
- worktree_path
- requirement_package
- allowed_paths
- max_fix_iterations
```

并在隔离 worktree 中完成代码修改。

### 4. 验证节点

当前已有 verify 能力，可以先复用项目配置的 verify command。

长期建议支持更细粒度命令：

```text
- run_tests
- run_lint
- run_typecheck
- run_build
- run_commands
```

或者提供统一节点：

```text
builtin:run_commands
```

配置示例：

```yaml
with:
  cwd: "{{ worktree_path }}"
  commands:
    - npm test
    - npm run lint
    - npm run typecheck
    - npm run build
```

### 5. Git commit 节点

建议新增：

```text
builtin:git_commit
```

职责：

```text
- 检查 worktree 是否有变更
- 生成 diff summary
- git add
- git commit
- 输出 commit sha
```

输出 artifact：

```json
{
  "type": "GIT_COMMIT_CREATED",
  "branch_name": "feature/xxx",
  "commit_sha": "abc123",
  "summary": "..."
}
```

### 6. Merge 节点

建议新增：

```text
builtin:git_merge_worktree_branch
```

职责：

```text
- 确认目标分支干净
- 合并 feature branch
- 记录冲突文件
- 简单冲突可尝试自动解决
- 复杂冲突失败并请求人工处理
```

输出 artifact：

```json
{
  "type": "MERGE_RESULT",
  "merged": true,
  "target_branch": "master",
  "source_branch": "feature/xxx",
  "conflicts": []
}
```

### 7. 真正可恢复的人工审批

当前 manual approval 更像静态节点：配置里 `approved: false` 时会产出审批请求并失败，尚不是真正的暂停 / 恢复节点。

长期建议支持：

```text
manual_approval 节点进入 BLOCKED 状态
  ↓
用户在 UI 审批
  ↓
Temporal workflow 通过 signal 恢复
  ↓
继续后续节点
```

这需要 Temporal signal、任务状态、UI 和 API 配合。

## MVP 建议

第一阶段先实现最小闭环：

```text
用户创建 Task，选择 workflow: one_sentence_to_product

节点：
1. intake
2. requirement_breakdown
3. create_worktree
4. implement_in_worktree
5. verify_in_worktree
6. commit_feature_branch
7. deliver
```

MVP 先不要自动 merge。

交付结果包括：

```text
- requirement package
- worktree path
- feature branch
- 测试结果
- commit sha
- 下一步建议：是否合并
```

第二阶段再增加：

```text
8. merge_to_main
9. verify_after_merge
10. cleanup_worktree
```

## 长期实现：Pipeline / 父子任务模型

如果未来必须让三段都是独立 WorkflowDefinition，则需要引入 pipeline 或父子任务模型。

目标形态：

```text
Pipeline / Root Task: 一句话需求
  ├── Child Task A: 需求拆分 Workflow
  ├── Child Task B: 开发实现 Workflow
  └── Child Task C: 集成合并 Workflow
```

这需要新增模型，例如：

```text
task_pipelines
  - id
  - root_task_id
  - current_stage
  - status

task_pipeline_steps
  - pipeline_run_id
  - step_key
  - workflow_id
  - task_id
  - status
```

或者在 tasks 上增加：

```text
parent_task_id
pipeline_id
sequence
```

还需要新增：

```text
- PipelineWorkflow.run(pipeline_id)
- 子任务创建 API
- 子任务等待与 artifact 读取
- 跨 task artifact 传递
- Pipeline UI 展示
```

长期结构可以是：

```text
PipelineWorkflow
  ↓
创建 Task A 并运行 requirement_breakdown workflow
  ↓
读取 REQUIREMENT_PACKAGE artifact
  ↓
创建 Task B 并运行 implementation workflow
  ↓
读取 FEATURE_BRANCH / COMMIT artifact
  ↓
创建 Task C 并运行 integration_merge workflow
  ↓
完成 root task
```

这个方案能力更强，但改动范围更大，不适合作为第一版。

## 默认策略

推荐的默认判断逻辑：

```text
if 需求简单且明确:
    轻量拆分
    直接进入复合 workflow

elif 需求中等复杂:
    先生成 requirement package
    一个 worktree 完成全部任务

elif 需求复杂且任务相互独立:
    可考虑多个 worktree 并行开发
    最后进入 integration workflow 汇总

else:
    请求用户澄清
```

## 设计结论

当前系统已支持任务级 3 Workflow Pipeline，因此三段式流程的推荐落地路径是：

```text
一个 Task
  → Pipeline steps
      1. Workflow A: 需求理解与任务拆分
      2. Workflow B: 开发实现
      3. Workflow C: 集成合并
```

每个 step 引用一个独立 WorkflowDefinition，并在任务创建时快照 workflow id/version/sha256。运行时每段生成独立 `workflow_run`，任务详情按 A/B/C 展示状态、events 和 artifacts。

`spec.phases` 不再作为三段式执行模型；它最多只是单个 Workflow 内部的节点分组展示。后续可以继续完善：

```text
- Workflow A/B/C 的默认模板
- A → B → C 的 artifact contract
- 合并主分支 → 冲突处理 → 合并后测试 → worktree 清理
```
