from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.db.connection import open_connection

DEFAULT_PROJECT_ID = "default"
DEFAULT_PROJECT_NAME = "Default Project"
DEFAULT_PROJECT_DESCRIPTION = "Backfilled project for tasks created before project support."
DEFAULT_PROJECT_BRANCH = "main"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  repo_path TEXT NOT NULL,
  description TEXT,
  default_branch TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  email TEXT,
  external_id TEXT,
  role TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_memberships (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  role TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_events (
  id TEXT PRIMARY KEY,
  actor_user_id TEXT,
  actor_display TEXT,
  action TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT,
  project_id TEXT,
  before_json TEXT,
  after_json TEXT,
  reason TEXT,
  request_id TEXT,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  project_id TEXT,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  status TEXT NOT NULL,
  workflow_id TEXT,
  workflow_run_id TEXT,
  workflow_definition_id TEXT,
  workflow_definition_version TEXT,
  workflow_definition_sha256 TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  type TEXT NOT NULL,
  message TEXT NOT NULL,
  payload_json TEXT,
  created_at TEXT NOT NULL,
  idempotency_key TEXT,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS artifacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  type TEXT NOT NULL,
  name TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  workflow_run_id TEXT,
  node_run_id TEXT,
  idempotency_key TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS workflow_definitions (
  id TEXT NOT NULL,
  version TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT,
  yaml_text TEXT NOT NULL,
  normalized_json TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 0,
  is_builtin INTEGER NOT NULL DEFAULT 0,
  category TEXT NOT NULL DEFAULT 'default',
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (id, version)
);

CREATE TABLE IF NOT EXISTS workflow_drafts (
  workflow_id TEXT PRIMARY KEY,
  yaml_text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_runs (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  workflow_id TEXT NOT NULL,
  workflow_version TEXT NOT NULL,
  workflow_sha256 TEXT NOT NULL,
  temporal_workflow_id TEXT,
  temporal_run_id TEXT,
  status TEXT NOT NULL,
  input_json TEXT,
  output_json TEXT,
  error_json TEXT,
  pipeline_step_order INTEGER,
  pipeline_step_key TEXT,
  pipeline_step_name TEXT,
  started_at TEXT,
  completed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS task_pipeline_steps (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  step_order INTEGER NOT NULL,
  step_key TEXT NOT NULL,
  step_name TEXT NOT NULL,
  workflow_id TEXT NOT NULL,
  workflow_version TEXT NOT NULL,
  workflow_sha256 TEXT NOT NULL,
  plan_step_id TEXT,
  instructions TEXT,
  expected_output TEXT,
  needs_json TEXT NOT NULL DEFAULT '[]',
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_step_id) REFERENCES work_item_plan_steps(id) ON DELETE SET NULL,
  UNIQUE(task_id, step_order)
);

CREATE TABLE IF NOT EXISTS task_templates (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT,
  enabled INTEGER NOT NULL DEFAULT 1,
  execution_mode TEXT NOT NULL DEFAULT 'workflow',
  workflow_id TEXT,
  workflow_version TEXT,
  title_template TEXT NOT NULL DEFAULT '{description_first_line}',
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  CHECK(execution_mode IN ('workflow', 'pipeline'))
);

CREATE TABLE IF NOT EXISTS task_template_pipeline_steps (
  id TEXT PRIMARY KEY,
  template_id TEXT NOT NULL,
  step_order INTEGER NOT NULL,
  step_key TEXT NOT NULL,
  step_name TEXT NOT NULL,
  workflow_id TEXT NOT NULL,
  workflow_version TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(template_id) REFERENCES task_templates(id) ON DELETE CASCADE,
  UNIQUE(template_id, step_order),
  UNIQUE(template_id, step_key)
);

CREATE TABLE IF NOT EXISTS workflow_node_runs (
  id TEXT PRIMARY KEY,
  workflow_run_id TEXT NOT NULL,
  node_id TEXT NOT NULL,
  node_type TEXT NOT NULL,
  status TEXT NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 1,
  config_json TEXT,
  input_json TEXT,
  output_json TEXT,
  error_json TEXT,
  started_at TEXT,
  completed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(workflow_run_id) REFERENCES workflow_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS workflow_start_outbox (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL UNIQUE,
  workflow_id TEXT NOT NULL UNIQUE,
  task_queue TEXT NOT NULL,
  status TEXT NOT NULL,
  temporal_run_id TEXT,
  attempt_count INTEGER NOT NULL DEFAULT 0,
  locked_at TEXT,
  locked_by TEXT,
  last_error_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS side_effects (
  id TEXT PRIMARY KEY,
  workflow_run_id TEXT NOT NULL,
  node_id TEXT NOT NULL,
  node_run_id TEXT,
  attempt INTEGER NOT NULL DEFAULT 1,
  side_effect_type TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL,
  input_sha256 TEXT,
  result_json TEXT,
  error_json TEXT,
  external_ref TEXT,
  started_at TEXT,
  completed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(workflow_run_id) REFERENCES workflow_runs(id) ON DELETE CASCADE,
  FOREIGN KEY(node_run_id) REFERENCES workflow_node_runs(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS resource_locks (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  resource_key TEXT NOT NULL,
  mode TEXT NOT NULL,
  holder_type TEXT NOT NULL,
  holder_id TEXT NOT NULL,
  task_id TEXT,
  workflow_run_id TEXT,
  acquired_at TEXT NOT NULL,
  released_at TEXT,
  expires_at TEXT,
  heartbeat_at TEXT,
  status TEXT NOT NULL,
  metadata_json TEXT,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL,
  FOREIGN KEY(workflow_run_id) REFERENCES workflow_runs(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS runtime_components (
  name TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  detail_json TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS backlog_items (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_id TEXT NOT NULL,
  rule_id TEXT,
  window_start TEXT,
  idempotency_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 0,
  risk_level TEXT NOT NULL DEFAULT 'LOW',
  claimed_at TEXT,
  claimed_by TEXT,
  claim_expires_at TEXT,
  claim_attempts INTEGER NOT NULL DEFAULT 0,
  task_id TEXT,
  workflow_id TEXT,
  workflow_run_id TEXT,
  result_summary TEXT,
  error_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(rule_id) REFERENCES project_automation_rules(id) ON DELETE SET NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS project_automation_rules (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  name TEXT NOT NULL,
  source_type TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  default_priority INTEGER NOT NULL DEFAULT 0,
  default_risk_level TEXT NOT NULL DEFAULT 'LOW',
  payload_json TEXT,
  mode TEXT NOT NULL DEFAULT 'propose-only',
  paused_at TEXT,
  paused_until TEXT,
  pause_reason TEXT,
  cooldown_until TEXT,
  policy_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS scheduler_firings (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  rule_id TEXT,
  trigger_type TEXT NOT NULL,
  window_start TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL,
  backlog_item_id TEXT,
  task_id TEXT,
  workflow_id TEXT,
  workflow_run_id TEXT,
  error_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  completed_at TEXT,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(rule_id) REFERENCES project_automation_rules(id) ON DELETE SET NULL,
  FOREIGN KEY(backlog_item_id) REFERENCES backlog_items(id) ON DELETE SET NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS project_agents (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL UNIQUE,
  mode TEXT NOT NULL DEFAULT 'ASSISTED',
  enabled INTEGER NOT NULL DEFAULT 1,
  max_concurrent_tasks INTEGER NOT NULL DEFAULT 1,
  daily_budget REAL,
  next_wakeup_at TEXT,
  last_observed_at TEXT,
  state TEXT NOT NULL DEFAULT 'IDLE',
  settings_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS project_agent_runs (
  id TEXT PRIMARY KEY,
  project_agent_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  trigger_type TEXT NOT NULL,
  trigger_payload_json TEXT,
  idempotency_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL,
  observation_json TEXT,
  decision_json TEXT,
  proposals_created INTEGER NOT NULL DEFAULT 0,
  tasks_started INTEGER NOT NULL DEFAULT 0,
  error_json TEXT,
  started_at TEXT,
  completed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_agent_id) REFERENCES project_agents(id) ON DELETE CASCADE,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS project_state (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  key TEXT NOT NULL,
  value_json TEXT,
  source_run_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(source_run_id) REFERENCES project_agent_runs(id) ON DELETE SET NULL,
  UNIQUE(project_id, key)
);

CREATE TABLE IF NOT EXISTS budget_usage (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  usage_date TEXT NOT NULL,
  backend TEXT NOT NULL,
  model TEXT NOT NULL,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  total_tokens INTEGER NOT NULL DEFAULT 0,
  cost REAL NOT NULL DEFAULT 0,
  runtime_seconds REAL NOT NULL DEFAULT 0,
  task_count INTEGER NOT NULL DEFAULT 0,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS approval_requests (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  project_agent_id TEXT,
  project_agent_run_id TEXT,
  backlog_item_id TEXT,
  task_id TEXT,
  workflow_id TEXT,
  workflow_run_id TEXT,
  status TEXT NOT NULL,
  risk_level TEXT NOT NULL,
  risk_reason TEXT NOT NULL,
  diff_summary_json TEXT,
  commands_to_run_json TEXT,
  files_to_modify_json TEXT,
  requested_by TEXT,
  approved_by TEXT,
  decision TEXT,
  decision_reason TEXT,
  requested_at TEXT NOT NULL,
  decided_at TEXT,
  expires_at TEXT,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(project_agent_id) REFERENCES project_agents(id) ON DELETE SET NULL,
  FOREIGN KEY(project_agent_run_id) REFERENCES project_agent_runs(id) ON DELETE SET NULL,
  FOREIGN KEY(backlog_item_id) REFERENCES backlog_items(id) ON DELETE SET NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS automation_decisions (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  project_agent_id TEXT,
  project_agent_run_id TEXT,
  rule_id TEXT,
  backlog_item_id TEXT,
  candidate_id TEXT NOT NULL,
  mode TEXT NOT NULL,
  decision TEXT NOT NULL,
  would_run INTEGER NOT NULL DEFAULT 0,
  risk_level TEXT NOT NULL,
  risk_reasons_json TEXT,
  matched_allowlist_json TEXT,
  matched_denylist_json TEXT,
  budget_snapshot_json TEXT,
  concurrency_snapshot_json TEXT,
  storm_snapshot_json TEXT,
  cooldown_snapshot_json TEXT,
  trace_json TEXT,
  execution_status TEXT,
  task_id TEXT,
  workflow_id TEXT,
  workflow_run_id TEXT,
  branch_name TEXT,
  pull_request_url TEXT,
  pull_request_number TEXT,
  verification_summary_json TEXT,
  artifacts_summary_json TEXT,
  usage_snapshot_json TEXT,
  execution_error_json TEXT,
  completed_at TEXT,
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(project_agent_id) REFERENCES project_agents(id) ON DELETE SET NULL,
  FOREIGN KEY(project_agent_run_id) REFERENCES project_agent_runs(id) ON DELETE SET NULL,
  FOREIGN KEY(rule_id) REFERENCES project_automation_rules(id) ON DELETE SET NULL,
  FOREIGN KEY(backlog_item_id) REFERENCES backlog_items(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS work_items (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT,
  source TEXT NOT NULL DEFAULT 'manual',
  requester TEXT,
  status TEXT NOT NULL,
  current_plan_id TEXT,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS work_item_plans (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  status TEXT NOT NULL,
  requirement_summary TEXT NOT NULL,
  complexity_size TEXT NOT NULL,
  complexity_score INTEGER NOT NULL,
  complexity_json TEXT NOT NULL,
  decomposition_strategy TEXT NOT NULL,
  open_questions_json TEXT NOT NULL,
  risks_json TEXT NOT NULL,
  human_gates_json TEXT NOT NULL,
  raw_plan_json TEXT NOT NULL,
  validation_status TEXT NOT NULL,
  validation_errors_json TEXT,
  semantic_quality_status TEXT,
  semantic_quality_errors_json TEXT,
  execution_plan_status TEXT,
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  approved_at TEXT,
  rejected_at TEXT,
  superseded_at TEXT,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  UNIQUE(work_item_id, version)
);

CREATE TABLE IF NOT EXISTS work_item_plan_steps (
  id TEXT PRIMARY KEY,
  plan_id TEXT NOT NULL,
  step_key TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  step_order INTEGER NOT NULL,
  delivery_phase_id TEXT,
  delivery_phase_name TEXT,
  delivery_phase_order INTEGER,
  process_phase_id TEXT,
  process_phase_name TEXT,
  process_phase_order INTEGER,
  expected_output TEXT NOT NULL,
  acceptance_criteria_json TEXT NOT NULL,
  dependencies_json TEXT NOT NULL,
  suggested_task_type TEXT,
  affected_areas_json TEXT,
  verification_strategy_json TEXT NOT NULL,
  risk_level TEXT NOT NULL,
  human_gate_required INTEGER NOT NULL DEFAULT 0,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
  UNIQUE(plan_id, step_key),
  UNIQUE(plan_id, step_order)
);

CREATE TABLE IF NOT EXISTS work_item_task_links (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  plan_step_id TEXT,
  task_id TEXT NOT NULL,
  pipeline_step_id TEXT,
  link_type TEXT NOT NULL,
  source_plan_step_ids_json TEXT,
  materialization_key TEXT,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_step_id) REFERENCES work_item_plan_steps(id) ON DELETE SET NULL,
  FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
  FOREIGN KEY(pipeline_step_id) REFERENCES task_pipeline_steps(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS task_dependencies (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  upstream_task_id TEXT NOT NULL,
  downstream_task_id TEXT NOT NULL,
  dependency_type TEXT NOT NULL DEFAULT 'finish_to_start',
  source_upstream_plan_step_id TEXT,
  source_downstream_plan_step_id TEXT,
  source_plan_step_dependency TEXT,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
  FOREIGN KEY(upstream_task_id) REFERENCES tasks(id) ON DELETE CASCADE,
  FOREIGN KEY(downstream_task_id) REFERENCES tasks(id) ON DELETE CASCADE,
  FOREIGN KEY(source_upstream_plan_step_id) REFERENCES work_item_plan_steps(id) ON DELETE SET NULL,
  FOREIGN KEY(source_downstream_plan_step_id) REFERENCES work_item_plan_steps(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS work_item_execution_packages (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  package_id TEXT NOT NULL,
  wave_id TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  role TEXT NOT NULL,
  task_type TEXT NOT NULL,
  source_plan_step_ids_json TEXT NOT NULL,
  affected_paths_json TEXT NOT NULL,
  required_capabilities_json TEXT NOT NULL,
  human_gate_required INTEGER NOT NULL DEFAULT 0,
  isolation_hints_json TEXT NOT NULL,
  status TEXT NOT NULL,
  materialized_task_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
  FOREIGN KEY(materialized_task_id) REFERENCES tasks(id) ON DELETE SET NULL,
  UNIQUE(plan_id, package_id)
);

CREATE TABLE IF NOT EXISTS work_item_execution_dependencies (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  upstream_package_id TEXT NOT NULL,
  downstream_package_id TEXT NOT NULL,
  dependency_type TEXT NOT NULL,
  metadata_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS work_item_execution_conflicts (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  left_package_id TEXT NOT NULL,
  right_package_id TEXT NOT NULL,
  severity TEXT NOT NULL,
  reason TEXT NOT NULL,
  metadata_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS work_item_spec_freezes (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  status TEXT NOT NULL,
  api_contract_json TEXT NOT NULL,
  db_contract_json TEXT NOT NULL,
  state_transitions_json TEXT NOT NULL,
  acceptance_criteria_json TEXT NOT NULL,
  shared_types_json TEXT NOT NULL,
  module_ownership_json TEXT NOT NULL,
  human_gate_required INTEGER NOT NULL DEFAULT 0,
  approved_at TEXT,
  approved_by TEXT,
  rejection_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
  UNIQUE(plan_id, version)
);

CREATE TABLE IF NOT EXISTS work_item_patch_sets (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  work_package_id TEXT NOT NULL,
  producing_task_id TEXT NOT NULL,
  base_commit TEXT NOT NULL,
  status TEXT NOT NULL,
  diff_artifact_path TEXT,
  diff_text TEXT,
  affected_paths_json TEXT NOT NULL,
  added_tests_json TEXT NOT NULL,
  verification_commands_json TEXT NOT NULL,
  verification_result_json TEXT NOT NULL,
  assumptions_json TEXT NOT NULL,
  integration_notes TEXT NOT NULL,
  risk_level TEXT NOT NULL,
  spec_freeze_id TEXT,
  declared_spec_drift INTEGER NOT NULL DEFAULT 0,
  superseded_by_patch_set_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
  FOREIGN KEY(producing_task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS work_item_patch_apply_attempts (
  id TEXT PRIMARY KEY,
  patch_set_id TEXT NOT NULL,
  integration_task_id TEXT NOT NULL,
  target_commit_before TEXT NOT NULL,
  target_commit_after TEXT,
  status TEXT NOT NULL,
  conflict_files_json TEXT NOT NULL,
  test_commands_json TEXT NOT NULL,
  test_result_json TEXT NOT NULL,
  error_json TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(patch_set_id) REFERENCES work_item_patch_sets(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS work_item_integration_runs (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  workflow_id TEXT,
  workflow_run_id TEXT,
  attempt INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL,
  integration_task_id TEXT NOT NULL,
  resource_lock_id TEXT,
  current_patch_set_id TEXT,
  applied_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
  blocked_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
  repair_package_ids_json TEXT NOT NULL DEFAULT '[]',
  target_base_commit TEXT,
  target_head_commit TEXT,
  full_verification_id TEXT,
  delivery_allowed INTEGER NOT NULL DEFAULT 0,
  error_json TEXT,
  started_at TEXT,
  completed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS work_item_integration_verifications (
  id TEXT PRIMARY KEY,
  integration_run_id TEXT NOT NULL,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  integration_task_id TEXT NOT NULL,
  status TEXT NOT NULL,
  commands_json TEXT NOT NULL DEFAULT '[]',
  result_json TEXT NOT NULL DEFAULT '{}',
  final_commit TEXT,
  delivery_allowed INTEGER NOT NULL DEFAULT 0,
  error_json TEXT,
  created_at TEXT NOT NULL,
  completed_at TEXT,
  FOREIGN KEY(integration_run_id) REFERENCES work_item_integration_runs(id) ON DELETE CASCADE,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS work_item_patch_drift_approvals (
  id TEXT PRIMARY KEY,
  patch_set_id TEXT NOT NULL,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  approved_by TEXT,
  reason TEXT,
  scope_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  FOREIGN KEY(patch_set_id) REFERENCES work_item_patch_sets(id) ON DELETE CASCADE,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS work_item_repair_packages (
  id TEXT PRIMARY KEY,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  source_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
  applied_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
  conflict_files_json TEXT NOT NULL DEFAULT '[]',
  failed_tests_json TEXT NOT NULL DEFAULT '[]',
  spec_freeze_id TEXT,
  repair_goal TEXT NOT NULL,
  max_repair_attempts INTEGER NOT NULL DEFAULT 2,
  attempt_count INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  created_task_id TEXT,
  produced_patch_set_id TEXT,
  error_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
  FOREIGN KEY(created_task_id) REFERENCES tasks(id) ON DELETE SET NULL,
  FOREIGN KEY(produced_patch_set_id) REFERENCES work_item_patch_sets(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS planning_agent_run_traces (
  id TEXT PRIMARY KEY,
  work_item_id TEXT,
  plan_id TEXT,
  run_id TEXT NOT NULL,
  agent_provider TEXT NOT NULL,
  agent_role TEXT NOT NULL,
  prompt_template_version TEXT,
  input_hash TEXT NOT NULL,
  input_summary TEXT,
  context_hash TEXT,
  context_summary TEXT,
  output_hash TEXT,
  output_summary TEXT,
  command TEXT,
  working_directory TEXT,
  permission_mode TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL,
  duration_ms INTEGER NOT NULL,
  exit_code INTEGER,
  parse_status TEXT NOT NULL,
  schema_validation_status TEXT NOT NULL,
  rule_score_json TEXT,
  agent_score_json TEXT,
  final_score_json TEXT,
  fallback_used TEXT,
  error_summary TEXT,
  cli_attempt_json TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE SET NULL,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS planning_approval_records (
  id TEXT PRIMARY KEY,
  approval_request_id TEXT,
  work_item_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  gate_stage TEXT NOT NULL,
  required_reason TEXT NOT NULL,
  related_step_ids_json TEXT NOT NULL DEFAULT '[]',
  approval_status TEXT NOT NULL,
  approver TEXT,
  comment TEXT,
  requested_at TEXT NOT NULL,
  decided_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
  FOREIGN KEY(approval_request_id) REFERENCES approval_requests(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_projects_name ON projects(name);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_external_id ON users(external_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_project_memberships_project_user
  ON project_memberships(project_id, user_id);
CREATE INDEX IF NOT EXISTS idx_project_memberships_user
  ON project_memberships(user_id);
CREATE INDEX IF NOT EXISTS idx_audit_events_project_created
  ON audit_events(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_events_actor_created
  ON audit_events(actor_user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_events_action_created
  ON audit_events(action, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_task_events_task_id ON task_events(task_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_task_id ON artifacts(task_id);
CREATE INDEX IF NOT EXISTS idx_workflow_definitions_active
  ON workflow_definitions(id, is_active);
CREATE INDEX IF NOT EXISTS idx_workflow_definitions_sha256
  ON workflow_definitions(sha256);
CREATE INDEX IF NOT EXISTS idx_workflow_drafts_updated_at
  ON workflow_drafts(updated_at);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_task_id ON workflow_runs(task_id);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_status ON workflow_runs(status);
CREATE INDEX IF NOT EXISTS idx_task_pipeline_steps_task_order
  ON task_pipeline_steps(task_id, step_order);
CREATE INDEX IF NOT EXISTS idx_workflow_node_runs_workflow_run_id
  ON workflow_node_runs(workflow_run_id);
CREATE INDEX IF NOT EXISTS idx_workflow_node_runs_status ON workflow_node_runs(status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_node_runs_unique_attempt
  ON workflow_node_runs(workflow_run_id, node_id, attempt);
CREATE INDEX IF NOT EXISTS idx_workflow_start_outbox_status_updated
  ON workflow_start_outbox(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_workflow_start_outbox_workflow_id
  ON workflow_start_outbox(workflow_id);
CREATE INDEX IF NOT EXISTS idx_side_effects_workflow_node
  ON side_effects(workflow_run_id, node_id, attempt, side_effect_type);
CREATE INDEX IF NOT EXISTS idx_side_effects_status_updated
  ON side_effects(status, updated_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_resource_locks_active_exclusive
  ON resource_locks(resource_key)
  WHERE status = 'ACTIVE' AND mode = 'exclusive';
CREATE INDEX IF NOT EXISTS idx_resource_locks_project_status
  ON resource_locks(project_id, status, acquired_at);
CREATE INDEX IF NOT EXISTS idx_resource_locks_task_status
  ON resource_locks(task_id, status, acquired_at);
CREATE INDEX IF NOT EXISTS idx_resource_locks_status_expires
  ON resource_locks(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_resource_locks_holder_status
  ON resource_locks(holder_type, holder_id, status);
CREATE INDEX IF NOT EXISTS idx_runtime_components_status ON runtime_components(status);
CREATE INDEX IF NOT EXISTS idx_runtime_components_last_seen_at
  ON runtime_components(last_seen_at);
CREATE INDEX IF NOT EXISTS idx_backlog_items_project_status_priority
  ON backlog_items(project_id, status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_backlog_items_task_id ON backlog_items(task_id);
CREATE INDEX IF NOT EXISTS idx_backlog_items_rule_window
  ON backlog_items(rule_id, window_start);
CREATE INDEX IF NOT EXISTS idx_project_automation_rules_project
  ON project_automation_rules(project_id, enabled);
CREATE INDEX IF NOT EXISTS idx_scheduler_firings_project_created
  ON scheduler_firings(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_scheduler_firings_rule_window
  ON scheduler_firings(rule_id, window_start);
CREATE INDEX IF NOT EXISTS idx_project_agents_project_enabled
  ON project_agents(project_id, enabled);
CREATE INDEX IF NOT EXISTS idx_project_agents_next_wakeup
  ON project_agents(enabled, next_wakeup_at);
CREATE INDEX IF NOT EXISTS idx_project_agent_runs_agent_created
  ON project_agent_runs(project_agent_id, created_at);
CREATE INDEX IF NOT EXISTS idx_project_agent_runs_project_status
  ON project_agent_runs(project_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_project_state_project_key
  ON project_state(project_id, key);
CREATE INDEX IF NOT EXISTS idx_budget_usage_project_date
  ON budget_usage(project_id, usage_date);
CREATE INDEX IF NOT EXISTS idx_approval_requests_project_status
  ON approval_requests(project_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_approval_requests_backlog_status
  ON approval_requests(backlog_item_id, status);
CREATE INDEX IF NOT EXISTS idx_approval_requests_status_expires
  ON approval_requests(status, expires_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_approval_requests_pending_backlog
  ON approval_requests(backlog_item_id)
  WHERE backlog_item_id IS NOT NULL AND status = 'PENDING';
CREATE INDEX IF NOT EXISTS idx_automation_decisions_project_created
  ON automation_decisions(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_automation_decisions_project_mode_decision
  ON automation_decisions(project_id, mode, decision, created_at);
CREATE INDEX IF NOT EXISTS idx_automation_decisions_rule_created
  ON automation_decisions(rule_id, created_at);
CREATE INDEX IF NOT EXISTS idx_automation_decisions_backlog_created
  ON automation_decisions(backlog_item_id, created_at);
CREATE INDEX IF NOT EXISTS idx_automation_decisions_run_created
  ON automation_decisions(project_agent_run_id, created_at);
CREATE INDEX IF NOT EXISTS idx_work_items_project_status
  ON work_items(project_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_work_item_plans_work_item_version
  ON work_item_plans(work_item_id, version);
CREATE INDEX IF NOT EXISTS idx_work_item_plans_work_item_status
  ON work_item_plans(work_item_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_work_item_plans_one_approved
  ON work_item_plans(work_item_id) WHERE status = 'approved';
CREATE INDEX IF NOT EXISTS idx_work_item_plan_steps_plan_order
  ON work_item_plan_steps(plan_id, delivery_phase_order, process_phase_order, step_order);
CREATE INDEX IF NOT EXISTS idx_work_item_task_links_work_item
  ON work_item_task_links(work_item_id);
CREATE INDEX IF NOT EXISTS idx_work_item_task_links_task
  ON work_item_task_links(task_id);
CREATE INDEX IF NOT EXISTS idx_work_item_execution_packages_plan_package
  ON work_item_execution_packages(plan_id, package_id);
CREATE INDEX IF NOT EXISTS idx_work_item_execution_packages_work_item_plan_status
  ON work_item_execution_packages(work_item_id, plan_id, status);
CREATE INDEX IF NOT EXISTS idx_work_item_execution_packages_materialized_task
  ON work_item_execution_packages(materialized_task_id);
CREATE INDEX IF NOT EXISTS idx_work_item_execution_dependencies_plan
  ON work_item_execution_dependencies(work_item_id, plan_id);
CREATE INDEX IF NOT EXISTS idx_work_item_execution_dependencies_downstream
  ON work_item_execution_dependencies(plan_id, downstream_package_id);
CREATE INDEX IF NOT EXISTS idx_work_item_execution_conflicts_plan
  ON work_item_execution_conflicts(work_item_id, plan_id);
CREATE INDEX IF NOT EXISTS idx_work_item_spec_freezes_plan_version
  ON work_item_spec_freezes(work_item_id, plan_id, version);
CREATE INDEX IF NOT EXISTS idx_work_item_spec_freezes_plan_status
  ON work_item_spec_freezes(work_item_id, plan_id, status);
CREATE INDEX IF NOT EXISTS idx_work_item_patch_sets_work_item_plan_status
  ON work_item_patch_sets(work_item_id, plan_id, status);
CREATE INDEX IF NOT EXISTS idx_work_item_patch_sets_work_package
  ON work_item_patch_sets(work_item_id, plan_id, work_package_id);
CREATE INDEX IF NOT EXISTS idx_work_item_patch_sets_producing_task
  ON work_item_patch_sets(producing_task_id);
CREATE INDEX IF NOT EXISTS idx_work_item_patch_apply_attempts_patch_created
  ON work_item_patch_apply_attempts(patch_set_id, created_at);
CREATE INDEX IF NOT EXISTS idx_work_item_patch_apply_attempts_task_status
  ON work_item_patch_apply_attempts(integration_task_id, status);
CREATE INDEX IF NOT EXISTS idx_work_item_integration_runs_plan_status
  ON work_item_integration_runs(work_item_id, plan_id, status, updated_at);
CREATE INDEX IF NOT EXISTS idx_work_item_integration_runs_workflow
  ON work_item_integration_runs(workflow_id, workflow_run_id);
CREATE INDEX IF NOT EXISTS idx_work_item_integration_verifications_plan
  ON work_item_integration_verifications(work_item_id, plan_id, created_at);
CREATE INDEX IF NOT EXISTS idx_work_item_patch_drift_approvals_patch
  ON work_item_patch_drift_approvals(patch_set_id, created_at);
CREATE INDEX IF NOT EXISTS idx_work_item_repair_packages_plan_status
  ON work_item_repair_packages(work_item_id, plan_id, status, updated_at);
CREATE INDEX IF NOT EXISTS idx_planning_agent_run_traces_work_item
  ON planning_agent_run_traces(work_item_id, created_at);
CREATE INDEX IF NOT EXISTS idx_planning_agent_run_traces_plan
  ON planning_agent_run_traces(plan_id, created_at);
CREATE INDEX IF NOT EXISTS idx_planning_agent_run_traces_run_id
  ON planning_agent_run_traces(run_id);
CREATE INDEX IF NOT EXISTS idx_planning_agent_run_traces_role_created
  ON planning_agent_run_traces(agent_role, created_at);
CREATE INDEX IF NOT EXISTS idx_planning_approval_records_work_item_plan
  ON planning_approval_records(work_item_id, plan_id);
CREATE INDEX IF NOT EXISTS idx_planning_approval_records_plan_stage
  ON planning_approval_records(plan_id, gate_stage);
CREATE INDEX IF NOT EXISTS idx_planning_approval_records_status
  ON planning_approval_records(approval_status, requested_at);
"""


def _table_has_column(connection, table_name: str, column_name: str) -> bool:
    columns = connection.execute(f"PRAGMA table_info({table_name})").fetchall()
    return any(column["name"] == column_name for column in columns)


def _tasks_has_project_id(connection) -> bool:
    return _table_has_column(connection, "tasks", "project_id")


def _current_timestamp() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")


def _ensure_default_project(connection) -> None:
    now = _current_timestamp()
    connection.execute(
        """
        INSERT INTO projects (
          id,
          name,
          repo_path,
          description,
          default_branch,
          created_at,
          updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO NOTHING
        """,
        (
            DEFAULT_PROJECT_ID,
            DEFAULT_PROJECT_NAME,
            str(Path.cwd()),
            DEFAULT_PROJECT_DESCRIPTION,
            DEFAULT_PROJECT_BRANCH,
            now,
            now,
        ),
    )


def _migrate_tasks_project_id(connection) -> None:
    if not _tasks_has_project_id(connection):
        connection.execute("ALTER TABLE tasks ADD COLUMN project_id TEXT")

    _ensure_default_project(connection)
    connection.execute(
        "UPDATE tasks SET project_id = ? WHERE project_id IS NULL",
        (DEFAULT_PROJECT_ID,),
    )
    connection.execute("CREATE INDEX IF NOT EXISTS idx_tasks_project_id ON tasks(project_id)")
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_tasks_project_status
          ON tasks(project_id, status, created_at)
        """
    )


def _migrate_tasks_workflow_definition_columns(connection) -> None:
    for column_name in (
        "workflow_definition_id",
        "workflow_definition_version",
        "workflow_definition_sha256",
    ):
        if not _table_has_column(connection, "tasks", column_name):
            connection.execute(f"ALTER TABLE tasks ADD COLUMN {column_name} TEXT")
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_tasks_workflow_definition
          ON tasks(workflow_definition_id, workflow_definition_version)
        """
    )


def _migrate_artifact_workflow_columns(connection) -> None:
    for column_name in ("workflow_run_id", "node_run_id", "idempotency_key"):
        if not _table_has_column(connection, "artifacts", column_name):
            connection.execute(f"ALTER TABLE artifacts ADD COLUMN {column_name} TEXT")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_artifacts_workflow_run_id ON artifacts(workflow_run_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_artifacts_node_run_id ON artifacts(node_run_id)"
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_artifacts_idempotency_key "
        "ON artifacts(idempotency_key) WHERE idempotency_key IS NOT NULL"
    )


def _migrate_task_event_idempotency_column(connection) -> None:
    if not _table_has_column(connection, "task_events", "idempotency_key"):
        connection.execute("ALTER TABLE task_events ADD COLUMN idempotency_key TEXT")
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_task_events_idempotency_key "
        "ON task_events(idempotency_key) WHERE idempotency_key IS NOT NULL"
    )


def _migrate_workflow_definition_builtin_column(connection) -> None:
    if not _table_has_column(connection, "workflow_definitions", "is_builtin"):
        connection.execute(
            "ALTER TABLE workflow_definitions ADD COLUMN is_builtin INTEGER NOT NULL DEFAULT 0"
        )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_definitions_builtin "
        "ON workflow_definitions(is_builtin)"
    )


def _migrate_workflow_definition_display_columns(connection) -> None:
    if not _table_has_column(connection, "workflow_definitions", "category"):
        connection.execute(
            "ALTER TABLE workflow_definitions ADD COLUMN category TEXT NOT NULL DEFAULT 'default'"
        )
    if not _table_has_column(connection, "workflow_definitions", "pinned"):
        connection.execute(
            "ALTER TABLE workflow_definitions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0"
        )
    connection.execute(
        "UPDATE workflow_definitions SET category = 'default' "
        "WHERE category IS NULL OR TRIM(category) = ''"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_definitions_category "
        "ON workflow_definitions(category)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_definitions_pinned_category "
        "ON workflow_definitions(pinned, category)"
    )

def _migrate_workflow_runs_pipeline_columns(connection) -> None:
    for column_name, column_type in (
        ("pipeline_step_order", "INTEGER"),
        ("pipeline_step_key", "TEXT"),
        ("pipeline_step_name", "TEXT"),
    ):
        if not _table_has_column(connection, "workflow_runs", column_name):
            connection.execute(f"ALTER TABLE workflow_runs ADD COLUMN {column_name} {column_type}")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_runs_task_pipeline_step "
        "ON workflow_runs(task_id, pipeline_step_order)"
    )


def _migrate_task_pipeline_steps_table(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS task_pipeline_steps (
          id TEXT PRIMARY KEY,
          task_id TEXT NOT NULL,
          step_order INTEGER NOT NULL,
          step_key TEXT NOT NULL,
          step_name TEXT NOT NULL,
          workflow_id TEXT NOT NULL,
          workflow_version TEXT NOT NULL,
          workflow_sha256 TEXT NOT NULL,
          plan_step_id TEXT,
          instructions TEXT,
          expected_output TEXT,
          needs_json TEXT NOT NULL DEFAULT '[]',
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_step_id) REFERENCES work_item_plan_steps(id) ON DELETE SET NULL,
          UNIQUE(task_id, step_order)
        )
        """
    )
    for column_name, column_type in (
        ("plan_step_id", "TEXT"),
        ("instructions", "TEXT"),
        ("expected_output", "TEXT"),
        ("needs_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("metadata_json", "TEXT"),
    ):
        if not _table_has_column(connection, "task_pipeline_steps", column_name):
            connection.execute(f"ALTER TABLE task_pipeline_steps ADD COLUMN {column_name} {column_type}")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_pipeline_steps_task_order "
        "ON task_pipeline_steps(task_id, step_order)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_pipeline_steps_plan_step "
        "ON task_pipeline_steps(plan_step_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_pipeline_steps_task_key "
        "ON task_pipeline_steps(task_id, step_key)"
    )


def _migrate_task_templates_table(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS task_templates (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          name TEXT NOT NULL,
          description TEXT,
          enabled INTEGER NOT NULL DEFAULT 1,
          execution_mode TEXT NOT NULL DEFAULT 'workflow',
          workflow_id TEXT,
          workflow_version TEXT,
          title_template TEXT NOT NULL DEFAULT '{description_first_line}',
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
          CHECK(execution_mode IN ('workflow', 'pipeline'))
        )
        """
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_task_templates_project_name "
        "ON task_templates(project_id, name)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_templates_project_enabled "
        "ON task_templates(project_id, enabled, created_at)"
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS task_template_pipeline_steps (
          id TEXT PRIMARY KEY,
          template_id TEXT NOT NULL,
          step_order INTEGER NOT NULL,
          step_key TEXT NOT NULL,
          step_name TEXT NOT NULL,
          workflow_id TEXT NOT NULL,
          workflow_version TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(template_id) REFERENCES task_templates(id) ON DELETE CASCADE,
          UNIQUE(template_id, step_order),
          UNIQUE(template_id, step_key)
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_template_pipeline_steps_template_order "
        "ON task_template_pipeline_steps(template_id, step_order)"
    )


def _migrate_backlog_lease_columns(connection) -> None:
    if not _table_has_column(connection, "backlog_items", "claim_expires_at"):
        connection.execute("ALTER TABLE backlog_items ADD COLUMN claim_expires_at TEXT")
    if not _table_has_column(connection, "backlog_items", "claim_attempts"):
        connection.execute(
            "ALTER TABLE backlog_items ADD COLUMN claim_attempts INTEGER NOT NULL DEFAULT 0"
        )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_backlog_items_lease "
        "ON backlog_items(project_id, status, claim_expires_at)"
    )


def _migrate_workflow_start_outbox_table(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_start_outbox (
          id TEXT PRIMARY KEY,
          task_id TEXT NOT NULL UNIQUE,
          workflow_id TEXT NOT NULL UNIQUE,
          task_queue TEXT NOT NULL,
          status TEXT NOT NULL,
          temporal_run_id TEXT,
          attempt_count INTEGER NOT NULL DEFAULT 0,
          locked_at TEXT,
          locked_by TEXT,
          last_error_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_start_outbox_status_updated "
        "ON workflow_start_outbox(status, updated_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_start_outbox_workflow_id "
        "ON workflow_start_outbox(workflow_id)"
    )
    now = _current_timestamp()
    connection.execute(
        """
        INSERT INTO workflow_start_outbox (
          id,
          task_id,
          workflow_id,
          task_queue,
          status,
          temporal_run_id,
          created_at,
          updated_at
        )
        SELECT
          'start-' || tasks.id,
          tasks.id,
          tasks.workflow_id,
          'default',
          CASE WHEN tasks.workflow_run_id IS NULL THEN 'PENDING' ELSE 'ACKED' END,
          tasks.workflow_run_id,
          ?,
          ?
        FROM tasks
        WHERE tasks.status IN ('QUEUED', 'RUNNING')
          AND tasks.workflow_id IS NOT NULL
        ON CONFLICT(task_id) DO NOTHING
        """,
        (now, now),
    )


def _migrate_side_effects_table(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS side_effects (
          id TEXT PRIMARY KEY,
          workflow_run_id TEXT NOT NULL,
          node_id TEXT NOT NULL,
          node_run_id TEXT,
          attempt INTEGER NOT NULL DEFAULT 1,
          side_effect_type TEXT NOT NULL,
          idempotency_key TEXT NOT NULL UNIQUE,
          status TEXT NOT NULL,
          input_sha256 TEXT,
          result_json TEXT,
          error_json TEXT,
          external_ref TEXT,
          started_at TEXT,
          completed_at TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(workflow_run_id) REFERENCES workflow_runs(id) ON DELETE CASCADE,
          FOREIGN KEY(node_run_id) REFERENCES workflow_node_runs(id) ON DELETE SET NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_side_effects_workflow_node "
        "ON side_effects(workflow_run_id, node_id, attempt, side_effect_type)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_side_effects_status_updated "
        "ON side_effects(status, updated_at)"
    )



def _migrate_resource_locks_table(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS resource_locks (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          resource_key TEXT NOT NULL,
          mode TEXT NOT NULL,
          holder_type TEXT NOT NULL,
          holder_id TEXT NOT NULL,
          task_id TEXT,
          workflow_run_id TEXT,
          acquired_at TEXT NOT NULL,
          released_at TEXT,
          expires_at TEXT,
          heartbeat_at TEXT,
          status TEXT NOT NULL,
          metadata_json TEXT,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
          FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL,
          FOREIGN KEY(workflow_run_id) REFERENCES workflow_runs(id) ON DELETE SET NULL
        )
        """
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_resource_locks_active_exclusive "
        "ON resource_locks(resource_key) "
        "WHERE status = 'ACTIVE' AND mode = 'exclusive'"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_resource_locks_project_status "
        "ON resource_locks(project_id, status, acquired_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_resource_locks_task_status "
        "ON resource_locks(task_id, status, acquired_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_resource_locks_status_expires "
        "ON resource_locks(status, expires_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_resource_locks_holder_status "
        "ON resource_locks(holder_type, holder_id, status)"
    )



def _migrate_project_agent_tables(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS project_agents (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL UNIQUE,
          mode TEXT NOT NULL DEFAULT 'ASSISTED',
          enabled INTEGER NOT NULL DEFAULT 1,
          max_concurrent_tasks INTEGER NOT NULL DEFAULT 1,
          daily_budget REAL,
          next_wakeup_at TEXT,
          last_observed_at TEXT,
          state TEXT NOT NULL DEFAULT 'IDLE',
          settings_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS project_agent_runs (
          id TEXT PRIMARY KEY,
          project_agent_id TEXT NOT NULL,
          project_id TEXT NOT NULL,
          trigger_type TEXT NOT NULL,
          trigger_payload_json TEXT,
          idempotency_key TEXT NOT NULL UNIQUE,
          status TEXT NOT NULL,
          observation_json TEXT,
          decision_json TEXT,
          proposals_created INTEGER NOT NULL DEFAULT 0,
          tasks_started INTEGER NOT NULL DEFAULT 0,
          error_json TEXT,
          started_at TEXT,
          completed_at TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(project_agent_id) REFERENCES project_agents(id) ON DELETE CASCADE,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS project_state (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          key TEXT NOT NULL,
          value_json TEXT,
          source_run_id TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
          FOREIGN KEY(source_run_id) REFERENCES project_agent_runs(id) ON DELETE SET NULL,
          UNIQUE(project_id, key)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS budget_usage (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          usage_date TEXT NOT NULL,
          backend TEXT NOT NULL,
          model TEXT NOT NULL,
          input_tokens INTEGER NOT NULL DEFAULT 0,
          output_tokens INTEGER NOT NULL DEFAULT 0,
          cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
          cache_read_tokens INTEGER NOT NULL DEFAULT 0,
          total_tokens INTEGER NOT NULL DEFAULT 0,
          cost REAL NOT NULL DEFAULT 0,
          runtime_seconds REAL NOT NULL DEFAULT 0,
          task_count INTEGER NOT NULL DEFAULT 0,
          metadata_json TEXT,
          idempotency_key TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_agents_project_enabled "
        "ON project_agents(project_id, enabled)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_agents_next_wakeup "
        "ON project_agents(enabled, next_wakeup_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_agent_runs_agent_created "
        "ON project_agent_runs(project_agent_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_agent_runs_project_status "
        "ON project_agent_runs(project_id, status, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_state_project_key "
        "ON project_state(project_id, key)"
    )
    for column_name, column_type in (
        ("cache_creation_tokens", "INTEGER NOT NULL DEFAULT 0"),
        ("cache_read_tokens", "INTEGER NOT NULL DEFAULT 0"),
        ("idempotency_key", "TEXT"),
    ):
        if not _table_has_column(connection, "budget_usage", column_name):
            connection.execute(f"ALTER TABLE budget_usage ADD COLUMN {column_name} {column_type}")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_budget_usage_project_date "
        "ON budget_usage(project_id, usage_date)"
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_budget_usage_idempotency_key "
        "ON budget_usage(idempotency_key) WHERE idempotency_key IS NOT NULL"
    )


def _migrate_automation_rule_policy_columns(connection) -> None:
    for column_name, column_type in (
        ("mode", "TEXT NOT NULL DEFAULT 'propose-only'"),
        ("paused_at", "TEXT"),
        ("paused_until", "TEXT"),
        ("pause_reason", "TEXT"),
        ("cooldown_until", "TEXT"),
        ("policy_json", "TEXT"),
    ):
        if not _table_has_column(connection, "project_automation_rules", column_name):
            connection.execute(f"ALTER TABLE project_automation_rules ADD COLUMN {column_name} {column_type}")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_automation_rules_project_mode "
        "ON project_automation_rules(project_id, mode, enabled)"
    )


def _migrate_approval_requests_table(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS approval_requests (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          project_agent_id TEXT,
          project_agent_run_id TEXT,
          backlog_item_id TEXT,
          task_id TEXT,
          workflow_id TEXT,
          workflow_run_id TEXT,
          status TEXT NOT NULL,
          risk_level TEXT NOT NULL,
          risk_reason TEXT NOT NULL,
          diff_summary_json TEXT,
          commands_to_run_json TEXT,
          files_to_modify_json TEXT,
          requested_by TEXT,
          approved_by TEXT,
          decision TEXT,
          decision_reason TEXT,
          requested_at TEXT NOT NULL,
          decided_at TEXT,
          expires_at TEXT,
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
          FOREIGN KEY(project_agent_id) REFERENCES project_agents(id) ON DELETE SET NULL,
          FOREIGN KEY(project_agent_run_id) REFERENCES project_agent_runs(id) ON DELETE SET NULL,
          FOREIGN KEY(backlog_item_id) REFERENCES backlog_items(id) ON DELETE SET NULL,
          FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_approval_requests_project_status "
        "ON approval_requests(project_id, status, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_approval_requests_backlog_status "
        "ON approval_requests(backlog_item_id, status)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_approval_requests_status_expires "
        "ON approval_requests(status, expires_at)"
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_approval_requests_pending_backlog "
        "ON approval_requests(backlog_item_id) "
        "WHERE backlog_item_id IS NOT NULL AND status = 'PENDING'"
    )



def _migrate_automation_decisions_table(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS automation_decisions (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          project_agent_id TEXT,
          project_agent_run_id TEXT,
          rule_id TEXT,
          backlog_item_id TEXT,
          candidate_id TEXT NOT NULL,
          mode TEXT NOT NULL,
          decision TEXT NOT NULL,
          would_run INTEGER NOT NULL DEFAULT 0,
          risk_level TEXT NOT NULL,
          risk_reasons_json TEXT,
          matched_allowlist_json TEXT,
          matched_denylist_json TEXT,
          budget_snapshot_json TEXT,
          concurrency_snapshot_json TEXT,
          storm_snapshot_json TEXT,
          cooldown_snapshot_json TEXT,
          trace_json TEXT,
          idempotency_key TEXT NOT NULL UNIQUE,
          created_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
          FOREIGN KEY(project_agent_id) REFERENCES project_agents(id) ON DELETE SET NULL,
          FOREIGN KEY(project_agent_run_id) REFERENCES project_agent_runs(id) ON DELETE SET NULL,
          FOREIGN KEY(rule_id) REFERENCES project_automation_rules(id) ON DELETE SET NULL,
          FOREIGN KEY(backlog_item_id) REFERENCES backlog_items(id) ON DELETE SET NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_automation_decisions_project_created "
        "ON automation_decisions(project_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_automation_decisions_project_mode_decision "
        "ON automation_decisions(project_id, mode, decision, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_automation_decisions_rule_created "
        "ON automation_decisions(rule_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_automation_decisions_backlog_created "
        "ON automation_decisions(backlog_item_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_automation_decisions_run_created "
        "ON automation_decisions(project_agent_run_id, created_at)"
    )


def _migrate_automation_decision_execution_columns(connection) -> None:
    for column_name, column_type in (
        ("execution_status", "TEXT"),
        ("task_id", "TEXT"),
        ("workflow_id", "TEXT"),
        ("workflow_run_id", "TEXT"),
        ("branch_name", "TEXT"),
        ("pull_request_url", "TEXT"),
        ("pull_request_number", "TEXT"),
        ("verification_summary_json", "TEXT"),
        ("artifacts_summary_json", "TEXT"),
        ("usage_snapshot_json", "TEXT"),
        ("execution_error_json", "TEXT"),
        ("completed_at", "TEXT"),
    ):
        if not _table_has_column(connection, "automation_decisions", column_name):
            connection.execute(f"ALTER TABLE automation_decisions ADD COLUMN {column_name} {column_type}")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_automation_decisions_execution_status "
        "ON automation_decisions(project_id, mode, execution_status, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_automation_decisions_pull_request_url "
        "ON automation_decisions(pull_request_url)"
    )


def _migrate_work_item_tables(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_items (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          title TEXT NOT NULL,
          description TEXT,
          source TEXT NOT NULL DEFAULT 'manual',
          requester TEXT,
          status TEXT NOT NULL,
          current_plan_id TEXT,
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_plans (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          version INTEGER NOT NULL,
          status TEXT NOT NULL,
          requirement_summary TEXT NOT NULL,
          complexity_size TEXT NOT NULL,
          complexity_score INTEGER NOT NULL,
          complexity_json TEXT NOT NULL,
          decomposition_strategy TEXT NOT NULL,
          open_questions_json TEXT NOT NULL,
          risks_json TEXT NOT NULL,
          human_gates_json TEXT NOT NULL,
          raw_plan_json TEXT NOT NULL,
          validation_status TEXT NOT NULL,
          validation_errors_json TEXT,
          semantic_quality_status TEXT,
          semantic_quality_errors_json TEXT,
          execution_plan_status TEXT,
          created_by TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          approved_at TEXT,
          rejected_at TEXT,
          superseded_at TEXT,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          UNIQUE(work_item_id, version)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_plan_steps (
          id TEXT PRIMARY KEY,
          plan_id TEXT NOT NULL,
          step_key TEXT NOT NULL,
          title TEXT NOT NULL,
          description TEXT NOT NULL,
          step_order INTEGER NOT NULL,
          delivery_phase_id TEXT,
          delivery_phase_name TEXT,
          delivery_phase_order INTEGER,
          process_phase_id TEXT,
          process_phase_name TEXT,
          process_phase_order INTEGER,
          expected_output TEXT NOT NULL,
          acceptance_criteria_json TEXT NOT NULL,
          dependencies_json TEXT NOT NULL,
          suggested_task_type TEXT,
          affected_areas_json TEXT,
          verification_strategy_json TEXT NOT NULL,
          risk_level TEXT NOT NULL,
          human_gate_required INTEGER NOT NULL DEFAULT 0,
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
          UNIQUE(plan_id, step_key),
          UNIQUE(plan_id, step_order)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_plan_generation_attempts (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          work_item_id TEXT NOT NULL,
          job_id TEXT,
          status TEXT NOT NULL,
          outcome TEXT,
          created_by TEXT,
          started_at TEXT NOT NULL,
          completed_at TEXT,
          plan_id TEXT,
          error_json TEXT,
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE SET NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_task_links (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          plan_step_id TEXT,
          task_id TEXT NOT NULL,
          pipeline_step_id TEXT,
          link_type TEXT NOT NULL,
          source_plan_step_ids_json TEXT,
          materialization_key TEXT,
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_step_id) REFERENCES work_item_plan_steps(id) ON DELETE SET NULL,
          FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
          FOREIGN KEY(pipeline_step_id) REFERENCES task_pipeline_steps(id) ON DELETE SET NULL
        )
        """
    )
    for column_name, column_type in (
        ("semantic_quality_status", "TEXT"),
        ("semantic_quality_errors_json", "TEXT"),
        ("execution_plan_status", "TEXT"),
    ):
        if not _table_has_column(connection, "work_item_plans", column_name):
            connection.execute(
                f"ALTER TABLE work_item_plans ADD COLUMN {column_name} {column_type}"
            )
    if not _table_has_column(connection, "work_item_plan_generation_attempts", "outcome"):
        connection.execute(
            "ALTER TABLE work_item_plan_generation_attempts ADD COLUMN outcome TEXT"
        )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_items_project_status "
        "ON work_items(project_id, status, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_plans_work_item_version "
        "ON work_item_plans(work_item_id, version)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_plans_work_item_status "
        "ON work_item_plans(work_item_id, status)"
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_work_item_plans_one_approved "
        "ON work_item_plans(work_item_id) WHERE status = 'approved'"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_plan_generation_attempts_work_item "
        "ON work_item_plan_generation_attempts(work_item_id, created_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_plan_generation_attempts_job "
        "ON work_item_plan_generation_attempts(job_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_plan_steps_plan_order "
        "ON work_item_plan_steps(plan_id, delivery_phase_order, process_phase_order, step_order)"
    )
    if not _table_has_column(connection, "work_item_task_links", "pipeline_step_id"):
        connection.execute("ALTER TABLE work_item_task_links ADD COLUMN pipeline_step_id TEXT")
    if not _table_has_column(connection, "work_item_task_links", "source_plan_step_ids_json"):
        connection.execute("ALTER TABLE work_item_task_links ADD COLUMN source_plan_step_ids_json TEXT")
    if not _table_has_column(connection, "work_item_task_links", "materialization_key"):
        connection.execute("ALTER TABLE work_item_task_links ADD COLUMN materialization_key TEXT")
    if not _table_has_column(connection, "work_item_task_links", "metadata_json"):
        connection.execute("ALTER TABLE work_item_task_links ADD COLUMN metadata_json TEXT")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_task_links_work_item "
        "ON work_item_task_links(work_item_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_task_links_task "
        "ON work_item_task_links(task_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_task_links_plan "
        "ON work_item_task_links(plan_id, link_type)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_task_links_pipeline_step "
        "ON work_item_task_links(pipeline_step_id)"
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_work_item_task_links_materialization_key "
        "ON work_item_task_links(materialization_key) WHERE materialization_key IS NOT NULL"
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS task_dependencies (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          upstream_task_id TEXT NOT NULL,
          downstream_task_id TEXT NOT NULL,
          dependency_type TEXT NOT NULL DEFAULT 'finish_to_start',
          source_upstream_plan_step_id TEXT,
          source_downstream_plan_step_id TEXT,
          source_plan_step_dependency TEXT,
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
          FOREIGN KEY(upstream_task_id) REFERENCES tasks(id) ON DELETE CASCADE,
          FOREIGN KEY(downstream_task_id) REFERENCES tasks(id) ON DELETE CASCADE,
          FOREIGN KEY(source_upstream_plan_step_id) REFERENCES work_item_plan_steps(id) ON DELETE SET NULL,
          FOREIGN KEY(source_downstream_plan_step_id) REFERENCES work_item_plan_steps(id) ON DELETE SET NULL
        )
        """
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_task_dependencies_unique "
        "ON task_dependencies(plan_id, upstream_task_id, downstream_task_id, dependency_type)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_dependencies_downstream_task "
        "ON task_dependencies(downstream_task_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_dependencies_upstream_task "
        "ON task_dependencies(upstream_task_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_dependencies_work_item_plan "
        "ON task_dependencies(work_item_id, plan_id)"
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS planning_agent_run_traces (
          id TEXT PRIMARY KEY,
          work_item_id TEXT,
          plan_id TEXT,
          run_id TEXT NOT NULL,
          agent_provider TEXT NOT NULL,
          agent_role TEXT NOT NULL,
          prompt_template_version TEXT,
          input_hash TEXT NOT NULL,
          input_summary TEXT,
          context_hash TEXT,
          context_summary TEXT,
          output_hash TEXT,
          output_summary TEXT,
          command TEXT,
          working_directory TEXT,
          permission_mode TEXT,
          started_at TEXT NOT NULL,
          finished_at TEXT NOT NULL,
          duration_ms INTEGER NOT NULL,
          exit_code INTEGER,
          parse_status TEXT NOT NULL,
          schema_validation_status TEXT NOT NULL,
          rule_score_json TEXT,
          agent_score_json TEXT,
          final_score_json TEXT,
          fallback_used TEXT,
          error_summary TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE SET NULL,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE SET NULL
        )
        """
    )
    if not _table_has_column(connection, "planning_agent_run_traces", "cli_attempt_json"):
        connection.execute("ALTER TABLE planning_agent_run_traces ADD COLUMN cli_attempt_json TEXT")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS planning_approval_records (
          id TEXT PRIMARY KEY,
          approval_request_id TEXT,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          gate_stage TEXT NOT NULL,
          required_reason TEXT NOT NULL,
          related_step_ids_json TEXT NOT NULL DEFAULT '[]',
          approval_status TEXT NOT NULL,
          approver TEXT,
          comment TEXT,
          requested_at TEXT NOT NULL,
          decided_at TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
          FOREIGN KEY(approval_request_id) REFERENCES approval_requests(id) ON DELETE SET NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_planning_agent_run_traces_work_item "
        "ON planning_agent_run_traces(work_item_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_planning_agent_run_traces_plan "
        "ON planning_agent_run_traces(plan_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_planning_agent_run_traces_run_id "
        "ON planning_agent_run_traces(run_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_planning_agent_run_traces_role_created "
        "ON planning_agent_run_traces(agent_role, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_planning_approval_records_work_item_plan "
        "ON planning_approval_records(work_item_id, plan_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_planning_approval_records_plan_stage "
        "ON planning_approval_records(plan_id, gate_stage)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_planning_approval_records_status "
        "ON planning_approval_records(approval_status, requested_at)"
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_work_item_task_links_single_pipeline_task "
        "ON work_item_task_links(plan_id, link_type) "
        "WHERE plan_step_id IS NULL AND link_type = 'single_pipeline_task'"
    )
    connection.execute("DROP INDEX IF EXISTS idx_work_item_task_links_plan_step")
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_work_item_task_links_plan_step "
        "ON work_item_task_links(plan_id, plan_step_id, link_type) "
        "WHERE plan_step_id IS NOT NULL "
        "AND link_type IN ('plan_step_pipeline_step', 'step_task')"
    )


def _migrate_work_item_execution_tables(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_execution_packages (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          package_id TEXT NOT NULL,
          wave_id TEXT NOT NULL,
          title TEXT NOT NULL,
          description TEXT NOT NULL,
          role TEXT NOT NULL,
          task_type TEXT NOT NULL,
          source_plan_step_ids_json TEXT NOT NULL,
          affected_paths_json TEXT NOT NULL,
          required_capabilities_json TEXT NOT NULL,
          human_gate_required INTEGER NOT NULL DEFAULT 0,
          isolation_hints_json TEXT NOT NULL,
          status TEXT NOT NULL,
          materialized_task_id TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
          FOREIGN KEY(materialized_task_id) REFERENCES tasks(id) ON DELETE SET NULL,
          UNIQUE(plan_id, package_id)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_execution_dependencies (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          upstream_package_id TEXT NOT NULL,
          downstream_package_id TEXT NOT NULL,
          dependency_type TEXT NOT NULL,
          metadata_json TEXT NOT NULL,
          created_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_execution_conflicts (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          left_package_id TEXT NOT NULL,
          right_package_id TEXT NOT NULL,
          severity TEXT NOT NULL,
          reason TEXT NOT NULL,
          metadata_json TEXT NOT NULL,
          created_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_spec_freezes (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          version INTEGER NOT NULL,
          status TEXT NOT NULL,
          api_contract_json TEXT NOT NULL,
          db_contract_json TEXT NOT NULL,
          state_transitions_json TEXT NOT NULL,
          acceptance_criteria_json TEXT NOT NULL,
          shared_types_json TEXT NOT NULL,
          module_ownership_json TEXT NOT NULL,
          human_gate_required INTEGER NOT NULL DEFAULT 0,
          approved_at TEXT,
          approved_by TEXT,
          rejection_reason TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
          UNIQUE(plan_id, version)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_patch_sets (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          work_package_id TEXT NOT NULL,
          producing_task_id TEXT NOT NULL,
          base_commit TEXT NOT NULL,
          status TEXT NOT NULL,
          diff_artifact_path TEXT,
          diff_text TEXT,
          affected_paths_json TEXT NOT NULL,
          added_tests_json TEXT NOT NULL,
          verification_commands_json TEXT NOT NULL,
          verification_result_json TEXT NOT NULL,
          assumptions_json TEXT NOT NULL,
          integration_notes TEXT NOT NULL,
          risk_level TEXT NOT NULL,
          spec_freeze_id TEXT,
          declared_spec_drift INTEGER NOT NULL DEFAULT 0,
          superseded_by_patch_set_id TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
          FOREIGN KEY(producing_task_id) REFERENCES tasks(id) ON DELETE CASCADE,
          FOREIGN KEY(spec_freeze_id) REFERENCES work_item_spec_freezes(id) ON DELETE SET NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_patch_apply_attempts (
          id TEXT PRIMARY KEY,
          patch_set_id TEXT NOT NULL,
          integration_task_id TEXT NOT NULL,
          target_commit_before TEXT NOT NULL,
          target_commit_after TEXT,
          status TEXT NOT NULL,
          conflict_files_json TEXT NOT NULL,
          test_commands_json TEXT NOT NULL,
          test_result_json TEXT NOT NULL,
          error_json TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(patch_set_id) REFERENCES work_item_patch_sets(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_integration_runs (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          workflow_id TEXT,
          workflow_run_id TEXT,
          attempt INTEGER NOT NULL DEFAULT 1,
          status TEXT NOT NULL,
          integration_task_id TEXT NOT NULL,
          resource_lock_id TEXT,
          current_patch_set_id TEXT,
          applied_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
          blocked_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
          repair_package_ids_json TEXT NOT NULL DEFAULT '[]',
          target_base_commit TEXT,
          target_head_commit TEXT,
          full_verification_id TEXT,
          delivery_allowed INTEGER NOT NULL DEFAULT 0,
          error_json TEXT,
          started_at TEXT,
          completed_at TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_integration_verifications (
          id TEXT PRIMARY KEY,
          integration_run_id TEXT NOT NULL,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          integration_task_id TEXT NOT NULL,
          status TEXT NOT NULL,
          commands_json TEXT NOT NULL DEFAULT '[]',
          result_json TEXT NOT NULL DEFAULT '{}',
          final_commit TEXT,
          delivery_allowed INTEGER NOT NULL DEFAULT 0,
          error_json TEXT,
          created_at TEXT NOT NULL,
          completed_at TEXT,
          FOREIGN KEY(integration_run_id) REFERENCES work_item_integration_runs(id) ON DELETE CASCADE,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_patch_drift_approvals (
          id TEXT PRIMARY KEY,
          patch_set_id TEXT NOT NULL,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          approved_by TEXT,
          reason TEXT,
          scope_json TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL,
          FOREIGN KEY(patch_set_id) REFERENCES work_item_patch_sets(id) ON DELETE CASCADE,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS work_item_repair_packages (
          id TEXT PRIMARY KEY,
          work_item_id TEXT NOT NULL,
          plan_id TEXT NOT NULL,
          source_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
          applied_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
          conflict_files_json TEXT NOT NULL DEFAULT '[]',
          failed_tests_json TEXT NOT NULL DEFAULT '[]',
          spec_freeze_id TEXT,
          repair_goal TEXT NOT NULL,
          max_repair_attempts INTEGER NOT NULL DEFAULT 2,
          attempt_count INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL,
          created_task_id TEXT,
          produced_patch_set_id TEXT,
          error_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
          FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE,
          FOREIGN KEY(created_task_id) REFERENCES tasks(id) ON DELETE SET NULL,
          FOREIGN KEY(produced_patch_set_id) REFERENCES work_item_patch_sets(id) ON DELETE SET NULL
        )
        """
    )
    for table_name, columns in {
        "work_item_spec_freezes": (
            ("approved_by", "TEXT"),
            ("rejection_reason", "TEXT"),
        ),
        "work_item_patch_sets": (
            ("diff_text", "TEXT"),
            ("superseded_by_patch_set_id", "TEXT"),
        ),
        "work_item_integration_runs": (
            ("workflow_run_id", "TEXT"),
            ("resource_lock_id", "TEXT"),
            ("current_patch_set_id", "TEXT"),
            ("applied_patch_set_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("blocked_patch_set_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("repair_package_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("target_base_commit", "TEXT"),
            ("target_head_commit", "TEXT"),
            ("full_verification_id", "TEXT"),
            ("delivery_allowed", "INTEGER NOT NULL DEFAULT 0"),
            ("error_json", "TEXT"),
            ("started_at", "TEXT"),
            ("completed_at", "TEXT"),
        ),
        "work_item_integration_verifications": (
            ("final_commit", "TEXT"),
            ("error_json", "TEXT"),
            ("completed_at", "TEXT"),
        ),
    }.items():
        for column_name, column_type in columns:
            if not _table_has_column(connection, table_name, column_name):
                connection.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")
    _migrate_integration_task_id_foreign_keys(connection)
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_execution_packages_plan_package "
        "ON work_item_execution_packages(plan_id, package_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_execution_packages_work_item_plan_status "
        "ON work_item_execution_packages(work_item_id, plan_id, status)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_execution_packages_materialized_task "
        "ON work_item_execution_packages(materialized_task_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_execution_dependencies_plan "
        "ON work_item_execution_dependencies(work_item_id, plan_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_execution_dependencies_downstream "
        "ON work_item_execution_dependencies(plan_id, downstream_package_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_execution_conflicts_plan "
        "ON work_item_execution_conflicts(work_item_id, plan_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_spec_freezes_plan_version "
        "ON work_item_spec_freezes(work_item_id, plan_id, version)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_spec_freezes_plan_status "
        "ON work_item_spec_freezes(work_item_id, plan_id, status)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_patch_sets_work_item_plan_status "
        "ON work_item_patch_sets(work_item_id, plan_id, status)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_patch_sets_work_package "
        "ON work_item_patch_sets(work_item_id, plan_id, work_package_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_patch_sets_producing_task "
        "ON work_item_patch_sets(producing_task_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_patch_apply_attempts_patch_created "
        "ON work_item_patch_apply_attempts(patch_set_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_patch_apply_attempts_task_status "
        "ON work_item_patch_apply_attempts(integration_task_id, status)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_integration_runs_plan_status "
        "ON work_item_integration_runs(work_item_id, plan_id, status, updated_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_integration_runs_workflow "
        "ON work_item_integration_runs(workflow_id, workflow_run_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_integration_verifications_plan "
        "ON work_item_integration_verifications(work_item_id, plan_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_patch_drift_approvals_patch "
        "ON work_item_patch_drift_approvals(patch_set_id, created_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_item_repair_packages_plan_status "
        "ON work_item_repair_packages(work_item_id, plan_id, status, updated_at)"
    )


def _table_has_foreign_key(connection, table_name: str, column_name: str, foreign_table: str) -> bool:
    foreign_keys = connection.execute(f"PRAGMA foreign_key_list({table_name})").fetchall()
    return any(
        foreign_key["from"] == column_name and foreign_key["table"] == foreign_table
        for foreign_key in foreign_keys
    )


def _rebuild_table_without_integration_task_foreign_key(
    connection,
    *,
    table_name: str,
    create_sql: str,
    columns: tuple[str, ...],
) -> None:
    temporary_table_name = f"{table_name}_new"
    quoted_columns = ", ".join(columns)
    connection.execute(f"DROP TABLE IF EXISTS {temporary_table_name}")
    connection.execute(create_sql.replace("{table_name}", temporary_table_name))
    connection.execute(
        f"INSERT INTO {temporary_table_name} ({quoted_columns}) "
        f"SELECT {quoted_columns} FROM {table_name}"
    )
    connection.execute(f"DROP TABLE {table_name}")
    connection.execute(f"ALTER TABLE {temporary_table_name} RENAME TO {table_name}")


def _migrate_integration_task_id_foreign_keys(connection) -> None:
    tables_to_rebuild: list[tuple[str, str, tuple[str, ...]]] = []
    if _table_has_foreign_key(connection, "work_item_patch_apply_attempts", "integration_task_id", "tasks"):
        tables_to_rebuild.append(
            (
                "work_item_patch_apply_attempts",
                """
                CREATE TABLE {table_name} (
                  id TEXT PRIMARY KEY,
                  patch_set_id TEXT NOT NULL,
                  integration_task_id TEXT NOT NULL,
                  target_commit_before TEXT NOT NULL,
                  target_commit_after TEXT,
                  status TEXT NOT NULL,
                  conflict_files_json TEXT NOT NULL,
                  test_commands_json TEXT NOT NULL,
                  test_result_json TEXT NOT NULL,
                  error_json TEXT,
                  created_at TEXT NOT NULL,
                  FOREIGN KEY(patch_set_id) REFERENCES work_item_patch_sets(id) ON DELETE CASCADE
                )
                """,
                (
                    "id",
                    "patch_set_id",
                    "integration_task_id",
                    "target_commit_before",
                    "target_commit_after",
                    "status",
                    "conflict_files_json",
                    "test_commands_json",
                    "test_result_json",
                    "error_json",
                    "created_at",
                ),
            )
        )
    if _table_has_foreign_key(connection, "work_item_integration_runs", "integration_task_id", "tasks"):
        tables_to_rebuild.append(
            (
                "work_item_integration_runs",
                """
                CREATE TABLE {table_name} (
                  id TEXT PRIMARY KEY,
                  project_id TEXT NOT NULL,
                  work_item_id TEXT NOT NULL,
                  plan_id TEXT NOT NULL,
                  workflow_id TEXT,
                  workflow_run_id TEXT,
                  attempt INTEGER NOT NULL DEFAULT 1,
                  status TEXT NOT NULL,
                  integration_task_id TEXT NOT NULL,
                  resource_lock_id TEXT,
                  current_patch_set_id TEXT,
                  applied_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
                  blocked_patch_set_ids_json TEXT NOT NULL DEFAULT '[]',
                  repair_package_ids_json TEXT NOT NULL DEFAULT '[]',
                  target_base_commit TEXT,
                  target_head_commit TEXT,
                  full_verification_id TEXT,
                  delivery_allowed INTEGER NOT NULL DEFAULT 0,
                  error_json TEXT,
                  started_at TEXT,
                  completed_at TEXT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
                  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
                  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
                )
                """,
                (
                    "id",
                    "project_id",
                    "work_item_id",
                    "plan_id",
                    "workflow_id",
                    "workflow_run_id",
                    "attempt",
                    "status",
                    "integration_task_id",
                    "resource_lock_id",
                    "current_patch_set_id",
                    "applied_patch_set_ids_json",
                    "blocked_patch_set_ids_json",
                    "repair_package_ids_json",
                    "target_base_commit",
                    "target_head_commit",
                    "full_verification_id",
                    "delivery_allowed",
                    "error_json",
                    "started_at",
                    "completed_at",
                    "created_at",
                    "updated_at",
                ),
            )
        )
    if _table_has_foreign_key(connection, "work_item_integration_verifications", "integration_task_id", "tasks"):
        tables_to_rebuild.append(
            (
                "work_item_integration_verifications",
                """
                CREATE TABLE {table_name} (
                  id TEXT PRIMARY KEY,
                  integration_run_id TEXT NOT NULL,
                  work_item_id TEXT NOT NULL,
                  plan_id TEXT NOT NULL,
                  integration_task_id TEXT NOT NULL,
                  status TEXT NOT NULL,
                  commands_json TEXT NOT NULL DEFAULT '[]',
                  result_json TEXT NOT NULL DEFAULT '{}',
                  final_commit TEXT,
                  delivery_allowed INTEGER NOT NULL DEFAULT 0,
                  error_json TEXT,
                  created_at TEXT NOT NULL,
                  completed_at TEXT,
                  FOREIGN KEY(integration_run_id) REFERENCES work_item_integration_runs(id) ON DELETE CASCADE,
                  FOREIGN KEY(work_item_id) REFERENCES work_items(id) ON DELETE CASCADE,
                  FOREIGN KEY(plan_id) REFERENCES work_item_plans(id) ON DELETE CASCADE
                )
                """,
                (
                    "id",
                    "integration_run_id",
                    "work_item_id",
                    "plan_id",
                    "integration_task_id",
                    "status",
                    "commands_json",
                    "result_json",
                    "final_commit",
                    "delivery_allowed",
                    "error_json",
                    "created_at",
                    "completed_at",
                ),
            )
        )
    if not tables_to_rebuild:
        return

    connection.commit()
    connection.execute("PRAGMA foreign_keys=OFF")
    try:
        for table_name, create_sql, columns in tables_to_rebuild:
            _rebuild_table_without_integration_task_foreign_key(
                connection,
                table_name=table_name,
                create_sql=create_sql,
                columns=columns,
            )
        connection.commit()
    finally:
        connection.execute("PRAGMA foreign_keys=ON")


def _workflow_runs_has_definition_foreign_key(connection) -> bool:
    foreign_keys = connection.execute("PRAGMA foreign_key_list(workflow_runs)").fetchall()
    return any(foreign_key["table"] == "workflow_definitions" for foreign_key in foreign_keys)


def _migrate_workflow_runs_definition_foreign_key(connection) -> None:
    if not _workflow_runs_has_definition_foreign_key(connection):
        return

    connection.commit()
    connection.execute("PRAGMA foreign_keys=OFF")
    try:
        connection.execute(
            """
            CREATE TABLE workflow_runs_new (
              id TEXT PRIMARY KEY,
              task_id TEXT NOT NULL,
              workflow_id TEXT NOT NULL,
              workflow_version TEXT NOT NULL,
              workflow_sha256 TEXT NOT NULL,
              temporal_workflow_id TEXT,
              temporal_run_id TEXT,
              status TEXT NOT NULL,
              input_json TEXT,
              output_json TEXT,
              error_json TEXT,
              pipeline_step_order INTEGER,
              pipeline_step_key TEXT,
              pipeline_step_name TEXT,
              started_at TEXT,
              completed_at TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            INSERT INTO workflow_runs_new (
              id,
              task_id,
              workflow_id,
              workflow_version,
              workflow_sha256,
              temporal_workflow_id,
              temporal_run_id,
              status,
              input_json,
              output_json,
              error_json,
              pipeline_step_order,
              pipeline_step_key,
              pipeline_step_name,
              started_at,
              completed_at,
              created_at,
              updated_at
            )
            SELECT
              id,
              task_id,
              workflow_id,
              workflow_version,
              workflow_sha256,
              temporal_workflow_id,
              temporal_run_id,
              status,
              input_json,
              output_json,
              error_json,
              pipeline_step_order,
              pipeline_step_key,
              pipeline_step_name,
              started_at,
              completed_at,
              created_at,
              updated_at
            FROM workflow_runs
            """
        )
        connection.execute("DROP TABLE workflow_runs")
        connection.execute("ALTER TABLE workflow_runs_new RENAME TO workflow_runs")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_workflow_runs_task_id ON workflow_runs(task_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_workflow_runs_status ON workflow_runs(status)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_workflow_runs_task_pipeline_step "
            "ON workflow_runs(task_id, pipeline_step_order)"
        )
        connection.commit()
    finally:
        connection.execute("PRAGMA foreign_keys=ON")


def init_db(sqlite_path: str | None = None) -> None:
    with open_connection(sqlite_path) as connection:
        connection.executescript(SCHEMA_SQL)
        _migrate_tasks_project_id(connection)
        _migrate_tasks_workflow_definition_columns(connection)
        _migrate_artifact_workflow_columns(connection)
        _migrate_task_event_idempotency_column(connection)
        _migrate_workflow_definition_builtin_column(connection)
        _migrate_workflow_definition_display_columns(connection)
        _migrate_workflow_runs_pipeline_columns(connection)
        _migrate_task_pipeline_steps_table(connection)
        _migrate_task_templates_table(connection)
        _migrate_backlog_lease_columns(connection)
        _migrate_workflow_start_outbox_table(connection)
        _migrate_side_effects_table(connection)
        _migrate_resource_locks_table(connection)
        _migrate_project_agent_tables(connection)
        _migrate_automation_rule_policy_columns(connection)
        _migrate_approval_requests_table(connection)
        _migrate_automation_decisions_table(connection)
        _migrate_automation_decision_execution_columns(connection)
        _migrate_work_item_tables(connection)
        _migrate_work_item_execution_tables(connection)
        _migrate_workflow_runs_definition_foreign_key(connection)
