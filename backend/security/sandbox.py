"""Restricted Docker sandbox for running approved test commands on temporary copies."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from backend.config import Settings
from backend.security.workspace import IGNORED_DIRS, SENSITIVE_FILENAMES

FORBIDDEN_SHELL_TOKENS = {";", "&&", "||", "|", "`", "$(", ">", "<", "&", "\n", "\r"}

ALLOWED_BASE_COMMANDS = {
    "pytest",
    "python",
    "python3",
    "uv",
    "npm",
}


class SandboxCommandError(ValueError):
    """Raised when a test command is not in the safe allowlist."""


@dataclass
class SandboxResult:
    sandbox_mode: str  # "docker" | "unavailable" | "rejected"
    passed: bool
    exit_code: int | None
    stdout: str
    stderr: str
    duration_ms: int


def validate_test_command(command: str) -> list[str]:
    """Validate and tokenize a test command against strict safety rules."""
    raw = command.strip()
    if not raw:
        raise SandboxCommandError("Test command cannot be empty.")

    for token in FORBIDDEN_SHELL_TOKENS:
        if token in raw:
            raise SandboxCommandError(f"Disallowed shell operator '{token}' in test command.")

    parts = shlex.split(raw)
    if not parts:
        raise SandboxCommandError("Failed to parse test command.")

    base = parts[0]
    if base not in ALLOWED_BASE_COMMANDS:
        raise SandboxCommandError(
            f"Command '{base}' is not allowlisted. Allowed: {sorted(ALLOWED_BASE_COMMANDS)}."
        )

    if base in {"python", "python3"}:
        if len(parts) < 3 or parts[1] != "-m" or parts[2] not in {"pytest", "unittest"}:
            raise SandboxCommandError(
                "Python test execution must use '-m pytest' or '-m unittest'."
            )
    elif base == "uv":
        if len(parts) < 3 or parts[1] != "run" or parts[2] != "pytest":
            raise SandboxCommandError("uv test execution must use 'uv run pytest'.")
    elif base == "npm":
        if len(parts) < 2 or parts[1] != "test":
            raise SandboxCommandError("npm test execution must use 'npm test'.")

    return parts


def _copy_workspace_for_sandbox(source_root: Path, dest_root: Path) -> None:
    """Copy project files into a temporary directory, stripping secrets and VCS."""
    for item in source_root.iterdir():
        if item.name in IGNORED_DIRS or item.name in SENSITIVE_FILENAMES:
            continue
        if item.is_symlink():
            continue
        target = dest_root / item.name
        if item.is_dir():
            shutil.copytree(
                item,
                target,
                ignore=lambda directory, names: {
                    name for name in names
                    if name in IGNORED_DIRS
                    or name in SENSITIVE_FILENAMES
                    or (Path(directory) / name).is_symlink()
                },
                symlinks=True,
            )
        elif item.is_file():
            shutil.copy2(item, target)


def _format_docker_mount_path(path: Path) -> str:
    """Format host path for Docker -v bind mount across Windows and POSIX hosts."""
    resolved = path.resolve()
    return os.fspath(resolved).replace("\\", "/")


def _decode_partial_output(raw: str | bytes | None) -> str:
    """Decode partial stdout/stderr from TimeoutExpired safely."""
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return raw


def build_docker_command(
    temp_workspace: Path,
    command_parts: list[str],
    settings: Settings,
    *,
    container_name: str | None = None,
) -> list[str]:
    """Build a hardened, non-privileged, network-isolated Docker run command."""
    cmd = [
        "docker",
        "run",
        "--rm",
    ]
    if container_name:
        cmd.extend(["--name", container_name])
    cmd.extend([
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=128m",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=64",
        f"--memory={settings.codepilot_docker_memory_limit}",
        f"--cpus={settings.codepilot_docker_cpu_limit}",
        "-u",
        "65534:65534",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "HOME=/tmp",
        "-e",
        "PYTHONPATH=/workspace",
        "-e",
        "PYTEST_ADDOPTS=-o cache_dir=/tmp/pytest_cache",
        "-v",
        f"{_format_docker_mount_path(temp_workspace)}:/workspace:rw",
        "-w",
        "/workspace",
        settings.codepilot_docker_image,
        *command_parts,
    ])
    return cmd


class DockerSandboxRunner:
    """Runs approved test commands inside a restricted Docker container."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def run_tests(self, workspace_root: Path, command: str) -> SandboxResult:
        """Copy workspace to temp dir and execute validated test command in Docker."""
        start = time.monotonic()
        try:
            parts = validate_test_command(command)
        except SandboxCommandError as exc:
            return SandboxResult(
                sandbox_mode="rejected",
                passed=False,
                exit_code=None,
                stdout="",
                stderr=str(exc),
                duration_ms=int((time.monotonic() - start) * 1000),
            )

        with tempfile.TemporaryDirectory(prefix="codepilot_sandbox_") as tmp_dir:
            temp_workspace = Path(tmp_dir) / "repo"
            temp_workspace.mkdir(parents=True, exist_ok=True)
            _copy_workspace_for_sandbox(workspace_root.resolve(strict=True), temp_workspace)

            container_name = f"codepilot_sbx_{uuid.uuid4().hex[:12]}"
            docker_cmd = build_docker_command(
                temp_workspace,
                parts,
                self.settings,
                container_name=container_name,
            )
            try:
                proc = subprocess.run(
                    docker_cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.settings.codepilot_docker_timeout_seconds,
                    check=False,
                )
            except FileNotFoundError:
                return SandboxResult(
                    sandbox_mode="unavailable",
                    passed=False,
                    exit_code=None,
                    stdout="",
                    stderr="Docker CLI is not installed or not on PATH.",
                    duration_ms=int((time.monotonic() - start) * 1000),
                )
            except subprocess.TimeoutExpired as exc:
                subprocess.run(
                    ["docker", "rm", "-f", container_name],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
                partial_out = _decode_partial_output(exc.stdout)[-12000:]
                partial_err = _decode_partial_output(exc.stderr)[-12000:]
                timeout_msg = (
                    f"Test execution timed out after "
                    f"{self.settings.codepilot_docker_timeout_seconds}s."
                )
                combined_err = f"{partial_err}\n{timeout_msg}".strip()
                return SandboxResult(
                    sandbox_mode="docker",
                    passed=False,
                    exit_code=124,
                    stdout=partial_out,
                    stderr=combined_err,
                    duration_ms=int((time.monotonic() - start) * 1000),
                )

            duration_ms = int((time.monotonic() - start) * 1000)
            stderr_lower = proc.stderr.lower()
            if proc.returncode != 0 and (
                "docker daemon" in stderr_lower
                or "cannot connect to the docker" in stderr_lower
                or "pipe/docker_engine" in stderr_lower
            ):
                return SandboxResult(
                    sandbox_mode="unavailable",
                    passed=False,
                    exit_code=proc.returncode,
                    stdout=proc.stdout,
                    stderr=proc.stderr.strip(),
                    duration_ms=duration_ms,
                )

            return SandboxResult(
                sandbox_mode="docker",
                passed=proc.returncode == 0,
                exit_code=proc.returncode,
                stdout=proc.stdout[-12000:],
                stderr=proc.stderr[-12000:],
                duration_ms=duration_ms,
            )
