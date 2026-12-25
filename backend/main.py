"""FastAPI application and REST/SSE endpoints for CodePilot AI."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from pathlib import Path
from typing import AsyncIterator

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.agents.graph import CodePilotOrchestrator
from backend.config import PROJECT_ROOT, Settings, get_settings
from backend.db import Database
from backend.llm.provider import LLMRouter
from backend.schemas import (
    AgentLogEntry,
    ApprovalRequest,
    AuthorizeRepoRequest,
    CreateTaskRequest,
    PatchArtifact,
    ProviderName,
    ProviderStatusItem,
    ProviderVerifyRequest,
    RejectionRequest,
    RepoAnalysisResponse,
    RunTestsRequest,
    TaskDetail,
    TaskStatus,
    TestRunReport,
    WorkspaceInfo,
)
from backend.security.sandbox import DockerSandboxRunner
from backend.security.workspace import (
    WorkspaceSecurityError,
    apply_approved_patches,
    build_workspace_tree,
    list_workspace_files,
    read_workspace_file,
)

LANG_EXTENSIONS = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (React)",
    ".js": "JavaScript",
    ".jsx": "JavaScript (React)",
    ".json": "JSON",
    ".md": "Markdown",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".css": "CSS",
    ".html": "HTML",
}

DEPENDENCY_FILENAMES = {
    "pyproject.toml",
    "requirements.txt",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "uv.lock",
}


def create_app(
    settings: Settings | None = None,
    llm_router: LLMRouter | None = None,
    sandbox_runner: DockerSandboxRunner | None = None,
) -> FastAPI:
    """Create and configure the CodePilot AI FastAPI app."""
    cfg = settings or get_settings()
    db = Database(cfg.db_path)
    router = llm_router or LLMRouter(cfg)
    sandbox = sandbox_runner or DockerSandboxRunner(cfg)
    orchestrator = CodePilotOrchestrator(db=db, llm_router=router, sandbox_runner=sandbox)

    # Auto-register the bundled harmless demo repository if present
    demo_dir = PROJECT_ROOT / "demo_repo"
    if demo_dir.exists() and demo_dir.is_dir():
        db.authorize_workspace(str(demo_dir), name="demo_repo")

    app = FastAPI(
        title="CodePilot AI",
        description="Autonomous multi-agent coding assistant built with LangGraph & FastAPI.",
        version="0.1.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.db = db
    app.state.orchestrator = orchestrator
    app.state.llm_router = router
    app.state.settings = cfg

    # --- Health & Providers ---

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "codepilot-ai"}

    @app.get("/api/providers", response_model=list[ProviderStatusItem])
    def list_providers() -> list[ProviderStatusItem]:
        return router.get_status_summary()

    @app.post("/api/providers/verify", response_model=list[ProviderStatusItem])
    def verify_providers(req: ProviderVerifyRequest | None = None) -> list[ProviderStatusItem]:
        if req and req.provider:
            return [router.verify_connectivity(req.provider)]
        return [
            router.verify_connectivity(ProviderName.GROQ),
            router.verify_connectivity(ProviderName.GEMINI),
        ]

    # --- Repositories ---

    @app.get("/api/repos", response_model=list[WorkspaceInfo])
    def list_repos() -> list[WorkspaceInfo]:
        return db.list_workspaces()

    @app.post("/api/repos/authorize", response_model=WorkspaceInfo)
    def authorize_repo(req: AuthorizeRepoRequest) -> WorkspaceInfo:
        candidate = Path(req.path)
        if not candidate.exists() or not candidate.is_dir():
            raise HTTPException(status_code=400, detail="Repository path does not exist.")
        return db.authorize_workspace(str(candidate), name=req.name)

    @app.post("/api/repos/{workspace_id}/analyze", response_model=RepoAnalysisResponse)
    def analyze_repo(workspace_id: str) -> RepoAnalysisResponse:
        ws = db.get_workspace(workspace_id)
        if not ws:
            raise HTTPException(status_code=404, detail="Authorized workspace not found.")
        root = Path(ws.root_path)
        files = list_workspace_files(root, max_files=300)
        tree = build_workspace_tree(root)

        lang_counts: Counter[str] = Counter()
        dep_files: list[str] = []
        for rel in files:
            p = Path(rel)
            if p.name in DEPENDENCY_FILENAMES:
                dep_files.append(rel)
            lang = LANG_EXTENSIONS.get(p.suffix.lower())
            if lang:
                lang_counts[lang] += 1

        summary = (
            f"Workspace '{ws.name}' contains {len(files)} files across "
            f"{len(lang_counts)} recognized language/config types."
        )
        return RepoAnalysisResponse(
            workspace_id=ws.id,
            root_path=ws.root_path,
            file_count=len(files),
            languages=dict(lang_counts),
            dependency_files=dep_files,
            summary=summary,
            tree=tree,
        )

    @app.get("/api/repos/{workspace_id}/tree")
    def get_repo_tree(workspace_id: str):
        ws = db.get_workspace(workspace_id)
        if not ws:
            raise HTTPException(status_code=404, detail="Authorized workspace not found.")
        return build_workspace_tree(Path(ws.root_path))

    @app.get("/api/repos/{workspace_id}/file")
    def get_repo_file(workspace_id: str, path: str = Query(..., min_length=1)):
        ws = db.get_workspace(workspace_id)
        if not ws:
            raise HTTPException(status_code=404, detail="Authorized workspace not found.")
        try:
            content = read_workspace_file(Path(ws.root_path), path)
        except WorkspaceSecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"path": path, "content": content}

    # --- Tasks ---

    @app.get("/api/tasks", response_model=list[TaskDetail])
    def list_tasks() -> list[TaskDetail]:
        return db.list_tasks(limit=50)

    @app.post("/api/tasks", response_model=TaskDetail)
    def create_task(req: CreateTaskRequest, background_tasks: BackgroundTasks) -> TaskDetail:
        ws = db.get_workspace(req.workspace_id)
        if not ws:
            raise HTTPException(status_code=404, detail="Authorized workspace not found.")

        model_name = req.model or router.default_model_for(req.provider)
        task = db.create_task(
            workspace_id=ws.id,
            prompt=req.prompt,
            provider=req.provider.value,
            model=model_name,
            enable_fallback=req.enable_fallback,
            max_iterations=cfg.codepilot_max_iterations,
            test_command=req.test_command,
        )
        db.add_log(
            task.id,
            "supervisor",
            f"Task queued for workspace '{ws.name}' using {req.provider.value}:{model_name}.",
        )
        background_tasks.add_task(orchestrator.run_task, task.id)
        return task

    @app.get("/api/tasks/{task_id}", response_model=TaskDetail)
    def get_task(task_id: str) -> TaskDetail:
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found.")
        return task

    @app.get("/api/tasks/{task_id}/logs", response_model=list[AgentLogEntry])
    def get_task_logs(task_id: str, after_id: int = 0) -> list[AgentLogEntry]:
        if not db.get_task(task_id):
            raise HTTPException(status_code=404, detail="Task not found.")
        return db.get_logs(task_id, after_id=after_id)

    @app.get("/api/tasks/{task_id}/events")
    async def stream_task_events(task_id: str):
        if not db.get_task(task_id):
            raise HTTPException(status_code=404, detail="Task not found.")

        async def event_generator() -> AsyncIterator[str]:
            last_log_id = 0
            last_status = ""
            terminal = {
                TaskStatus.COMPLETED.value,
                TaskStatus.FAILED.value,
                TaskStatus.REJECTED.value,
            }
            for _ in range(180):
                task = db.get_task(task_id)
                if not task:
                    break
                logs = db.get_logs(task_id, after_id=last_log_id)
                for entry in logs:
                    last_log_id = entry.id
                    payload = entry.model_dump(mode="json")
                    yield f"event: log\ndata: {json.dumps(payload)}\n\n"

                if task.status.value != last_status:
                    last_status = task.status.value
                    yield (
                        "event: status\n"
                        f"data: {json.dumps({'status': last_status, 'current_agent': task.current_agent, 'iteration_count': task.iteration_count})}\n\n"  # noqa: E501
                    )

                if task.status.value in terminal and not logs:
                    break
                await asyncio.sleep(0.5)

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @app.get("/api/tasks/{task_id}/patches", response_model=list[PatchArtifact])
    def get_task_patches(task_id: str) -> list[PatchArtifact]:
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found.")
        return task.patches

    @app.post("/api/tasks/{task_id}/approve", response_model=TaskDetail)
    def approve_task(task_id: str, req: ApprovalRequest | None = None) -> TaskDetail:
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found.")
        if task.status not in {TaskStatus.AWAITING_APPROVAL, TaskStatus.APPROVED}:
            raise HTTPException(
                status_code=400,
                detail=f"Task cannot be approved in status '{task.status.value}'.",
            )
        ws = db.get_workspace(task.workspace_id)
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found.")

        try:
            applied = apply_approved_patches(Path(ws.root_path), task.patches)
        except WorkspaceSecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        db.update_patches_status(task_id, "applied")
        db.update_task(task_id, status=TaskStatus.APPROVED.value)
        note = f" Note: {req.note}" if (req and req.note) else ""
        db.add_log(
            task_id,
            "human_gate",
            f"Human approved and applied {len(applied)} patch(es): {', '.join(applied)}.{note}",
            level="success",
        )

        if req and req.run_tests_after_apply:
            cmd = req.test_command or task.test_command
            orchestrator.run_testing_agent(task_id, cmd)

        updated = db.get_task(task_id)
        assert updated is not None
        return updated

    @app.post("/api/tasks/{task_id}/reject", response_model=TaskDetail)
    def reject_task(task_id: str, req: RejectionRequest | None = None) -> TaskDetail:
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found.")
        db.update_patches_status(task_id, "rejected")
        db.update_task(task_id, status=TaskStatus.REJECTED.value)
        reason = req.reason if (req and req.reason) else "Rejected by user."
        db.add_log(task_id, "human_gate", f"Patches rejected: {reason}", level="warning")
        updated = db.get_task(task_id)
        assert updated is not None
        return updated

    @app.post("/api/tasks/{task_id}/tests/run", response_model=TestRunReport)
    def run_task_tests(task_id: str, req: RunTestsRequest) -> TestRunReport:
        if not req.approved:
            raise HTTPException(
                status_code=400,
                detail="Explicit human approval is required to run tests.",
            )
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found.")
        report_dict = orchestrator.run_testing_agent(task_id, req.command)
        return TestRunReport.model_validate(report_dict)

    @app.get("/api/tasks/{task_id}/tests", response_model=list[TestRunReport])
    def get_task_tests(task_id: str) -> list[TestRunReport]:
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found.")
        return task.test_runs

    # Serve built frontend if present
    frontend_dist = PROJECT_ROOT / "frontend" / "dist"
    if frontend_dist.exists() and frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")

    return app


app = create_app()
