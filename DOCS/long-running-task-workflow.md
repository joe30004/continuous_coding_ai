# Long-running task workflow

This document explains how the current task-agent lifecycle runs over time and what is required for it to become a production-grade long-running workflow system.

## Current phase model

The current planner creates a fixed four-stage plan:

```text
EXPLORE → IMPLEMENT → VERIFY → DELIVER
```

For one root task, this is a finite lifecycle template rather than an infinite agent loop.

```text
Create RootTask
  ↓
Create TaskPlan
  ↓
Create four TaskNodes
  ↓
EXPLORE
  ↓
IMPLEMENT
  ↓
VERIFY
  ↓
DELIVER
  ↓
Task ends
```

The four stages describe the shape of one task run:

- `EXPLORE`: inspect context, identify relevant files, risks, and implementation notes.
- `IMPLEMENT`: produce an implementation or patch artifact based on exploration output.
- `VERIFY`: run deterministic verification independent of the implementation backend.
- `DELIVER`: summarize artifacts, events, and verification results into a final report.

A single task normally terminates when all nodes succeed, a node fails, or the scheduler has no executable node left.

## Node and plan states

The domain model supports explicit node states:

```text
PENDING
READY
RUNNING
SUCCEEDED
FAILED
SKIPPED
NEEDS_HUMAN
```

A plan moves through:

```text
DRAFT
APPROVED
ACTIVE
SUCCEEDED
FAILED
```

The scheduler finds executable nodes by checking whether all dependencies have already succeeded. In the current fixed plan, every node depends on the previous one, so the graph is linear.

Conceptually:

```text
EXPLORE     READY
IMPLEMENT   PENDING, depends on EXPLORE
VERIFY      PENDING, depends on IMPLEMENT
DELIVER     PENDING, depends on VERIFY
```

## What actually runs for a long time?

The phase list itself does not make the system long-running. The long-running behavior comes from the outer runtime:

```text
Task runner / scheduler / Temporal workflow / persistent state
```

There are two different meanings of "long-running".

### 1. The system is long-running

The application can stay online and process many finite tasks over time:

```text
task-001: EXPLORE → IMPLEMENT → VERIFY → DELIVER
task-002: EXPLORE → IMPLEMENT → VERIFY → DELIVER
task-003: EXPLORE → IMPLEMENT → VERIFY → DELIVER
...
```

In this sense, the API server, worker process, Temporal worker, database, and frontend dashboard are the long-running components. Each individual task still has a finite lifecycle.

### 2. One task is long-running

One root task may last a long time because individual steps or waits are long:

```text
EXPLORE: 5 minutes
IMPLEMENT: 20 minutes
Wait for human approval: 2 days
VERIFY: 30 minutes
DELIVER: 1 minute
```

This requires durable execution, persistent state, signals, retries, timeouts, and resume behavior. Temporal is the mechanism in this project that supports that model.

## Non-Temporal execution

Without Temporal, the local task runner starts a background promise and calls the scheduler until the task becomes idle.

Conceptually:

```text
start(rootTaskId)
  ↓
runUntilIdle(rootTaskId)
  ↓
execute ready node
  ↓
execute next ready node
  ↓
finalize
```

This is useful for simple local execution but is not enough for robust long-running production work, because process restarts, human waits, worker crashes, long tests, and retry policies must all be handled manually.

A hand-built non-Temporal system would need at least:

```text
Task table
Plan table
Node table
Event table
Artifact table
Job queue
Worker process
Lease / lock
Retry policy
Heartbeat
Timeout
Human approval state
Resume logic
```

A simplified worker loop would look like:

```ts
while (workerRunning) {
  const node = await claimNextReadyNode();

  if (!node) {
    await sleep(1000);
    continue;
  }

  try {
    await markRunning(node);
    const artifacts = await execute(node);
    await saveArtifacts(artifacts);
    await markSucceeded(node);
    await enqueueDependentsIfReady(node);
  } catch (error) {
    await markFailed(node, error);
  }
}
```

Temporal provides many of these durable execution capabilities, so it is the preferred substrate once tasks may wait, retry, or resume across process restarts.

## Temporal execution model

With Temporal, each root task can be represented by one workflow execution.

The workflow does roughly this:

```text
start task
  ↓
loop:
  execute ready node
  if no ready node: stop loop
  if implementation succeeded: wait for human approval signal
  if node failed: stop loop
  ↓
finalize task
  ↓
mark workflow finished
```

The important point is that the loop is durable. Waiting inside the workflow does not mean a JavaScript process is busy forever. Temporal records workflow history and can replay or resume the workflow after crashes or worker restarts.

A key long-running point is human approval after implementation:

```text
IMPLEMENT succeeded
  ↓
markImplementationNeedsHuman
  ↓
wait for approveImplementation signal
  ↓
if rejected: mark rejected and stop
  ↓
if approved: continue to VERIFY
```

In code, this is represented by a Temporal signal handler and a condition wait:

```ts
setHandler(approveImplementationSignal, (approved) => {
  implementationApproval = approved;
});

await condition(() => implementationApproval !== undefined);
```

The workflow can remain logically waiting for minutes, hours, or days without relying on an in-memory HTTP request or an always-active thread.

## Responsibility split

The current architecture can be understood as:

```text
Four-stage plan = task lifecycle template
Temporal workflow = long-running durable execution carrier
SchedulerService = ready-node scheduling logic
NodeExecutor = node execution and artifact/event capture
PlanStore / EventStore / ArtifactStore = state and output record
```

