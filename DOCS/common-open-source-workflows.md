# 通用开源平台 Workflow 模式分析

本文整理 GitHub Actions 等开源平台中常见的通用 workflow 类型，并说明它们如何映射到本项目的 `WorkflowDefinition` / LangGraph / Temporal 分层设计。

## 背景：本项目中的 Workflow 定位

本项目里的 workflow 可以分成两类概念：

| 概念 | 所属层 | 作用 |
| --- | --- | --- |
| `TaskWorkflow` | Temporal | 外层可靠编排：开始、执行 graph、结束、失败处理、重试 |
| `run_task_graph` activity | Temporal Activity + 应用桥接层 | Temporal 调用它，它再进入 LangGraph |
| `WorkflowDefinition` / YAML | 项目业务 DSL | 定义业务流程图：节点、依赖、版本、配置 |
| `TaskGraph` / `StateGraph` | LangGraph | 执行 workflow 定义出来的任务图 |
| `workflow_runs` / `workflow_node_runs` | 项目数据库状态 | 记录一次 workflow 执行和每个节点执行状态 |

因此，GitHub Actions 等平台里的 workflow YAML 更接近本项目的 `WorkflowDefinition`，而 GitHub runner / Actions 平台提供的可靠调度能力更接近本项目中 Temporal + Worker 的角色。

## 1. CI Workflow：持续集成

这是开源项目最常见的 workflow。

典型流程：

```text
checkout code
  -> setup runtime
  -> install dependencies
  -> lint
  -> type check
  -> unit test
  -> integration test
  -> upload test report / coverage
```

适合映射为本项目 workflow：

```text
INTAKE -> PREPARE_ENV -> LINT -> TEST -> REPORT
```

常见触发方式：

- pull request
- push to main
- 手动触发

