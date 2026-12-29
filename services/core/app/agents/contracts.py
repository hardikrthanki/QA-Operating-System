from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


SourceRef = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=5,
        max_length=300,
        pattern=r"^(Paragraph|Row|Line) \d+( · .+)?$",
    ),
]
Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=400)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Evidence(_Strict):
    source_ref: SourceRef
    quote: Quote


class ActorItem(Evidence):
    name: Annotated[str, StringConstraints(min_length=2, max_length=80)]


class BusinessRuleItem(Evidence):
    rule_text: Annotated[str, StringConstraints(min_length=10, max_length=1000)]
    actors: list[Annotated[str, StringConstraints(min_length=2, max_length=80)]] = Field(
        default_factory=list, max_length=10
    )
    category: Literal[
        "functional",
        "validation",
        "permission",
        "calculation",
        "workflow",
        "integration",
        "non_functional",
    ] = "functional"
    confidence: float = Field(ge=0.0, le=1.0, default=0.7)


class DependencyItem(Evidence):
    subject: Annotated[str, StringConstraints(min_length=2, max_length=200)]
    depends_on: Annotated[str, StringConstraints(min_length=2, max_length=200)]
    kind: Literal["must_exist_before", "updates_after", "external_system"]


class GapItem(Evidence):
    title: Annotated[str, StringConstraints(min_length=5, max_length=200)]
    detail: Annotated[str, StringConstraints(min_length=10, max_length=1000)]
    kind: Literal[
        "undefined_term",
        "missing_failure_path",
        "missing_owner",
        "missing_value",
        "conflict",
    ]


class ClarificationQuestion(Evidence):
    question: Annotated[str, StringConstraints(min_length=10, max_length=500, pattern=r".*\?$")]
    why_it_matters: Annotated[str, StringConstraints(min_length=10, max_length=500)]


class RequirementAgentOutput(_Strict):
    actors: list[ActorItem] = Field(default_factory=list, max_length=50)
    business_rules: list[BusinessRuleItem] = Field(default_factory=list, max_length=100)
    dependencies: list[DependencyItem] = Field(default_factory=list, max_length=100)
    gaps_and_ambiguities: list[GapItem] = Field(default_factory=list, max_length=100)
    clarification_questions: list[ClarificationQuestion] = Field(default_factory=list, max_length=100)


class TestCaseItem(_Strict):
    rule_id: Annotated[str, StringConstraints(min_length=36, max_length=36)]
    source_ref: SourceRef
    title: Annotated[str, StringConstraints(min_length=5, max_length=300)]
    type: Literal["positive", "negative", "boundary", "role_based"]
    priority: Literal["P1", "P2", "P3"]
    classification: Literal["AUTO", "MANUAL"]
    role: Annotated[str, StringConstraints(min_length=2, max_length=80)] | None = None
    preconditions: list[Annotated[str, StringConstraints(min_length=3, max_length=300)]] = Field(
        default_factory=list, max_length=10
    )
    test_data: list[Annotated[str, StringConstraints(min_length=1, max_length=300)]] = Field(
        default_factory=list, max_length=10
    )
    steps: list[Annotated[str, StringConstraints(min_length=3, max_length=300)]] = Field(
        min_length=3, max_length=15
    )
    expected_result: Annotated[str, StringConstraints(min_length=5, max_length=1000)]

    @model_validator(mode="after")
    def _role_rule(self) -> "TestCaseItem":
        if (self.type == "role_based") != (self.role is not None):
            raise ValueError("role is required for role_based cases and only allowed there")
        return self


class TestDesignAgentOutput(_Strict):
    test_cases: list[TestCaseItem] = Field(min_length=1, max_length=60)


class QualityFindingItem(Evidence):
    kind: Literal["gap", "question"] = "gap"
    title: Annotated[str, StringConstraints(min_length=5, max_length=200)]
    detail: Annotated[str, StringConstraints(min_length=10, max_length=1000)]
    severity: Literal["high", "medium", "low"] = "medium"


