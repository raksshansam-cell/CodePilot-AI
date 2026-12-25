"""LangGraph multi-agent workflow for CodePilot AI."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from backend.agents.tools import create_workspace_tools
from backend.db import Database
from backend.llm.provider import LLMRouter
from backend.schemas import (
    AgentName,
    CodeGenerationOutput,
    CodeReviewOutput,
    DebugDiagnosisOutput,
    FinalSummaryOutput,
    ImplementationPlan,
    PatchArtifact,
    ProposedFileChange,
    SupervisorDecision,
    TaskStatus,
    TestAnalysisOutput,
)
from backend.security.sandbox import DockerSandboxRunner
from backend.security.workspace import (
    WorkspaceSecurityError,
    generate_unified_diff,
    list_workspace_files,
    read_workspace_file,
    resolve_safe_path,
)


class CodePilotState(TypedDict, total=False):
    task_id: str
    workspace_id: str
    workspace_root: str
    prompt: str
    provider: str
    model: str | None
    enable_fallback: bool
    test_command: str

    iteration_count: int
    max_iterations: int
    next_agent: str
    task_category: str
    revision_count: int

    repo_summary: str
    repo_files: list[str]
    file_context: str
    plan: dict[str, Any] | None
    debug_diagnosis: dict[str, Any] | None
    patches: list[dict[str, Any]]
    review: dict[str, Any] | None
    summary_markdown: str
    commit_message: str
    error_message: str


def _collect_repo_context(
    workspace_root: Path, max_files_to_read: int = 8
) -> tuple[list[str], str]:
    """Use workspace tools to gather file listing and key source snippets."""
    tools = {t.name: t for t in create_workspace_tools(workspace_root)}
    files = list_workspace_files(workspace_root, max_files=200)
    snippets: list[str] = []
    priority_files = [
        f
        for f in files
        if f.endswith((".py", ".toml", ".json", ".ts", ".tsx", ".md", ".yaml", ".yml"))
    ][:max_files_to_read]

    for rel in priority_files:
        content = tools["read_repo_file"].invoke({"relative_path": rel})
        if not content.startswith("ERROR:"):
            trimmed = content[:4000]
            snippets.append(f"### FILE: {rel}\n```\n{trimmed}\n```")

    return files, "\n\n".join(snippets)


def _build_patch_artifacts(
    task_id: str,
    workspace_root: Path,
    changes: list[ProposedFileChange],
) -> list[PatchArtifact]:
    """Validate proposed changes against workspace security and compute unified diffs."""
    artifacts: list[PatchArtifact] = []
    for change in changes:
        safe_path = resolve_safe_path(workspace_root, change.file_path)
        original = ""
        if safe_path.exists() and safe_path.is_file():
            original = read_workspace_file(workspace_root, change.file_path)

        new_text = "" if change.action == "delete" else change.new_content
        diff = generate_unified_diff(change.file_path, original, new_text)
        artifacts.append(
            PatchArtifact(
                id=f"patch_{uuid.uuid4().hex[:10]}",
                task_id=task_id,
                file_path=change.file_path,
                action=change.action,
                rationale=change.rationale,
                original_content=original,
                new_content=new_text,
                unified_diff=diff,
                status="pending",
            )
        )
    return artifacts


class CodePilotOrchestrator:
    """Builds and executes the 7-agent LangGraph workflow."""

    def __init__(
        self,
        db: Database,
        llm_router: LLMRouter,
        sandbox_runner: DockerSandboxRunner,
    ) -> None:
        self.db = db
        self.llm = llm_router
        self.sandbox = sandbox_runner
        self.checkpointer = MemorySaver()
        self.graph = self._build_graph()

    def _log(self, task_id: str, agent: str, message: str, level: str = "info") -> None:
        self.db.add_log(task_id, agent, message, level=level)

    def _supervisor_node(self, state: CodePilotState) -> dict[str, Any]:
        task_id = state["task_id"]
        iteration = state.get("iteration_count", 0) + 1
        max_iter = state.get("max_iterations", 12)

        self.db.update_task(
            task_id,
            status=TaskStatus.RUNNING.value,
            current_agent=AgentName.SUPERVISOR.value,
            iteration_count=iteration,
        )

        if iteration > max_iter:
            self._log(
                task_id,
                AgentName.SUPERVISOR.value,
                f"Reached max iterations ({max_iter}); halting at human gate.",
                level="warning",
            )
            return {"iteration_count": iteration, "next_agent": "human_gate"}

        has_repo = bool(state.get("repo_summary"))
        has_plan = bool(state.get("plan"))
        has_patches = bool(state.get("patches"))
        review = state.get("review")
        revisions = state.get("revision_count", 0)

        # Deterministic guardrails + LLM Supervisor routing
        if not has_repo:
            decision_next = "repo_analyzer"
            rationale = "Repository context has not been analyzed yet."
            category = "analysis"
        elif not has_plan:
            decision_next = "planner"
            rationale = "Implementation plan is required before modifying code."
            category = "feature"
        elif not has_patches:
            try:
                decision, used_prov, used_model = self.llm.invoke_structured(
                    SupervisorDecision,
                    system_prompt=(
                        "You are the Supervisor Agent in CodePilot AI. "
                        "Choose whether to route to 'debugger' (for bug/error diagnosis) "
                        "or 'coder' (for feature/refactor implementation) next."
                    ),
                    user_prompt=(
                        f"User request: {state['prompt']}\n"
                        f"Plan summary: {state['plan'].get('summary', '')}\n"
                        "Pick next_agent as 'debugger' or 'coder'."
                    ),
                    preferred_provider=state["provider"],
                    model_override=state.get("model"),
                    enable_fallback=state.get("enable_fallback", True),
                )
                decision_next = (
                    decision.next_agent
                    if decision.next_agent in {"debugger", "coder"}
                    else "coder"
                )
                rationale = f"{decision.rationale} [{used_prov.value}:{used_model}]"
                category = decision.task_category
            except Exception:
                prompt_lower = state["prompt"].lower()
                decision_next = (
                    "debugger"
                    if any(k in prompt_lower for k in ("bug", "fix", "error", "fail", "broken"))
                    else "coder"
                )
                rationale = "Routed via heuristic fallback."
                category = "bugfix" if decision_next == "debugger" else "feature"
        elif review is None:
            decision_next = "reviewer"
            rationale = "Proposed patches must pass Code Review before human approval."
            category = state.get("task_category", "feature")
        elif not review.get("approved", True) and revisions < 1:
            decision_next = (
                "debugger" if state.get("task_category") == "bugfix" else "coder"
            )
            rationale = "Code Review requested revisions; routing back for one refinement pass."
            category = state.get("task_category", "feature")
        else:
            decision_next = "human_gate"
            rationale = "Plan, patches, and code review are ready for human approval."
            category = state.get("task_category", "feature")

        self._log(
            task_id,
            AgentName.SUPERVISOR.value,
            f"Iteration {iteration}/{max_iter} -> routing to `{decision_next}`: {rationale}",
        )
        return {
            "iteration_count": iteration,
            "next_agent": decision_next,
            "task_category": category,
        }

    def _repo_analyzer_node(self, state: CodePilotState) -> dict[str, Any]:
        task_id = state["task_id"]
        root = Path(state["workspace_root"])
        self.db.update_task(task_id, current_agent=AgentName.REPO_ANALYZER.value)
        self._log(task_id, AgentName.REPO_ANALYZER.value, "Scanning authorized repository...")

        files, file_context = _collect_repo_context(root)
        memories = self.db.get_recent_memories(state["workspace_id"], limit=3)
        mem_text = "\n".join(f"- {m['key']}: {m['content']}" for m in memories) or "None"

        summary = (
            f"Repository has {len(files)} non-ignored files. "
            f"Key files: {', '.join(files[:15])}. Recent memory entries: {len(memories)}."
        )
        self.db.update_task(task_id, repo_summary=summary)
        self._log(
            task_id,
            AgentName.REPO_ANALYZER.value,
            f"Analyzed {len(files)} files and loaded {len(memories)} memory entries.",
            level="success",
        )
        return {
            "repo_files": files,
            "file_context": f"Recent workspace memory:\n{mem_text}\n\n{file_context}",
            "repo_summary": summary,
        }

    def _planner_node(self, state: CodePilotState) -> dict[str, Any]:
        task_id = state["task_id"]
        self.db.update_task(task_id, current_agent=AgentName.PLANNER.value)
        self._log(task_id, AgentName.PLANNER.value, "Generating implementation plan...")

        plan, used_prov, used_model = self.llm.invoke_structured(
            ImplementationPlan,
            system_prompt=(
                "You are the Planning Agent in CodePilot AI. "
                "Create a concise, actionable implementation plan referencing exact repo paths."
            ),
            user_prompt=(
                f"Task: {state['prompt']}\n\n"
                f"Repository files:\n{', '.join(state.get('repo_files', []))}\n\n"
                f"Code context:\n{state.get('file_context', '')[:12000]}"
            ),
            preferred_provider=state["provider"],
            model_override=state.get("model"),
            enable_fallback=state.get("enable_fallback", True),
        )
        plan_dict = plan.model_dump()
        self.db.update_task(task_id, plan_json=plan.model_dump_json())
        self._log(
            task_id,
            AgentName.PLANNER.value,
            f"Created {len(plan.steps)}-step plan using {used_prov.value}:{used_model}.",
            level="success",
        )
        return {"plan": plan_dict}

    def _debugger_node(self, state: CodePilotState) -> dict[str, Any]:
        task_id = state["task_id"]
        root = Path(state["workspace_root"])
        self.db.update_task(task_id, current_agent=AgentName.DEBUGGER.value)
        self._log(task_id, AgentName.DEBUGGER.value, "Diagnosing bug and generating fix...")

        review_feedback = ""
        if state.get("review") and not state["review"].get("approved", True):
            review_feedback = f"\n\nPrevious review feedback:\n{state['review']}"

        diagnosis, used_prov, used_model = self.llm.invoke_structured(
            DebugDiagnosisOutput,
            system_prompt=(
                "You are the Debugging Agent in CodePilot AI. "
                "Identify the root cause and return complete updated file contents for each "
                "modified or created file. Only use relative paths inside the repository."
            ),
            user_prompt=(
                f"Task: {state['prompt']}\n\n"
                f"Plan: {state.get('plan')}\n\n"
                f"Code context:\n{state.get('file_context', '')[:14000]}"
                f"{review_feedback}"
            ),
            preferred_provider=state["provider"],
            model_override=state.get("model"),
            enable_fallback=state.get("enable_fallback", True),
        )
        artifacts = _build_patch_artifacts(task_id, root, diagnosis.changes)
        self.db.replace_patches(task_id, artifacts)
        self._log(
            task_id,
            AgentName.DEBUGGER.value,
            (
                f"Root cause: {diagnosis.root_cause[:140]} | "
                f"Proposed {len(artifacts)} patch(es) via {used_prov.value}:{used_model}."
            ),
            level="success",
        )
        return {
            "debug_diagnosis": diagnosis.model_dump(),
            "patches": [a.model_dump() for a in artifacts],
            "review": None,
            "revision_count": state.get("revision_count", 0) + (1 if review_feedback else 0),
        }

    def _coder_node(self, state: CodePilotState) -> dict[str, Any]:
        task_id = state["task_id"]
        root = Path(state["workspace_root"])
        self.db.update_task(task_id, current_agent=AgentName.CODER.value)
        self._log(task_id, AgentName.CODER.value, "Generating code modifications...")

        review_feedback = ""
        if state.get("review") and not state["review"].get("approved", True):
            review_feedback = f"\n\nPrevious review feedback:\n{state['review']}"

        code_out, used_prov, used_model = self.llm.invoke_structured(
            CodeGenerationOutput,
            system_prompt=(
                "You are the Coding Agent in CodePilot AI. "
                "Generate clean, well-tested code changes. For each file, provide the COMPLETE "
                "new file content in `new_content` and use relative paths inside the repository."
            ),
            user_prompt=(
                f"Task: {state['prompt']}\n\n"
                f"Plan: {state.get('plan')}\n\n"
                f"Code context:\n{state.get('file_context', '')[:14000]}"
                f"{review_feedback}"
            ),
            preferred_provider=state["provider"],
            model_override=state.get("model"),
            enable_fallback=state.get("enable_fallback", True),
        )
        artifacts = _build_patch_artifacts(task_id, root, code_out.changes)
        self.db.replace_patches(task_id, artifacts)
        self._log(
            task_id,
            AgentName.CODER.value,
            f"Proposed {len(artifacts)} file patch(es) via {used_prov.value}:{used_model}.",
            level="success",
        )
        return {
            "patches": [a.model_dump() for a in artifacts],
            "review": None,
            "revision_count": state.get("revision_count", 0) + (1 if review_feedback else 0),
        }

    def _reviewer_node(self, state: CodePilotState) -> dict[str, Any]:
        task_id = state["task_id"]
        self.db.update_task(task_id, current_agent=AgentName.REVIEWER.value)
        self._log(
            task_id,
            AgentName.REVIEWER.value,
            "Reviewing diffs for correctness & security...",
        )

        diffs_text = "\n\n".join(
            f"File: {p['file_path']} ({p['action']})\n```diff\n{p['unified_diff']}\n```"
            for p in state.get("patches", [])
        )
        review, used_prov, used_model = self.llm.invoke_structured(
            CodeReviewOutput,
            system_prompt=(
                "You are the Code Review Agent in CodePilot AI. "
                "Evaluate correctness, edge cases, security, and code quality."
            ),
            user_prompt=(
                f"Task: {state['prompt']}\n\n"
                f"Proposed Diffs:\n{diffs_text[:14000]}"
            ),
            preferred_provider=state["provider"],
            model_override=state.get("model"),
            enable_fallback=state.get("enable_fallback", True),
        )
        self.db.update_task(task_id, review_json=review.model_dump_json())
        level = "success" if review.approved else "warning"
        self._log(
            task_id,
            AgentName.REVIEWER.value,
            (
                f"Review {'approved' if review.approved else 'flagged issues'} "
                f"({len(review.findings)} findings) via {used_prov.value}:{used_model}."
            ),
            level=level,
        )
        return {"review": review.model_dump()}

    def _human_gate_node(self, state: CodePilotState) -> dict[str, Any]:
        task_id = state["task_id"]
        # Generate initial summary & commit message suggestion before human review
        summary_md = state.get("summary_markdown", "")
        commit_msg = state.get("commit_message", "")
        if not summary_md:
            try:
                summary_out, _, _ = self.llm.invoke_structured(
                    FinalSummaryOutput,
                    system_prompt=(
                        "You are the Summary Agent in CodePilot AI. "
                        "Provide a concise markdown summary of proposed changes and a "
                        "Conventional Commits message suggestion."
                    ),
                    user_prompt=(
                        f"Task: {state['prompt']}\n"
                        f"Plan: {state.get('plan')}\n"
                        f"Patches: {[p['file_path'] for p in state.get('patches', [])]}\n"
                        f"Review: {state.get('review')}"
                    ),
                    preferred_provider=state["provider"],
                    model_override=state.get("model"),
                    enable_fallback=state.get("enable_fallback", True),
                )
                summary_md = summary_out.summary_markdown
                commit_msg = summary_out.commit_message
            except Exception:
                files = ", ".join(p["file_path"] for p in state.get("patches", [])) or "none"
                summary_md = f"Prepared proposed changes for: {files}."
                commit_msg = "chore: apply CodePilot AI proposed changes"

        self.db.update_task(
            task_id,
            status=TaskStatus.AWAITING_APPROVAL.value,
            current_agent=AgentName.HUMAN_GATE.value,
            summary_markdown=summary_md,
            commit_message=commit_msg,
        )
        self._log(
            task_id,
            AgentName.HUMAN_GATE.value,
            "Paused at human approval checkpoint. Review diffs and approve or reject.",
            level="info",
        )
        self.db.save_memory(
            state["workspace_id"],
            task_id,
            "task_plan",
            f"{state['prompt'][:120]} -> {len(state.get('patches', []))} patch(es)",
        )
        return {"summary_markdown": summary_md, "commit_message": commit_msg}

    def _route_from_supervisor(self, state: CodePilotState) -> str:
        return state.get("next_agent", "human_gate")

    def _build_graph(self):
        builder = StateGraph(CodePilotState)
        builder.add_node("supervisor", self._supervisor_node)
        builder.add_node("repo_analyzer", self._repo_analyzer_node)
        builder.add_node("planner", self._planner_node)
        builder.add_node("debugger", self._debugger_node)
        builder.add_node("coder", self._coder_node)
        builder.add_node("reviewer", self._reviewer_node)
        builder.add_node("human_gate", self._human_gate_node)

        builder.add_edge(START, "supervisor")
        builder.add_conditional_edges(
            "supervisor",
            self._route_from_supervisor,
            {
                "repo_analyzer": "repo_analyzer",
                "planner": "planner",
                "debugger": "debugger",
                "coder": "coder",
                "reviewer": "reviewer",
                "human_gate": "human_gate",
                "finish": END,
            },
        )
        for worker in ("repo_analyzer", "planner", "debugger", "coder", "reviewer"):
            builder.add_edge(worker, "supervisor")
        builder.add_edge("human_gate", END)

        return builder.compile(checkpointer=self.checkpointer)

    def run_task(self, task_id: str) -> None:
        """Execute the multi-agent workflow for a queued task up to human approval."""
        task = self.db.get_task(task_id)
        if not task:
            return
        ws = self.db.get_workspace(task.workspace_id)
        if not ws:
            self.db.update_task(
                task_id,
                status=TaskStatus.FAILED.value,
                error_message="Authorized workspace not found.",
            )
            return

        initial_state: CodePilotState = {
            "task_id": task.id,
            "workspace_id": task.workspace_id,
            "workspace_root": ws.root_path,
            "prompt": task.prompt,
            "provider": task.provider,
            "model": task.model,
            "enable_fallback": task.enable_fallback,
            "test_command": task.test_command,
            "iteration_count": 0,
            "max_iterations": task.max_iterations,
            "revision_count": 0,
        }
        try:
            self.graph.invoke(
                initial_state,
                config={"configurable": {"thread_id": task.id}},
            )
        except WorkspaceSecurityError as exc:
            self._log(task_id, AgentName.SUPERVISOR.value, f"Security block: {exc}", level="error")
            self.db.update_task(
                task_id,
                status=TaskStatus.FAILED.value,
                error_message=str(exc),
            )
        except Exception as exc:
            self._log(task_id, AgentName.SUPERVISOR.value, f"Workflow error: {exc}", level="error")
            self.db.update_task(
                task_id,
                status=TaskStatus.FAILED.value,
                error_message=str(exc),
            )

    def run_testing_agent(self, task_id: str, command: str) -> dict[str, Any]:
        """Run an approved test command in the Docker sandbox and analyze results."""
        task = self.db.get_task(task_id)
        if not task:
            raise ValueError("Task not found.")
        ws = self.db.get_workspace(task.workspace_id)
        if not ws:
            raise ValueError("Workspace not found.")

        self.db.update_task(
            task_id,
            status=TaskStatus.TESTING.value,
            current_agent=AgentName.TESTER.value,
        )
        self._log(
            task_id,
            AgentName.TESTER.value,
            f"Executing approved test command in Docker sandbox: `{command}`",
        )

        result = self.sandbox.run_tests(Path(ws.root_path), command)
        analysis_text = ""

        if result.sandbox_mode == "rejected":
            analysis_text = f"Command rejected by sandbox policy: {result.stderr}"
            self._log(task_id, AgentName.TESTER.value, analysis_text, level="error")
        elif result.sandbox_mode == "unavailable":
            analysis_text = (
                "Docker sandbox is unavailable on this host. "
                "Start Docker Desktop/Engine to run isolated tests."
            )
            self._log(task_id, AgentName.TESTER.value, analysis_text, level="warning")
        else:
            try:
                test_analysis, _, _ = self.llm.invoke_structured(
                    TestAnalysisOutput,
                    system_prompt=(
                        "You are the Testing Agent in CodePilot AI. "
                        "Analyze the sandboxed test output concisely."
                    ),
                    user_prompt=(
                        f"Command: {command}\n"
                        f"Passed: {result.passed} (exit_code={result.exit_code})\n"
                        f"STDOUT:\n{result.stdout[-4000:]}\n"
                        f"STDERR:\n{result.stderr[-4000:]}"
                    ),
                    preferred_provider=task.provider,
                    model_override=task.model,
                    enable_fallback=task.enable_fallback,
                )
                analysis_text = test_analysis.summary
            except Exception:
                analysis_text = (
                    "All tests passed in Docker sandbox."
                    if result.passed
                    else f"Tests failed with exit code {result.exit_code}."
                )

            self._log(
                task_id,
                AgentName.TESTER.value,
                analysis_text,
                level="success" if result.passed else "warning",
            )

        report = self.db.add_test_run(
            task_id=task_id,
            command=command,
            sandbox_mode=result.sandbox_mode,
            passed=result.passed,
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
            analysis=analysis_text,
            duration_ms=result.duration_ms,
        )
        final_status = (
            TaskStatus.COMPLETED.value if result.passed else TaskStatus.APPROVED.value
        )
        self.db.update_task(task_id, status=final_status)
        return report.model_dump()
