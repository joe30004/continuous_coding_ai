# Phase 07：生产化准备

> 状态：partial（2026-07-29）。已补入基础 token / trusted-header 认证、项目角色与审计事件持久化骨架、关键操作权限/审计抽样覆盖、`/live`、degraded smoke CI、Docker/compose 入口，以及生产部署、环境变量、SQLite→Postgres 评估、数据保留与成本策略文档。OIDC、细粒度 RBAC、自动 retention cleanup、Postgres 双栈和 browser E2E 仍属于后续方向。

## 背景

如果项目只作为本地个人工具，SQLite、prototype UI 和本地 Temporal dev server 可以继续支撑。但如果要进入团队或生产使用，还需要补齐认证、权限、审计、多用户隔离、数据库迁移、部署和运行治理能力。

当前文档已经指出生产化缺口包括：

- 认证
- 权限
- 多用户隔离
- 审计日志
- 项目级权限边界
- 租户隔离
- 数据保留策略
- Postgres 迁移准备
- CI E2E
- UI 自动化测试
- 真 Temporal worker 环境 smoke test

## 阶段目标

让系统具备团队/生产环境试运行的基础条件。

## 实施步骤

### Step 1：认证与身份模型

新增用户身份模型：

- user id
- display name
- email / external id
- role
- created_at / updated_at

支持至少一种认证方式：

- 本地开发 token
- OIDC
- 反向代理传入身份 header

### Step 2：权限模型

定义项目级权限：

- project owner
- maintainer
- reviewer
- viewer
- automation service account

权限控制点：

- 创建 WorkItem
- 生成计划
- 审批 Human Gate
- 启动 Execution Run
- cancel / retry
- 修改 runtime limits
- 修改 backend profiles
- 执行 recovery

### Step 3：审计日志

新增审计事件：

- actor
- action
- target type
- target id
- before / after summary
- reason
- request id
- created_at

覆盖：

- approval decisions
- cancel / retry / recover
- config changes
- resource lock reclaim
- project agent start/signal
- integration actions

### Step 4：数据库迁移准备

SQLite 适合 MVP，但生产需要评估 Postgres。

准备项：

- schema migration 工具
- repository SQL 兼容性检查
- transaction boundary 梳理
- JSON 字段兼容策略
- index 梳理
- 并发写测试

### Step 5：部署与环境配置

补充：

- Dockerfile
- docker-compose for local full stack
- Temporal worker deployment docs
- API deployment docs
- environment variables reference
- health/readiness/liveness 区分

### Step 6：E2E 与 smoke 自动化

CI 增加：

- degraded smoke
- Temporal dev server smoke
- worker full-chain smoke
- UI browser smoke

可分层：

- PR 必跑：lint + unit + degraded smoke
- nightly：Temporal + worker + browser E2E

### Step 7：数据保留与成本治理

需要策略：

- artifacts 保留时间
- stdout/stderr/log retention
- patch set retention
- old execution runs cleanup
- agent token/cost budget
- project daily budget
- runaway workflow detection

## 验收标准

- API 有基本认证。
- 关键操作有权限检查。
- 关键操作写审计日志。
- 有生产部署说明和环境变量说明。
- 至少 degraded smoke 和 worker smoke 可在自动化环境运行。
- 有 SQLite 到 Postgres 的迁移评估文档。
- 有数据保留和成本预算策略。

## 非目标

本阶段不要求一次性完成企业级多租户 SaaS。目标是团队内部生产试运行所需的最低治理能力。

## 后续方向

完成本阶段后，可以考虑：

- 多租户隔离
- 组织/团队管理
- SSO
- 细粒度 RBAC
- 配额与计费
- 分布式 worker pool
- 长期运行任务 SLA
