# Workflow layering and LangGraph task flow

This document summarizes the intended workflow architecture for turning the current finite task runner into a continuously running task-agent system.

## Core problem

The current task lifecycle is finite:

```text
EXPLORE → IMPLEMENT → VERIFY → DELIVER
```

That model is useful for completing one specific task, but it does not by itself create an always-running system. After `DELIVER`, the task ends and the workflow exits.

For a continuously running system, the four phases should be treated as the lifecycle of one task, not the lifecycle of the whole agent runtime.

```text
Four phases = one task lifecycle
Always-running system = outer project agent / supervisor workflow
```

## Target architecture

The system should use layered workflows:

```text
ProjectAgentWorkflow       long-running Temporal workflow
  ↓
TaskWorkflow               finite workflow for one task
  ↓
LangGraph TaskGraph         intelligent task execution graph
  ↓
Git worktree / branch       isolated code workspace
  ↓
IntegrationWorkflow         merge, full verification, delivery
```

The important separation is:

```text
Temporal manages durable execution.
LangGraph manages intelligent task reasoning and action.
Git worktree manages code isolation.
CI / local runner manages deterministic verification.
```

## Temporal and LangGraph responsibility split

Temporal and LangGraph should not be treated as the same layer.

### Temporal responsibilities

Temporal should handle long-running and reliable orchestration:

```text
- Workflow start
- Child workflow start
- Durable waits
- Signals
- Human approval
- Retry policy
- Timeout policy
- Worker restart recovery
- Continue-as-new
- Workflow history
- Task queue dispatch
```

Temporal is the process manager and durable coordinator.

### LangGraph responsibilities

LangGraph should handle intelligent task execution:

```text
- Requirement understanding
- Code exploration
- Planning
- Tool-use loops
- Implementation reasoning
- Verification diagnosis
- Repair loops
- Review / critique
- Final task summary
```

LangGraph is the task-level reasoning graph.

## Important Temporal constraint

Temporal workflow code should remain deterministic and replayable. LangGraph usually performs non-deterministic operations, such as:

```text
- Calling LLMs
- Reading and writing files
- Running shell commands
- Calling Git
- Calling external APIs
- Running tests
```

Therefore, LangGraph should usually run inside a Temporal activity or inside a child workflow wrapper, not directly inside deterministic Temporal workflow code.

Recommended structure:

```text
Temporal Workflow
  ↓
Activity: runLangGraphTask(...)
  ↓
LangGraph TaskGraph executes EXPLORE / PLAN / IMPLEMENT / VERIFY / REPAIR / DELIVER
  ↓
Activity returns structured result to Temporal
```

Avoid this:

```text
Temporal workflow function directly calls LLM / shell / Git / LangGraph tools
```

Prefer this:

```text
Temporal workflow function calls activities
Activities run LangGraph and external effects
```

## Always-running system model

The current system behaves like this:

```text
User creates one RootTask
  ↓
TaskWorkflow runs
  ↓
EXPLORE → IMPLEMENT → VERIFY → DELIVER
  ↓
Task ends
  ↓
Workflow exits
```

A continuously running system should behave like this:

```text
ProjectAgentWorkflow starts
  ↓
Wait for requirement / issue / feedback / timer / log / metric
  ↓
Create or update backlog
  ↓
Select executable work
  ↓
Start one or more TaskWorkflows
  ↓
Collect results
  ↓
Run integration if needed
  ↓
Continue waiting for the next trigger
```

In other words:

```text
The outer workflow stays alive.
Inner task workflows start, finish, and report results.
```

## ProjectAgentWorkflow

`ProjectAgentWorkflow` is the long-running Temporal workflow for a project or workspace.

Responsibilities:

```text
- Receive new requirements
- Receive user feedback
- Poll or receive issue events
- React to logs or metrics
- Maintain backlog
- Maintain roadmap
- Decide which work can run now
- Start TaskWorkflow children
- Track task results
- Start IntegrationWorkflow when needed
- Pause / resume / stop the agent
- Continue-as-new periodically
```

