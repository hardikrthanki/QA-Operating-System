# QVerity API Documentation

Baseline date: 29 December 2026. Product owner: Quantum Infoway.

This document lists every HTTP endpoint defined in `services/core/app/main.py`. The list was extracted from the route decorators in that file and checked against the handler bodies. Related documents: [HANDOVER.md](HANDOVER.md), [DATABASE_DOCUMENTATION.md](DATABASE_DOCUMENTATION.md), [ARCHITECTURE_DOCUMENTATION.md](ARCHITECTURE_DOCUMENTATION.md), [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

## 1. Overview

| Item | Value |
|---|---|
| Core API | `http://127.0.0.1:8001` ("PIOS Core API", version 0.2.0) |
| Gateway | `http://127.0.0.1:8000` ("PIOS Gateway", version 0.2.0) |
| Endpoints | 174 core endpoints |
| Format | JSON, except file uploads (multipart) and file downloads |
| Authentication | None on any endpoint |
| Authorization | None. There are no user roles or per-project permissions. |
| Interactive docs | FastAPI defaults `/docs`, `/redoc` and `/openapi.json` on the core API |

The web UI calls the gateway, which forwards each request to the core API unchanged. When the UI is opened from a host other than localhost, it uses the Vite proxy path `/gateway`.

### 1.1 Gateway

`apps/gateway/app.py` defines two routes:

| Route | Behaviour |
|---|---|
| `GET /health` | Calls core `/health` with a 3 second timeout and returns `{status, database, runtime_root, version, gateway, core}`, or HTTP 503 with a degraded status. |
| `/{path:path}` for GET, POST, PATCH, PUT, DELETE | Proxies to `PIOS_CORE_URL` (default `http://127.0.0.1:8001`) with a 600 second timeout. Only the `Content-Type` header is forwarded. Returns HTTP 503 `Core service unavailable` when core cannot be reached. |

## 2. Conventions that apply to every endpoint

- **Authentication requirements:** none. Any client that can reach the port can call any endpoint.
- **Permission checks:** none based on identity. The checks listed per endpoint are business rules, such as requiring an approved test case.
- **Project scoping:** endpoints with `{project_id}` return HTTP 404 `Project not found` for an unknown project. Child records are looked up within that project.
- **Errors:** failures return `{"detail": ...}`. Unhandled `ValueError` exceptions become HTTP 422. Pydantic validation failures return the standard FastAPI 422 body.
- **Runnable environment:** where an endpoint says "runnable environment", the environment must have a valid http(s) URL, be allowlisted, not be read-only and not be named `prod`, `production` or `live`.
- **Long-running calls:** browser runs, exploration and agent runs are synchronous. Only session capture and flow recording return 202 and continue in a background thread.
- **Pagination:** no endpoint supports pagination.

Named types such as `ProjectCreate` are defined in sections 5 and 6. Braces such as `{reset, project_id}` list the keys of a response object.

## 3. Endpoints

### 3.1 Health and backups

#### `GET /health`

Reports core and database health.

| Aspect | Detail |
|---|---|
| Request | None |
| Response (200) | HealthOut |
| Validation and checks | 503 when the database is unavailable or schema problems exist. |
| Handler | `health` (`services/core/app/main.py:219`) |
| Services | schema.migrate_database (startup) |
| Data | - |
| Used by web UI | Yes |

#### `GET /backups`

Lists backup archives.

| Aspect | Detail |
|---|---|
| Request | None |
| Response (200) | {backup_dir, backups: [BackupInfo]} |
| Validation and checks | None |
| Handler | `api_list_backups` (`services/core/app/main.py:241`) |
| Services | backup.list_backups |
| Data | files: runtime_data/backups |
| Used by web UI | Yes |

#### `POST /backups`

Creates a full backup and verifies it.

| Aspect | Detail |
|---|---|
| Request | None |
| Response (201) | BackupInfo plus verification: {ok, checked, problems} |
| Validation and checks | 409 while another backup or restore runs; 501 on non-SQLite. |
| Handler | `api_create_backup` (`services/core/app/main.py:247`) |
| Services | backup.create_backup, backup.verify_backup |
| Data | whole database |
| Used by web UI | Yes |

#### `POST /backups/{name}/verify`

Re-checks the hashes and database copy of a backup.

| Aspect | Detail |
|---|---|
| Path parameters | `name` |
| Request | None |
| Response (200) | {ok, checked, problems} |
| Validation and checks | 404 for an unknown name. |
| Handler | `api_verify_backup` (`services/core/app/main.py:261`) |
| Services | backup.verify_backup |
| Data | files: runtime_data/backups |
| Used by web UI | Yes |

#### `POST /backups/{name}/restore`

Replaces the database and project files with a backup.

| Aspect | Detail |
|---|---|
| Path parameters | `name` |
| Request | BackupRestoreIn; confirm must be RESTORE |
| Response (200) | {restored, previous_projects_moved_to, files, safety_backup, schema_problems} |
| Validation and checks | 409 while a tracked run or another backup is active; 422 for wrong confirmation or failed verification; 501 on non-SQLite. |
| Handler | `api_restore_backup` (`services/core/app/main.py:269`) |
| Services | backup.restore_backup, schema.migrate_database |
| Data | whole database |
| Used by web UI | Yes |


### 3.2 Projects and dashboard

#### `GET /projects`

Lists all projects, newest first.

| Aspect | Detail |
|---|---|
| Request | None |
| Response (200) | [ProjectOut] |
| Validation and checks | None |
| Handler | `list_projects` (`services/core/app/main.py:300`) |
| Services | services.project_dict |
| Data | projects, environments |
| Used by web UI | Yes |

#### `POST /projects`

Creates a project with six default environments and one smoke-check test case.

| Aspect | Detail |
|---|---|
| Request | ProjectCreate |
| Response (201) | ProjectOut |
| Validation and checks | Profile keys are allowlisted by normalize_profile; repo_path must be an existing folder. |
| Handler | `add_project` (`services/core/app/main.py:305`) |
| Services | services.create_project, services.local_identity, services.git_identity |
| Data | organizations, users, projects, environments, test_cases, audit_events |
| Used by web UI | Yes |

#### `GET /projects/summary`

Returns a summary for every project.

| Aspect | Detail |
|---|---|
| Request | None |
| Response (200) | [ProjectSummary without qa] |
| Validation and checks | None |
| Handler | `all_projects_summary` (`services/core/app/main.py:416`) |
| Services | pipeline.qa_status |
| Data | projects, requirements, test_cases, executions, source_registry, project_settings |
| Used by web UI | No |

#### `GET /dashboard`

Portfolio dashboard across projects.

| Aspect | Detail |
|---|---|
| Request | None |
| Response (200) | {totals, projects: [ProjectDashboard], by_priority, by_type, trend}. Totals exclude archived projects. |
| Validation and checks | None |
| Handler | `dashboard_overview` (`services/core/app/main.py:546`) |
| Services | pipeline.qa_status, classify, _flow_status |
| Data | projects, requirements, test_cases, executions, source_registry, project_settings |
| Used by web UI | Yes |

#### `GET /dashboard/projects/{project_id}`

Dashboard for one project.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | ProjectDashboard plus sections, failures (up to 50), findings, trend |
| Validation and checks | None |
| Handler | `dashboard_project` (`services/core/app/main.py:590`) |
| Services | pipeline.qa_status, classify, _flow_status |
| Data | projects, requirements, test_cases, executions, source_registry, project_settings |
| Used by web UI | Yes |

#### `GET /projects/{project_id}`

Returns one project.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | ProjectOut |
| Validation and checks | None |
| Handler | `project_details` (`services/core/app/main.py:598`) |
| Services | services.project_dict |
| Data | projects, environments |
| Used by web UI | No |

#### `PATCH /projects/{project_id}`

Updates project name, description, repository path or profile.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | ProjectUpdate |
| Response (200) | ProjectOut |
| Validation and checks | A supplied profile replaces the whole profile after normalisation. |
| Handler | `edit_project` (`services/core/app/main.py:603`) |
| Services | services.update_project |
| Data | projects, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/archive`

Marks a project Archived.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | ProjectOut |
| Validation and checks | None |
| Handler | `archive_project` (`services/core/app/main.py:613`) |
| Services | services.project_dict |
| Data | projects, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/reset`

Clears a project's documents, requirements, test cases, executions, evidence and UAT rounds.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | ProjectResetIn; confirm_name must equal the project name |
| Response (200) | {reset, project_id, cleared: {evidence_items, executions, test_cases, business_rules, requirements, sources, files}} |
| Validation and checks | 422 on name mismatch. Keeps credential_names, environments, audit events, agent data and finding decisions. |
| Handler | `reset_project` (`services/core/app/main.py:647`) |
| Services | _clear_project_files |
| Data | evidence_items, executions, test_cases, business_rules, requirements, source_registry, project_settings, uat_rounds, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/reconnect`

Re-reads repository git identity and merges files from another project folder.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | ProjectReconnect |
| Response (200) | ReconnectOut |
| Validation and checks | local_storage_path must contain specs, scripts or evidence. |
| Handler | `reconnect_project` (`services/core/app/main.py:680`) |
| Services | services.git_identity, paths.merge_directory_without_overwrite |
| Data | projects, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/summary`

Summary of one project including QA status.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | ProjectSummary with qa |
| Validation and checks | None |
| Handler | `project_summary` (`services/core/app/main.py:1350`) |
| Services | pipeline.qa_status |
| Data | projects, requirements, test_cases, executions, source_registry, project_settings |
| Used by web UI | Yes |


### 3.3 Environments, sessions, credentials and audit

#### `POST /projects/{project_id}/environments`

Adds an environment.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | EnvironmentCreate |
| Response (201) | EnvironmentOut |
| Validation and checks | http(s) URL without embedded credentials; production names cannot be allowlisted. |
| Handler | `add_environment` (`services/core/app/main.py:702`) |
| Services | _environment_out |
| Data | environments, audit_events |
| Used by web UI | No |

#### `PATCH /projects/{project_id}/environments/{environment_id}`

Updates environment URL and safety flags.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `environment_id` |
| Request | EnvironmentUpdate |
| Response (200) | EnvironmentOut |
| Validation and checks | Production stays read-only and blocked; allows_test_writes is forced off for read-only environments. |
| Handler | `edit_environment` (`services/core/app/main.py:726`) |
| Services | _environment_out |
| Data | environments, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/environments/{environment_id}/session`

Returns metadata about a saved browser session.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `environment_id` |
| Request | None |
| Response (200) | {saved, saved_at, cookies, origins, expires_at, expired, capturing, message} |
| Validation and checks | Session contents are never returned. |
| Handler | `get_environment_session` (`services/core/app/main.py:765`) |
| Services | browser_session.session_info, run_control.RunRegistry |
| Data | environments |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/environments/{environment_id}/session/capture`

Opens a visible browser so a person can sign in once.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `environment_id` |
| Request | None |
| Response (202) | {capturing, environment} |
| Validation and checks | Runnable environment required; 409 if a capture is already running. |
| Handler | `start_environment_session_capture` (`services/core/app/main.py:776`) |
| Services | browser_session.capture_session |
| Data | environments, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/environments/{environment_id}/session/stop`

Asks the active session capture to finish.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `environment_id` |
| Request | None |
| Response (200) | {stopping} |
| Validation and checks | environment_id is not checked. |
| Handler | `stop_environment_session_capture` (`services/core/app/main.py:807`) |
| Services | run_control.RunRegistry |
| Data | projects |
| Used by web UI | Yes |

#### `DELETE /projects/{project_id}/environments/{environment_id}/session`

Deletes the saved browser session.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `environment_id` |
| Request | None |
| Response (200) | {cleared} |
| Validation and checks | None |
| Handler | `clear_environment_session` (`services/core/app/main.py:813`) |
| Services | browser_session.delete_session |
| Data | environments, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/credentials`

Lists names of saved logins.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | CredentialStatusOut |
| Validation and checks | Secrets are never returned. |
| Handler | `credential_status` (`services/core/app/main.py:840`) |
| Services | keyring |
| Data | project_settings |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/credentials`

Saves or replaces a login in the OS credential store.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | CredentialInput |
| Response (201) | {stored, credential_name, message} |
| Validation and checks | 503 when no secure keyring is available. |
| Handler | `store_credential` (`services/core/app/main.py:857`) |
| Services | keyring |
| Data | project_settings, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/audit`

Lists recent audit events.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | Query limit (default 50, clamped 1-200) |
| Response (200) | [AuditEventOut] |
| Validation and checks | None |
| Handler | `project_audit` (`services/core/app/main.py:888`) |
| Services | audit_out |
| Data | audit_events |
| Used by web UI | Yes |


### 3.4 Documents and analysis

#### `POST /projects/{project_id}/sources`

Uploads a specification and extracts requirement candidates.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | Multipart: file; mode = auto, new_document or new_version (default auto); compare_to_source_id optional |
| Response (201) | SourceOut |
| Validation and checks | .docx, .xlsx, .xlsm, .csv, .txt, .md up to 20 MB; identical content returns the existing source. |
| Handler | `upload_source` (`services/core/app/main.py:895`) |
| Services | services.requirement_candidates, versions.import_new_version, traceability.ensure_analysis |
| Data | source_registry, requirements, project_settings, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/sources`

Lists uploaded documents.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [SourceOut] |
| Validation and checks | None |
| Handler | `list_sources` (`services/core/app/main.py:991`) |
| Services | source_out |
| Data | source_registry, requirements |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/sources/{source_id}/impact`

Returns the version comparison for a document.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `source_id` |
| Request | None |
| Response (200) | SourceDiff or null |
| Validation and checks | None |
| Handler | `get_source_impact` (`services/core/app/main.py:1009`) |
| Services | versions.load_diff |
| Data | project_settings, requirements |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/sources/{source_id}/impact/{item_id}`

Resolves one changed or removed requirement.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `source_id`, `item_id` |
| Request | ImpactResolveIn |
| Response (200) | SourceDiff |
| Validation and checks | changed accepts use_new or keep_old; removed accepts retire or keep; 409 for an invalid action or an already resolved item. |
| Handler | `resolve_source_impact` (`services/core/app/main.py:1015`) |
| Services | versions.resolve_item |
| Data | project_settings, requirements, test_cases, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/sources/{source_id}/analysis`

Returns the document analysis.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `source_id` |
| Request | None |
| Response (200) | SourceAnalysis or null |
| Validation and checks | May rebuild an outdated draft and may create business rules. |
| Handler | `get_source_analysis` (`services/core/app/main.py:1056`) |
| Services | traceability.load_analysis, traceability.sync_business_rules |
| Data | project_settings, business_rules, audit_events |
| Used by web UI | Yes |

#### `PUT /projects/{project_id}/sources/{source_id}/analysis`

Saves an edited document analysis.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `source_id` |
| Request | SourceAnalysis |
| Response (200) | SourceAnalysis |
| Validation and checks | source_id, source_hash and source_file_name must match the stored source. |
| Handler | `save_source_analysis` (`services/core/app/main.py:1075`) |
| Services | traceability.sync_business_rules |
| Data | project_settings, business_rules, audit_events |
| Used by web UI | Yes |

#### `PATCH /projects/{project_id}/sources/{source_id}/analysis`

Marks the analysis reviewed or reopens it.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `source_id` |
| Request | AnalysisStatusUpdate |
| Response (200) | SourceAnalysis |
| Validation and checks | 404 when no analysis exists. |
| Handler | `update_source_analysis_status` (`services/core/app/main.py:1108`) |
| Services | traceability.load_analysis |
| Data | project_settings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/sources/{source_id}/analysis/rebuild`

Regenerates the analysis while keeping handled items.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `source_id` |
| Request | None |
| Response (200) | SourceAnalysis |
| Validation and checks | 409 when the analysis is reviewed. |
| Handler | `rebuild_source_analysis` (`services/core/app/main.py:1125`) |
| Services | traceability.build_source_analysis, analysis_insights |
| Data | project_settings, business_rules, test_cases, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/sources/{source_id}/analysis/promote`

Turns an analysis item into a pending requirement.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `source_id` |
| Request | PromoteFindingIn |
| Response (200) | {analysis: SourceAnalysis, requirement: RequirementOut} |
| Validation and checks | 404 for a missing analysis or index. |
| Handler | `promote_analysis_finding` (`services/core/app/main.py:1169`) |
| Services | services.extract_actors |
| Data | requirements, project_settings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/sources/{source_id}/revalidate`

Adds missing requirement candidates and repairs references.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `source_id` |
| Request | None |
| Response (200) | ValidationReport plus added_requirements, cleaned_citations, repaired_refs |
| Validation and checks | None |
| Handler | `revalidate_source` (`services/core/app/main.py:1533`) |
| Services | services.requirement_candidates, traceability.repair_requirement_refs, traceability.enrich_project_cases |
| Data | requirements, project_settings, test_cases, audit_events |
| Used by web UI | Yes |


### 3.5 Requirements

#### `GET /projects/{project_id}/requirements`

Lists requirements, newest first.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [RequirementOut] |
| Validation and checks | May fill in missing actors and commit. |
| Handler | `list_requirements` (`services/core/app/main.py:1207`) |
| Services | classify, services.repair_requirement_actors |
| Data | requirements |
| Used by web UI | Yes |

#### `PATCH /projects/{project_id}/requirements/{requirement_id}`

Edits or decides a requirement.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `requirement_id` |
| Request | RequirementApproval |
| Response (200) | RequirementOut |
| Validation and checks | Edits reset approval to pending; rejection cascades to linked test cases. |
| Handler | `approve_requirement` (`services/core/app/main.py:1216`) |
| Services | get_requirement |
| Data | requirements, test_cases, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/requirements/bulk`

Decides up to 500 requirements.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | BulkDecisionIn |
| Response (200) | {updated, approval_status} |
| Validation and checks | Unknown ids are ignored. |
| Handler | `bulk_decide_requirements` (`services/core/app/main.py:1423`) |
| Services | - |
| Data | requirements, test_cases, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/business-rules`

Lists business rules.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [{id, source_id, requirement_id, page_ref, rule_text, provenance, approval_status}] |
| Validation and checks | Creates rules from the newest analysis when none exist. |
| Handler | `list_business_rules` (`services/core/app/main.py:1377`) |
| Services | traceability.sync_business_rules |
| Data | business_rules, source_registry, project_settings |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/ai/invoke`

Older AI suggestion endpoint for rule extraction or test design. The web UI uses it with provider manual.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | AIInvokeIn; project_id must match the URL |
| Response (200) | AIInvokeOut |
| Validation and checks | Creates pending requirements or test cases; 422 on adapter failure. |
| Handler | `ai_invoke` (`services/core/app/main.py:1257`) |
| Services | ai_adapters.invoke_with_meta |
| Data | requirements, test_cases, source_registry, audit_events |
| Used by web UI | Yes |


### 3.6 Test cases

#### `POST /projects/{project_id}/requirements/{requirement_id}/test-cases`

Generates test cases for one approved requirement.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `requirement_id` |
| Request | None |
| Response (200) | GenerateTestsOut |
| Validation and checks | 409 unless the requirement is approved. |
| Handler | `generate_test_cases` (`services/core/app/main.py:1305`) |
| Services | services.create_test_cases, traceability.enrich_case |
| Data | requirements, test_cases, business_rules, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/requirements/generate-test-cases`

Generates test cases for all approved requirements.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | GenerateTestsOut |
| Validation and checks | 409 when nothing is approved. |
| Handler | `generate_approved_test_cases` (`services/core/app/main.py:1325`) |
| Services | services.create_test_cases, pipeline.prune_inapplicable_cases |
| Data | requirements, test_cases, business_rules, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/test-cases`

Lists test cases with their latest result.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | Query compact (default false), include_rejected (default false) |
| Response (200) | [TestCaseOut]. compact empties steps, trims details and hides rejected cases unless include_rejected. |
| Validation and checks | None |
| Handler | `list_test_cases` (`services/core/app/main.py:1394`) |
| Services | testcase_out, testcase_compact |
| Data | test_cases, requirements, executions |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/test-cases/{test_case_id}`

Returns one test case.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `test_case_id` |
| Request | None |
| Response (200) | TestCaseOut |
| Validation and checks | None |
| Handler | `get_test_case` (`services/core/app/main.py:1413`) |
| Services | testcase_out |
| Data | test_cases, executions |
| Used by web UI | Yes |

#### `PATCH /projects/{project_id}/test-cases/{test_case_id}`

Edits or decides a test case, or sets its live plan.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `test_case_id` |
| Request | TestCaseApproval |
| Response (200) | TestCaseOut |
| Validation and checks | Edits reset approval; approval needs an approved requirement; live_plan is validated as LivePlan. |
| Handler | `approve_test_case` (`services/core/app/main.py:1601`) |
| Services | live_runner.parse_plan, traceability.enrich_case |
| Data | test_cases, requirements, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/test-cases/bulk`

Decides up to 500 test cases.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | BulkDecisionIn |
| Response (200) | {updated, skipped, approval_status} |
| Validation and checks | Cases whose requirement is not approved are skipped on approval. |
| Handler | `bulk_decide_test_cases` (`services/core/app/main.py:1446`) |
| Services | traceability.enrich_case |
| Data | test_cases, requirements, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/test-cases/enrich`

Rebuilds detailed steps for all test cases.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {updated, validation: ValidationReport} |
| Validation and checks | Overwrites steps and expected results without resetting approval. |
| Handler | `enrich_test_cases` (`services/core/app/main.py:1570`) |
| Services | traceability.enrich_project_cases |
| Data | test_cases, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/test-cases/rewrite`

Rewrites unexecuted test cases in the current style and returns them to pending.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {rewritten, added, withdrawn, kept_with_results} |
| Validation and checks | Cases with executions are kept. |
| Handler | `rewrite_project_test_cases` (`services/core/app/main.py:1579`) |
| Services | pipeline.rewrite_test_cases |
| Data | test_cases, requirements, executions, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/export.xlsx`

Downloads approved test cases as an Excel workbook.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | XLSX file |
| Validation and checks | Refreshes stale case details and commits. |
| Handler | `export_project_xlsx` (`services/core/app/main.py:1587`) |
| Services | traceability.export_workbook |
| Data | test_cases, requirements, source_registry |
| Used by web UI | Yes |


### 3.7 QA pipeline, quality and validation

#### `GET /projects/{project_id}/approvals`

Returns pending approvals.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {analysis_status, pending_requirements, pending_requirement_count, pending_scenarios, pending_scenario_count, smoke, questions, gaps} |
| Validation and checks | None |
| Handler | `approval_queue` (`services/core/app/main.py:1356`) |
| Services | pipeline.qa_status |
| Data | requirements, test_cases, source_registry, project_settings |
| Used by web UI | No |

#### `GET /projects/{project_id}/validation`

Checks data consistency and traceability.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | Query brief (default false), checks (default false) |
| Response (200) | ValidationReport; brief omits traceability; checks adds upload checks |
| Validation and checks | None |
| Handler | `project_validation` (`services/core/app/main.py:1512`) |
| Services | traceability.validate_project |
| Data | projects, source_registry, requirements, test_cases, project_settings |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/qa/status`

Returns QA pipeline status.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | QaStatus |
| Validation and checks | None |
| Handler | `project_qa_status` (`services/core/app/main.py:1521`) |
| Services | pipeline.qa_status |
| Data | source_registry, requirements, test_cases, project_settings |
| Used by web UI | No |

#### `POST /projects/{project_id}/qa/run`

Classifies pending requirements and drafts test cases.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {ran, message, requirements, scenarios, status: QaStatus, validation}. Without a document: {ran: false, message, status}. |
| Validation and checks | Nothing is approved automatically. |
| Handler | `project_qa_run` (`services/core/app/main.py:1527`) |
| Services | pipeline.run_qa |
| Data | source_registry, requirements, test_cases, business_rules, project_settings, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/quality`

Scores test case quality and coverage.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {summary, issues, cases, coverage, sample} |
| Validation and checks | None |
| Handler | `get_project_quality` (`services/core/app/main.py:1026`) |
| Services | quality.project_quality |
| Data | requirements, test_cases, project_settings |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/quality/sample`

Draws a random sample of test cases for review.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | QualitySampleIn (optional body) |
| Response (200) | QualitySample |
| Validation and checks | 409 when there are no test cases. |
| Handler | `create_quality_sample` (`services/core/app/main.py:1032`) |
| Services | quality.draw_sample |
| Data | test_cases, project_settings, audit_events |
| Used by web UI | Yes |

#### `PATCH /projects/{project_id}/quality/sample/{case_id}`

Records a verdict on a sampled case.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `case_id` |
| Request | QualityVerdictIn |
| Response (200) | QualitySample |
| Validation and checks | 404 when the case is not in the sample. |
| Handler | `review_quality_sample` (`services/core/app/main.py:1044`) |
| Services | quality.record_verdict |
| Data | project_settings, audit_events |
| Used by web UI | Yes |


### 3.8 Execution and evidence

#### `POST /projects/{project_id}/test-cases/{test_case_id}/manual-run`

Records a manual test result.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `test_case_id` |
| Request | ManualRunRequest |
| Response (201) | ExecutionOut |
| Validation and checks | Approved case; non-production, non-read-only environment; note required for FAIL or BLOCKED. |
| Handler | `record_manual_run` (`services/core/app/main.py:1467`) |
| Services | paths.write_immutable |
| Data | test_cases, environments, executions, evidence_items, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/test-cases/{test_case_id}/run`

Runs the fixed page-load smoke check.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `test_case_id` |
| Request | TestRunRequest |
| Response (201) | ExecutionOut |
| Validation and checks | Approved AUTO case; runnable environment. |
| Handler | `run_test_case` (`services/core/app/main.py:1671`) |
| Services | safe_playwright_runner.cjs, readonly_database_check |
| Data | test_cases, environments, executions, evidence_items, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/test-cases/{test_case_id}/automation-run`

Runs an approved Playwright script for a test case.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `test_case_id` |
| Request | TestRunRequest |
| Response (201) | ExecutionOut |
| Validation and checks | Approved case and approved automation finding; runnable environment. |
| Handler | `run_automated_test_case` (`services/core/app/main.py:1766`) |
| Services | automation_runner.run_automation_script |
| Data | test_cases, environments, agent_findings, project_settings, executions, evidence_items, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/live-run`

Runs the live plans of up to 50 approved test cases in sequence.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | LiveRunRequest |
| Response (201) | [ExecutionOut] |
| Validation and checks | Runnable environment; write steps need allows_test_writes; 409 if a live run is active. |
| Handler | `run_live_checks` (`services/core/app/main.py:1833`) |
| Services | live_runner.run_live_plan, run_control.RunRegistry |
| Data | test_cases, environments, project_settings, executions, evidence_items, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/live-run/stop`

Requests a stop of the active live or flow run.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {stopping} |
| Validation and checks | None |
| Handler | `api_stop_live_run` (`services/core/app/main.py:3218`) |
| Services | run_control.RunRegistry |
| Data | projects |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/runs`

Shows whether tracked runs are active.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {explore, live, record, session}, each {running, started_at, stop_requested, last} |
| Validation and checks | None |
| Handler | `api_run_status` (`services/core/app/main.py:3211`) |
| Services | run_control.RunRegistry |
| Data | projects |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/executions`

Lists all executions of a project.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [ExecutionOut] |
| Validation and checks | None |
| Handler | `list_executions` (`services/core/app/main.py:2999`) |
| Services | execution_out |
| Data | executions, evidence_items |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/evidence/{evidence_id}/file`

Downloads an evidence file.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `evidence_id` |
| Request | None |
| Response (200) | PNG or text file |
| Validation and checks | Only log and screenshot kinds inside the project's evidence folder. |
| Handler | `download_evidence` (`services/core/app/main.py:3006`) |
| Services | - |
| Data | evidence_items |
| Used by web UI | Yes |


### 3.9 End-to-end flows

#### `POST /projects/{project_id}/scenario-plans/draft`

Drafts a flow from a description.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | ScenarioDraftIn |
| Response (201) | PlanSummary |
| Validation and checks | Tries the text parser, then the Explorer screen map, then local Ollama; 503 when none works. |
| Handler | `draft_scenario_plan` (`services/core/app/main.py:2071`) |
| Services | scenario_plan.parse_text_flow, flow_context.ground_task, ai_adapters.complete (imported as complete_local) |
| Data | projects |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/parse-text`

Drafts a flow from step lines.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | ScenarioParseTextIn |
| Response (201) | PlanSummary |
| Validation and checks | 422 on parse errors. |
| Handler | `parse_text_scenario_plan` (`services/core/app/main.py:2115`) |
| Services | scenario_plan.parse_text_flow |
| Data | projects |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/generate-from-project`

Drafts up to 10 flows from approved test cases that have live plans.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (201) | {created: [PlanSummary], skipped} |
| Validation and checks | 422 when none can be created. |
| Handler | `generate_scenarios_from_project` (`services/core/app/main.py:2130`) |
| Services | _plan_from_live_case |
| Data | test_cases |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/scenario-plans/context`

Returns known screens, approved test cases, requirements and rules.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {screens, explored_at, test_cases, requirements, rules} |
| Validation and checks | Up to 300 cases and 300 requirements. |
| Handler | `scenario_context` (`services/core/app/main.py:2209`) |
| Services | flow_context.screen_catalog |
| Data | test_cases, requirements, project_settings |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/scenario-plans/starters`

Suggests read-only starter flows from explored screens.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {explored_at, screens, starters} |
| Validation and checks | Nothing is saved. |
| Handler | `scenario_starters` (`services/core/app/main.py:2237`) |
| Services | flow_context.starter_flows |
| Data | projects |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/from-test-case/{test_case_id}`

Drafts a flow linked to an approved test case.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `test_case_id` |
| Request | ScenarioFromCaseIn |
| Response (201) | PlanSummary |
| Validation and checks | 409 unless the case is approved. |
| Handler | `scenario_from_test_case` (`services/core/app/main.py:2250`) |
| Services | flow_context.ground_task |
| Data | test_cases |
| Used by web UI | Yes |

#### `PUT /projects/{project_id}/scenario-plans/{plan_id}/link`

Links or unlinks a flow and a test case.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `plan_id` |
| Request | ScenarioLinkIn |
| Response (200) | PlanSummary |
| Validation and checks | The case must exist in the project; approval is not checked. |
| Handler | `link_scenario_plan` (`services/core/app/main.py:2275`) |
| Services | _save_scenario |
| Data | test_cases |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/{plan_id}/repair`

Replaces a missing button or field name.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `plan_id` |
| Request | ScenarioRepairIn |
| Response (200) | PlanDetail |
| Validation and checks | An approved flow produces a new draft. |
| Handler | `repair_scenario_plan` (`services/core/app/main.py:2289`) |
| Services | flow_context.apply_repair |
| Data | projects |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/record`

Starts recording a flow in a visible browser.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | FlowRecordIn |
| Response (202) | RecordingState |
| Validation and checks | Runnable environment; allow_test_writes needs allows_test_writes; 409 if a recording is active. |
| Handler | `start_flow_recording` (`services/core/app/main.py:2329`) |
| Services | recorder.record_flow |
| Data | environments, project_settings |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/scenario-plans/record/{recording_id}`

Returns the state of a recording.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `recording_id` |
| Request | None |
| Response (200) | RecordingState |
| Validation and checks | None |
| Handler | `get_flow_recording` (`services/core/app/main.py:2379`) |
| Services | - |
| Data | projects |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/record/stop`

Ends the active recording.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {stopping} |
| Validation and checks | None |
| Handler | `stop_flow_recording` (`services/core/app/main.py:2391`) |
| Services | run_control.RunRegistry |
| Data | projects |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/scenario-plans/schedule`

Returns the flow schedule.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | FlowSchedule |
| Validation and checks | None |
| Handler | `get_flow_schedule` (`services/core/app/main.py:2428`) |
| Services | _load_schedule |
| Data | projects |
| Used by web UI | Yes |

#### `PUT /projects/{project_id}/scenario-plans/schedule`

Saves the flow schedule.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | FlowScheduleIn |
| Response (200) | FlowSchedule |
| Validation and checks | When enabled: runnable environment and approved flows that do not write data. |
| Handler | `save_flow_schedule` (`services/core/app/main.py:2435`) |
| Services | _schedulable |
| Data | environments, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/scenario-plans`

Lists saved flows.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [PlanSummary plus hidden and last_run]; invalid files appear as {id, invalid} |
| Validation and checks | None |
| Handler | `list_scenario_plans` (`services/core/app/main.py:2624`) |
| Services | _scenario_plan_rows |
| Data | projects |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/scenario-plans/runs`

Lists the newest 100 flow runs.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [FlowRunReport or SuiteRunReport plus hidden] |
| Validation and checks | None |
| Handler | `list_scenario_runs` (`services/core/app/main.py:2630`) |
| Services | _all_scenario_runs |
| Data | projects |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/runs/hide`

Hides or shows flow runs.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | HideRunsIn |
| Response (200) | {hidden: [run ids]} |
| Validation and checks | Ids must be UUIDs. |
| Handler | `hide_scenario_runs` (`services/core/app/main.py:2642`) |
| Services | - |
| Data | audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/{plan_id}/hide`

Hides or shows a flow.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `plan_id` |
| Request | HidePlanIn |
| Response (200) | PlanSummary plus hidden |
| Validation and checks | None |
| Handler | `hide_scenario_plan` (`services/core/app/main.py:2663`) |
| Services | _save_scenario |
| Data | audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/run-suite`

Runs several approved flows in order.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | ScenarioSuiteRunIn |
| Response (201) | SuiteRunReport |
| Validation and checks | Runnable environment; approved flows; write steps need allows_test_writes; 409 if a live run is active. |
| Handler | `run_scenario_suite` (`services/core/app/main.py:2676`) |
| Services | _run_suite, live_runner.run_live_plan |
| Data | environments, project_settings, test_cases, executions, evidence_items, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/scenario-plans/{plan_id}`

Returns a full flow.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `plan_id` |
| Request | None |
| Response (200) | PlanDetail |
| Validation and checks | None |
| Handler | `get_scenario_plan` (`services/core/app/main.py:2775`) |
| Services | scenario_plan.plan_to_text |
| Data | projects |
| Used by web UI | Yes |

#### `PUT /projects/{project_id}/scenario-plans/{plan_id}/text`

Replaces a draft flow from step lines.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `plan_id` |
| Request | ScenarioTextIn |
| Response (200) | PlanDetail |
| Validation and checks | 409 for approved flows. |
| Handler | `update_scenario_plan_text` (`services/core/app/main.py:2787`) |
| Services | scenario_plan.parse_text_flow |
| Data | projects |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans`

Creates a hand-written draft flow.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | JSON object validated as ScenarioPlan |
| Response (201) | PlanSummary |
| Validation and checks | Always saved as draft with expectations pending review. |
| Handler | `create_scenario_plan` (`services/core/app/main.py:2803`) |
| Services | scenario_plan.ScenarioPlan |
| Data | projects |
| Used by web UI | No |

#### `PUT /projects/{project_id}/scenario-plans/{plan_id}`

Replaces a draft flow.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `plan_id` |
| Request | JSON object validated as ScenarioPlan |
| Response (200) | PlanSummary |
| Validation and checks | 409 for approved flows. |
| Handler | `update_scenario_plan` (`services/core/app/main.py:2822`) |
| Services | scenario_plan.ScenarioPlan |
| Data | projects |
| Used by web UI | No |

#### `POST /projects/{project_id}/scenario-plans/{plan_id}/approve`

Approves the reviewed version of a flow.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `plan_id` |
| Request | ScenarioApproveIn |
| Response (200) | PlanSummary |
| Validation and checks | Fingerprint must match; no open items; data changes must be confirmed when a step writes data. 409 otherwise. |
| Handler | `approve_scenario_plan` (`services/core/app/main.py:2840`) |
| Services | scenario_plan.ScenarioPlan.approve |
| Data | audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/scenario-plans/{plan_id}/run`

Runs one approved flow.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `plan_id` |
| Request | ScenarioRunIn |
| Response (201) | FlowRunReport |
| Validation and checks | Same checks as run-suite. |
| Handler | `run_scenario_plan` (`services/core/app/main.py:2856`) |
| Services | live_runner.run_live_plan, usability.review_usability |
| Data | environments, project_settings, test_cases, executions, evidence_items, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/scenario-plans/runs/{run_id}`

Returns one flow run report.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `run_id` |
| Request | None |
| Response (200) | FlowRunReport or SuiteRunReport |
| Validation and checks | None |
| Handler | `get_scenario_run` (`services/core/app/main.py:2919`) |
| Services | - |
| Data | projects |
| Used by web UI | No |

#### `GET /projects/{project_id}/scenario-plans/runs/{run_id}/screenshots/{file_path:path}`

Serves a flow run screenshot.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `run_id` |
| Request | None |
| Response (200) | PNG file |
| Validation and checks | PNG files inside the run folder only. |
| Handler | `get_scenario_run_screenshot` (`services/core/app/main.py:2932`) |
| Services | - |
| Data | projects |
| Used by web UI | Yes |


### 3.10 Agents

#### `GET /agents`

Lists ready and planned agents.

| Aspect | Detail |
|---|---|
| Request | None |
| Response (200) | [{key, name, agent_name, step, status, does}] |
| Validation and checks | None |
| Handler | `api_agent_registry` (`services/core/app/main.py:3088`) |
| Services | agents.orchestrator.AGENT_REGISTRY |
| Data | - |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/requirement/run`

Runs the Requirement Analyst on a document.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | RequirementAgentRunIn |
| Response (200) | {agent_name, provider, units_run, items_inserted, items_rejected, runs: [AgentRunResult]} |
| Validation and checks | Output is pending only. |
| Handler | `api_run_requirement_agent` (`services/core/app/main.py:3020`) |
| Services | agents.run_requirement_agent |
| Data | source_registry, requirements, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/test-design/run`

Runs the Test Designer.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | TestDesignAgentRunIn |
| Response (200) | {agent_name, provider, batches_run, items_inserted, items_rejected, runs: [AgentRunResult]} |
| Validation and checks | Output is pending only. |
| Handler | `api_run_test_design_agent` (`services/core/app/main.py:3039`) |
| Services | agents.run_test_design_agent |
| Data | requirements, test_cases, agent_runs, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/quality/run`

Runs the Coverage Validator.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | TestDesignAgentRunIn (rule_ids ignored) |
| Response (200) | AgentRunResult |
| Validation and checks | Output is pending only. |
| Handler | `api_run_quality_agent` (`services/core/app/main.py:3056`) |
| Services | agents.run_quality_agent |
| Data | requirements, test_cases, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/release/run`

Runs the Release Manager.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | TestDesignAgentRunIn (rule_ids ignored) |
| Response (200) | AgentRunResult |
| Validation and checks | Output is pending only. |
| Handler | `api_run_release_agent` (`services/core/app/main.py:3066`) |
| Services | agents.run_release_agent |
| Data | requirements, test_cases, executions, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/automation/run`

Runs the Automation Engineer.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | TestDesignAgentRunIn (rule_ids are test case ids) |
| Response (200) | AgentBatch |
| Validation and checks | Output is pending only. |
| Handler | `api_run_automation_agent` (`services/core/app/main.py:3105`) |
| Services | agents.run_automation_agent |
| Data | test_cases, requirements, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/live-qa/run`

Runs the Live QA Tester to draft live plans.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | TestDesignAgentRunIn (rule_ids are test case ids) |
| Response (200) | AgentBatch |
| Validation and checks | Drafts only; does not run a browser. |
| Handler | `api_run_live_qa_agent` (`services/core/app/main.py:3115`) |
| Services | agents.run_live_qa_agent |
| Data | test_cases, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/defect/run`

Runs the Defect Manager.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | TestDesignAgentRunIn (rule_ids ignored) |
| Response (200) | AgentBatch |
| Validation and checks | Output is pending only. |
| Handler | `api_run_defect_agent` (`services/core/app/main.py:3446`) |
| Services | agents.run_defect_agent |
| Data | executions, test_cases, environments, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/review/run`

Runs the Reviewer.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | TestDesignAgentRunIn (rule_ids ignored) |
| Response (200) | AgentRunResult |
| Validation and checks | Output is pending only. |
| Handler | `api_run_review_agent` (`services/core/app/main.py:3456`) |
| Services | agents.run_review_agent |
| Data | requirements, test_cases, source_registry, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/pipeline/run`

Runs six agents in sequence.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | TestDesignAgentRunIn (rule_ids ignored) |
| Response (200) | {provider, steps: [AgentBatch]} |
| Validation and checks | Order: test design, quality, automation, defect, review, release. |
| Handler | `api_run_agent_pipeline` (`services/core/app/main.py:3466`) |
| Services | agents orchestrator |
| Data | requirements, test_cases, executions, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/agent-runs`

Lists the newest 100 agent runs.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [{id, source_id, agent_name, unit_ref, provider, model_version, prompt_version, outcome, items_proposed, items_inserted, items_rejected, gate_errors, tokens_in, tokens_out, input_chars, output_chars, raw_ref, duration_ms, created_at}] |
| Validation and checks | None |
| Handler | `api_list_agent_runs` (`services/core/app/main.py:3483`) |
| Services | - |
| Data | agent_runs |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/agent-findings`

Lists the newest 200 agent findings.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | Query kind (optional) |
| Response (200) | [{id, source_id, agent_run_id, kind, title, detail, payload, source_ref, quote, provenance, approval_status, prompt_version, model_version, provider, created_at}] |
| Validation and checks | None |
| Handler | `api_list_agent_findings` (`services/core/app/main.py:3518`) |
| Services | - |
| Data | agent_findings |
| Used by web UI | Yes |

#### `PATCH /projects/{project_id}/agent-findings/{finding_id}`

Approves or rejects an agent finding.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `finding_id` |
| Request | AgentFindingDecisionIn |
| Response (200) | {id, approval_status} |
| Validation and checks | Approving a live_qa finding copies its plan into the test case. |
| Handler | `api_decide_agent_finding` (`services/core/app/main.py:3547`) |
| Services | - |
| Data | agent_findings, test_cases, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/automation/drafts/{file_name}`

Returns the text of an automation draft.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `file_name` |
| Request | None |
| Response (200) | Plain text |
| Validation and checks | File name must match the allowed pattern. |
| Handler | `api_automation_draft` (`services/core/app/main.py:3093`) |
| Services | - |
| Data | projects |
| Used by web UI | Yes |


### 3.11 Test profile and Explorer

#### `GET /projects/{project_id}/test-profile`

Returns the project test profile.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | TestProfile |
| Validation and checks | None |
| Handler | `api_get_test_profile` (`services/core/app/main.py:3148`) |
| Services | project_profile.parse_profile |
| Data | project_settings |
| Used by web UI | Yes |

#### `PUT /projects/{project_id}/test-profile`

Replaces the project test profile.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | JSON object validated as TestProfile |
| Response (200) | TestProfile |
| Validation and checks | Formulas are checked against a whitelist. Not audited. |
| Handler | `api_save_test_profile` (`services/core/app/main.py:3155`) |
| Services | project_profile.parse_profile |
| Data | project_settings |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/test-profile/request-rules`

Classifies a blocked request path.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | RequestRuleIn |
| Response (200) | {path, decision, read_requests, ignored_requests} |
| Validation and checks | The method prefix and query string are removed and the result is validated by TestProfile. |
| Handler | `api_set_request_rule` (`services/core/app/main.py:3183`) |
| Services | project_profile.parse_profile |
| Data | project_settings, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/explore/config`

Returns saved Explorer settings and progress.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | ExploreConfig plus environment_id, visited_count, queued_count, running |
| Validation and checks | None |
| Handler | `api_get_explore_config` (`services/core/app/main.py:3253`) |
| Services | - |
| Data | project_settings |
| Used by web UI | Yes |

#### `PUT /projects/{project_id}/explore/config`

Saves Explorer settings.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | ExploreConfigIn |
| Response (200) | ExploreConfig plus environment_id |
| Validation and checks | environment_id is not checked. Not audited. |
| Handler | `api_save_explore_config` (`services/core/app/main.py:3274`) |
| Services | explorer.ExploreConfig |
| Data | project_settings |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/explorer/run`

Explores a website and files findings.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | ExploreRunIn |
| Response (200) | {run_id, status, message, findings_created, findings_total, stats, visited_count, queued_count, report_url, report_docx_url} |
| Validation and checks | Runnable environment; 409 if an exploration is active. |
| Handler | `api_run_explorer` (`services/core/app/main.py:3297`) |
| Services | explorer.run_exploration |
| Data | environments, project_settings, agent_runs, agent_findings, audit_events |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/agents/explorer/stop`

Requests a stop of the active exploration.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {stopping} |
| Validation and checks | None |
| Handler | `api_stop_explorer` (`services/core/app/main.py:3268`) |
| Services | run_control.RunRegistry |
| Data | projects |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/explore/{run_id}/report`

Returns the Markdown exploration report.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `run_id` |
| Request | None |
| Response (200) | Markdown text |
| Validation and checks | None |
| Handler | `api_explore_report` (`services/core/app/main.py:3404`) |
| Services | - |
| Data | projects |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/explore/{run_id}/report.docx`

Downloads the Word exploration report.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `run_id` |
| Request | None |
| Response (200) | DOCX file |
| Validation and checks | None |
| Handler | `api_explore_docx` (`services/core/app/main.py:3413`) |
| Services | - |
| Data | projects |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/explore/{run_id}/files/{name}`

Serves an exploration screenshot.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `run_id`, `name` |
| Request | None |
| Response (200) | PNG file |
| Validation and checks | Name must match shot-N.png, shot-N-form.png or shot-N-mobile.png. |
| Handler | `api_explore_file` (`services/core/app/main.py:3435`) |
| Services | - |
| Data | projects |
| Used by web UI | Yes |


### 3.12 UAT results, findings and reports

#### `GET /projects/{project_id}/uat`

Lists imported UAT rounds.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [UatRoundSummary] |
| Validation and checks | None |
| Handler | `list_uat_rounds` (`services/core/app/main.py:3632`) |
| Services | uat_results.role_counts |
| Data | uat_rounds |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/uat-coverage`

Combines workflow coverage across rounds.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {basis, rounds, other_rounds, total, done, partial, not_run, modules, steps} |
| Validation and checks | None |
| Handler | `get_uat_coverage` (`services/core/app/main.py:3642`) |
| Services | uat_results.overall_coverage |
| Data | uat_rounds |
| Used by web UI | Yes |

#### `POST /projects/{project_id}/uat`

Imports a UAT results file.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | Multipart: file (.zip or .json) |
| Response (201) | UatRoundSummary |
| Validation and checks | 400 MB limit; 409 for a duplicate round_key; 422 for invalid content. |
| Handler | `import_uat_round` (`services/core/app/main.py:3656`) |
| Services | uat_results.read_upload, uat_results.summarize |
| Data | uat_rounds, audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/uat/{round_id}`

Returns one UAT round with decisions.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `round_id` |
| Request | None |
| Response (200) | {round: UatRoundSummary, results: UatFile, decisions: {finding suffix: decision}} |
| Validation and checks | None |
| Handler | `get_uat_round` (`services/core/app/main.py:3690`) |
| Services | - |
| Data | uat_rounds, finding_decisions |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/uat/{round_id}/screenshots/{name}`

Serves a UAT screenshot.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `round_id`, `name` |
| Request | None |
| Response (200) | PNG file |
| Validation and checks | PNG files inside the round folder only. |
| Handler | `get_uat_screenshot` (`services/core/app/main.py:3700`) |
| Services | - |
| Data | uat_rounds |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/findings`

Returns the findings inbox.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | {items: [FindingItem], counts: {open, defect, improvement, question, not_issue}, explore_to_confirm} |
| Validation and checks | None |
| Handler | `list_findings` (`services/core/app/main.py:3718`) |
| Services | findings_inbox |
| Data | agent_findings, executions, test_cases, environments, uat_rounds, finding_decisions |
| Used by web UI | Yes |

#### `PUT /projects/{project_id}/findings/decision`

Decides, changes or reopens a finding.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | FindingDecisionIn |
| Response (200) | {key, decision, severity, reason}; for open: {key, decision: null} |
| Validation and checks | not_issue needs a reason; unknown keys return 404. |
| Handler | `decide_finding` (`services/core/app/main.py:3736`) |
| Services | findings_inbox |
| Data | finding_decisions, audit_events and the inbox source tables |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/reports`

Lists the four reports.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | None |
| Response (200) | [ReportCard] |
| Validation and checks | None |
| Handler | `list_reports` (`services/core/app/main.py:3807`) |
| Services | reports.card |
| Data | finding_decisions, executions, test_cases, requirements, agent_findings, uat_rounds, project_settings |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/reports/{kind}`

Previews a report.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `kind` |
| Request | None |
| Response (200) | ReportCard plus rows and truncated; summary adds facts, flows, not_tested, counts |
| Validation and checks | 404 for an unknown kind. |
| Handler | `preview_report` (`services/core/app/main.py:3814`) |
| Services | reports.preview |
| Data | as for GET /projects/{project_id}/reports |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/reports/{kind}/word`

Downloads a report as Word.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `kind` |
| Request | None |
| Response (200) | DOCX file |
| Validation and checks | 409 when the report has no data. |
| Handler | `download_report_word` (`services/core/app/main.py:3824`) |
| Services | reports.build_word |
| Data | as for GET /projects/{project_id}/reports, plus audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/reports/{kind}/csv`

Downloads a report as CSV.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id`, `kind` |
| Request | None |
| Response (200) | CSV file |
| Validation and checks | 409 for summary or an empty report. |
| Handler | `download_report_csv` (`services/core/app/main.py:3843`) |
| Services | reports.build_csv |
| Data | as for GET /projects/{project_id}/reports, plus audit_events |
| Used by web UI | Yes |

#### `GET /projects/{project_id}/module-report.docx`

Downloads a combined Live QA and Explorer report.

| Aspect | Detail |
|---|---|
| Path parameters | `project_id` |
| Request | Query test_case_ids (repeatable, optional) |
| Response (200) | DOCX file |
| Validation and checks | None |
| Handler | `api_module_report` (`services/core/app/main.py:3422`) |
| Services | module_report.collect, module_report.build_docx |
| Data | test_cases, executions, agent_runs |
| Used by web UI | Yes |

### 3.13 UAT Testing

All paths are under `/projects/{project_id}/uat-testing`. Handlers are in `services/core/app/uat_testing_api.py`, and validation models are in `services/core/app/uat_testing.py`. Data is stored in `uat_test_rounds`, `uat_test_checks` and `project_settings` (`uat_roles`). The web UI uses every endpoint. Changes to a running round return 409. Invalid input returns 422.

| Endpoint | Request | Response | Handler |
|---|---|---|---|
| `GET /setup` | — | roles, credentials, demo_sign_in_button, uploads, templates, types | `setup` |
| `PUT /roles` | RoleList | RoleList | `save_roles` |
| `POST /uploads` | multipart file | 201 {name} | `add_upload` |
| `GET /rounds` | — | [Round] | `list_rounds` |
| `POST /rounds` | RoundIn | 201 Round | `create_round` |
| `GET /rounds/{round_id}` | — | Round + settings, checks, coverage, access, records, record_name | `read_round` |
| `PUT /rounds/{round_id}` | RoundIn | Round | `update_round` |
| `DELETE /rounds/{round_id}` | — | {deleted} | `delete_round` |
| `POST /rounds/{round_id}/copy` | — | 201 Round | `copy_round` |
| `POST /rounds/{round_id}/workflow` | multipart file (.xlsx, .xlsm, .csv) | {steps, basis} | `upload_workflow` |
| `POST /rounds/{round_id}/checks` | {checks: [CheckIn]} | 201 [Check] | `create_checks` |
| `POST /rounds/{round_id}/checks/import` | multipart JSON file | 201 {imported} | `import_checks` |
| `GET /rounds/{round_id}/checks/export` | — | JSON file {checks} | `export_checks` |
| `POST /rounds/{round_id}/checks/from-source` | FromSourceIn | 201 Check | `from_source` |
| `POST /rounds/{round_id}/checks/approve` | {checks: [{id, fingerprint}], confirm_data_changes} | {approved} | `approve_checks` |
| `POST /rounds/{round_id}/checks/unapprove` | {ids} | {unapproved} | `unapprove_checks` |
| `POST /rounds/{round_id}/checks/review` | {ids, result, severity} | {reviewed} | `bulk_review` |
| `GET /rounds/{round_id}/checks/{check_id}` | — | Check with full run | `read_check` |
| `PUT /rounds/{round_id}/checks/{check_id}` | CheckIn | Check | `update_check` |
| `DELETE /rounds/{round_id}/checks/{check_id}` | — | {deleted} | `delete_check` |
| `POST /rounds/{round_id}/checks/{check_id}/copy-roles` | {roles: [{role, access, steps}]} | 201 {added} | `copy_roles` |
| `PUT /rounds/{round_id}/checks/{check_id}/review` | ReviewIn | Check | `review_check` |
| `POST /rounds/{round_id}/checks/{check_id}/suggest` | — | {result, severity, actual, suggestion}; 503 without Ollama | `suggest` |
| `GET /rounds/{round_id}/checks/{check_id}/screenshots/{name}` | — | PNG | `screenshot` |
| `POST /rounds/{round_id}/run` | {scope: pending, failed, all or selected; ids} | 202 Round | `run_round` |
| `POST /rounds/{round_id}/stop` | {pause} | {pausing, stopping} | `stop_round` |
| `POST /rounds/{round_id}/publish` | — | 201 {uat_round_id, checks} | `publish` |
| `GET /rounds/{round_id}/report/{kind}` | kind: validation or actions | DOCX file | `report` |
| `GET /rounds/{round_id}/compare/{uat_round_id}` | — | {against, fixed, new_failures, still_failing, added, removed} | `compare` |
| `GET /rounds/{round_id}/compare-round/{other_id}` | — | The same, against another UAT Testing round | `compare_round` |

The test plan and site map handlers are in `services/core/app/uat_discovery.py`, with plan models in `services/core/app/uat_plan.py`. Their data is stored as files in the round's `discovery/` folder. Starting a site map requires a runnable environment and the `live` run lock.

| Endpoint | Request | Response | Handler |
|---|---|---|---|
| `GET /rounds/{round_id}/plan` | — | {plan: Plan or null} | `read_plan` |
| `POST /rounds/{round_id}/plan` | {source_id} | 201 {plan} | `create_plan` |
| `DELETE /rounds/{round_id}/plan` | — | {plan: null} | `delete_plan` |
| `POST /rounds/{round_id}/plan/items` | PlanItemIn + section | 201 {plan} | `add_item` |
| `PUT /rounds/{round_id}/plan/items/{item_id}` | PlanItemIn | {plan} | `edit_item` |
| `POST /rounds/{round_id}/plan/status` | {ids, status: open, accepted or rejected} | {plan} | `set_status` |
| `PUT /rounds/{round_id}/plan/roles` | {roles: {document role: login role}} | {plan} | `confirm_roles` |
| `GET /rounds/{round_id}/prepared` | — | {plan: {items, open} or null, map: status or null, access: true when a rule is saved} | `read_prepared` |
| `GET /rounds/{round_id}/site-map` | — | {site_map: SiteMap or null} | `read_map` |
| `POST /rounds/{round_id}/site-map` | {roles, resume} | 202 {site_map} | `start_map` |
| `POST /rounds/{round_id}/site-map/pause` | — | {pausing} | `pause_map` |
| `DELETE /rounds/{round_id}/site-map` | — | {site_map: null} | `delete_map` |
| `GET /rounds/{round_id}/site-map/screen` | query `role`, `key` | Full screen record | `read_screen` |

Automatic checks, access rules and coverage are in `services/core/app/uat_build_api.py`. Drafts are written by `uat_generate.py`, and coverage is worked out by `uat_coverage.py`.

| Endpoint | Request | Response |
|---|---|---|
| `POST /rounds/{round_id}/build` | {kinds: [screens, flows, logic, access], depth: essential or full, preview} | {total, kept, removed, did_not_fit, saves_data, questions, kinds, types, modules, sample, skipped}. 409 without a site map, for flows alone without a test plan, or while mapping |
| `GET /rounds/{round_id}/access` | — | {roles, rows}: each screen and action with what each role saw, what the document says, the rule and the latest result |
| `PUT /rounds/{round_id}/access` | {rules: {key: {role: allowed, denied or empty}}} | The same as `GET` |
| `GET /rounds/{round_id}/site-coverage` | — | {site, plan, types} |
| `GET /rounds/{round_id}/site-map/changes` | — | New, changed and removed screens since the previous map |

| Structure | Fields |
|---|---|
| `PlanItemIn` | `module`, `title`, `detail`, `who`, `where`, `expected`, `kind`, `needs`, `affects`, `how_to_test`, `answer`, `screen` (null matches automatically, empty means no screen) |
| `Plan` | `source_id`, `source_name`, `summary`, `items[]` (`PlanItemIn` plus `id`, `section`, `source_ref`, `source_place`, `source_line`, `status`, `edited`, `matches`), `document_roles`, `role_map`, `roles_confirmed`, `counts`, `has_site_map` |
| `SiteMap` | `status`, `detail`, `environment`, `base_url`, `pausing`, `roles[]` (`role`, `status`, `login`, `screens`, `menus`, `problems`, `waiting`, `blocked_writes`) |
| `RoleList` | `roles[]`: `name`, `kind` (`credential`, `demo`, `session`, `none`), `account` |
| `RoundIn` | `title`, `environment_id`, `settings` (`RoundSettings`) |
| `RoundSettings` | `scope`, `basis`, `summary`, `viewport_width`, `viewport_height`, `latitude`, `longitude`, `coverage[]`, `questions`, `improvements`, `observations`, `remaining`, `notes` |
| `CheckIn` | `title`, `module`, `role`, `type`, `expected`, `steps`, `review`, `depends_on`, `workflow_module`, `workflow_step`, `linked_creates`, `write_exceptions[]` (`method`, `path`, `role`, `reason`), `group`, `access` |
| `ReviewIn` | `result`, `severity`, `actual`, `suggestion` |
| `FromSourceIn` | `kind` (`flow`, `test_case`), `source_id`, `module`, `role` |
| `Round` | `id`, `title`, `environment_id`, `environment`, `status`, `created_at`, `updated_at`, `published_round_id`, `counts`, `progress`, `last_run` |
| `Check` | `id`, `ref`, `position`, `definition`, `approval_status`, `fingerprint`, `approval_problem`, `run_status`, `review`, `run` |

## 4. API review findings

### 4.1 Duplicate or overlapping endpoints

No two routes share the same method and path. The following overlap in purpose:

| Endpoints | Overlap |
|---|---|
| `GET /projects/summary` and `GET /dashboard` | Both summarise every project. |
| `GET /projects/{project_id}/summary` and `GET /dashboard/projects/{project_id}` | Both summarise one project. |
| `GET /projects/{project_id}/qa/status` and `GET /projects/{project_id}/summary` | The summary includes the same QA status under `qa`. |
| `POST .../scenario-plans`, `POST .../scenario-plans/parse-text`, `POST .../scenario-plans/draft` | Three ways to create a draft flow. |
| `PUT .../scenario-plans/{plan_id}` and `PUT .../scenario-plans/{plan_id}/text` | Two ways to replace a draft flow. |
| `POST .../requirements/generate-test-cases` and `POST .../qa/run` | Both generate test cases for approved requirements. |
| `POST .../ai/invoke` and `POST .../agents/requirement/run` | Both propose requirements from text. |

### 4.2 Endpoints not called by the web UI

| Endpoint | Handler |
|---|---|
| `GET /projects/summary` | `all_projects_summary` |
| `GET /projects/{project_id}` | `project_details` |
| `POST /projects/{project_id}/environments` | `add_environment` |
| `GET /projects/{project_id}/approvals` | `approval_queue` |
| `GET /projects/{project_id}/qa/status` | `project_qa_status` |
| `POST /projects/{project_id}/scenario-plans` | `create_scenario_plan` |
| `PUT /projects/{project_id}/scenario-plans/{plan_id}` | `update_scenario_plan` |
| `GET /projects/{project_id}/scenario-plans/runs/{run_id}` | `get_scenario_run` |

Agent run URLs and report download URLs are assembled dynamically in `AgentsPanel.tsx` and `ReportsPanel.tsx`, so those endpoints are in use.

### 4.3 Incomplete or inconsistent endpoints

| Endpoint | Observation |
|---|---|
| `GET /projects/{project_id}/evidence/{evidence_id}/file` | Serves only `log` and `screenshot`. `manual_note` evidence created by manual runs returns 404. |
| `POST /projects/{project_id}/reset` | Returns HTTP 500 when an `agent_runs` row references one of the project's documents. Leaves agent data, finding decisions and several folders. |
| `PATCH /projects/{project_id}/test-cases/{test_case_id}` | Edited `steps` and `expected_result` are not copied into `details.steps`. The response omits the latest execution. |
| `POST /projects/{project_id}/test-cases/enrich` | Rewrites steps of approved cases without returning them to pending. |
| `PATCH /projects/{project_id}/agent-findings/{finding_id}` | Approving a `live_qa` finding replaces the case's live plan without resetting the case's approval. |
| `POST /projects/{project_id}/ai/invoke` | Test case de-duplication searches across all projects, and created cases have no requirement link. |
| `POST /projects/{project_id}/live-run` | The docstring says read-only, but write steps are allowed on sandbox environments. |
| `POST /projects/{project_id}/scenario-plans/generate-from-project` | Repeated calls create duplicate drafts. |
| `PUT /projects/{project_id}/scenario-plans/{plan_id}/link` | Accepts a test case that is not approved. |
| `POST /projects/{project_id}/scenario-plans/{plan_id}/run` and `run-suite` | Create the run folder before taking the run lock, leaving an empty folder when another run is active. |
| `POST /projects/{project_id}/environments/{environment_id}/session/stop` | Ignores `environment_id`. |

There are no endpoints to delete or unarchive a project, delete an environment, delete a saved login, delete a document, delete a UAT round, or edit or approve a business rule.

### 4.4 Validation and error-handling gaps

| Area | Observation |
|---|---|
| `sqlite_db_path` on environments | Accepted as free text. The smoke run opens that path read-only and lists its tables. |
| `PUT /projects/{project_id}/explore/config` | `environment_id` is not checked against the project. |
| `PUT /projects/{project_id}/test-profile`, `PUT .../explore/config` | Changes are not recorded in the audit log. |
| `POST /projects/{project_id}/requirements/bulk`, `POST .../test-cases/bulk` | Unknown ids are silently ignored. |
| `TestDesignAgentRunIn.rule_ids` | Reused for test case ids by two agents and ignored by others. No length limit. |
| `create_scenario_plan`, `update_scenario_plan`, `api_save_test_profile` | Take an untyped `dict`, so the OpenAPI schema does not describe the body. Validation happens inside the handler. |
| `POST /projects/{project_id}/sources` | If `compare_to_source_id` is invalid, the uploaded file has already been written to disk. |
| `POST /projects/{project_id}/sources`, `POST .../uat` | Declared `async` but perform blocking parsing, which stalls the event loop. |
| `GET` endpoints with side effects | `.../requirements`, `.../business-rules`, `.../sources/{source_id}/analysis`, `.../export.xlsx` and report downloads write to the database. |
| Untyped responses | Most endpoints declare no `response_model`, so their output is not part of the OpenAPI schema. |
| Unbounded lists | Requirements, test cases, executions, sources and projects return every row. `list_executions` runs one evidence query per execution. |
| `GET /health` | Exposes the absolute runtime folder path. Several responses also expose absolute file paths. |

### 4.5 Endpoints without a direct API test

A search of `services/core/tests` found no direct call to the following endpoints. Some of the underlying logic is tested through service functions.

- `POST /projects/{project_id}/environments`
- The four `/environments/{environment_id}/session` endpoints
- `POST /projects/{project_id}/sources/{source_id}/analysis/rebuild`
- `POST /projects/{project_id}/test-cases/enrich`
- `POST /projects/{project_id}/scenario-plans/generate-from-project`
- `PUT /projects/{project_id}/scenario-plans/{plan_id}/link`
- UAT Testing: `PUT /rounds/{round_id}`, `checks/from-source`, `checks/unapprove`, `POST checks/review`, `PUT` and `DELETE checks/{check_id}`
- `POST /projects/{project_id}/agents/{test-design, automation, defect, review}/run` (the agents themselves are tested directly and through the pipeline endpoint)

### 4.6 Endpoints described elsewhere but absent from the code

Earlier handover notes described project hand-over endpoints. `services/core/app/handover.py` and `apps/web/src/components/handover/HandoverPage.tsx` exist, but no hand-over route is registered and the page is not imported.

## 5. Named response structures

These structures are built as dictionaries in code and have no Pydantic model. The names are used only in this documentation.

| Name | Fields |
|---|---|
| BackupInfo | `name`, `size`, `readable`, `created_at`, `pios_version`, `database_revision`, `rows`, `file_count`, `project_files` |
| RunBucket | `total`, `passed`, `failed`, `blocked`, `skipped`, `not_verified`, `not_run` |
| ProjectSummary | `project_id`, `project_name`, `status`, `stage`, `source_file`, `analysis_status`, `requirements{total, pending, approved, rejected}`, `scenarios{approved, pending, total}`, `execution` (RunBucket), `open_questions`, `open_gaps`, `needs_person`, optional `qa` (QaStatus) |
| ProjectDashboard | ProjectSummary without `qa`, plus `coverage{approved_requirements, with_test_cases, executed, all_passed}`, `open_risks`, `by_priority`, `by_type`, `last_run_at`, `flows` (FlowStatus) |
| FlowStatus | `approved`, `passed`, `failed`, `not_verified`, `not_run`, `last_run_at`, `attention[{plan_id, title, result, run_id, finished_at}]` |
| Dashboard totals | `projects`, `active_projects`, `requirements_approved`, `requirements_total`, `cases_approved`, `cases_total`, `open_questions`, `open_gaps`, `open_risks`, `needs_person`, `execution`, `coverage` |
| Trend entry | `date`, `passed`, `failed`, `blocked`, `skipped`, `not_verified` (30 days) |
| Dashboard detail | `sections[{section, requirements_approved, requirements_pending, cases}]`, `failures[{id, display_id, title, status, section, page_ref, executed_at, notes}]`, `findings[{kind, title, description, source_refs}]` |
| QaStatus | `approved_without_cases`, `scenario_total`, `scenario_approved`, `source_file`, `analysis_status`, `questions`, `review`, `review_count`, `clear_pending`, `labels_pending`, `approved_labels`, `approved_label_count`, `pending_scenarios`, `ready_to_run`, `can_run`, `gaps`, `gap_count`, `smoke` |
| ValidationReport | `checks`, `project_id`, `project_name`, `source`, `analysis`, `requirements`, `scenarios`, `traceability`, `issues`, `ready_for_export` |
| SourceDiff | `source_id`, `previous_source_id`, `previous_file_name`, `compared_at`, `counts{unchanged, changed, added, removed, carried}`, `items[{id, kind, status, similarity, old, new, affected_cases, affected_approved, action, resolved_at, cases_rejected, cases_created}]`, `open` |
| QualitySample | `id`, `created_at`, `pool`, `pool_size`, `case_ids`, `verdicts`, `reviewed`, `good`, `needs_fix`, `pass_rate`, `advice` |
| Quality response | `summary{cases, good, fair, poor, average_score}`, `issues`, `cases`, `coverage{approved_requirements, complete, with_gaps, types, gaps}`, `sample` |
| PlanSummary | `id`, `title`, `source`, `status`, `created_at`, `updated_at`, `login_role`, `demo_account`, `mode`, `steps`, `expectations`, `pending_review`, `open_items`, `writes_data`, `fingerprint`, `approved_fingerprint`, `test_case_id` |
| PlanDetail | PlanSummary plus `plan` (ScenarioPlan), `text`, `text_note`, `grounding`, `repaired_from` |
| FlowRunReport | `run_id`, `plan_id`, `plan_title`, `test_case_id`, `execution_id`, `repairs`, `login_role`, `demo_account`, `saved_sign_in`, `plan_fingerprint`, `environment`, `result`, `ended`, `detail`, `shared_record_name`, `finished_at`, `screenshots[{label, file, failed_screen}]`, `steps`, optional `usability`, `safety`, `log`, `since_last_run` |
| SuiteRunReport | `run_id`, `kind` (`suite`), `environment`, `base_url`, `shared_record_name`, `result`, `ended`, `detail`, `plans_requested`, `plans_completed`, `trigger`, `finished_at`, `runs` (one entry per flow with an `index`) |
| RecordingState | `id`, `status`, `environment`, `started_at`, `allow_test_writes`, `login_role`; later `message`, `notes`, `finished_at`, `plan_id` or `text` |
| FlowSchedule | `enabled`, `environment_id`, `plan_ids`, `every_hours`, `review_usability`, `next_run_at`; after a run `last_run_at`, `last_run_id`, `last_result`, `last_error` |
| AgentRunResult | `run_id`, `agent_name`, `unit_ref`, `outcome`, `items_proposed`, `items_inserted`, `items_rejected`, `errors`, `provider`, `model_version`, `prompt_version`, `tokens_in`, `tokens_out`, `raw_ref` |
| AgentBatch | `agent_name`, `provider`, `runs_count`, `items_inserted`, `items_rejected`, `message`, `runs` |
| UatRoundSummary | `id`, `round_key`, `screenshots`, `imported_at`, `title`, `tested_on`, `environment`, `total`, `results`, `bugs`, `coverage`, `findings`, `modules`, `roles` |
| FindingItem | `key`, `source`, `title`, `detail`, `severity`, `suggested`, `status`, `evidence`, `still_seen`, `decision{decision, reason, severity, decided_at, actor}` |
| ReportCard | `kind`, `title`, `audience`, `detail`, `available`, `reason`, `count`, `formats` |

## 6. Request and response models

Generated from the Pydantic class definitions. Custom validators are not shown; see the source file for them. `ApprovalUpdate` in `schemas.py` is imported by `main.py` but never used.

#### EnvironmentOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` |  |
| `name` | `str` | `required` |  |
| `base_url` | `str \| None` | `required` |  |
| `is_read_only` | `bool` | `required` |  |
| `is_allowlisted` | `bool` | `required` |  |
| `allows_test_writes` | `bool` | `False` |  |
| `sqlite_db_path` | `str \| None` | `None` |  |

#### ProjectCreate

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `name` | `str` | `required` | min_length=1, max_length=200 |
| `description` | `str` | `''` | max_length=5000 |
| `repo_path` | `str \| None` | `None` |  |
| `profile` | `dict[str, Any]` | `dict()` |  |

#### ProjectReconnect

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `repo_path` | `str \| None` | `None` |  |
| `local_storage_path` | `str \| None` | `None` |  |

#### ProjectOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` |  |
| `name` | `str` | `required` |  |
| `description` | `str` | `required` |  |
| `profile` | `dict[str, Any]` | `required` |  |
| `repo_path` | `str \| None` | `required` |  |
| `local_storage_path` | `str` | `required` |  |
| `git_branch` | `str \| None` | `required` |  |
| `git_commit` | `str \| None` | `required` |  |
| `status` | `str` | `required` |  |
| `created_at` | `datetime` | `required` |  |
| `environments` | `list[EnvironmentOut]` | `[]` |  |

#### EnvironmentUpdate

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `base_url` | `str \| None` | `None` |  |
| `is_read_only` | `bool \| None` | `None` |  |
| `is_allowlisted` | `bool \| None` | `None` |  |
| `allows_test_writes` | `bool \| None` | `None` |  |
| `sqlite_db_path` | `str \| None` | `None` |  |

#### ProjectUpdate

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `name` | `str \| None` | `None` | min_length=1, max_length=200 |
| `description` | `str \| None` | `None` | max_length=5000 |
| `repo_path` | `str \| None` | `None` |  |
| `profile` | `dict[str, Any] \| None` | `None` |  |

#### SourceOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` |  |
| `project_id` | `str` | `required` |  |
| `file_name` | `str` | `required` |  |
| `file_hash` | `str` | `required` |  |
| `page_count` | `int \| None` | `required` |  |
| `imported_at` | `datetime` | `required` |  |
| `candidate_count` | `int` | `0` |  |
| `version` | `int` | `1` |  |

#### AnalysisItem

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `title` | `str` | `required` | min_length=1, max_length=200 |
| `description` | `str` | `required` | min_length=1, max_length=4000 |
| `source_refs` | `list[str]` | `list()` | max_length=12 |
| `basis` | `Literal['explicit', 'inferred']` | `'inferred'` |  |
| `severity` | `Literal['critical', 'high', 'medium', 'low'] \| None` | `None` |  |
| `evidence` | `str \| None` | `None` | max_length=4000 |
| `reason` | `str \| None` | `None` | max_length=2000 |
| `impact` | `str \| None` | `None` | max_length=2000 |
| `status` | `Literal['open', 'resolved', 'accepted', 'mitigated', 'out_of_scope']` | `'open'` |  |
| `resolution_note` | `str \| None` | `None` | max_length=2000 |
| `resolved_at` | `datetime \| None` | `None` |  |
| `promoted_requirement_id` | `str \| None` | `None` |  |

#### PromoteFindingIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `section` | `Literal['flows', 'business_rules', 'dependencies', 'risks', 'questions', 'gaps', 'assumptions']` | `required` |  |
| `index` | `int` | `required` | ge=0 |
| `rule_text` | `str \| None` | `None` | max_length=4000 |
| `resolution_note` | `str \| None` | `None` | max_length=2000 |

#### SourceAnalysis

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `source_id` | `str` | `required` | min_length=1, max_length=36 |
| `source_hash` | `str` | `required` | pattern='^[a-f0-9]{64}$' |
| `source_file_name` | `str` | `required` | min_length=1, max_length=255 |
| `analyzed_at` | `datetime` | `required` |  |
| `status` | `Literal['draft', 'reviewed']` | `'draft'` |  |
| `summary` | `str` | `required` | min_length=1, max_length=10000 |
| `flows` | `list[AnalysisItem]` | `list()` | max_length=50 |
| `business_rules` | `list[AnalysisItem]` | `list()` | max_length=100 |
| `dependencies` | `list[AnalysisItem]` | `list()` | max_length=100 |
| `risks` | `list[AnalysisItem]` | `list()` | max_length=100 |
| `questions` | `list[AnalysisItem]` | `list()` | max_length=100 |
| `assumptions` | `list[AnalysisItem]` | `list()` | max_length=100 |
| `gaps` | `list[AnalysisItem]` | `list()` | max_length=100 |
| `analysis_note` | `str` | `''` | max_length=3000 |
| `generator_version` | `int \| None` | `None` |  |

#### RequirementOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` |  |
| `project_id` | `str` | `required` |  |
| `source_id` | `str \| None` | `required` |  |
| `page_ref` | `str \| None` | `required` |  |
| `rule_text` | `str` | `required` |  |
| `actors` | `list[str]` | `required` |  |
| `category` | `str` | `required` |  |
| `provenance` | `str` | `required` |  |
| `confidence` | `float \| None` | `required` |  |
| `approval_status` | `str` | `required` |  |
| `created_at` | `datetime` | `required` |  |
| `priority` | `str` | `'P3'` |  |
| `section` | `str` | `'Unsorted'` |  |
| `applicable_types` | `list[str]` | `list()` |  |
| `review_kind` | `str \| None` | `None` |  |
| `review_reason` | `str \| None` | `None` |  |

#### RequirementApproval

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `approval_status` | `Literal['approved', 'rejected', 'pending'] \| None` | `None` |  |
| `rule_text` | `str \| None` | `None` | min_length=1, max_length=5000 |
| `actors` | `list[str] \| None` | `None` |  |
| `category` | `str \| None` | `None` | min_length=1, max_length=64 |
| `page_ref` | `str \| None` | `None` | max_length=300 |

#### AnalysisStatusUpdate

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `status` | `Literal['draft', 'reviewed']` | `required` |  |

#### TestCaseOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` |  |
| `project_id` | `str` | `required` |  |
| `requirement_id` | `str \| None` | `required` |  |
| `title` | `str` | `required` |  |
| `scenario_type` | `str` | `required` |  |
| `steps` | `list[str]` | `required` |  |
| `expected_result` | `str` | `required` |  |
| `eligibility` | `Literal['AUTO', 'MANUAL']` | `required` |  |
| `script_path` | `str \| None` | `required` |  |
| `status` | `str` | `required` |  |
| `approval_status` | `Literal['pending', 'approved', 'rejected']` | `required` |  |
| `created_at` | `datetime` | `required` |  |
| `details` | `dict[str, Any]` | `dict()` |  |
| `display_id` | `str \| None` | `None` |  |
| `priority` | `str` | `'P3'` |  |
| `section` | `str` | `'Unsorted'` |  |
| `step_count` | `int \| None` | `None` |  |
| `rule_id` | `str \| None` | `None` |  |
| `last_execution_status` | `str \| None` | `None` |  |
| `last_executed_at` | `datetime \| None` | `None` |  |

#### BulkDecisionIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `ids` | `list[str]` | `required` | min_length=1, max_length=500 |
| `approval_status` | `Literal['approved', 'rejected', 'pending']` | `required` |  |

#### ManualRunRequest

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `environment_id` | `str` | `required` |  |
| `status` | `Literal['PASS', 'FAIL', 'BLOCKED', 'SKIPPED']` | `required` |  |
| `notes` | `str` | `''` | max_length=5000 |

#### TestCaseApproval

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `approval_status` | `Literal['pending', 'approved', 'rejected'] \| None` | `None` |  |
| `title` | `str \| None` | `None` | min_length=1, max_length=500 |
| `scenario_type` | `str \| None` | `None` | min_length=1, max_length=32 |
| `steps` | `list[str] \| None` | `None` |  |
| `expected_result` | `str \| None` | `None` | min_length=1, max_length=4000 |
| `live_plan` | `dict[str, Any] \| None` | `None` |  |

#### LiveRunRequest

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `environment_id` | `str` | `required` |  |
| `test_case_ids` | `list[str]` | `required` | min_length=1, max_length=50 |

#### ExploreRunIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `environment_id` | `str` | `required` |  |
| `demo_account` | `str \| None` | `None` | max_length=60 |
| `login_role` | `str \| None` | `None` | max_length=40 |
| `start_path` | `str` | `'/'` | max_length=300 |
| `seed_paths` | `list[str]` | `list()` | max_length=20 |
| `max_screens` | `int` | `25` | ge=1, le=60 |
| `max_minutes` | `int` | `5` | ge=1, le=8 |
| `resume` | `bool` | `True` |  |

#### ExploreConfigIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `environment_id` | `str \| None` | `None` |  |
| `demo_account` | `str \| None` | `None` | max_length=60 |
| `login_role` | `str \| None` | `None` | max_length=40 |
| `start_path` | `str` | `'/'` | max_length=300 |
| `seed_paths` | `list[str]` | `list()` | max_length=20 |
| `max_screens` | `int` | `25` | ge=1, le=60 |
| `max_minutes` | `int` | `5` | ge=1, le=8 |

#### GenerateTestsOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `created` | `int` | `required` |  |
| `duplicates_skipped` | `int` | `required` |  |
| `test_cases` | `list[TestCaseOut]` | `required` |  |

#### CredentialInput

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `credential_name` | `str` | `required` | min_length=1, max_length=120 |
| `username` | `str` | `required` | min_length=1, max_length=200 |
| `secret` | `SecretStr` | `required` |  |

#### CredentialStatusOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `available` | `bool` | `required` |  |
| `credential_names` | `list[str]` | `required` |  |
| `backend` | `str` | `required` |  |
| `message` | `str \| None` | `None` |  |

#### AIInvokeIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `operation` | `Literal['rule_extraction', 'test_design']` | `required` |  |
| `provider` | `Literal['manual', 'ollama', 'cli_bridge']` | `'manual'` |  |
| `project_id` | `str` | `required` |  |
| `input_text` | `str` | `required` | min_length=1, max_length=100000 |
| `source_id` | `str \| None` | `None` |  |

#### AIInvokeOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `provider` | `str` | `required` |  |
| `template_version` | `str` | `required` |  |
| `result` | `dict` | `required` |  |
| `approval_status` | `Literal['pending']` | `'pending'` |  |
| `message` | `str \| None` | `None` |  |
| `model` | `str \| None` | `None` |  |
| `usage` | `dict \| None` | `None` |  |
| `raw_ref` | `str \| None` | `None` |  |

#### TestRunRequest

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `environment_id` | `str` | `required` |  |

#### EnvironmentCreate

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `name` | `str` | `required` | min_length=1, max_length=64 |
| `base_url` | `str \| None` | `None` |  |
| `is_allowlisted` | `bool` | `False` |  |
| `sqlite_db_path` | `str \| None` | `None` |  |

#### ReconnectOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `project` | `ProjectOut` | `required` |  |
| `files_recovered` | `int` | `required` |  |

#### HealthOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `status` | `Literal['ok']` | `required` |  |
| `database` | `Literal['ok']` | `required` |  |
| `runtime_root` | `str` | `required` |  |
| `version` | `str` | `required` |  |

#### EvidenceOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` |  |
| `kind` | `str` | `required` |  |
| `file_path` | `str \| None` | `required` |  |
| `content_sha256` | `str` | `required` |  |
| `created_at` | `datetime` | `required` |  |

#### ExecutionOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` |  |
| `project_id` | `str` | `required` |  |
| `test_case_id` | `str` | `required` |  |
| `environment_id` | `str` | `required` |  |
| `status` | `str` | `required` |  |
| `logs` | `str` | `required` |  |
| `screenshot_path` | `str \| None` | `required` |  |
| `db_check_result` | `str` | `required` |  |
| `executed_at` | `datetime` | `required` |  |
| `evidence` | `list[EvidenceOut]` | `required` |  |

#### ImpactResolveIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `action` | `Literal['use_new', 'keep_old', 'retire', 'keep']` | `required` |  |

#### ProjectResetIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `confirm_name` | `str` | `required` | min_length=1, max_length=200 |

#### BackupRestoreIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `confirm` | `str` | `required` | min_length=1, max_length=20 |

#### QualitySampleIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `size` | `int \| None` | `None` | ge=1, le=25 |

#### QualityVerdictIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `verdict` | `Literal['good', 'needs_fix', 'clear']` | `required` |  |
| `note` | `str \| None` | `None` | max_length=500 |

#### AuditEventOut

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` |  |
| `project_id` | `str \| None` | `required` |  |
| `actor` | `str` | `required` |  |
| `action` | `str` | `required` |  |
| `entity_type` | `str` | `required` |  |
| `entity_id` | `str \| None` | `required` |  |
| `details` | `dict` | `required` |  |
| `created_at` | `datetime` | `required` |  |

#### RequirementAgentRunIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `source_id` | `str` | `required` |  |
| `provider` | `Literal['local', 'ollama']` | `'local'` |  |

#### TestDesignAgentRunIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `provider` | `Literal['local', 'ollama']` | `'local'` |  |
| `rule_ids` | `list[str] \| None` | `None` |  |

#### AgentFindingDecisionIn

Defined in `services/core/app/schemas.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `approval_status` | `Literal['approved', 'rejected']` | `required` |  |

#### ScenarioDraftIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `description` | `str` | `required` | min_length=10, max_length=4000 |
| `title` | `str \| None` | `None` | max_length=120 |
| `login_role` | `str \| None` | `None` | max_length=40 |
| `outcome` | `str \| None` | `None` | max_length=1000 |

#### ScenarioFromCaseIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `login_role` | `str \| None` | `None` | max_length=40 |

#### ScenarioLinkIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `test_case_id` | `str \| None` | `None` | max_length=64 |

#### ScenarioRepairIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `missing` | `str` | `required` | min_length=1, max_length=200 |
| `replacement` | `str` | `required` | min_length=1, max_length=200 |
| `kind` | `str` | `required` | pattern='^(button/field)$' |

#### FlowScheduleIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `enabled` | `bool` | `False` |  |
| `environment_id` | `str \| None` | `None` | max_length=64 |
| `plan_ids` | `list[str]` | `list()` | max_length=20 |
| `every_hours` | `int` | `24` | ge=1, le=168 |
| `review_usability` | `bool` | `True` |  |

#### ScenarioTextIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `text` | `str` | `required` | min_length=5, max_length=8000 |

#### ScenarioParseTextIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `text` | `str` | `required` | min_length=5, max_length=8000 |
| `title` | `str \| None` | `None` | max_length=120 |
| `login_role` | `str \| None` | `None` | max_length=40 |

#### ScenarioApproveIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `fingerprint` | `str` | `required` | min_length=64, max_length=64 |
| `confirm_data_changes` | `bool` | `False` |  |

#### ScenarioRunIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `environment_id` | `str` | `required` | min_length=1, max_length=64 |
| `shared_record_name` | `str \| None` | `None` | max_length=60 |
| `review_usability` | `bool` | `True` |  |

#### ScenarioSuiteRunIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `environment_id` | `str` | `required` | min_length=1, max_length=64 |
| `plan_ids` | `list[str]` | `required` | min_length=1, max_length=20 |
| `shared_record_name` | `str \| None` | `None` | max_length=60 |
| `review_usability` | `bool` | `True` |  |

#### FlowRecordIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `environment_id` | `str` | `required` | min_length=1, max_length=64 |
| `login_role` | `str \| None` | `None` | max_length=40 |
| `title` | `str \| None` | `None` | max_length=120 |
| `allow_test_writes` | `bool` | `False` |  |
| `max_minutes` | `int` | `15` | ge=1, le=30 |

#### HideRunsIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `run_ids` | `list[str]` | `required` | min_length=1, max_length=200 |
| `hidden` | `bool` | `True` |  |

#### HidePlanIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `hidden` | `bool` | `True` |  |

#### RequestRuleIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `request` | `str` | `required` | min_length=1, max_length=220 |
| `decision` | `str` | `required` | pattern='^(read/ignore/clear)$' |

#### FindingDecisionIn

Defined in `services/core/app/main.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `key` | `str` | `required` | min_length=3, max_length=600 |
| `decision` | `Literal['defect', 'improvement', 'question', 'not_issue', 'open']` | `required` |  |
| `reason` | `str` | `''` | max_length=2000 |
| `severity` | `Literal['critical', 'high', 'medium', 'low'] \| None` | `None` |  |

#### PlanStep

Defined in `services/core/app/scenario_plan.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `purpose` | `str` | `required` | min_length=1, max_length=300 |
| `modules` | `list[str]` | `list()` | max_length=10 |

#### Expectation

Defined in `services/core/app/scenario_plan.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `str` | `required` | min_length=1, max_length=40 |
| `step` | `str` | `required` | min_length=1, max_length=120 |
| `kind` | `Literal['screen_text', 'screen_hidden']` | `required` |  |
| `text` | `str` | `required` | min_length=1, max_length=200 |
| `statement` | `str` | `required` | min_length=1, max_length=300 |
| `source` | `Literal['user', 'agent_suggested']` | `required` |  |
| `source_ref` | `str` | `required` | min_length=1, max_length=300 |
| `status` | `Literal['pending_review', 'approved']` | `'pending_review'` |  |

#### ScenarioPlan

Defined in `services/core/app/scenario_plan.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `title` | `str` | `required` | min_length=1, max_length=120 |
| `business_flow` | `str` | `required` | min_length=1, max_length=2000 |
| `mode` | `Literal['read_only', 'full']` | `'read_only'` |  |
| `record_prefix` | `str` | `'QA-TEST'` | min_length=2, max_length=24 |
| `login_role` | `str \| None` | `None` | max_length=40 |
| `demo_account` | `str \| None` | `None` | max_length=60 |
| `inputs` | `dict[str, str \| int \| float \| bool]` | `dict()` | max_length=30 |
| `test_data` | `list[str]` | `list()` | max_length=30 |
| `steps` | `list[PlanStep]` | `required` | min_length=1, max_length=MAX_STEPS |
| `expectations` | `list[Expectation]` | `list()` | max_length=80 |
| `clarifications` | `list[str]` | `list()` | max_length=30 |
| `data_changes` | `list[str]` | `list()` | max_length=20 |
| `status` | `Literal['draft', 'approved']` | `'draft'` |  |
| `approved_fingerprint` | `str \| None` | `None` |  |

#### DataCheck

Defined in `services/core/app/live_runner.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `field` | `str` | `required` | min_length=1, max_length=120 |
| `op` | `Literal['equals', 'not_equals', 'empty', 'not_empty', 'contains', 'increased_by', 'unchanged', 'matches_rule']` | `required` |  |
| `value` | `str \| int \| float \| bool \| None` | `None` |  |
| `base` | `str \| None` | `None` | max_length=40 |

#### LiveAction

Defined in `services/core/app/live_runner.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `type` | `Literal['click', 'fill', 'select', 'upload', 'expect_disabled', 'expect_enabled', 'press', 'wait', 'api_check', 'capture_text', 'compare', 'rows_check', 'count_rows', 'pick', 'confirm', 'row_click', 'expect_message', 'expect_visible', 'expect_hidden', 'remember_page', 'reload', 'download', 'screenshot', 'menu_items']` | `required` |  |
| `target` | `str \| None` | `None` | max_length=120 |
| `label` | `str \| None` | `None` | max_length=120 |
| `value` | `str \| None` | `None` | max_length=300 |
| `key` | `str \| None` | `None` | max_length=40 |
| `ms` | `int \| None` | `None` | ge=50, le=10000 |
| `allow_invalid` | `bool` | `False` |  |
| `path` | `str \| None` | `None` | max_length=300 |
| `save` | `dict[str, str]` | `dict()` | max_length=10 |
| `checks` | `list[DataCheck]` | `list()` | max_length=20 |
| `pattern` | `str \| None` | `None` | max_length=120 |
| `save_as` | `str \| None` | `None` | max_length=40 |
| `match` | `Literal['contains', 'equals'] \| None` | `None` |  |
| `exact` | `bool` | `False` |  |
| `nth` | `int \| None` | `None` | ge=1, le=50 |
| `optional` | `bool` | `False` |  |

#### LiveStep

Defined in `services/core/app/live_runner.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `name` | `str` | `required` | min_length=1, max_length=120 |
| `path` | `str` | `required` | min_length=1, max_length=300 |
| `test_type` | `str` | `'Functional'` | min_length=1, max_length=60 |
| `writes_data` | `bool` | `False` |  |
| `allow_write_errors` | `bool` | `False` |  |
| `actions` | `list[LiveAction]` | `list()` | max_length=25 |
| `expect_text` | `list[str]` | `list()` | max_length=20 |
| `forbid_text` | `list[str]` | `list()` | max_length=20 |
| `stay` | `bool` | `False` |  |
| `as_role` | `str \| None` | `None` | max_length=60 |

#### LivePlan

Defined in `services/core/app/live_runner.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `login_role` | `str \| None` | `None` | max_length=40 |
| `demo_account` | `str \| None` | `None` | max_length=60 |
| `mode` | `Literal['read_only', 'full']` | `'read_only'` |  |
| `record_prefix` | `str` | `'QA-TEST'` | min_length=2, max_length=24, must start with QA-TEST |
| `api_origin` | `str \| None` | `None` | max_length=120 |
| `error_texts` | `list[str]` | `list()` | max_length=20 |
| `demo_sign_in_button` | `str \| None` | `None` | max_length=80 |
| `inputs` | `dict[str, str \| int \| float \| bool]` | `dict()` | max_length=30 |
| `steps` | `list[LiveStep]` | `required` | min_length=1, max_length=MAX_STEPS |

#### CalcRule

Defined in `services/core/app/project_profile.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `name` | `str` | `required` | min_length=1, max_length=40 |
| `formula` | `str` | `required` | min_length=1, max_length=MAX_FORMULA |
| `description` | `str` | `''` | max_length=300 |
| `source` | `str` | `''` | max_length=300 |
| `tolerance` | `float` | `0` | ge=0, le=1000000 |

#### TestProfile

Defined in `services/core/app/project_profile.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `api_origin` | `str \| None` | `None` | max_length=120 |
| `sandbox_origins` | `list[str]` | `list()` | max_length=10 |
| `error_texts` | `list[str]` | `list()` | max_length=20 |
| `read_requests` | `list[str]` | `list()` | max_length=30 |
| `ignored_requests` | `list[str]` | `list()` | max_length=30 |
| `demo_sign_in_button` | `str \| None` | `None` | max_length=80 |
| `modules` | `list[str]` | `list()` | max_length=100 |
| `rules` | `list[CalcRule]` | `list()` | max_length=100 |

#### ExploreConfig

Defined in `services/core/app/explorer.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `login_role` | `str \| None` | `None` | max_length=40 |
| `demo_account` | `str \| None` | `None` | max_length=60 |
| `demo_sign_in_button` | `str \| None` | `None` | max_length=80 |
| `start_path` | `str` | `'/'` | max_length=300 |
| `seed_paths` | `list[str]` | `list()` | max_length=20 |
| `max_screens` | `int` | `25` | ge=1, le=60 |
| `max_minutes` | `int` | `5` | ge=1, le=MAX_MINUTES |
| `checks` | `list[str]` | `lambda: list(ALL_CHECKS)()` | max_length=len(ALL_CHECKS) |

#### UatCase

Defined in `services/core/app/uat_results.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `id` | `Annotated[str, StringConstraints(pattern='^[A-Za-z0-9_.-]{1,60}$')]` | `required` |  |
| `ref` | `_text(40)` | `''` |  |
| `module` | `Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]` | `required` |  |
| `title` | `Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]` | `required` |  |
| `result` | `Literal['pass', 'fail', 'improve', 'info', 'blocked']` | `required` |  |
| `severity` | `Literal['critical', 'high', 'medium', 'low'] \| None` | `None` |  |
| `type` | `_text(80)` | `''` |  |
| `role` | `_text(80)` | `''` |  |
| `expected` | `_text(2000)` | `''` |  |
| `actual` | `_text(4000)` | `''` |  |
| `suggestion` | `_text(2000)` | `''` |  |
| `steps` | `list[_text(1000)]` | `list()` | max_length=100 |
| `screenshots` | `list[str]` | `list()` | max_length=10 |

#### UatCoverage

Defined in `services/core/app/uat_results.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `module` | `Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]` | `required` |  |
| `step` | `_text(20)` | `''` |  |
| `action` | `_text(400)` | `''` |  |
| `state` | `Literal['done', 'partial', 'not_run']` | `required` |  |
| `note` | `_text(1000)` | `''` |  |

#### UatRecord

Defined in `services/core/app/uat_results.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `module` | `_text(120)` | `''` |  |
| `name` | `_text(200)` | `required` |  |

