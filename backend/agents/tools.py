"""Workspace-scoped read-only tools for CodePilot AI agents."""

from __future__ import annotations

from pathlib import Path

from langchain_core.tools import tool

from backend.security.workspace import (
    WorkspaceSecurityError,
    list_workspace_files,
    read_workspace_file,
)


def create_workspace_tools(workspace_root: Path) -> list:
    """Create LangChain tools strictly bound to an authorized workspace root."""

    @tool
    def list_repo_files(max_files: int = 150) -> str:
        """List relative file paths inside the authorized repository."""
        files = list_workspace_files(workspace_root, max_files=max_files)
        return "\n".join(files) if files else "(empty repository)"

    @tool
    def read_repo_file(relative_path: str) -> str:
        """Read a UTF-8 file inside the authorized repository."""
        try:
            return read_workspace_file(workspace_root, relative_path)
        except (WorkspaceSecurityError, FileNotFoundError, ValueError) as exc:
            return f"ERROR: {exc}"

    @tool
    def search_repo_text(query: str, max_matches: int = 25) -> str:
        """Search for a case-insensitive substring across repository text files."""
        q = query.strip().lower()
        if not q:
            return "ERROR: Empty search query."
        matches: list[str] = []
        for rel_path in list_workspace_files(workspace_root, max_files=200):
            try:
                content = read_workspace_file(workspace_root, rel_path)
            except Exception:
                continue
            for idx, line in enumerate(content.splitlines(), start=1):
                if q in line.lower():
                    matches.append(f"{rel_path}:{idx}: {line.strip()[:140]}")
                    if len(matches) >= max_matches:
                        return "\n".join(matches)
        return "\n".join(matches) if matches else "No matches found."

    return [list_repo_files, read_repo_file, search_repo_text]
