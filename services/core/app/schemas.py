from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class EnvironmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    base_url: str | None
    is_read_only: bool
    is_allowlisted: bool
    allows_test_writes: bool = False
    sqlite_db_path: str | None = None


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    repo_path: str | None = None
    profile: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Project name cannot be blank")
        return value


class ProjectReconnect(BaseModel):
    repo_path: str | None = None
    local_storage_path: str | None = None


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    profile: dict[str, Any]
    repo_path: str | None
    local_storage_path: str
    git_branch: str | None
    git_commit: str | None
    status: str
    created_at: datetime
    environments: list[EnvironmentOut] = []


class EnvironmentUpdate(BaseModel):
    base_url: str | None = None
    is_read_only: bool | None = None
    is_allowlisted: bool | None = None
    allows_test_writes: bool | None = None
    sqlite_db_path: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    repo_path: str | None = None
    profile: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def clean_optional_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("Project name cannot be blank")
        return value


class SourceOut(BaseModel):
    id: str
    project_id: str
    file_name: str
    file_hash: str
    page_count: int | None
    imported_at: datetime
    candidate_count: int = 0
    version: int = 1


class AnalysisItem(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    source_refs: list[str] = Field(default_factory=list, max_length=12)
    basis: Literal["explicit", "inferred"] = "inferred"
    severity: Literal["critical", "high", "medium", "low"] | None = None
    evidence: str | None = Field(default=None, max_length=4000)
    reason: str | None = Field(default=None, max_length=2000)
    impact: str | None = Field(default=None, max_length=2000)
    status: Literal["open", "resolved", "accepted", "mitigated", "out_of_scope"] = "open"
    resolution_note: str | None = Field(default=None, max_length=2000)
    resolved_at: datetime | None = None
    promoted_requirement_id: str | None = None


class PromoteFindingIn(BaseModel):
    section: Literal["flows", "business_rules", "dependencies", "risks", "questions", "gaps", "assumptions"]
    index: int = Field(ge=0)
    rule_text: str | None = Field(default=None, max_length=4000)
    resolution_note: str | None = Field(default=None, max_length=2000)


class SourceAnalysis(BaseModel):
    source_id: str = Field(min_length=1, max_length=36)
    source_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_file_name: str = Field(min_length=1, max_length=255)
    analyzed_at: datetime
    status: Literal["draft", "reviewed"] = "draft"
    summary: str = Field(min_length=1, max_length=10000)
    flows: list[AnalysisItem] = Field(default_factory=list, max_length=50)
    business_rules: list[AnalysisItem] = Field(default_factory=list, max_length=100)
    dependencies: list[AnalysisItem] = Field(default_factory=list, max_length=100)
    risks: list[AnalysisItem] = Field(default_factory=list, max_length=100)
    questions: list[AnalysisItem] = Field(default_factory=list, max_length=100)
    assumptions: list[AnalysisItem] = Field(default_factory=list, max_length=100)
    gaps: list[AnalysisItem] = Field(default_factory=list, max_length=100)
    analysis_note: str = Field(default="", max_length=3000)
    generator_version: int | None = None


class RequirementOut(BaseModel):
    id: str
    project_id: str
    source_id: str | None
    page_ref: str | None
    rule_text: str
    actors: list[str]
    category: str
    provenance: str
    confidence: float | None
    approval_status: str
    created_at: datetime
    priority: str = "P3"
    section: str = "Unsorted"
    applicable_types: list[str] = Field(default_factory=list)
    review_kind: str | None = None
    review_reason: str | None = None


class RequirementApproval(BaseModel):
    approval_status: Literal["approved", "rejected", "pending"] | None = None
    rule_text: str | None = Field(default=None, min_length=1, max_length=5000)
    actors: list[str] | None = None
    category: str | None = Field(default=None, min_length=1, max_length=64)
    page_ref: str | None = Field(default=None, max_length=300)


class ApprovalUpdate(BaseModel):
    approval_status: Literal["approved", "rejected", "pending"]


class AnalysisStatusUpdate(BaseModel):
    status: Literal["draft", "reviewed"]


class TestCaseOut(BaseModel):
    id: str
    project_id: str
    requirement_id: str | None
    title: str
    scenario_type: str
    steps: list[str]
    expected_result: str
    eligibility: Literal["AUTO", "MANUAL"]
    script_path: str | None
    status: str
    approval_status: Literal["pending", "approved", "rejected"]
    created_at: datetime
    details: dict[str, Any] = Field(default_factory=dict)
    display_id: str | None = None
    priority: str = "P3"
    section: str = "Unsorted"
    step_count: int | None = None
    rule_id: str | None = None
    last_execution_status: str | None = None
    last_executed_at: datetime | None = None


class BulkDecisionIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    approval_status: Literal["approved", "rejected", "pending"]


class ManualRunRequest(BaseModel):
    environment_id: str
    status: Literal["PASS", "FAIL", "BLOCKED", "SKIPPED"]
    notes: str = Field(default="", max_length=5000)


class TestCaseApproval(BaseModel):
    approval_status: Literal["pending", "approved", "rejected"] | None = None
    title: str | None = Field(default=None, min_length=1, max_length=500)
    scenario_type: str | None = Field(default=None, min_length=1, max_length=32)
    steps: list[str] | None = None
    expected_result: str | None = Field(default=None, min_length=1, max_length=4000)
    live_plan: dict[str, Any] | None = None


class LiveRunRequest(BaseModel):
    environment_id: str
    test_case_ids: list[str] = Field(min_length=1, max_length=50)


class ExploreRunIn(BaseModel):
    environment_id: str
    demo_account: str | None = Field(default=None, max_length=60)
    login_role: str | None = Field(default=None, max_length=40)
    start_path: str = Field(default="/", max_length=300)
    seed_paths: list[str] = Field(default_factory=list, max_length=20)
    max_screens: int = Field(default=25, ge=1, le=60)
    max_minutes: int = Field(default=5, ge=1, le=8)
    resume: bool = True


class ExploreConfigIn(BaseModel):
    environment_id: str | None = None
    demo_account: str | None = Field(default=None, max_length=60)
    login_role: str | None = Field(default=None, max_length=40)
    start_path: str = Field(default="/", max_length=300)
    seed_paths: list[str] = Field(default_factory=list, max_length=20)
    max_screens: int = Field(default=25, ge=1, le=60)
    max_minutes: int = Field(default=5, ge=1, le=8)


class GenerateTestsOut(BaseModel):
    created: int
    duplicates_skipped: int
    test_cases: list[TestCaseOut]


class CredentialInput(BaseModel):
    credential_name: str = Field(min_length=1, max_length=120)
    username: str = Field(min_length=1, max_length=200)
    secret: SecretStr


class CredentialStatusOut(BaseModel):
    available: bool
    credential_names: list[str]
    backend: str
    message: str | None = None


class AIInvokeIn(BaseModel):
    operation: Literal["rule_extraction", "test_design"]
    provider: Literal["manual", "ollama", "cli_bridge"] = "manual"
    project_id: str
    input_text: str = Field(min_length=1, max_length=100_000)
    source_id: str | None = None


class AIInvokeOut(BaseModel):
    provider: str
    template_version: str
    result: dict
    approval_status: Literal["pending"] = "pending"
    message: str | None = None
    model: str | None = None
    usage: dict | None = None
    raw_ref: str | None = None


class TestRunRequest(BaseModel):
    environment_id: str


class EnvironmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    base_url: str | None = None
    is_allowlisted: bool = False
    sqlite_db_path: str | None = None


class ReconnectOut(BaseModel):
    project: ProjectOut
    files_recovered: int


class HealthOut(BaseModel):
    status: Literal["ok"]
    database: Literal["ok"]
    runtime_root: str
    version: str


class EvidenceOut(BaseModel):
    id: str
    kind: str
    file_path: str | None
    content_sha256: str
    created_at: datetime


class ExecutionOut(BaseModel):
    id: str
    project_id: str
    test_case_id: str
    environment_id: str
    status: str
    logs: str
    screenshot_path: str | None
    db_check_result: str
    executed_at: datetime
    evidence: list[EvidenceOut]


class ImpactResolveIn(BaseModel):
    action: Literal["use_new", "keep_old", "retire", "keep"]


class ProjectResetIn(BaseModel):
    confirm_name: str = Field(min_length=1, max_length=200)


class BackupRestoreIn(BaseModel):
    # The person types RESTORE to confirm; restore replaces the whole PIOS database and project files.
    confirm: str = Field(min_length=1, max_length=20)


class QualitySampleIn(BaseModel):
    size: int | None = Field(default=None, ge=1, le=25)


class QualityVerdictIn(BaseModel):
    verdict: Literal["good", "needs_fix", "clear"]
    note: str | None = Field(default=None, max_length=500)


class AuditEventOut(BaseModel):
    id: str
    project_id: str | None
    actor: str
    action: str
    entity_type: str
    entity_id: str | None
    details: dict
    created_at: datetime


class RequirementAgentRunIn(BaseModel):
    source_id: str
    provider: Literal["local", "ollama"] = "local"


class TestDesignAgentRunIn(BaseModel):
    provider: Literal["local", "ollama"] = "local"
    rule_ids: list[str] | None = None


class AgentFindingDecisionIn(BaseModel):
    approval_status: Literal["approved", "rejected"]

