# Temporal and LangGraph for iterative IM development

This document uses an enterprise instant messaging (IM) product as a concrete example of how Temporal and LangGraph can work together to drive long-running, iterative product development.

## Core idea

Given a broad requirement such as:

```text
Develop an enterprise IM system.
```

The system should not treat this as one giant implementation task. Instead, it should turn the requirement into a durable, iterative product-development process.

A useful division of responsibility is:

```text
Temporal manages long-running, reliable, recoverable execution.
LangGraph manages intelligent planning, decomposition, implementation reasoning, repair, and improvement strategy.
```

In other words:

- Temporal answers: what step is running, what is waiting, what failed, what should retry, what requires human approval, and how execution resumes after interruption.
- LangGraph answers: how to understand the requirement, how to split the work, what code areas are relevant, how to implement a feature, why verification failed, and what should be improved next.

## High-level architecture

A combined architecture can look like this:

```text
User request: develop an IM
  ↓
Temporal ProductDevelopmentWorkflow
  ↓
LangGraph Product Planner
  ↓
Temporal FeatureWorkflows
  ↓
LangGraph Explore / Implement / Repair / Review graphs
  ↓
Temporal verification, approval, delivery, and scheduling
```

Expanded:

```text
Temporal
  ├── Persist task and workflow state
  ├── Wait for human approval
  ├── Retry failed activities
  ├── Trigger the next iteration on a schedule
  ├── Track each feature lifecycle
  └── Recover after worker restarts

LangGraph
  ├── Analyze requirements
  ├── Decompose features
  ├── Decide the next useful action
  ├── Inspect code context
  ├── Generate implementation plans
  ├── Modify code or produce patches
  ├── Analyze test failures
  └── Propose future improvements from feedback and metrics
```

## IM product roadmap

A broad IM requirement can be split into product milestones.

### Milestone 1: MVP

```text
User login
User profile
Contacts
Direct conversation
Send text message
Realtime receive
Message history
Basic frontend pages
Basic tests
```

### Milestone 2: Group chat

```text
Create group
Invite members
Manage group members
Group messages
Group permissions
Group message history
```

### Milestone 3: Experience improvements

```text
Unread count
Read receipts
Typing indicator
Message recall
Message edit
Message search
Notifications
```

### Milestone 4: Production hardening

```text
Reliable delivery
Idempotency
Offline messages
Push notification
Audit log
Rate limiting
Risk control
Monitoring
Tracing
Load testing
Canary release
```

### Milestone 5: Continuous improvement

```text
Improve UI from user feedback
Optimize indexes from slow queries
Fix bugs from error logs
Add multi-tenancy from business growth
Improve permissions from security reviews
```

This roadmap is not meant to be completed in one run. It is a long-running product evolution process.

## Product-level Temporal workflow

At the product level, Temporal can run a long-lived workflow such as:

```text
ProductDevelopmentWorkflow(IM)
```

Conceptual flow:

```text
Collect requirement
  ↓
Call LangGraph to decompose product scope
  ↓
Generate roadmap
  ↓
Wait for human roadmap approval
  ↓
For each milestone:
    Start FeatureWorkflow
    Wait for feature completion
    Collect verification results
    If failed, run repair flow
    If succeeded, continue to next feature
  ↓
Periodically collect feedback and metrics
  ↓
Call LangGraph to generate the next improvement plan
  ↓
Continue iteration
```

Temporal is valuable here because IM development may last weeks or months. The process includes manual approvals, retries, failed features, worker restarts, and scheduled improvement cycles.

## LangGraph for initial decomposition

When the user only says:

```text
Develop an IM.
```

LangGraph can run a planner graph:

```text
Requirement understanding
  ↓
Domain analysis
  ↓
Architecture proposal
  ↓
Feature decomposition
  ↓
Dependency inference
  ↓
Risk analysis
  ↓
Verification strategy
  ↓
Structured plan output
```

Example output:

```json
{
  "product": "Enterprise IM",
  "milestones": [
    {
      "id": "mvp",
      "title": "IM MVP",
      "features": [
        "auth",
        "user-profile",
        "contacts",
        "direct-conversation",
        "message-send",
        "realtime-delivery",
        "message-history",
        "basic-web-ui"
      ]
    },
    {
      "id": "group-chat",
      "title": "Group Chat",
      "features": [
        "group-create",
        "group-membership",
        "group-message",
        "group-permission"
      ]
    }
  ],
  "risks": [
    "message ordering",
    "realtime connection stability",
    "permission model",
    "message persistence",
    "offline delivery"
  ]
}
```

LangGraph turns an ambiguous business request into a structured roadmap. Temporal then persists, executes, and supervises that roadmap.

## Feature workflow: authentication

The first feature can be:

```text
Support user login.
```