Conceptual flow:

```text
ProjectAgentWorkflow
  ├── wait for user requirement
  ├── wait for feedback
  ├── wait for schedule timer
  ├── wait for error / metric trigger
  ├── update backlog
  ├── create RootTask
  ├── start TaskWorkflow as child workflow
  ├── collect result
  ├── maybe create follow-up task
  └── continue-as-new periodically
```

A simplified pseudo-flow:

```ts
export async function projectAgentWorkflow(projectId: string): Promise<void> {
  let iteration = 0;

  while (true) {
    const trigger = await activities.waitOrPollNextTrigger(projectId);

    if (trigger) {
      const rootTaskId = await activities.createRootTaskFromTrigger(projectId, trigger);

      const child = await startChild("taskWorkflow", {
        args: [rootTaskId],
        workflowId: `task-${rootTaskId}`,
      });

      await child.result();
      await activities.updateBacklogAfterTask(projectId, rootTaskId);
    }

    iteration += 1;

    if (iteration >= 100) {
      return continueAsNew<typeof projectAgentWorkflow>(projectId);
    }
  }
}
```

In production, `continue-as-new` is important because a Temporal workflow history should not grow forever. The logical agent can run forever, while the Temporal execution periodically continues as a new run.

## TaskWorkflow

`TaskWorkflow` is the finite workflow for one concrete task.

It should not be responsible for the whole always-running system. It should complete one task and return a result.

Responsibilities:

```text
- Prepare or claim a workspace
- Create a Git worktree / branch
- Run the LangGraph TaskGraph
- Persist artifacts
- Persist events
- Handle approval if needed
- Finalize task status
- Keep or clean workspace according to outcome
```

Conceptual flow:

```text
TaskWorkflow
  ↓
prepare worktree
  ↓
run LangGraph TaskGraph
  ↓
persist artifacts and events
  ↓
request approval if needed
  ↓
finalize task
  ↓
return result
```

The current four phases can remain inside this task lifecycle, but they should be expanded over time.

## Recommended LangGraph TaskGraph

If `TaskWorkflow` uses LangGraph internally, the recommended standard graph is:

```text
START
  ↓
INTAKE
  ↓
EXPLORE
  ↓
PLAN
  ↓
RISK_CHECK
  ├── high risk → APPROVAL
  └── normal risk
  ↓
IMPLEMENT
  ↓
VERIFY
  ├── passed → REVIEW
  ├── failed and attempts left → REPAIR
  └── failed and no attempts left → FAILED
  ↓
REPAIR
  ↓
VERIFY
  ↓
REVIEW
  ├── passed → DELIVER
  └── failed → REPAIR
  ↓
DELIVER
  ↓
END
```

Short version:

```text
INTAKE → EXPLORE → PLAN → IMPLEMENT → VERIFY → REPAIR → REVIEW → DELIVER
```

Human explanation:

```text
Understand the request
  ↓
Inspect the code
  ↓
Make a plan
  ↓
Modify the code
  ↓
Run checks
  ↓
If checks fail, repair and retry
  ↓
Review the result
  ↓
Deliver the summary / patch / PR
```

This is more suitable than only:

```text
EXPLORE → IMPLEMENT → VERIFY → DELIVER
```

because real coding tasks often require planning, risk checks, review, and repair loops.

## Suggested TaskState

A LangGraph task graph should keep structured state rather than relying only on text transcripts.

Example state shape:

```ts
type TaskState = {
  taskId: string;
  requirement: string;
  workspacePath: string;
  branchName: string;

  exploreReport?: string;
  plan?: unknown;
  patch?: string;
  verificationResult?: unknown;
  reviewResult?: unknown;

  riskLevel?: "LOW" | "MEDIUM" | "HIGH";
  approvalRequired?: boolean;

  attemptCount: number;
  maxAttempts: number;

  status:
    | "INTAKE"
    | "EXPLORE"
    | "PLAN"
    | "IMPLEMENT"
    | "VERIFY"
    | "REPAIR"
    | "REVIEW"
    | "DELIVER"
    | "FAILED"
    | "SUCCEEDED";
};
```