#### UatFile

Defined in `services/core/app/uat_results.py`.

| Field | Type | Default | Constraints |
|---|---|---|---|
| `format` | `Literal['pios-uat-results']` | `required` |  |
| `version` | `Literal[1]` | `required` |  |
| `round_key` | `Annotated[str, StringConstraints(pattern='^[A-Za-z0-9_.-]{1,80}$')]` | `required` |  |
| `title` | `Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]` | `required` |  |
| `tested_on` | `_text(80)` | `''` |  |
| `environment` | `_text(200)` | `''` |  |
| `scope` | `_text(1000)` | `''` |  |
| `basis` | `_text(300)` | `''` |  |
| `summary` | `_text(4000)` | `''` |  |
| `urgent` | `list[_Line]` | `list()` | max_length=30 |
| `cases` | `list[UatCase]` | `required` | min_length=1, max_length=5000 |
| `coverage` | `list[UatCoverage]` | `list()` | max_length=2000 |
| `improvements` | `list[_Line]` | `list()` | max_length=200 |
| `observations` | `list[_Line]` | `list()` | max_length=200 |
| `questions` | `list[_Line]` | `list()` | max_length=200 |
| `remaining` | `list[_Line]` | `list()` | max_length=200 |
| `notes` | `list[_Line]` | `list()` | max_length=200 |
| `records` | `list[UatRecord]` | `list()` | max_length=2000 |
