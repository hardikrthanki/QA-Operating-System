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


class RequirementApproval(BaseModel):
    approval_status: Literal["approved", "rejected", "pending"]


class ApprovalUpdate(BaseModel):
    approval_status: Literal["approved", "rejected", "pending"]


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


class TestCaseApproval(BaseModel):
    approval_status: Literal["pending", "approved", "rejected"]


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


class AuditEventOut(BaseModel):
    id: str
    project_id: str | None
    actor: str
    action: str
    entity_type: str
    entity_id: str | None
    details: dict
    created_at: datetime