Temporal starts:

```text
FeatureWorkflow(auth)
```

The workflow can use the current four-stage lifecycle:

```text
EXPLORE → IMPLEMENT → VERIFY → DELIVER
```

Each stage can call LangGraph when intelligent reasoning or code interaction is needed.

### EXPLORE stage

Temporal calls an activity such as:

```text
runExploreGraph(feature = auth)
```

LangGraph performs:

```text
Inspect repository
  ↓
Find existing auth code
  ↓
Find user model
  ↓
Find routes or API layer
  ↓
Find frontend login page
  ↓
Find test framework
  ↓
Produce exploration report
```

Example artifact:

```json
{
  "feature": "auth",
  "relevantAreas": [
    "backend/user",
    "backend/session",
    "web/login",
    "tests/auth"
  ],
  "implementationNotes": [
    "Need User entity",
    "Need session token or cookie",
    "Need login API",
    "Need frontend form",
    "Need tests for success and failure"
  ],
  "risks": [
    "password hashing",
    "session expiration",
    "CSRF if cookie-based"
  ]
}
```

Temporal stores the report as an artifact.

### IMPLEMENT stage

Temporal calls:

```text
runImplementGraph(feature = auth, exploreReport)
```

LangGraph can perform:

```text
Load context
  ↓
Design implementation patch
  ↓
Edit backend user/session code
  ↓
Edit login API
  ↓
Edit frontend login page
  ↓
Add tests
  ↓
Self-review
  ↓
Output patch
```

If direct editing is allowed, LangGraph acts as the implementation executor. If the project is still artifact-only, LangGraph produces a patch artifact.

Example output:

```json
{
  "summary": "Added login API, session creation, and login UI.",
  "patch": "... unified diff ...",
  "diffStat": {
    "filesChanged": 8,
    "insertions": 430,
    "deletions": 20
  }
}
```

### VERIFY stage

Verification should be controlled by Temporal and deterministic tooling, not by the model declaring success.

Example verification commands:

```text
npm test -- auth
npm run typecheck
npm run lint
```

Example result:

```json
{
  "passed": false,
  "failedCommand": "npm test -- auth",
  "error": "Login should reject invalid password but returned 200"
}
```

### Repair loop

If verification fails, Temporal should not necessarily fail the whole feature immediately. It can start a repair loop:

```text
VERIFY failed
  ↓
Temporal calls RepairGraph
  ↓
LangGraph reads test failure
  ↓
LangGraph identifies likely cause
  ↓
LangGraph patches code or produces patch
  ↓
Temporal runs VERIFY again
```

Conceptually:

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

Temporal controls loop limits:

```text
If repair attempts > 3:
  mark NEEDS_HUMAN
  wait for human approval or intervention
```

LangGraph decides how to repair; Temporal decides whether, when, and how many times to run repair.

## Feature workflow: direct messages

After authentication, the next feature can be:

```text
Direct messaging.
```

LangGraph may decompose it into a feature DAG:

```text
message-schema
  ↓
conversation-model
  ↓
send-message-api
  ↓
message-history-api
  ↓
websocket-delivery
  ↓
frontend-chat-window
  ↓
tests
```

A more realistic DAG:

```text
             message-schema
                   ↓
        ┌──────────┴──────────┐
        ↓                     ↓
conversation-model      message-repository
        ↓                     ↓
        └──────────┬──────────┘
                   ↓
            send-message-api
                   ↓
        ┌──────────┴──────────┐
        ↓                     ↓
 websocket-delivery     message-history-api
        ↓                     ↓
        └──────────┬──────────┘
                   ↓
           frontend-chat-window
                   ↓
              verify-message-flow
```

Temporal manages this DAG by executing ready nodes, parallelizing independent work, waiting on dependencies, saving artifacts, retrying failed nodes, and invoking repair when needed.

LangGraph handles the intelligent implementation inside each complex node.

## Feature workflow: realtime delivery

Realtime delivery is a high-risk IM feature.

Requirement:

```text
User A sends a message.
User B receives it in realtime when online.
User B can fetch it from history when offline.
Message order is stable.
Duplicate sends do not create duplicate messages.
```

LangGraph can identify risks:

```text
WebSocket connection lifecycle
Message ordering
Deduplication
Offline storage
Acknowledgement mechanism
```

Temporal can enforce an architecture approval gate:

```text
LangGraph proposes realtime architecture
  ↓
Temporal stores architecture artifact
  ↓
Temporal marks task NEEDS_HUMAN
  ↓
Architect or product owner approves
  ↓
Temporal receives approval signal
  ↓
Implementation continues
```

High-risk architecture decisions should not be silently crossed by an autonomous implementation graph.

## Feature workflow: group chat

Group chat affects the permission model and may require refactoring previous direct-message assumptions.

