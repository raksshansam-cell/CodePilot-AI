"""Workspace authorization, path traversal prevention, and safe diff/patch utilities."""

from __future__ import annotations

import difflib
from pathlib import Path

from backend.schemas import FileTreeNode, PatchArtifact

IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
}

SENSITIVE_FILENAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519"}

MAX_FILE_BYTES = 512_000  # 512 KB cap for reading files into agent context


class WorkspaceSecurityError(PermissionError):
    """Raised when a path escapes an authorized workspace or violates safety rules."""


def _ensure_no_symlink_escape(root: Path, candidate: Path) -> None:
    """Verify no component between root and candidate is a symlink escaping root."""
    root_resolved = root.resolve(strict=True)
    current = root_resolved
    try:
        rel = candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise WorkspaceSecurityError(
            f"Path '{candidate}' is outside authorized workspace '{root_resolved}'."
        ) from exc

    for part in rel.parts:
        current = current / part
        if current.exists() and current.is_symlink():
            target = current.resolve(strict=False)
            if not target.is_relative_to(root_resolved):
                raise WorkspaceSecurityError(
                    f"Symlink '{current}' points outside authorized workspace."
                )


def resolve_safe_path(
    workspace_root: Path | str,
    relative_path: str,
    *,
    allow_sensitive: bool = False,
) -> Path:
    """Resolve a relative path strictly inside workspace_root.

    Blocks null bytes, absolute paths, '..' traversal, and symlink escapes.
    """
    if "\x00" in relative_path:
        raise WorkspaceSecurityError("Null byte detected in path.")

    cleaned = relative_path.strip().replace("\\", "/")
    if not cleaned or cleaned in {".", "./"}:
        raise WorkspaceSecurityError("Empty or root path is not allowed for file operations.")

    rel_obj = Path(cleaned)
    if rel_obj.is_absolute() or (len(cleaned) >= 2 and cleaned[1] == ":"):
        raise WorkspaceSecurityError(f"Absolute paths are not permitted: '{relative_path}'.")

    if ".." in rel_obj.parts:
        raise WorkspaceSecurityError(f"Path traversal ('..') is not permitted: '{relative_path}'.")

    root_resolved = Path(workspace_root).resolve(strict=True)
    candidate = (root_resolved / rel_obj).resolve(strict=False)

    if not candidate.is_relative_to(root_resolved):
        raise WorkspaceSecurityError(
            f"Resolved path '{candidate}' escapes workspace '{root_resolved}'."
        )

    _ensure_no_symlink_escape(root_resolved, candidate)

    if not allow_sensitive and candidate.name in SENSITIVE_FILENAMES:
        raise WorkspaceSecurityError(f"Access to sensitive file '{candidate.name}' is restricted.")

    if ".git" in rel_obj.parts:
        raise WorkspaceSecurityError("Direct access to .git internals is restricted.")

    return candidate


def read_workspace_file(workspace_root: Path | str, relative_path: str) -> str:
    """Safely read a UTF-8 text file inside the authorized workspace."""
    target = resolve_safe_path(workspace_root, relative_path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found: {relative_path}")
    size = target.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError(f"File '{relative_path}' exceeds {MAX_FILE_BYTES} byte limit.")
    return target.read_text(encoding="utf-8", errors="replace")


def list_workspace_files(workspace_root: Path | str, max_files: int = 300) -> list[str]:
    """Return relative POSIX paths of non-ignored files inside workspace_root."""
    root = Path(workspace_root).resolve(strict=True)
    results: list[str] = []

    def _walk(directory: Path) -> None:
        if len(results) >= max_files:
            return
        try:
            entries = sorted(directory.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError:
            return
        for entry in entries:
            if len(results) >= max_files:
                return
            if entry.is_symlink():
                target = entry.resolve(strict=False)
                if not target.is_relative_to(root):
                    continue
            if entry.is_dir():
                if entry.name in IGNORED_DIRS:
                    continue
                _walk(entry)
            elif entry.is_file():
                if entry.name in SENSITIVE_FILENAMES:
                    continue
                results.append(entry.relative_to(root).as_posix())

    _walk(root)
    return results


def build_workspace_tree(
    workspace_root: Path | str,
    max_depth: int = 4,
    max_entries: int = 300,
) -> list[FileTreeNode]:
    """Build a hierarchical file tree for the UI repository explorer."""
    root = Path(workspace_root).resolve(strict=True)
    count = 0

    def _walk(directory: Path, depth: int) -> list[FileTreeNode]:
        nonlocal count
        if depth > max_depth or count >= max_entries:
            return []
        nodes: list[FileTreeNode] = []
        try:
            entries = sorted(directory.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError:
            return []

        for entry in entries:
            if count >= max_entries:
                break
            if entry.is_symlink() and not entry.resolve(strict=False).is_relative_to(root):
                continue
            if entry.is_dir():
                if entry.name in IGNORED_DIRS:
                    continue
                count += 1
                rel = entry.relative_to(root).as_posix()
                children = _walk(entry, depth + 1)
                nodes.append(
                    FileTreeNode(
                        name=entry.name,
                        path=rel,
                        kind="directory",
                        children=children,
                    )
                )
            elif entry.is_file():
                if entry.name in SENSITIVE_FILENAMES:
                    continue
                count += 1
                rel = entry.relative_to(root).as_posix()
                nodes.append(
                    FileTreeNode(
                        name=entry.name,
                        path=rel,
                        kind="file",
                        size=entry.stat().st_size,
                    )
                )
        return nodes

    return _walk(root, 0)


def generate_unified_diff(file_path: str, original_content: str, new_content: str) -> str:
    """Generate a Git-style unified diff string."""
    orig_lines = original_content.splitlines(keepends=True)
    new_lines = new_content.splitlines(keepends=True)
    diff = difflib.unified_diff(
        orig_lines,
        new_lines,
        fromfile=f"a/{file_path}",
        tofile=f"b/{file_path}",
        lineterm="",
    )
    return "\n".join(line.rstrip("\n") for line in diff)


def apply_approved_patches(workspace_root: Path | str, patches: list[PatchArtifact]) -> list[str]:
    """Apply human-approved patches inside the authorized workspace.

    Validates all target paths before writing any file.
    """
    validated: list[tuple[PatchArtifact, Path]] = []
    for patch in patches:
        target = resolve_safe_path(workspace_root, patch.file_path)
        validated.append((patch, target))

    applied_paths: list[str] = []
    for patch, target in validated:
        if patch.action == "delete":
            if target.exists() and target.is_file():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(patch.new_content, encoding="utf-8")
        applied_paths.append(patch.file_path)

    return applied_paths