GitHub Actions 官方文档将 workflows、jobs、steps、runners 作为 CI/CD 基本模型来介绍，见 [Understanding GitHub Actions](https://docs.github.com/en/actions/get-started/understand-github-actions)。

## 2. CD / Deploy Workflow：持续部署

典型流程：

```text
checkout
  -> build artifact
  -> run tests
  -> package
  -> deploy to staging
  -> smoke test
  -> manual approval
  -> deploy to production
  -> post-deploy verification
```

适合映射为：

```text
INTAKE -> BUILD -> VERIFY -> DEPLOY_STAGING -> SMOKE_TEST -> APPROVAL -> DEPLOY_PROD -> DELIVER
```

常见场景：

- Web 服务部署
- Docker 镜像发布
- 静态站点发布
- serverless function 发布

GitHub 官方 `actions/starter-workflows` 仓库包含大量 CI 和 deployment 模板，可参考 [actions/starter-workflows](https://github.com/actions/starter-workflows)。

## 3. Release Workflow：版本发布

开源项目常见的发布流程：

```text
detect version
  -> generate changelog
  -> run full test suite
  -> build packages
  -> create GitHub release
  -> upload artifacts
  -> publish package
  -> tag release
```

常见发布目标：

- npm
- PyPI
- Docker Hub / GHCR
- Maven Central
- crates.io
- GitHub Releases

适合映射为：

```text
INTAKE -> VERSION_CHECK -> CHANGELOG -> BUILD -> TEST -> PACKAGE -> PUBLISH -> DELIVER
```

GitHub 官方文档中关于维护和发布 Actions 的内容，也覆盖了发布自动化、依赖更新、版本管理等实践，见 [Releasing and maintaining actions](https://docs.github.com/en/actions/how-tos/create-and-publish-actions/release-and-maintain-actions)。

## 4. Code Quality Workflow：代码质量检查

典型流程：

```text
checkout
  -> format check
  -> lint
  -> type check
  -> complexity check
  -> static analysis
  -> coverage threshold
```

常见工具：

- Ruff / Flake8 / Black / mypy
- ESLint / Prettier / TypeScript
- golangci-lint
- Checkstyle / SpotBugs
- SonarQube
- CodeQL

适合映射为：

```text
INTAKE -> FORMAT_CHECK -> LINT -> TYPE_CHECK -> STATIC_ANALYSIS -> REPORT
```

这类 workflow 可以作为本项目 `VERIFY` 阶段的增强版本。

## 5. Security Scan Workflow：安全扫描

典型流程：

```text
checkout
  -> dependency vulnerability scan
  -> secret scan
  -> SAST
  -> container image scan
  -> license policy check
  -> report / block PR
```

常见工具：

- GitHub Dependency Review
- CodeQL
- Trivy
- OSV Scanner
- Semgrep
- Gitleaks
- Snyk

GitHub 官方提供 Dependency Review Action，用于在 PR 中检查依赖变更和漏洞风险，见 [Configuring the dependency review action](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/manage-your-dependency-security/configure-dependency-review-action) 和 [Dependency Review Action examples](https://github.com/actions/dependency-review-action/blob/main/docs/examples.md)。OSV 也提供 GitHub Action，见 [OSV-Scanner GitHub Action](https://google.github.io/osv-scanner/github-action/)。

适合映射为：

```text
INTAKE -> DEPENDENCY_SCAN -> SECRET_SCAN -> SAST -> LICENSE_CHECK -> SECURITY_REPORT
```

## 6. Dependency Update Workflow：依赖升级

典型流程：

```text
scheduled trigger
  -> check outdated dependencies
  -> update lockfile
  -> run tests
  -> open pull request
  -> assign reviewers
```

典型工具：

- Dependabot
- Renovate
- pip-tools
- npm-check-updates

适合映射为：

```text
SCHEDULED_INTAKE -> CHECK_OUTDATED -> UPDATE_DEPS -> TEST -> OPEN_PR -> DELIVER
```

这种 workflow 很适合长时间任务系统，因为它具备明显的“计划任务 + 执行 + 验证 + 产出 PR”模式。

## 7. PR Review Workflow：Pull Request 检查

典型流程：

```text
on pull_request
  -> validate title
  -> check changed files
  -> run targeted tests
  -> dependency review
  -> code owners review
  -> label PR
  -> comment summary
```

常见能力：

- 自动打 label
- 检查 PR title 是否符合 Conventional Commits
- 根据变更路径请求不同 reviewer
- 检查测试覆盖率变化
- 自动评论 CI 摘要

适合映射为：

```text
INTAKE -> DIFF_ANALYSIS -> TARGETED_VERIFY -> REVIEW_SUMMARY -> DELIVER
```

这和本项目未来的 agent code review / agent implement 方向高度契合。

## 8. Issue Triage Workflow：Issue 分流

开源项目常见自动化：

```text
on issue opened
  -> parse title/body
  -> classify bug/feature/question
  -> apply labels
  -> check duplicate
  -> request missing info
  -> assign maintainer
```

适合映射为：

```text
INTAKE -> CLASSIFY -> DUPLICATE_CHECK -> LABEL -> ASSIGN -> RESPOND
```

如果引入 LLM agent，这类 workflow 很有价值。

## 9. Documentation Workflow：文档生成和发布

典型流程：

```text
checkout
  -> validate markdown links
  -> build docs
  -> run spell check
  -> generate API docs
  -> deploy docs site
```

常见目标：

- GitHub Pages
- MkDocs
- Docusaurus
- Sphinx
- Javadoc
- Storybook

GitHub Actions 支持 Pages 等自动发布模板，starter workflows 中也包含相关类别，见 [actions/starter-workflows](https://github.com/actions/starter-workflows)。

适合映射为：

```text
INTAKE -> DOC_BUILD -> LINK_CHECK -> SPELL_CHECK -> PUBLISH_DOCS -> DELIVER
```

## 10. Container Build Workflow：镜像构建发布

典型流程：

```text
checkout
  -> docker build
  -> run image tests
  -> scan image
  -> login registry
  -> push image
  -> sign image
  -> generate SBOM
```

适合映射为：

```text
INTAKE -> BUILD_IMAGE -> TEST_IMAGE -> SCAN_IMAGE -> SIGN -> PUSH -> DELIVER
```

常见 registry：

- GHCR
- Docker Hub
- ECR
- GCR / Artifact Registry
- ACR

## 11. Infrastructure Workflow：基础设施变更

常见于 Terraform / Pulumi / Kubernetes。

典型流程：

```text
checkout
  -> terraform fmt
  -> terraform validate
  -> terraform plan
  -> comment plan on PR
  -> manual approval
  -> terraform apply
```

适合映射为：

```text
INTAKE -> VALIDATE_IAC -> PLAN_INFRA -> REVIEW_APPROVAL -> APPLY -> DELIVER
```

这类 workflow 对审批和可追溯记录要求高，也适合 Temporal + SQLite 的长任务系统。

## 12. Scheduled Maintenance Workflow：定时维护

典型流程：

```text
cron trigger
  -> cleanup old artifacts
  -> rotate reports
  -> refresh cache
  -> sync external data
  -> notify result
```

适合映射为：

```text
SCHEDULED_INTAKE -> RUN_MAINTENANCE -> VERIFY -> NOTIFY
```

GitHub Actions 支持 `schedule` 触发器；本项目如果未来要做定时任务，也可以借鉴。

## 13. Matrix Test Workflow：多版本/多平台测试

典型流程：

```text
for os in [ubuntu, windows, macos]
  for python in [3.10, 3.11, 3.12]
    install
    test
aggregate results
```

适合映射为：

```text
INTAKE -> EXPAND_MATRIX -> RUN_PARALLEL_TESTS -> AGGREGATE -> REPORT
```

这对 LangGraph 很有启发：workflow 不一定是线性的，也可以是 DAG 或 fan-out/fan-in。

## 14. Benchmark / Performance Workflow：性能回归检查

典型流程：

```text
checkout
  -> run benchmark
  -> compare with baseline
  -> detect regression
  -> comment result
  -> store artifact
```

适合映射为：

```text
INTAKE -> RUN_BENCHMARK -> COMPARE_BASELINE -> PERF_REPORT -> DELIVER
```

常见于数据库、编译器、前端框架、机器学习库等开源项目。

## 15. AI Agent Workflow：AI 辅助开发流程

这是和本项目最相关的一类。

典型流程：

```text
receive task
  -> inspect repo
  -> create plan
  -> modify code
  -> run tests
  -> review diff
  -> produce summary / PR
```

适合本项目当前方向：

```text
INTAKE -> EXPLORE -> PLAN -> IMPLEMENT -> VERIFY -> REVIEW -> DELIVER
```

本项目 README 当前默认流程是：

```text
INTAKE -> EXPLORE -> PLAN -> VERIFY -> DELIVER
```

如果要做真正的 agent coding，可以继续加入：

```text
IMPLEMENT
REVIEW
PATCH
ROLLBACK
HUMAN_APPROVAL
```

## 推荐本项目优先支持的通用 Workflow

### 第一优先级：软件开发主线

```text
1. code_quality_check
2. ci_test
3. agent_implement
4. pr_review
5. release
```

原因：这些与本项目“任务管理 + agent execution + artifact”最贴近。

### 第二优先级：安全和运维

```text
6. security_scan
7. dependency_update
8. deploy
9. infra_plan_apply
```

原因：这些是长任务、高风险、需要审计记录和人工确认的场景，很适合 Temporal。

### 第三优先级：社区协作

```text
10. issue_triage
11. docs_publish
12. scheduled_maintenance
```

原因：适合做自动化，但不是本项目最核心的能力。

## 可以抽象的通用节点类型

为了支持上述 workflow，本项目可以考虑抽象一组通用 node：

```text
checkout_repo
setup_runtime
install_dependencies
run_command
run_tests
run_linter
run_static_analysis
collect_artifacts
parse_report
llm_analyze
llm_plan
llm_implement
human_approval
create_pull_request
post_comment
send_notification
deploy
rollback
```

示例 YAML：

```yaml
apiVersion: task-manager/v1
kind: Workflow
metadata:
  id: ci_test
  version: 1
  name: CI Test Workflow
spec:
  entrypoint: install
  nodes:
    - id: install
      uses: shell.run
      with:
        command: pip install -e ".[dev]"

    - id: lint
      uses: shell.run
      needs: [install]
      with:
        command: python -m ruff check .

    - id: test
      uses: shell.run
      needs: [install]
      with:
        command: python -m pytest

    - id: report
      uses: artifact.summary
      needs: [lint, test]
```

## 和 GitHub Actions 的对应关系

| GitHub Actions | 本项目可对应为 |
| --- | --- |
| workflow YAML | `WorkflowDefinition` YAML |
| job | workflow node 或 node group |
| step | node 内部动作，或更细粒度 node |
| action | `uses` 指向的 platform node |
| runner | worker |
| artifact | `artifacts` 表 |
| workflow run | `workflow_runs` 表 |
| job run | `workflow_node_runs` 表 |
| secrets | permissions/config/env 管理 |
| environments approval | human approval node |

## 参考资料

- [GitHub Docs — Understanding GitHub Actions](https://docs.github.com/en/actions/get-started/understand-github-actions)
- [GitHub Docs — Quickstart for GitHub Actions](https://docs.github.com/en/actions/get-started/quickstart)
- [GitHub Docs — Creating an example workflow](https://docs.github.com/en/actions/tutorials/create-an-example-workflow)
- [GitHub — actions/starter-workflows](https://github.com/actions/starter-workflows)
- [GitHub Docs — Configuring the dependency review action](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/manage-your-dependency-security/configure-dependency-review-action)
- [GitHub — Dependency Review Action examples](https://github.com/actions/dependency-review-action/blob/main/docs/examples.md)
- [OSV-Scanner GitHub Action](https://google.github.io/osv-scanner/github-action/)
- [OWASP GitHub Actions Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/GitHub_Actions_Security_Cheat_Sheet.html)
- [GitHub Docs — Secure use reference](https://docs.github.com/en/actions/reference/security/secure-use)
- [OpenSSF — Mitigating Attack Vectors in GitHub Workflows](https://openssf.org/blog/2024/08/12/mitigating-attack-vectors-in-github-workflows/)
