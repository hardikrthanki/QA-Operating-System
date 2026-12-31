# QVerity Implementation Status

Baseline date: 29 December 2026. Product owner: Quantum Infoway.

This matrix records the implementation status of each feature of the existing application (named PIOS in the source code). Each status is based on the source code listed in the evidence column. Related documents: [HANDOVER.md](HANDOVER.md), [ARCHITECTURE_DOCUMENTATION.md](ARCHITECTURE_DOCUMENTATION.md), [API_DOCUMENTATION.md](API_DOCUMENTATION.md), [DATABASE_DOCUMENTATION.md](DATABASE_DOCUMENTATION.md).

## Status definitions

| Status | Meaning |
|---|---|
| Implemented | The feature exists end to end and is usable as designed. |
| Partially Implemented | A usable part of the feature exists, and some expected capability is missing. |
| Incomplete | Code exists, but the feature is not connected or has a defect that prevents normal use. |
| Planned | Mentioned in the code or project plans as future work, with no working implementation. |
| Not Found | No implementation was identified in the current codebase. |
| Needs Verification | Code exists, but its behaviour in real use was not confirmed during this review. |

Path abbreviations: `core/` is `services/core/app/`, `web/` is `apps/web/src/components/`. Handlers without a file prefix are in `services/core/app/main.py`.

## 1. Project management

| Feature | Status | Evidence |
|---|---|---|
| Create, list and edit projects | Implemented | `add_project`, `list_projects`, `edit_project`; `core/services.py` `create_project`, `update_project`; `web/Overview.tsx`, `web/Setup.tsx` |
| Testing path selection (document or existing app) | Implemented | `core/services.py` `normalize_profile`; `apps/web/src/lib/ui.ts` `testingPath`; `web/ProjectPath.tsx` |
| Archive project | Partially Implemented | `archive_project` sets `Archived`. No unarchive endpoint exists. |
| Delete project | Not Found | No route deletes a project. |
| Reset project | Incomplete | `reset_project` fails with HTTP 500 after a Requirement Analyst run and leaves agent data, finding decisions and several folders. |
| Reconnect repository or storage | Implemented | `reconnect_project`; `core/paths.py` `merge_directory_without_overwrite` |
| Local Git branch and commit detection | Implemented | `core/services.py` `git_identity` |
| Project hand-over pack | Incomplete | `core/handover.py` and `web/handover/HandoverPage.tsx` exist without routes or navigation. |

## 2. Document upload and analysis

| Feature | Status | Evidence |
|---|---|---|
| Upload DOCX, XLSX, XLSM, CSV, TXT, MD | Implemented | `upload_source`; `core/traceability.py` `extract_source_text`, `extract_excel_text` |
| PDF upload | Not Found | `upload_source` rejects other extensions with 415. |
| DOCX table extraction | Implemented | `core/traceability.py` `extract_docx_text` |
| Multiple documents and version comparison | Implemented | `upload_source` `mode`; `core/versions.py` `import_new_version`, `resolve_item`; `web/VersionImpact.tsx` |
| Document analysis | Implemented | `core/traceability.py` `build_source_analysis`; `core/analysis_insights.py` `document_insights` |
| Analysis review, rebuild and promotion | Implemented | `save_source_analysis`, `update_source_analysis_status`, `rebuild_source_analysis`, `promote_analysis_finding` |
| Business rules | Partially Implemented | `sync_business_rules` and `list_business_rules` exist. No edit or approval endpoint. |
| Delete a document | Not Found | No route deletes a `source_registry` row. |

## 3. Requirement extraction and approval

| Feature | Status | Evidence |
|---|---|---|
| Rule-based requirement extraction | Implemented | `core/services.py` `requirement_candidates` |
| Classification and priority | Implemented | `core/classify.py` `classify_requirement`, `requirement_priority` |
| Actor detection | Partially Implemented | `core/services.py` `extract_actors` uses a fixed list of actor words. |
| Agent-based extraction | Implemented | `core/agents/requirement_agent.py`; `api_run_requirement_agent` |
| Legacy suggestion endpoint | Partially Implemented | `ai_invoke` with the `manual` adapter, used by `web/Requirements.tsx` `suggestRules`. |
| Approve, reject and edit requirements | Implemented | `approve_requirement`, `bulk_decide_requirements` |
| Duplicate flagging | Implemented | `core/pipeline.py` `reject_duplicate_requirements` |

## 4. Test case generation and management