LangGraph may discover:

```text
The existing conversation model only supports direct chat.
It should be generalized to conversation_type: direct | group.
A membership table is required.
Group roles are required: owner | admin | member.
```

Possible plan:

```text
refactor-conversation-model
  ↓
add-group-membership
  ↓
add-group-create-api
  ↓
add-group-invite-api
  ↓
add-group-message-permission-check
  ↓
update-ui
  ↓
verify-direct-chat-regression
  ↓
verify-group-chat
```

Temporal ensures that:

- refactoring happens before group features;
- direct-message regression tests still pass;
- group permissions are verified before delivery;
- permission-related changes can require human approval.

## Continuous improvement workflow

After the IM MVP is released, the product should keep improving based on evidence.

Continuous improvement inputs include:

```text
User feedback
Online error logs
Performance metrics
Slow queries
Security reviews
Test coverage
Product requests
Competitor analysis
Support tickets
```

Temporal can run a scheduled workflow:

```text
ContinuousImprovementWorkflow
```

Flow:

```text
Schedule tick
  ↓
Collect telemetry
  ↓
Collect user feedback
  ↓
LangGraph analyzes pain points
  ↓
Generate improvement backlog
  ↓
Human prioritization
  ↓
Start selected FeatureWorkflows
```

Example LangGraph output:

```json
{
  "improvements": [
    {
      "id": "message-search",
      "priority": "high",
      "reason": "Repeated user requests",
      "suggestedTasks": [
        "Add message indexing",
        "Add search API",
        "Add search UI",
        "Add permission filtering",
        "Add search tests"
      ]
    },
    {
      "id": "optimize-message-history",
      "priority": "high",
      "reason": "Slow query p95 above threshold",
      "suggestedTasks": [
        "Analyze query plan",
        "Add composite index",
        "Add pagination cursor",
        "Add load test"
      ]
    },
    {
      "id": "websocket-reconnect",
      "priority": "medium",
      "reason": "High disconnect rate",
      "suggestedTasks": [
        "Add heartbeat",
        "Add reconnect backoff",
        "Add missed-message sync"
      ]
    }
  ]
}
```

Temporal turns approved improvements into feature workflows.

## Example: message search improvement

User feedback:

```text
There are many chat records. It is hard to find messages. We need search.
```

Temporal creates:

```text
FeatureWorkflow(message-search)
```

LangGraph produces a DAG:

```text
EXPLORE-search-requirements
  ↓
DESIGN-search-permission-model
  ↓
┌─────────────────────────┬─────────────────────────┐
│ IMPLEMENT-search-index  │ IMPLEMENT-search-api    │
└─────────────┬───────────┴─────────────┬───────────┘
              ↓                         ↓
       IMPLEMENT-search-ui       IMPLEMENT-tests
              └────────────┬────────────┘
                           ↓
                  VERIFY-search-flow
                           ↓
                  VERIFY-permission-leak
                           ↓
                         DELIVER
```

The key check is:

```text
VERIFY-permission-leak
```

IM search must not return messages from conversations the user cannot access.

If verification fails:

```text
Test failed: user can search messages from a group they left.
  ↓
RepairGraph analyzes permission filtering
  ↓
Patch search query
  ↓
Run permission tests again
```

Temporal enforces that permission verification must pass before delivery.

## Clear boundary between Temporal and LangGraph

The boundary should stay explicit.

### Temporal should not be the thinking layer

Temporal should not decide:

```text
How should the IM be designed?
Why did the test fail?
What code should change?
What is the next product improvement?
```

These belong to LangGraph or another planner/model layer.

### LangGraph should not be the reliability layer

LangGraph should not be responsible for:

```text
Workflow persistence
Worker crash recovery
Activity retry
Human approval durable waits
Task locking
Cross-day state recovery
Final task state consistency
```

These belong to Temporal or an equivalent durable workflow runtime.

### Recommended division

```text
Temporal asks:
- Which node is ready?
- Has the node completed?
- Should it retry?
- Should it wait for a human?
- Has it timed out?
- Should the next feature start?

LangGraph asks:
- How should this requirement be decomposed?
- Which files or subsystems are relevant?
- How should the code change?
- Why did verification fail?
- What should be repaired?
- What should be improved next?
```

## Relationship to the current four stages

The current project has:

```text
EXPLORE → IMPLEMENT → VERIFY → DELIVER
```

For an IM system, this is too coarse if applied to the whole product as one task.

A better evolution is incremental.

### First evolution: feature-level decomposition

```text
Product: IM
  ↓
Feature: auth
  ↓
Feature: direct-message
  ↓
Feature: group-chat
  ↓
Feature: unread-count
  ↓
Feature: search
```

Each feature can still use:

```text
EXPLORE → IMPLEMENT → VERIFY → DELIVER
```

