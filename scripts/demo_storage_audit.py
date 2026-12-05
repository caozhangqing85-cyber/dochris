#!/usr/bin/env python3
"""Replay a synthetic storage audit through the real CLI, without cloud keys."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def snapshot(root: Path) -> dict[str, str]:
    """Include directories as well as file bytes to catch accidental writes."""
    return {
        path.relative_to(root).as_posix(): (
            "directory" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
        )
        for path in sorted(root.rglob("*"))
    }


def main() -> int:
    repo = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="dochris-storage-audit-") as temporary:
        sandbox = Path(temporary)
        workspace = sandbox / "workspace"
        shutil.copytree(repo / "examples/storage-audit", workspace)
        before = snapshot(workspace)
        env = {
            key: value
            for key, value in os.environ.items()
            if key in {"PATH", "LANG", "LC_ALL", "SYSTEMROOT"}
        }
        env["PYTHONPATH"] = str(repo / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "dochris",
                "storage",
                "audit",
                "--workspace",
                str(workspace),
                "--json",
                "--check-links",
            ],
            cwd=sandbox,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        # This fixture intentionally has missing/ambiguous links: CLI exit 1 is expected.
        if result.returncode != 1:
            print(result.stderr or result.stdout, file=sys.stderr)
            return 1
        report = json.loads(result.stdout)
        expected = {"ok": 3, "missing": 2, "ambiguous": 1, "skipped": 4}
        if (
            report["links"]["counts"] != expected
            or report["safe_to_migrate"] != 1
            or snapshot(workspace) != before
        ):
            print("Replay failed: report differs or input tree changed", file=sys.stderr)
            return 1
        # A stable report should not retain a machine-specific temporary directory.
        report["workspace"] = "<synthetic-workspace>"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print(
            "PASS: real CLI, no cloud keys, expected findings, unchanged input tree",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