| Feature | Status | Evidence |
|---|---|---|
| Generate test cases from approved requirements | Implemented | `generate_test_cases`, `generate_approved_test_cases`; `core/services.py` `create_test_cases`; `core/case_writer.py` |
| Run QA pipeline | Implemented | `project_qa_run`; `core/pipeline.py` `run_qa`. Processes only the newest document. |
| Security test cases | Implemented | `core/security.py` `security_categories`, `catalog_entry` |
| Detailed steps, preconditions and test data | Implemented | `core/traceability.py` `build_case_details`, `enrich_case` |
| Approve and reject test cases | Implemented | `approve_test_case`, `bulk_decide_test_cases` |
| Edit test case steps | Incomplete | `approve_test_case` updates `steps_json` but not `details_json.steps`, which Run Tests and export display. |
| Create a test case manually | Not Found | No endpoint creates a test case from scratch. |
| Rewrite test cases | Implemented | `core/pipeline.py` `rewrite_test_cases` |
| Rebuild details | Partially Implemented | `enrich_test_cases` overwrites steps of approved cases without resetting approval. |
| Quality scoring and sample review | Implemented | `core/quality.py`; `web/QualityReview.tsx` |
| Traceability validation | Implemented | `core/traceability.py` `validate_project`; `web/ValidationPanel.tsx` |
| Excel export | Implemented | `export_project_xlsx`; `core/traceability.py` `export_workbook` |

## 5. Manual test execution

| Feature | Status | Evidence |
|---|---|---|
| Record PASS, FAIL, BLOCKED, SKIPPED | Implemented | `record_manual_run`; `web/TestCases.tsx`, `web/RunMode.tsx` |
| Execution history | Implemented | `list_executions` |
| Manual evidence download | Incomplete | `download_evidence` returns 404 for `manual_note` evidence. |
| Attach screenshots to manual runs | Not Found | `ManualRunRequest` accepts only status and notes. |

## 6. Automated browser testing

| Feature | Status | Evidence |
|---|---|---|
| Page-load smoke check | Implemented | `run_test_case`; `core/safe_playwright_runner.cjs` |
| Playwright script generation | Implemented | `core/agents/automation_agent.py`, `core/agents/automation_script.py` |
| Run approved Playwright scripts | Implemented | `run_automated_test_case`; `core/automation_runner.py` |
| Live QA runs | Partially Implemented | `run_live_checks`; `core/live_runner.py`. The UI has no editor for a case's `live_plan`; plans come from the Live QA agent or the API. |
| Stop a running Live QA run | Implemented | `api_stop_live_run`; `core/run_control.py` |
| Read-only database check | Partially Implemented | `readonly_database_check` only lists SQLite tables during the smoke check. |
| API checks inside flows | Implemented | `core/live_runner.py` `LiveAction` type `api_check` |
| Cross-browser testing | Not Found | All runners launch Chromium. |
| Mobile app automation | Planned | `appium` entry in `AGENT_REGISTRY` |

## 7. Application Explorer

| Feature | Status | Evidence |
|---|---|---|
| Screen discovery and probes | Implemented | `api_run_explorer`; `core/explorer.py`; `core/safe_explorer.cjs`; `web/explore/ExplorePage.tsx` |
| Resume exploration | Implemented | `_load_explore_state`, `_save_explore_state` |
| Accessibility checks | Implemented | axe-core loaded by `core/safe_explorer.cjs` |
| Choose which checks run | Not Found | `ExploreConfig.checks` exists, but `ExploreRunIn` does not expose it. |
| Explorer reports | Implemented | `api_explore_report`, `api_explore_docx` |
| Starter flows from explored screens | Implemented | `scenario_starters`; `core/flow_context.py` `starter_flows` |

## 8. End-to-end workflows

| Feature | Status | Evidence |
|---|---|---|
| Draft a flow from a description | Implemented | `draft_scenario_plan`; `core/flow_context.py` `ground_task` |
| Draft from step lines | Implemented | `parse_text_scenario_plan`; `core/scenario_plan.py` `parse_text_flow` |
| Draft from a test case | Implemented | `scenario_from_test_case` |
| Bulk generation from project cases | Partially Implemented | `generate_scenarios_from_project` creates up to 10 drafts and duplicates them on repeat calls. |
| Record a flow in a browser | Implemented | `start_flow_recording`; `core/recorder.py` |
| Review and approve a flow | Implemented | `approve_scenario_plan`; `ScenarioPlan.approve`; `web/flows/NewFlowWizard.tsx` |
| Edit an approved flow | Not Found | Approved plans cannot be edited. A repair creates a new draft. |
| Run a flow or a suite | Implemented | `run_scenario_plan`, `_run_suite` |
| Usability review | Implemented | `core/usability.py` `review_usability` |
| Repair proposals | Implemented | `repair_scenario_plan`; `core/flow_context.py` `repair_proposals` |
| Scheduled runs | Implemented | `save_flow_schedule`, `run_due_schedules`. Runs only while core is running. |
| Hide flows and runs | Implemented | `hide_scenario_plan`, `hide_scenario_runs` |
| Delete flows or runs | Not Found | Only hiding is available. |
| Calculation rules | Implemented | `core/project_profile.py` `CalcRule`; `core/live_runner.py` `resolve_rule_check` |

