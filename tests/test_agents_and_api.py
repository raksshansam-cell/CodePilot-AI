"""Tests for LangGraph multi-agent routing, API endpoints, approval flow, and SQLite persistence."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.db import Database
from backend.main import create_app
from backend.schemas import (
    CodeGenerationOutput,
    CodeReviewOutput,
    DebugDiagnosisOutput,
    FinalSummaryOutput,
    ImplementationPlan,
    PlanStep,
    ProposedFileChange,
    ProviderName,
    ProviderStatusItem,
    SupervisorDecision,
    TaskStatus,
    TestAnalysisOutput,
)
from backend.security.sandbox import DockerSandboxRunner, SandboxResult


class _MockLLMRouter:
    """Deterministic mock LLM router for multi-agent workflow tests."""

    def __init__(self, *, reject_first_review: bool = False) -> None:
        self.reject_first_review = reject_first_review
        self.review_calls = 0

    def default_model_for(self, provider: ProviderName) -> str:
        return "openai/gpt-oss-20b" if provider == ProviderName.GROQ else "gemini-3.5-flash-lite"

    def get_status_summary(self) -> list[ProviderStatusItem]:
        return [
            ProviderStatusItem(
                provider=ProviderName.GROQ,
                model="openai/gpt-oss-20b",
                configured=True,
                message="Mocked",
            )
        ]

    def verify_connectivity(self, provider: ProviderName) -> ProviderStatusItem:
        return ProviderStatusItem(
            provider=provider,
            model=self.default_model_for(provider),
            configured=True,
            reachable=True,
            latency_ms=5,
            message="Mocked OK",
        )

    def invoke_structured(
        self,
        schema,
        system_prompt: str,
        user_prompt: str,
        *,
        preferred_provider: ProviderName | str = ProviderName.GROQ,
        model_override: str | None = None,
        enable_fallback: bool = True,
    ):
        prov = (
            preferred_provider
            if isinstance(preferred_provider, ProviderName)
            else ProviderName(preferred_provider)
        )
        model = model_override or self.default_model_for(prov)

        if schema is SupervisorDecision:
            is_bug = "bug" in user_prompt.lower() or "fix" in user_prompt.lower()
            return (
                SupervisorDecision(
                    next_agent="debugger" if is_bug else "coder",
                    rationale="Mocked supervisor routing",
                    task_category="bugfix" if is_bug else "feature",
                ),
                prov,
                model,
            )

        if schema is ImplementationPlan:
            return (
                ImplementationPlan(
                    summary="Fix discount calculation in app/inventory.py",
                    steps=[
                        PlanStep(
                            step_number=1,
                            title="Fix apply_discount",
                            description="Subtract percent instead of adding it.",
                            target_files=["app/inventory.py"],
                        )
                    ],
                    risks=["None"],
                    suggested_test_command="pytest",
                ),
                prov,
                model,
            )

        if schema is DebugDiagnosisOutput:
            return (
                DebugDiagnosisOutput(
                    root_cause="apply_discount adds percent instead of subtracting.",
                    affected_files=["app/inventory.py"],
                    fix_strategy="Use (1 - percent / 100).",
                    changes=[
                        ProposedFileChange(
                            file_path="app/inventory.py",
                            action="modify",
                            rationale="Subtract discount percentage.",
                            new_content=(
                                "def apply_discount(price: float, percent: float) -> float:\n"
                                "    return round(price * (1 - percent / 100), 2)\n"
                            ),
                        )
                    ],
                ),
                prov,
                model,
            )

        if schema is CodeGenerationOutput:
            return (
                CodeGenerationOutput(
                    explanation="Added helper",
                    changes=[
                        ProposedFileChange(
                            file_path="app/inventory.py",
                            action="modify",
                            rationale="Updated code",
                            new_content=(
                                "def apply_discount(price: float, percent: float) -> float:\n"
                                "    return round(price * (1 - percent / 100), 2)\n"
                            ),
                        )
                    ],
                ),
                prov,
                model,
            )

        if schema is CodeReviewOutput:
            self.review_calls += 1
            if self.reject_first_review and self.review_calls == 1:
                return (
                    CodeReviewOutput(
                        approved=False,
                        summary="Needs validation check.",
                        findings=[],
                    ),
                    prov,
                    model,
                )
            return (
                CodeReviewOutput(
                    approved=True,
                    summary="Patch is clean and safe.",
                    findings=[],
                ),
                prov,
                model,
            )

        if schema is FinalSummaryOutput:
            return (
                FinalSummaryOutput(
                    summary_markdown="### Summary\nFixed discount calculation.",
                    commit_message="fix(inventory): subtract discount percentage",
                ),
                prov,
                model,
            )

        if schema is TestAnalysisOutput:
            return (
                TestAnalysisOutput(
                    passed=True,
                    summary="All unit tests passed in Docker sandbox.",
                    recommended_next_step="finish",
                ),
                prov,
                model,
            )

        raise AssertionError(f"Unexpected schema: {schema}")


class _MockSandboxRunner(DockerSandboxRunner):
    def run_tests(self, _workspace_root: Path, _command: str) -> SandboxResult:
        return SandboxResult(
            sandbox_mode="docker",
            passed=True,
            exit_code=0,
            stdout="2 passed in 0.10s",
            stderr="",
            duration_ms=100,
        )


def _setup_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "sample_repo"
    (ws / "app").mkdir(parents=True)
    (ws / "app" / "inventory.py").write_text(
        "def apply_discount(price: float, percent: float) -> float:\n"
        "    return round(price * (1 + percent / 100), 2)\n",
        encoding="utf-8",
    )
    return ws


def test_end_to_end_task_approval_and_persistence(tmp_path: Path) -> None:
    ws_dir = _setup_workspace(tmp_path)
    db_file = tmp_path / "test.db"
    settings = Settings(codepilot_db_path=str(db_file))
    app = create_app(
        settings=settings,
        llm_router=_MockLLMRouter(reject_first_review=True),  # type: ignore[arg-type]
        sandbox_runner=_MockSandboxRunner(settings),
    )

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.post("/api/providers/verify").status_code == 200

        ws_resp = client.post("/api/repos/authorize", json={"path": str(ws_dir), "name": "sample"})
        assert ws_resp.status_code == 200
        ws_id = ws_resp.json()["id"]

        # Path traversal blocked on file read
        bad_file = client.get(f"/api/repos/{ws_id}/file", params={"path": "../../etc/passwd"})
        assert bad_file.status_code == 403

        # Submit bugfix task
        task_resp = client.post(
            "/api/tasks",
            json={
                "workspace_id": ws_id,
                "prompt": "Fix the discount bug in app/inventory.py",
                "provider": "groq",
                "enable_fallback": True,
                "test_command": "pytest",
            },
        )
        assert task_resp.status_code == 200
        task_id = task_resp.json()["id"]

        detail = client.get(f"/api/tasks/{task_id}").json()
        assert detail["status"] == TaskStatus.AWAITING_APPROVAL.value, detail["error_message"]
        assert len(detail["patches"]) == 1
        diff_text = detail["patches"][0]["unified_diff"]
        assert "-    return round(price * (1 + percent / 100), 2)" in diff_text
        assert detail["commit_message"] == "fix(inventory): subtract discount percentage"

        # Workspace file is NOT modified before approval
        original_disk = (ws_dir / "app" / "inventory.py").read_text(encoding="utf-8")
        assert "1 + percent / 100" in original_disk

        # Approve & run sandboxed tests
        unauthorized_test = client.post(
            f"/api/tasks/{task_id}/tests/run",
            json={"command": "pytest"},
        )
        assert unauthorized_test.status_code == 400

        approve_resp = client.post(
            f"/api/tasks/{task_id}/approve",
            json={"note": "Looks good", "run_tests_after_apply": True, "test_command": "pytest"},
        )
        assert approve_resp.status_code == 200
        approved = approve_resp.json()
        assert approved["status"] == TaskStatus.COMPLETED.value
        assert approved["test_runs"][0]["passed"] is True

        # File IS updated after approval
        updated_disk = (ws_dir / "app" / "inventory.py").read_text(encoding="utf-8")
        assert "1 - percent / 100" in updated_disk

    # Verify SQLite persistence across fresh Database instance
    reloaded_db = Database(db_file)
    reloaded_task = reloaded_db.get_task(task_id)
    assert reloaded_task is not None
    assert reloaded_task.status == TaskStatus.COMPLETED
    assert len(reloaded_db.get_logs(task_id)) >= 5


def test_reject_task_leaves_workspace_untouched(tmp_path: Path) -> None:
    ws_dir = _setup_workspace(tmp_path)
    settings = Settings(codepilot_db_path=str(tmp_path / "reject.db"))
    app = create_app(
        settings=settings,
        llm_router=_MockLLMRouter(),  # type: ignore[arg-type]
        sandbox_runner=_MockSandboxRunner(settings),
    )

    with TestClient(app) as client:
        ws_id = client.post("/api/repos/authorize", json={"path": str(ws_dir)}).json()["id"]
        task_id = client.post(
            "/api/tasks",
            json={"workspace_id": ws_id, "prompt": "Fix bug", "provider": "groq"},
        ).json()["id"]

        rej = client.post(f"/api/tasks/{task_id}/reject", json={"reason": "Not needed"})
        assert rej.status_code == 200
        assert rej.json()["status"] == TaskStatus.REJECTED.value
        assert "1 + percent / 100" in (ws_dir / "app" / "inventory.py").read_text(encoding="utf-8")
