"""Pydantic schemas for CodePilot AI API and multi-agent structured outputs."""

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class ProviderName(str, Enum):
    GROQ = "groq"
    GEMINI = "gemini"


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    TESTING = "testing"
    COMPLETED = "completed"
    FAILED = "failed"


class AgentName(str, Enum):
    SUPERVISOR = "supervisor"
    REPO_ANALYZER = "repo_analyzer"
    PLANNER = "planner"
    CODER = "coder"
    DEBUGGER = "debugger"
    REVIEWER = "reviewer"
    TESTER = "tester"
    HUMAN_GATE = "human_gate"


# --- Structured Agent Outputs ---


class SupervisorDecision(BaseModel):
    next_agent: Literal[
        "repo_analyzer",
        "planner",
        "coder",
        "debugger",
        "reviewer",
        "human_gate",
        "tester",
        "finish",
    ]
    rationale: str = Field(description="Brief explanation for routing to the next agent.")
    task_category: Literal["feature", "bugfix", "refactor", "analysis"] = "feature"


class PlanStep(BaseModel):
    step_number: int
    title: str
    description: str
    target_files: list[str] = Field(default_factory=list)


class ImplementationPlan(BaseModel):
    summary: str
    steps: list[PlanStep] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    suggested_test_command: str = "pytest"


class ProposedFileChange(BaseModel):
    file_path: str
    action: Literal["modify", "create", "delete"] = "modify"
    rationale: str = ""
    new_content: str = ""


class CodeGenerationOutput(BaseModel):
    explanation: str
    changes: list[ProposedFileChange] = Field(default_factory=list)


class DebugDiagnosisOutput(BaseModel):
    root_cause: str
    affected_files: list[str] = Field(default_factory=list)
    fix_strategy: str
    changes: list[ProposedFileChange] = Field(default_factory=list)


class ReviewFinding(BaseModel):
    severity: Literal["info", "warning", "critical"] = "info"
    file_path: str = ""
    message: str


class CodeReviewOutput(BaseModel):
    approved: bool
    summary: str
    findings: list[ReviewFinding] = Field(default_factory=list)
    security_notes: list[str] = Field(default_factory=list)


class TestAnalysisOutput(BaseModel):
    passed: bool
    summary: str
    failure_causes: list[str] = Field(default_factory=list)
    recommended_next_step: Literal["finish", "debugger", "coder"] = "finish"


class FinalSummaryOutput(BaseModel):
    summary_markdown: str
    commit_message: str


# --- API & Persistence Models ---


class AuthorizeRepoRequest(BaseModel):
    path: str = Field(..., min_length=1, description="Absolute path to a local repository.")
    name: str | None = Field(default=None, description="Optional friendly display name.")


class WorkspaceInfo(BaseModel):
    id: str
    name: str
    root_path: str
    authorized_at: datetime


class FileTreeNode(BaseModel):
    name: str
    path: str
    kind: Literal["file", "directory"]
    size: int | None = None
    children: list["FileTreeNode"] = Field(default_factory=list)


class RepoAnalysisResponse(BaseModel):
    workspace_id: str
    root_path: str
    file_count: int
    languages: dict[str, int]
    dependency_files: list[str]
    summary: str
    tree: list[FileTreeNode]


class CreateTaskRequest(BaseModel):
    workspace_id: str
    prompt: str = Field(..., min_length=3, max_length=8000)
    provider: ProviderName = ProviderName.GROQ
    model: str | None = None
    enable_fallback: bool = True
    test_command: str = "pytest"


class PatchArtifact(BaseModel):
    id: str
    task_id: str
    file_path: str
    action: Literal["modify", "create", "delete"]
    rationale: str
    original_content: str
    new_content: str
    unified_diff: str
    status: Literal["pending", "approved", "rejected", "applied"] = "pending"


class AgentLogEntry(BaseModel):
    id: int
    task_id: str
    agent: str
    level: Literal["info", "warning", "error", "success"] = "info"
    message: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class TestRunReport(BaseModel):
    id: str
    task_id: str
    command: str
    sandbox_mode: Literal["docker", "unavailable", "rejected"]
    passed: bool
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    analysis: str = ""
    duration_ms: int = 0
    created_at: datetime


class ApprovalRequest(BaseModel):
    note: str = ""
    run_tests_after_apply: bool = False
    test_command: str | None = None


class RejectionRequest(BaseModel):
    reason: str = ""


class RunTestsRequest(BaseModel):
    command: str = "pytest"
    approved: bool = False


class TaskDetail(BaseModel):
    id: str
    workspace_id: str
    prompt: str
    provider: str
    model: str
    enable_fallback: bool
    status: TaskStatus
    current_agent: str
    iteration_count: int
    max_iterations: int
    repo_summary: str = ""
    plan: ImplementationPlan | None = None
    review: CodeReviewOutput | None = None
    summary_markdown: str = ""
    commit_message: str = ""
    error_message: str = ""
    test_command: str = "pytest"
    patches: list[PatchArtifact] = Field(default_factory=list)
    test_runs: list[TestRunReport] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ProviderStatusItem(BaseModel):
    provider: ProviderName
    model: str
    configured: bool
    reachable: bool | None = None
    latency_ms: int | None = None
    message: str = ""


class ProviderVerifyRequest(BaseModel):
    provider: ProviderName | None = None