## 9. UAT result imports

| Feature | Status | Evidence |
|---|---|---|
| Import UAT results (JSON or zip) | Implemented | `import_uat_round`; `core/uat_results.py` `read_upload` |
| Checks, module and role views | Implemented | `web/uat/UatPage.tsx`, `web/uat/UatRoles.tsx` |
| Overall workflow coverage | Implemented | `get_uat_coverage`; `core/uat_results.py` `overall_coverage`; `web/uat/UatOverall.tsx` |
| Compare rounds | Implemented | `web/uat/UatPage.tsx` |
| Remove a UAT round | Not Found | Only project reset removes rounds. |

### 9.1 UAT Testing

| Feature | Status | Evidence |
|---|---|---|
| Roles and sign-in methods | Implemented | `core/uat_testing.py` `Role`; `web/uattest/SetupPanels.tsx` |
| Document test plan | Implemented | `core/uat_plan.py`; `core/uat_discovery.py`; `web/uattest/PlanPanel.tsx` |
| Site map per role | Implemented | `core/safe_site_mapper.cjs`; `core/uat_discovery.py`; `web/uattest/SiteMapPanel.tsx` |
| Automatic screen, flow, business logic and access checks | Implemented | `core/uat_generate.py`; `core/uat_build_api.py`; `web/uattest/BuildPanel.tsx`. Verified on a local sample site only. |
| Role access rules | Implemented | `core/uat_generate.py` `access_items`; `core/uat_coverage.py` `access_results`; `web/uattest/AccessPanel.tsx` |
| Website and document coverage | Implemented | `core/uat_coverage.py`; `web/uattest/CoveragePanel.tsx` |
| Retry of read-only failures and website changes | Implemented | `core/uat_testing_api.py` `work`; `core/uat_coverage.py` `map_changes` |
| Create, import and copy checks | Implemented | `core/uat_testing_api.py`; `web/uattest/CheckEditor.tsx` |
| Bulk approval | Implemented | `core/uat_testing.py` `fingerprint`, `approval_problem` |
| Background run, pause, stop and resume | Implemented | `core/uat_testing_api.py` `run_round`, `work`, `stop_round` |
| Multi-role checks and carried test records | Implemented | `core/live_runner.py` `RoundContext`; `core/safe_live_runner.cjs` |
| Result review | Implemented | `web/uattest/ReviewPanel.tsx`; `core/uat_testing.py` `initial_review`, `signals` |
| Local AI review suggestion | Needs Verification | `core/uat_testing.py` `suggestion_prompt`, `parse_suggestion`. Tested with a stand-in response only. |
| Workflow file coverage | Implemented | `core/uat_testing.py` `read_workflow`, `coverage_for` |
| Publish, reports and comparison | Implemented | `core/uat_testing.py` `publishable`, `build_report`, `compare` |
| Use on a real application | Needs Verification | Verified on a local test site only. |

## 10. Findings and defect management

| Feature | Status | Evidence |
|---|---|---|
| Findings inbox | Implemented | `list_findings`, `_inbox_found`; `core/findings_inbox.py`; `web/findings/FindingsPage.tsx` |
| Decide and reopen findings | Implemented | `decide_finding` |
| Bulk finding decisions | Not Found | One decision per request. |
| Defect lifecycle (assigned, fixed, retested) | Not Found | `finding_decisions` stores only the classification. |
| Agent defect drafts | Partially Implemented | `core/agents/defect_agent.py` creates `agent_findings` that do not feed the Findings inbox. |
| Issue tracker integration | Not Found | Only a Jira-format CSV export exists in `core/reports.py`. |

## 11. Reports and dashboard

| Feature | Status | Evidence |
|---|---|---|
| Defect, improvement, questions and summary reports | Implemented | `core/reports.py`; `web/reports/ReportsPanel.tsx` |
| Word and CSV export | Implemented | `download_report_word`, `download_report_csv` |
| PDF export | Not Found | No PDF generation in the codebase. |
| Merged module report | Implemented | `api_module_report`; `core/module_report.py` |
| Project dashboard | Implemented | `dashboard_project`, `project_summary`; `web/Overview.tsx` |
| All-projects dashboard | Implemented | `dashboard_overview`; `web/Dashboard.tsx` |
| Release readiness screen | Implemented | `web/Pages.tsx` `ReleasePage`; `apps/web/src/lib/activity.ts` `releaseState` |
| Recorded release sign-off | Not Found | The Release screen computes a verdict but stores no sign-off. |
| Audit history | Partially Implemented | `project_audit`; `web/Pages.tsx` `EvidencePage` shows the latest 50 events. |
| Global search | Implemented | `web/GlobalSearch.tsx` |
| In-app testing guide | Implemented | `web/ScreenGuide.tsx`, `web/Workflow.tsx`, `apps/web/src/lib/testingGuide.ts` |

