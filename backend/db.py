"""SQLite persistence for workspaces, tasks, patches, agent logs, test runs, and memory."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.schemas import (
    AgentLogEntry,
    CodeReviewOutput,
    ImplementationPlan,
    PatchArtifact,
    TaskDetail,
    TaskStatus,
    TestRunReport,
    WorkspaceInfo,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe SQLite repository for CodePilot AI state."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS workspaces (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    root_path TEXT NOT NULL UNIQUE,
                    authorized_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    enable_fallback INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL,
                    current_agent TEXT NOT NULL DEFAULT 'supervisor',
                    iteration_count INTEGER NOT NULL DEFAULT 0,
                    max_iterations INTEGER NOT NULL DEFAULT 12,
                    repo_summary TEXT NOT NULL DEFAULT '',
                    plan_json TEXT,
                    review_json TEXT,
                    summary_markdown TEXT NOT NULL DEFAULT '',
                    commit_message TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    test_command TEXT NOT NULL DEFAULT 'pytest',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (workspace_id) REFERENCES workspaces(id)
                );

                CREATE TABLE IF NOT EXISTS patches (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    action TEXT NOT NULL,
                    rationale TEXT NOT NULL DEFAULT '',
                    original_content TEXT NOT NULL DEFAULT '',
                    new_content TEXT NOT NULL DEFAULT '',
                    unified_diff TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS agent_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    level TEXT NOT NULL DEFAULT 'info',
                    message TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS test_runs (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    command TEXT NOT NULL,
                    sandbox_mode TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    exit_code INTEGER,
                    stdout TEXT NOT NULL DEFAULT '',
                    stderr TEXT NOT NULL DEFAULT '',
                    analysis TEXT NOT NULL DEFAULT '',
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS agent_memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workspace_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    memory_key TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
                );
                """
            )

    # --- Workspaces ---

    def authorize_workspace(self, root_path: str, name: str | None = None) -> WorkspaceInfo:
        resolved = str(Path(root_path).resolve(strict=True))
        display_name = name.strip() if name else Path(resolved).name
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM workspaces WHERE root_path = ?",
                (resolved,),
            ).fetchone()
            if existing:
                return WorkspaceInfo(
                    id=existing["id"],
                    name=existing["name"],
                    root_path=existing["root_path"],
                    authorized_at=datetime.fromisoformat(existing["authorized_at"]),
                )
            ws_id = f"ws_{uuid.uuid4().hex[:10]}"
            now = _utc_now()
            conn.execute(
                "INSERT INTO workspaces (id, name, root_path, authorized_at) VALUES (?, ?, ?, ?)",
                (ws_id, display_name, resolved, now),
            )
            return WorkspaceInfo(
                id=ws_id,
                name=display_name,
                root_path=resolved,
                authorized_at=datetime.fromisoformat(now),
            )

    def list_workspaces(self) -> list[WorkspaceInfo]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM workspaces ORDER BY authorized_at DESC"
            ).fetchall()
        return [
            WorkspaceInfo(
                id=r["id"],
                name=r["name"],
                root_path=r["root_path"],
                authorized_at=datetime.fromisoformat(r["authorized_at"]),
            )
            for r in rows
        ]

    def get_workspace(self, workspace_id: str) -> WorkspaceInfo | None:
        with self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM workspaces WHERE id = ?",
                (workspace_id,),
            ).fetchone()
        if not r:
            return None
        return WorkspaceInfo(
            id=r["id"],
            name=r["name"],
            root_path=r["root_path"],
            authorized_at=datetime.fromisoformat(r["authorized_at"]),
        )

    # --- Tasks ---

    def create_task(
        self,
        *,
        workspace_id: str,
        prompt: str,
        provider: str,
        model: str,
        enable_fallback: bool,
        max_iterations: int,
        test_command: str,
    ) -> TaskDetail:
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, workspace_id, prompt, provider, model, enable_fallback,
                    status, current_agent, iteration_count, max_iterations,
                    test_command, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    workspace_id,
                    prompt,
                    provider,
                    model,
                    1 if enable_fallback else 0,
                    TaskStatus.QUEUED.value,
                    "supervisor",
                    0,
                    max_iterations,
                    test_command,
                    now,
                    now,
                ),
            )
        task = self.get_task(task_id)
        assert task is not None
        return task

    def update_task(self, task_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = _utc_now()
        columns = ", ".join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [task_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {columns} WHERE id = ?", values)

    def get_task(self, task_id: str) -> TaskDetail | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not row:
                return None
            patch_rows = conn.execute(
                "SELECT * FROM patches WHERE task_id = ? ORDER BY created_at ASC",
                (task_id,),
            ).fetchall()
            test_rows = conn.execute(
                "SELECT * FROM test_runs WHERE task_id = ? ORDER BY created_at DESC",
                (task_id,),
            ).fetchall()

        plan = (
            ImplementationPlan.model_validate_json(row["plan_json"])
            if row["plan_json"]
            else None
        )
        review = (
            CodeReviewOutput.model_validate_json(row["review_json"])
            if row["review_json"]
            else None
        )
        patches = [
            PatchArtifact(
                id=p["id"],
                task_id=p["task_id"],
                file_path=p["file_path"],
                action=p["action"],
                rationale=p["rationale"],
                original_content=p["original_content"],
                new_content=p["new_content"],
                unified_diff=p["unified_diff"],
                status=p["status"],
            )
            for p in patch_rows
        ]
        test_runs = [
            TestRunReport(
                id=t["id"],
                task_id=t["task_id"],
                command=t["command"],
                sandbox_mode=t["sandbox_mode"],
                passed=bool(t["passed"]),
                exit_code=t["exit_code"],
                stdout=t["stdout"],
                stderr=t["stderr"],
                analysis=t["analysis"],
                duration_ms=t["duration_ms"],
                created_at=datetime.fromisoformat(t["created_at"]),
            )
            for t in test_rows
        ]
        return TaskDetail(
            id=row["id"],
            workspace_id=row["workspace_id"],
            prompt=row["prompt"],
            provider=row["provider"],
            model=row["model"],
            enable_fallback=bool(row["enable_fallback"]),
            status=TaskStatus(row["status"]),
            current_agent=row["current_agent"],
            iteration_count=row["iteration_count"],
            max_iterations=row["max_iterations"],
            repo_summary=row["repo_summary"],
            plan=plan,
            review=review,
            summary_markdown=row["summary_markdown"],
            commit_message=row["commit_message"],
            error_message=row["error_message"],
            test_command=row["test_command"],
            patches=patches,
            test_runs=test_runs,
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def list_tasks(self, limit: int = 50) -> list[TaskDetail]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM tasks ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        tasks: list[TaskDetail] = []
        for r in rows:
            t = self.get_task(r["id"])
            if t:
                tasks.append(t)
        return tasks

    # --- Patches ---

    def replace_patches(self, task_id: str, patches: list[PatchArtifact]) -> None:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute("DELETE FROM patches WHERE task_id = ?", (task_id,))
            for p in patches:
                conn.execute(
                    """
                    INSERT INTO patches (
                        id, task_id, file_path, action, rationale,
                        original_content, new_content, unified_diff, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        p.id,
                        task_id,
                        p.file_path,
                        p.action,
                        p.rationale,
                        p.original_content,
                        p.new_content,
                        p.unified_diff,
                        p.status,
                        now,
                    ),
                )

    def update_patches_status(self, task_id: str, status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE patches SET status = ? WHERE task_id = ?",
                (status, task_id),
            )

    # --- Logs ---

    def add_log(
        self,
        task_id: str,
        agent: str,
        message: str,
        *,
        level: str = "info",
        metadata: dict[str, Any] | None = None,
    ) -> AgentLogEntry:
        now = _utc_now()
        meta_str = json.dumps(metadata or {})
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_logs (task_id, agent, level, message, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (task_id, agent, level, message, meta_str, now),
            )
            log_id = cur.lastrowid or 0
        return AgentLogEntry(
            id=log_id,
            task_id=task_id,
            agent=agent,
            level=level,  # type: ignore[arg-type]
            message=message,
            metadata=metadata or {},
            created_at=datetime.fromisoformat(now),
        )

    def get_logs(self, task_id: str, after_id: int = 0) -> list[AgentLogEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM agent_logs
                WHERE task_id = ? AND id > ?
                ORDER BY id ASC
                """,
                (task_id, after_id),
            ).fetchall()
        return [
            AgentLogEntry(
                id=r["id"],
                task_id=r["task_id"],
                agent=r["agent"],
                level=r["level"],
                message=r["message"],
                metadata=json.loads(r["metadata_json"]),
                created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]

    # --- Test Runs ---

    def add_test_run(
        self,
        *,
        task_id: str,
        command: str,
        sandbox_mode: str,
        passed: bool,
        exit_code: int | None,
        stdout: str,
        stderr: str,
        analysis: str,
        duration_ms: int,
    ) -> TestRunReport:
        run_id = f"test_{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO test_runs (
                    id, task_id, command, sandbox_mode, passed, exit_code,
                    stdout, stderr, analysis, duration_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    task_id,
                    command,
                    sandbox_mode,
                    1 if passed else 0,
                    exit_code,
                    stdout,
                    stderr,
                    analysis,
                    duration_ms,
                    now,
                ),
            )
        return TestRunReport(
            id=run_id,
            task_id=task_id,
            command=command,
            sandbox_mode=sandbox_mode,  # type: ignore[arg-type]
            passed=passed,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            analysis=analysis,
            duration_ms=duration_ms,
            created_at=datetime.fromisoformat(now),
        )

    # --- Memory ---

    def save_memory(self, workspace_id: str, task_id: str, key: str, content: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_memory (workspace_id, task_id, memory_key, content, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (workspace_id, task_id, key, content, _utc_now()),
            )

    def get_recent_memories(self, workspace_id: str, limit: int = 5) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT memory_key, content, created_at FROM agent_memory
                WHERE workspace_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (workspace_id, limit),
            ).fetchall()
        return [
            {
                "key": r["memory_key"],
                "content": r["content"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