The graph should emit structured artifacts such as:

```text
EXPLORE_REPORT
IMPLEMENT_PLAN
PATCH
DIFF_STAT
VERIFY_RESULT
REVIEW_RESULT
DELIVERY_REPORT
```

## Workflow registration and async execution

Temporal has three core roles:

```text
Client
Temporal Server
Worker
```

Their responsibilities:

```text
Client: starts workflows, sends signals, queries status
Temporal Server: stores workflow history and dispatches work
Worker: executes workflows and activities from a task queue
```

A workflow must be loaded by a worker. In TypeScript this usually means configuring a worker with a `workflowsPath` and activity implementations:

```ts
Worker.create({
  workflowsPath: require.resolve("./workflows"),
  activities,
  taskQueue: "task-agent",
});
```

Starting a workflow is asynchronous:

```ts
await client.workflow.start("taskWorkflow", {
  args: [rootTaskId],
  taskQueue: "task-agent",
  workflowId: `task-${rootTaskId}`,
});
```

This does not run the whole task inside the HTTP request. It records the workflow start in Temporal, and a worker later executes it asynchronously from the task queue.

For the long-running system, both workflow types should be loaded by workers:

```text
agentWorkflow
 taskWorkflow
 integrationWorkflow
```

The client starts the long-running workflow:

```ts
await client.workflow.start("projectAgentWorkflow", {
  args: [projectId],
  taskQueue: "task-agent",
  workflowId: `agent-${projectId}`,
});
```

Then the agent workflow can start task workflows as children.

## Git worktree isolation

Multiple `TaskWorkflow` executions should not modify the same repository directory at the same time.

Recommended rule:

```text
One TaskWorkflow = one Git worktree / branch / sandbox
```

Example:

```text
main repo
  ├── worktrees/task-login
  ├── worktrees/task-message-api
  ├── worktrees/task-group-chat
  └── worktrees/task-search
```

Each task gets its own:

```text
- Workspace path
- Branch
- Patch
- Artifacts
- Verification result
```

This avoids different implementation tasks overwriting each other.

## Parallel implementation

`IMPLEMENT` can be parallelized, but at the correct layer.

### TaskWorkflow-level parallelism

Different `TaskWorkflow` executions can run in parallel if they are independent:

```text
ProjectAgentWorkflow
  ├── TaskWorkflow A → worktree A
  ├── TaskWorkflow B → worktree B
  └── TaskWorkflow C → worktree C
```

This is the safest first level of parallelism.

### Intra-task DAG parallelism

A single large task may later be split into a DAG:

```text
PLAN
  ↓
EXPLORE-auth       EXPLORE-message       EXPLORE-ui
  ↓                    ↓                    ↓
IMPLEMENT-auth     IMPLEMENT-api        IMPLEMENT-ui
  └──────────────┬─────┴──────────────┬────┘
                 ↓                    ↓
          VERIFY-unit           VERIFY-e2e
                 └──────────────┬─────┘
                                ↓
                             DELIVER
```

This is more complex and requires:

```text
- Dependency analysis
- File conflict detection
- Path ownership
- Patch merge strategy
- Full integration verification
```

The recommended evolution is:

```text
First support TaskWorkflow-level parallelism.
Later support intra-task DAG parallelism.
```

## IntegrationWorkflow

When multiple task workflows run in parallel, their results should not be merged blindly.

An `IntegrationWorkflow` should handle:

```text
- Collecting branches or patches
- Detecting conflicts
- Choosing merge order
- Applying patches or merging branches
- Running full verification
- Creating follow-up repair tasks if integration fails
- Creating PR or delivery report if integration succeeds
```