## 12. Project settings

| Feature | Status | Evidence |
|---|---|---|
| Environments and test websites | Implemented | `edit_environment`; `web/settings/Websites.tsx`, `web/Setup.tsx` |
| Add a custom environment | Partially Implemented | `add_environment` exists but is not used by the UI. |
| Production protection | Implemented | `core/services.py` `PRODUCTION_NAMES`; `_runnable_environment`. Based on the environment name. |
| Test-data sandbox flag | Implemented | `_require_test_writes`; `environments.allows_test_writes` |
| Test profile | Partially Implemented | `api_save_test_profile`. The UI edits calculation rules and request rules only; `api_origin`, `sandbox_origins`, `error_texts`, `demo_sign_in_button` and `modules` need the API. |
| Request rules | Implemented | `api_set_request_rule`; `web/settings/RequestRules.tsx` |
| Project profile fields | Partially Implemented | Only `testing_path` changes behaviour. Other fields in `normalize_profile` are descriptive. |
| Backup and restore | Implemented | `core/backup.py`; `web/Backups.tsx` |

## 13. User and credential management

| Feature | Status | Evidence |
|---|---|---|
| User login | Not Found | No authentication on any route. `AUTH_MODE` is read but unused. |
| Multiple users and roles | Not Found | `core/services.py` `local_identity` creates one local user. |
| Per-project access control | Not Found | Every caller can reach every project. |
| Save test logins | Implemented | `store_credential`, `credential_status` using `keyring` |
| Delete a saved login | Not Found | No delete route. Saving the same name overwrites it. |
| OTP/SSO via saved browser session | Implemented | `start_environment_session_capture`; `core/browser_session.py` |
| Automated OTP entry | Not Found | A person completes OTP or SSO in the visible browser. |

## 14. AI agents

| Agent | Status | Evidence |
|---|---|---|
| Requirement Analyst | Implemented | `core/agents/requirement_agent.py`. The UI runs it only with the `local` provider. |
| Test Designer | Partially Implemented | `core/agents/test_design_agent.py`. Approving its cases replaces their steps through `enrich_case`. |
| Automation Engineer | Implemented | `core/agents/automation_agent.py` |
| Live QA Tester | Partially Implemented | `core/agents/live_qa_agent.py` drafts a one-screen plan and does not run it. |
| Exploratory Tester | Implemented | `api_run_explorer`; rule-based, outside `BaseAgent`. |
| Defect Manager | Partially Implemented | `core/agents/defect_agent.py`. Output is not used by the Findings inbox. |
| Coverage Validator | Implemented | `core/agents/quality_agent.py` |
| Reviewer | Implemented | `core/agents/review_agent.py` |
| Release Manager | Partially Implemented | `core/agents/release_agent.py` counts all historical runs and stores its verdict as kind `question`. |
| Agent pipeline | Implemented | `api_run_agent_pipeline` |
| Ollama provider | Needs Verification | `core/ai_adapters.py` `complete`. Tests use a fake adapter; no real model run was performed for this review. |
| CLI bridge | Needs Verification | `core/ai_adapters.py` `invoke_with_meta` provider `cli_bridge`, reachable only through `ai_invoke`. |
| 14 registry agents marked `planned` | Planned | `core/agents/orchestrator.py` `AGENT_REGISTRY` |
| Cloud LLM providers | Not Found | `ALLOWED_AGENT_PROVIDERS` permits only `local` and `ollama`. |

## 15. Platform and operations

| Feature | Status | Evidence |
|---|---|---|
| Local setup and start scripts | Implemented | `scripts/setup.ps1`, `scripts/start.ps1`, `scripts/stop.ps1` |
| API gateway | Implemented | `apps/gateway/app.py` |
| Database migrations | Implemented | `services/core/migrations/versions/`; `core/schema.py` |
| Backend automated tests | Implemented | `services/core/tests/` |
| Frontend automated tests | Not Found | `test:browser` script exists in `apps/web/package.json` with no tests or Playwright config. |
| CI/CD pipeline | Not Found | No CI configuration in the repository. |
| Container or server deployment | Not Found | No Dockerfile or deployment configuration. |
| Multi-tenant SaaS hosting | Planned | `docs/PIOS_PROJECT_AND_HOSTING_PLAN.md` |
| MCP and RAG services | Planned | `services/mcp/app.py`, `services/rag/app.py` health stubs |
| Separate RIE, AIR, RI and OI services | Planned | `services/rie`, `services/air`, `services/ri`, `services/oi` health stubs |
| Job queue | Not Found | Long-running work is synchronous. |
| Data retention policy | Not Found | No automatic cleanup. |