This is the most realistic first step.

### Second evolution: feature-internal DAG

For `direct-message`:

```text
EXPLORE
  ↓
PLAN
  ↓
message-schema
  ↓
conversation-model
  ↓
send-api
  ↓
websocket-delivery
  ↓
frontend-chat
  ↓
VERIFY
  ↓
DELIVER
```

Now `TaskNode.dependsOn` becomes central.

### Third evolution: repair loop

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

LangGraph repairs; Temporal controls attempts, state transitions, and human escalation.

### Fourth evolution: continuous improvement

```text
IM is online
  ↓
Collect feedback, metrics, logs, and tickets
  ↓
LangGraph analyzes improvement opportunities
  ↓
Temporal creates new FeatureWorkflows
  ↓
The product keeps evolving
```

## Concrete IM development route

A practical route can be:

### Milestone 1: Basic usable IM

```text
auth
user-profile
contacts
direct-conversation
send-message
message-history
basic-web-ui
```

Acceptance criteria:

```text
Two users can log in.
A user can see contacts.
A user can open a direct conversation.
A user can send text messages.
The receiver can see the message after refresh.
Tests pass.
```

### Milestone 2: Realtime communication

```text
websocket-gateway
connection-manager
online-presence
realtime-message-push
reconnect-sync
```

Acceptance criteria:

```text
When user A sends a message, online user B receives it within 1 second.
After reconnecting, missed messages can be synced.
Duplicate messages are not inserted twice.
```

### Milestone 3: Group chat

```text
group-create
group-membership
group-role
group-message
group-permission
```

Acceptance criteria:

```text
A user can create a group.
A user can invite members.
Non-members cannot read group messages.
Group messages are pushed to online members.
```

### Milestone 4: Message experience

```text
unread-count
read-receipt
typing-indicator
message-recall
message-edit
message-search
```

Acceptance criteria:

```text
Unread counts are accurate.
Read status is correct.
Search does not leak unauthorized messages.
Recall and edit operations have audit records.
```

### Milestone 5: Production hardening

```text
rate-limit
audit-log
monitoring
tracing
load-test
message-retention
backup-restore
security-review
```

Acceptance criteria:

```text
Messages are not lost under high concurrency.
Slow queries are observable.
Failures trigger alerts.
Permission boundaries pass security tests.
```

## Design principles

### 1. Temporal is the main controller

Do not let LangGraph run an unbounded autonomous loop.

Bad pattern:

```text
LangGraph endlessly runs plan → implement → verify → repair.
```

Problems:

```text
Hard to resume
Hard to audit
Hard to interrupt
Hard to limit cost
Hard to enforce timeouts
```

Better pattern:

```text
Temporal controls the main loop.
LangGraph performs bounded intelligent decisions or node-internal workflows.
```

### 2. LangGraph should output structured artifacts

Each LangGraph call should return structured data, for example:

```json
{
  "summary": "...",
  "createdTasks": [],
  "modifiedFiles": [],
  "risks": [],
  "verificationSuggestions": [],
  "requiresApproval": false
}
```

This allows Temporal and the scheduler to continue deterministically.

### 3. Verification must be externalized

LangGraph should not be the authority that declares its own work correct.

Preferred flow:

```text
LangGraph proposes implementation
  ↓
Temporal runs deterministic verification
  ↓
Tests, checks, and human review decide pass or fail
```

LangGraph can interpret failures and propose repairs, but verification should come from deterministic checks and review gates.

### 4. High-risk nodes require approval

For an IM system, these areas should usually trigger human approval:

```text
Authentication
Authorization
Permission model
Message deletion
Message search
Data migration
Encryption
Audit log
Production deployment
```

Temporal can model this directly:

```text
mark NEEDS_HUMAN
wait for approval signal
continue or reject
```

## Final model

A mature system can look like this:

```text
Temporal ProductDevelopmentWorkflow
  ├── LangGraph generates roadmap
  ├── Temporal manages FeatureWorkflows
  ├── LangGraph explores, implements, reviews, and repairs complex nodes
  ├── Temporal runs verification and approval gates
  └── LangGraph analyzes feedback and proposes the next improvement round
```

For the current project, the most practical starting point is:

```text
Temporal FeatureWorkflow
  └── EXPLORE → IMPLEMENT → VERIFY → DELIVER
          └── IMPLEMENT uses LangGraph internally
```

Then evolve toward:

```text
Temporal ProductDevelopmentWorkflow
  ├── LangGraph Product Planner
  ├── Dynamic feature DAGs
  ├── Repair loops
  ├── Human approval gates
  └── Continuous improvement workflows
```

This makes "develop an IM" a long-running, observable, recoverable, and continuously improving engineering process instead of a single oversized implementation step.