Conceptual flow:

```text
TaskWorkflow A → patch / branch A
TaskWorkflow B → patch / branch B
TaskWorkflow C → patch / branch C
  ↓
IntegrationWorkflow
  ↓
merge patches / branches
  ↓
run full verification
  ↓
if failed: create repair task
  ↓
if passed: deliver / create PR
```

Important rule:

```text
Implementation can be parallel.
Integration should be controlled.
```

## Common workflow references

There is no single universal standard for AI coding-agent workflows, but there are several useful reference families.

### Business process references

```text
- BPMN
- State machines
- CMMN
```

Useful for defining task states, approval flows, cancellation, retries, and failure transitions.

### Software engineering references

```text
- SDLC
- CI/CD
- GitHub Flow
- Trunk-based development
```

Useful for mapping requirement → analysis → design → implementation → test → review → release.

Suggested mapping:

```text
Requirement       → INTAKE
Analysis          → EXPLORE
Design            → PLAN
Implementation    → IMPLEMENT
Testing           → VERIFY
Code review       → REVIEW
Release / report  → DELIVER
Maintenance       → MONITOR / FOLLOW-UP
```

### Agent workflow references

```text
- ReAct
- Plan-and-Execute
- Plan-Act-Observe
- Reflection / Reflexion
- Critic / Reviewer
- Self-healing loop
- Human-in-the-loop
- Tool-use loop
```

Useful for implementing:

```text
PLAN → ACT → OBSERVE → REPAIR → VERIFY
```

### Durable workflow references

```text
- Temporal
- Cadence
- AWS Step Functions
- Argo Workflows
- Airflow
- Dagster
- Prefect
```

Useful for understanding nodes, dependencies, retries, timeouts, workflow history, signals, and long-running execution.

### Agent framework references

```text
- LangGraph
- CrewAI Flows
- Microsoft AutoGen
- LlamaIndex Workflows
- Haystack Pipelines
- Dify Workflows
```

Useful for comparing ways to model multi-step agent behavior.

## Recommended standard for this project

This project should standardize around four workflow types:

```text
1. ProjectAgentWorkflow
   - Long-running Temporal workflow
   - Receives triggers
   - Maintains backlog and roadmap
   - Starts TaskWorkflows

2. TaskWorkflow
   - Finite workflow for one concrete task
   - Prepares a worktree
   - Runs LangGraph TaskGraph
   - Persists artifacts and events
   - Handles approval and finalization

3. LangGraphTaskGraph
   - Intelligent task execution graph
   - INTAKE → EXPLORE → PLAN → IMPLEMENT → VERIFY → REPAIR → REVIEW → DELIVER

4. IntegrationWorkflow
   - Collects multiple task results
   - Merges branches or patches
   - Runs full verification
   - Creates repair tasks or delivery output
```

Overall architecture:

```text
ProjectAgentWorkflow
  ├── TaskWorkflow A
  │     └── LangGraphTaskGraph
  │           └── EXPLORE → PLAN → IMPLEMENT → VERIFY → REPAIR → REVIEW → DELIVER
  │
  ├── TaskWorkflow B
  │     └── LangGraphTaskGraph
  │
  └── IntegrationWorkflow
        └── merge → full verify → deliver
```

## Final conclusion

The current `EXPLORE → IMPLEMENT → VERIFY → DELIVER` sequence should be kept as the simple lifecycle for one finite task, but it should not be the whole always-running system.

The target model should be:

```text
ProjectAgentWorkflow runs continuously.
TaskWorkflow completes one task.
LangGraph TaskGraph reasons through the task.
Git worktree isolates code changes.
IntegrationWorkflow merges and verifies results.
```

In one sentence:

```text
Temporal should run the durable outer system; LangGraph should run the intelligent inner task flow; Git worktrees should isolate parallel implementation; IntegrationWorkflow should merge and verify results before delivery.
```
