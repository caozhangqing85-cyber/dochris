"""Synthetic, deterministic contracts for read-only local link audits."""

from __future__ import annotations

import json
import os
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import pytest

from dochris.cli.cli_storage import cmd_storage
from dochris.storage.link_audit import audit_links
from dochris.storage.migration import StorageMigrationError, audit_storage

pytestmark = pytest.mark.fast


def _note(root: Path, relative: str, text: str = "# Synthetic note\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_link_findings_are_explainable_and_stable(tmp_path: Path) -> None:
    _note(tmp_path, "wiki/concepts/Known.md")
    _note(tmp_path, "wiki/concepts/Shared.md")
    _note(tmp_path, "outputs/concepts/Shared.md")
    _note(
        tmp_path,
        "wiki/summaries/Review.md",
        "[[Known|label]] [[Known#Not-checked]]\n"
        "[[Missing]] [[Shared]]\n"
        "[local](../concepts/Known.md) [gone](absent.md)\n"
        "[web](https://example.invalid/x) [anchor](#local)\n"
        "[escape](../../../outside.md) [encoded](%2Fetc%2Fpasswd.md)\n"
        '[complex](Known.md "title") `[[Inline example]]`\n'
        "```markdown\n[[Not a real link]]\n```\n"
        "~~~\n[[Also not real]]\n~~~\n"
        "[[wiki/concepts/Known]] [bad](%00.md)\n",
    )
    report = audit_links(tmp_path)
    rows = report["findings"]
    assert [(item["target"], item["status"]) for item in rows] == [
        ("Known|label", "ok"),
        ("Known#Not-checked", "ok"),
        ("Missing", "missing"),
        ("Shared", "ambiguous"),
        ("../concepts/Known.md", "ok"),
        ("absent.md", "missing"),
        ("https://example.invalid/x", "skipped"),
        ("#local", "skipped"),
        ("../../../outside.md", "skipped"),
        ("%2Fetc%2Fpasswd.md", "skipped"),
        ('Known.md "title"', "skipped"),
        ("Inline example", "skipped"),
        ("wiki/concepts/Known", "ok"),
        ("%00.md", "skipped"),
    ]
    assert rows[0]["source"] == "wiki/summaries/Review.md"
    assert rows[2]["line"] == 2
    assert report["counts"] == {"ok": 4, "missing": 2, "ambiguous": 1, "skipped": 7}
    assert report == audit_links(tmp_path)


@pytest.mark.parametrize("kind", ["file", "directory", "parent", "broken"])
def test_scan_symlinks_are_rejected_before_legacy_hashing(tmp_path: Path, kind: str) -> None:
    workspace = tmp_path / "workspace"
    root = workspace / "wiki/concepts"
    root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    _note(outside, "Secret.md", "Synthetic external content, must not be read")
    if kind == "file":
        (root / "Alias.md").symlink_to(outside / "Secret.md")
    elif kind == "directory":
        (root / "alias-dir").symlink_to(outside, target_is_directory=True)
    elif kind == "parent":
        root.rmdir()
        root.parent.rmdir()
        (workspace / "wiki").symlink_to(outside, target_is_directory=True)
    else:
        (root / "Broken.md").symlink_to(outside / "Absent.md")
    with patch("dochris.cli.cli_storage.audit_storage") as duplicate_audit:
        result = cmd_storage(
            Namespace(
                storage_command="audit", workspace=str(workspace), json=True, check_links=True
            )
        )
    assert result != 0
    duplicate_audit.assert_not_called()


def test_invalid_utf8_fails_instead_of_reporting_clean(tmp_path: Path) -> None:
    path = _note(tmp_path, "wiki/concepts/Bad.md")
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(UnicodeError):
        audit_links(tmp_path)
    with patch("dochris.cli.cli_storage.audit_storage") as duplicate_audit:
        result = cmd_storage(
            Namespace(storage_command="audit", workspace=str(tmp_path), json=True, check_links=True)
        )
    assert result != 0
    duplicate_audit.assert_not_called()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO is unavailable on this platform")
def test_non_regular_markdown_is_rejected_without_opening(tmp_path: Path) -> None:
    root = tmp_path / "wiki/concepts"
    root.mkdir(parents=True)
    os.mkfifo(root / "Pipe.md")
    with pytest.raises(StorageMigrationError, match="非常规文件"):
        audit_links(tmp_path)


def test_non_directory_scope_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki/concepts").write_text("not a directory", encoding="utf-8")
    with pytest.raises(StorageMigrationError, match="无效知识目录"):
        audit_links(tmp_path)


def test_single_and_double_backtick_code_spans_are_skipped(tmp_path: Path) -> None:
    _note(
        tmp_path,
        "wiki/concepts/Example.md",
        "`[[Single]]` ``[[Double]]`` ``some ` [[Nested]] code`` [[Real missing]]\n",
    )
    findings = audit_links(tmp_path)["findings"]
    assert [(item["target"], item["status"]) for item in findings] == [
        ("Single", "skipped"),
        ("Double", "skipped"),
        ("Nested", "skipped"),
        ("Real missing", "missing"),
    ]


def test_link_target_outside_scan_scope_is_not_read(tmp_path: Path) -> None:
    _note(tmp_path, "wiki/summaries/Review.md", "[outside](../../external.md)\n")
    external = tmp_path / "external.md"
    external.symlink_to(tmp_path.parent / "not-readable.md")
    assert audit_links(tmp_path)["findings"][0]["reason"] == "outside_workspace"


@pytest.mark.parametrize("absolute", [False, True])
def test_internal_file_alias_reaches_legacy_duplicate_audit(
    tmp_path: Path, capsys, absolute: bool
) -> None:
    original = _note(tmp_path, "wiki/concepts/Known.md", "# Synthetic internal note\n")
    alias = tmp_path / "outputs/summaries/Alias.md"
    alias.parent.mkdir(parents=True)
    alias.symlink_to(original if absolute else Path("../../wiki/concepts/Known.md"))
    with patch("dochris.cli.cli_storage.audit_storage", wraps=audit_storage) as duplicate_audit:
        result = cmd_storage(
            Namespace(storage_command="audit", workspace=str(tmp_path), json=True, check_links=True)
        )
    assert result == 0
    duplicate_audit.assert_called_once_with(tmp_path)
    report = json.loads(capsys.readouterr().out)
    assert report["scanned_files"] == 2
    assert report["retained"][0]["kind"] == "symlink_alias"
    assert report["links"]["scanned_files"] == 2
    assert alias.is_symlink()
    assert original.read_text(encoding="utf-8") == "# Synthetic internal note\n"


@pytest.mark.parametrize("kind", ["internal_directory", "nonregular_target"])
def test_unsafe_internal_alias_never_reaches_legacy_hashing(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "wiki/concepts"
    root.mkdir(parents=True)
    if kind == "internal_directory":
        destination = tmp_path / "raw"
        destination.mkdir()
        (root / "Alias").symlink_to(destination, target_is_directory=True)
    else:
        if not hasattr(os, "mkfifo"):
            pytest.skip("FIFO is unavailable on this platform")
        destination = tmp_path / "Pipe"
        os.mkfifo(destination)
        (root / "Alias.md").symlink_to(destination)
    with patch("dochris.cli.cli_storage.audit_storage") as duplicate_audit:
        result = cmd_storage(
            Namespace(storage_command="audit", workspace=str(tmp_path), json=True, check_links=True)
        )
    assert result != 0
    duplicate_audit.assert_not_called()
