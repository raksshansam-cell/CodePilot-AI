"""Tests for workspace path security, patch application, and Docker sandbox."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.config import Settings
from backend.schemas import PatchArtifact
from backend.security.sandbox import (
    DockerSandboxRunner,
    SandboxCommandError,
    build_docker_command,
    validate_test_command,
)
from backend.security.workspace import (
    WorkspaceSecurityError,
    apply_approved_patches,
    generate_unified_diff,
    resolve_safe_path,
)


def test_resolve_safe_path_blocks_traversal_and_sensitive_files(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('ok')", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=123", encoding="utf-8")

    ok = resolve_safe_path(tmp_path, "src/main.py")
    assert ok == (tmp_path / "src" / "main.py").resolve()

    for bad in (
        "../outside.txt",
        "src/../../outside.txt",
        "/etc/passwd",
        "C:\\Windows\\System32\\cmd.exe",
        "src/main.py\x00.txt",
        ".env",
        ".git/config",
    ):
        with pytest.raises(WorkspaceSecurityError):
            resolve_safe_path(tmp_path, bad)


def test_resolve_safe_path_blocks_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    workspace = tmp_path / "workspace"
    outside.mkdir()
    workspace.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("top-secret", encoding="utf-8")

    link = workspace / "escape_link.txt"
    try:
        os.symlink(secret, link)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this Windows host.")

    with pytest.raises(WorkspaceSecurityError):
        resolve_safe_path(workspace, "escape_link.txt")


def test_apply_approved_patches_and_unified_diff(tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("x = 1\n", encoding="utf-8")

    diff = generate_unified_diff("app.py", "x = 1\n", "x = 2\n")
    assert "--- a/app.py" in diff
    assert "+++ b/app.py" in diff
    assert "-x = 1" in diff
    assert "+x = 2" in diff

    patch_item = PatchArtifact(
        id="p1",
        task_id="t1",
        file_path="app.py",
        action="modify",
        rationale="Update value",
        original_content="x = 1\n",
        new_content="x = 2\n",
        unified_diff=diff,
    )
    applied = apply_approved_patches(tmp_path, [patch_item])
    assert applied == ["app.py"]
    assert target.read_text(encoding="utf-8") == "x = 2\n"


def test_validate_test_command_allowlist() -> None:
    assert validate_test_command("pytest -q") == ["pytest", "-q"]
    assert validate_test_command("python -m pytest") == ["python", "-m", "pytest"]
    assert validate_test_command("uv run pytest") == ["uv", "run", "pytest"]
    assert validate_test_command("npm test") == ["npm", "test"]

    for bad in ("pytest && rm -rf /", "bash -c ls", "python script.py", "pytest; whoami"):
        with pytest.raises(SandboxCommandError):
            validate_test_command(bad)


def test_docker_sandbox_command_and_mocked_execution(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("GROQ_API_KEY=secret", encoding="utf-8")
    (tmp_path / "test_sample.py").write_text("def test_ok(): assert True\n", encoding="utf-8")

    settings = Settings()
    cmd = build_docker_command(tmp_path, ["pytest"], settings, container_name="sbx_test")
    assert "--network=none" in cmd
    assert "--read-only" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges:true" in cmd
    assert "65534:65534" in cmd
    assert "sbx_test" in cmd
    assert "PYTHONPATH=/workspace" in cmd
    mount_arg = next(arg for arg in cmd if arg.endswith(":/workspace:rw"))
    assert "\\" not in mount_arg

    runner = DockerSandboxRunner(settings)
    with patch("backend.security.sandbox.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout="1 passed in 0.05s\n", stderr=""
        )
        res = runner.run_tests(tmp_path, "pytest")
        assert res.sandbox_mode == "docker"
        assert res.passed is True
        assert "1 passed" in res.stdout

    with patch(
        "backend.security.sandbox.subprocess.run",
        side_effect=[
            subprocess.TimeoutExpired(cmd=cmd, timeout=60, output=b"partial out", stderr=b"err"),
            subprocess.CompletedProcess(args=["docker", "rm", "-f"], returncode=0),
        ],
    ) as mock_timeout:
        res_timeout = runner.run_tests(tmp_path, "pytest")
        assert res_timeout.sandbox_mode == "docker"
        assert res_timeout.passed is False
        assert res_timeout.exit_code == 124
        assert "partial out" in res_timeout.stdout
        assert "timed out" in res_timeout.stderr
        assert mock_timeout.call_count == 2

    with patch("backend.security.sandbox.subprocess.run", side_effect=FileNotFoundError()):
        res_missing = runner.run_tests(tmp_path, "pytest")
        assert res_missing.sandbox_mode == "unavailable"
        assert res_missing.passed is False


def test_sandbox_copy_blocks_nested_symlink(tmp_path):
    import pytest

    from backend.security.sandbox import _copy_workspace_for_sandbox

    source = tmp_path / "source"
    destination = tmp_path / "destination"
    nested = source / "nested"
    nested.mkdir(parents=True)
    destination.mkdir()

    private_file = tmp_path / "private.txt"
    private_file.write_text("private test data")
    (nested / "safe.txt").write_text("safe")

    try:
        (nested / "link.txt").symlink_to(private_file)
    except OSError:
        pytest.skip("Symlinks unavailable on this system")

    _copy_workspace_for_sandbox(source, destination)

    assert (destination / "nested" / "safe.txt").is_file()
    assert not (destination / "nested" / "link.txt").exists()
    assert not (destination / "nested" / "link.txt").is_symlink()
