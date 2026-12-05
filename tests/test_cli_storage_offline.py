"""Real CLI subprocess checks: no credentials, .env reads, writes or hidden success."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]


def _snapshot(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): (
            "directory" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
        )
        for path in sorted(root.rglob("*"))
    }


def _run_cli(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    guard = tmp_path / "guard"
    guard.mkdir(exist_ok=True)
    # Runs before CLI import. Audit-hook failures cannot be hidden by mocked settings.
    (guard / "sitecustomize.py").write_text(
        "import os, sys\n"
        "def audit(event, args):\n"
        "    if event == 'open':\n"
        "        path = args[0]\n"
        "        if isinstance(path, (str, bytes, os.PathLike)) and os.fsdecode(path).endswith('.env'):\n"
        "            raise RuntimeError('TEST: .env read forbidden')\n"
        "    if event == 'socket.connect':\n"
        "        raise RuntimeError('TEST: network forbidden')\n"
        "sys.addaudithook(audit)\n",
        encoding="utf-8",
    )
    env = {
        key: value
        for key, value in os.environ.items()
        if key in {"PATH", "LANG", "LC_ALL", "SYSTEMROOT"}
    }
    env["PYTHONPATH"] = os.pathsep.join((str(guard), str(REPO / "src")))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Deliberately invalid config would fail if default settings were consulted.
    env["WORKSPACE"] = str(tmp_path / "unrelated-default")
    return subprocess.run(
        [sys.executable, "-m", "dochris", *args],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )


def test_real_cli_is_offline_and_preserves_input_tree(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    concepts = workspace / "wiki/concepts"
    concepts.mkdir(parents=True)
    (concepts / "Known.md").write_text("# Known\n", encoding="utf-8")
    (concepts / "Known_1.md").write_text("# Known\n", encoding="utf-8")
    (concepts / "Review.md").write_text("[[Known]] [[Absent]]\n", encoding="utf-8")
    (workspace / ".env").write_text("OPENAI_API_KEY=synthetic-not-a-real-key\n", encoding="utf-8")
    (tmp_path / ".env").write_text("WORKSPACE=/invalid-synthetic-workspace\n", encoding="utf-8")
    before = _snapshot(workspace)
    result = _run_cli(
        tmp_path, "storage", "audit", "--workspace", str(workspace), "--json", "--check-links"
    )
    assert result.returncode == 1, result.stderr + result.stdout
    report = json.loads(result.stdout)
    assert report["safe_to_migrate"] == 1
    assert report["links"]["counts"] == {"ok": 1, "missing": 1, "ambiguous": 0, "skipped": 0}
    assert _snapshot(workspace) == before
    assert not (tmp_path / "unrelated-default").exists()


@pytest.mark.parametrize(
    ("text", "expected_exit"),
    [("[[Missing]]", 1), ("[web](https://example.invalid)", 0), ("# No links", 0)],
)
def test_link_health_exit_status(tmp_path: Path, text: str, expected_exit: int) -> None:
    workspace = tmp_path / "workspace"
    concepts = workspace / "wiki/concepts"
    concepts.mkdir(parents=True)
    (concepts / "Review.md").write_text(text, encoding="utf-8")
    result = _run_cli(
        tmp_path, "storage", "audit", "--workspace", str(workspace), "--json", "--check-links"
    )
    assert result.returncode == expected_exit, result.stderr + result.stdout
    assert "links" in json.loads(result.stdout)


def test_old_explicit_audit_keeps_json_contract(tmp_path: Path) -> None:
    workspace = tmp_path / "empty"
    workspace.mkdir()
    result = _run_cli(tmp_path, "storage", "audit", "--workspace", str(workspace), "--json")
    assert result.returncode == 0, result.stderr + result.stdout
    assert set(json.loads(result.stdout)) == {
        "workspace",
        "scanned_files",
        "safe_to_migrate",
        "retained_aliases",
        "planned_moves",
        "retained",
    }


@pytest.mark.parametrize("problem", ["absent", "file", "encoding"])
def test_real_cli_errors_have_nonzero_process_exit(tmp_path: Path, problem: str) -> None:
    workspace = tmp_path / "workspace"
    if problem == "file":
        workspace.write_text("not a directory", encoding="utf-8")
    elif problem == "encoding":
        (workspace / "wiki/concepts").mkdir(parents=True)
        (workspace / "wiki/concepts/Bad.md").write_bytes(b"\xff")
    result = _run_cli(
        tmp_path, "storage", "audit", "--workspace", str(workspace), "--json", "--check-links"
    )
    assert result.returncode != 0
    assert json.loads(result.stdout)["error"] == "storage_migration_failed"


def test_link_check_requires_explicit_workspace_before_initialization(tmp_path: Path) -> None:
    result = _run_cli(tmp_path, "storage", "audit", "--json", "--check-links")
    assert result.returncode != 0
    assert "--workspace" in result.stderr


def test_fast_path_skips_settings_logging_and_cleanup_import(tmp_path: Path) -> None:
    from unittest.mock import patch

    from dochris.cli.main import main

    with (
        patch("sys.argv", ["kb", "storage", "audit", "--workspace", str(tmp_path), "--json"]),
        patch("dochris.cli.main.get_settings", side_effect=AssertionError("settings initialized")),
        patch("dochris.cli.main._setup_logging", side_effect=AssertionError("logging initialized")),
        patch("atexit.register", side_effect=AssertionError("LLM cleanup registered")),
    ):
        assert main() == 0