More concretely:

- `PlannerService` creates the fixed four-node plan.
- `TaskPlan` and `TaskNode` model the executable graph and statuses.
- `getReadyNodes` determines which nodes are executable based on dependencies.
- `SchedulerService` starts the plan, executes ready nodes, and finalizes the task.
- `NodeExecutorService` runs each node through its backend and saves outputs as artifacts.
- `TemporalTaskRunnerService` starts a Temporal workflow and sends approval signals.
- `taskWorkflow` provides durable sequencing and human approval waiting.

## Current limitations

The current design is a good long-running workflow skeleton, but it is not yet a full production task-agent system.

Important limitations:

1. The plan is fixed and linear.

   ```text
   EXPLORE → IMPLEMENT → VERIFY → DELIVER
   ```

2. `dependsOn` supports DAG-like scheduling, but the planner currently creates only a chain.

3. `EXPLORE` produces a report; it does not yet produce structured work items or a refined sub-DAG.

4. `IMPLEMENT` currently produces implementation artifacts such as a patch; it is not yet a full code-application loop.

5. `VERIFY` is currently deterministic/local-runner oriented and does not yet represent multiple verification nodes such as unit, integration, UI, security, and regression checks.

6. Failure handling is basic. A failed node generally leads to final failure rather than automatic repair and re-verification.

7. In-memory stores are not sufficient for production long-running execution. Production needs durable persistence for tasks, plans, nodes, events, artifacts, and workflow metadata.

## Production evolution path

A production-grade version should evolve in stages.

### Stage 1: Keep the four phases but make state durable

Keep the current lifecycle:

```text
EXPLORE → IMPLEMENT → VERIFY → DELIVER
```

But ensure all important state is durable:

```text
RootTask
TaskPlan
TaskNode
Event
Artifact
Workflow execution state
Approval state
```

This makes task execution resumable and observable.

### Stage 2: Make EXPLORE produce a structured plan

Instead of only producing Markdown, `EXPLORE` or a new `PLAN` step should produce structured work items:

```json
{
  "workItems": [
    {
      "id": "inspect-auth-flow",
      "kind": "EXPLORE",
      "title": "Inspect auth flow",
      "dependsOn": []
    },
    {
      "id": "update-callback-route",
      "kind": "IMPLEMENT",
      "title": "Update OAuth callback route",
      "dependsOn": ["inspect-auth-flow"]
    },
    {
      "id": "add-auth-tests",
      "kind": "VERIFY",
      "title": "Add and run auth tests",
      "dependsOn": ["update-callback-route"]
    }
  ]
}
```

The system should validate this structure before executing it.

### Stage 3: Replace the fixed chain with a dynamic DAG

A richer plan may look like:

```text
PLAN
  ↓
EXPLORE-auth       EXPLORE-ui       EXPLORE-tests
  ↓                  ↓                ↓
IMPLEMENT-backend  IMPLEMENT-ui      IMPLEMENT-tests
  └──────────────┬───────┬────────────┘
                 ↓       ↓
            VERIFY-unit  VERIFY-integration
                 └───────┬────────────┘
                         ↓
                      DELIVER
```

This is where `dependsOn` becomes central. Independent nodes can run in parallel, while downstream nodes wait for their prerequisites.

### Stage 4: Add repair and replan loops

Real long-running tasks should not always fail immediately after one verification failure. They should be able to repair and verify again:

```text
IMPLEMENT
  ↓
VERIFY
  ↓ failed
REPAIR
  ↓
VERIFY
  ↓ passed
DELIVER
```

This is no longer a pure static DAG. It becomes:

```text
DAG + state machine
```

Temporal is well suited for this because workflows can express loops, conditions, retries, signals, and long waits.

## Recommended target model

A mature version of this project could use the following model:

```text
RootTask
  ↓
Temporal Workflow started
  ↓
PLAN node
  ↓
Plan Validator
  ↓
Human approval if high risk
  ↓
DAG Execution Loop
  ├─ claim ready nodes
  ├─ run activities
  ├─ save artifacts/events
  ├─ handle retries
  ├─ wait for signals
  └─ replan on failure
  ↓
DELIVER
  ↓
Workflow completed
```

The node types may eventually expand beyond the current four:

```text
EXPLORE
PLAN
IMPLEMENT
VERIFY
REVIEW
REPAIR
APPROVAL
DELIVER
ROLLBACK
```

The task statuses may also need to expand:

```text
DRAFT
APPROVED
ACTIVE
WAITING_FOR_HUMAN
SUCCEEDED
FAILED
CANCELLED
```

Node statuses may need:

```text
PENDING
READY
RUNNING
SUCCEEDED
FAILED
SKIPPED
NEEDS_HUMAN
CANCELLED
RETRYING
```

## Key conclusion

The existing `EXPLORE → IMPLEMENT → VERIFY → DELIVER` sequence is a finite task template. It does not itself make the system long-running.

Long-running behavior comes from the execution substrate around it:

```text
Temporal workflow
Scheduler
Worker process
Persistent stores
Signals for human approval
Retry and timeout policies
Event and artifact logs
```

With Temporal, a task can safely wait for human approval, survive worker restarts, and continue execution later. Without Temporal or equivalent durable infrastructure, the same four-stage flow is mostly a local one-shot scheduler run.