class QualityAgentOutput(_Strict):
    findings: list[QualityFindingItem] = Field(default_factory=list, max_length=100)


class ReleaseAgentOutput(Evidence):
    verdict: Literal["GO", "CONDITIONAL", "NO_GO"]
    score: int = Field(ge=0, le=100)
    summary: Annotated[str, StringConstraints(min_length=10, max_length=1000)]
    blockers: list[Annotated[str, StringConstraints(min_length=5, max_length=300)]] = Field(
        default_factory=list, max_length=20
    )


class AutomationScriptItem(_Strict):
    test_case_id: Annotated[str, StringConstraints(min_length=36, max_length=36)]
    source_ref: SourceRef
    file_name: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{2,80}\.spec\.ts$")]
    framework: Literal["playwright"] = "playwright"
    script: Annotated[str, StringConstraints(min_length=80, max_length=20000)]


class AutomationAgentOutput(_Strict):
    scripts: list[AutomationScriptItem] = Field(min_length=1, max_length=30)


class LiveQAPlanItem(_Strict):
    test_case_id: Annotated[str, StringConstraints(min_length=36, max_length=36)]
    source_ref: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    module_name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    mode: Literal["read_only", "full"] = "read_only"
    record_prefix: Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{1,23}$")] = "QA-TEST"
    steps: list[dict[str, Any]] = Field(min_length=1, max_length=20)


class LiveQAAgentOutput(_Strict):
    plans: list[LiveQAPlanItem] = Field(min_length=1, max_length=30)


class DefectItem(Evidence):
    execution_id: Annotated[str, StringConstraints(min_length=36, max_length=36)]
    test_case_id: Annotated[str, StringConstraints(min_length=36, max_length=36)]
    title: Annotated[str, StringConstraints(min_length=10, max_length=200)]
    steps_to_reproduce: list[Annotated[str, StringConstraints(min_length=3, max_length=300)]] = Field(
        min_length=1, max_length=20
    )
    expected_result: Annotated[str, StringConstraints(min_length=5, max_length=1000)]
    actual_result: Annotated[str, StringConstraints(min_length=5, max_length=1000)]
    severity: Literal["critical", "major", "minor"]
    environment: Annotated[str, StringConstraints(min_length=2, max_length=64)]


class DefectAgentOutput(_Strict):
    defects: list[DefectItem] = Field(min_length=1, max_length=50)


class ReviewFindingItem(Evidence):
    area: Literal["requirements", "test_cases", "automation", "defects", "analysis", "agents"]
    title: Annotated[str, StringConstraints(min_length=5, max_length=200)]
    detail: Annotated[str, StringConstraints(min_length=10, max_length=1000)]
    severity: Literal["high", "medium", "low"]


class ReviewAgentOutput(_Strict):
    verdict: Literal["PASS", "NEEDS_WORK"]
    summary: Annotated[str, StringConstraints(min_length=10, max_length=1000)]
    findings: list[ReviewFindingItem] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _verdict_rule(self) -> "ReviewAgentOutput":
        if self.verdict == "PASS" and any(item.severity == "high" for item in self.findings):
            raise ValueError("verdict cannot be PASS while high-severity findings exist")
        return self


class GateError(BaseModel):
    code: str
    path: str
    message: str


class AgentContext(BaseModel):
    project_id: str
    provider: str = "local"
    source_id: str | None = None
    unit_ref: str | None = None
    unit_rows: list[tuple[str, str]] = Field(default_factory=list)
    rule_ids: list[str] = Field(default_factory=list)


class AgentRunResult(BaseModel):
    run_id: str
    agent_name: str
    unit_ref: str | None = None
    outcome: Literal["inserted", "rejected", "failed"]
    items_proposed: int = 0
    items_inserted: int = 0
    items_rejected: int = 0
    errors: list[GateError] = Field(default_factory=list)
    provider: str
    model_version: str
    prompt_version: str
    tokens_in: int | None = None
    tokens_out: int | None = None
    raw_ref: str | None = None
