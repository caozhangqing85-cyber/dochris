"""Conservative, read-only local Markdown link checks (no settings or network)."""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from dochris.storage.migration import StorageMigrationError

_DIRECTORIES = ("outputs/concepts", "outputs/summaries", "wiki/concepts", "wiki/summaries")
_LINK = re.compile(r"\[\[([^\]\n]+)\]\]|!?\[[^\]\n]*\]\(([^)\n]*)\)")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def _inside(path: Path, workspace: Path) -> bool:
    return path.resolve().is_relative_to(workspace)


def _scan_files(workspace: Path) -> list[Path]:
    """Allow contained file aliases; preflight before legacy duplicate hashing."""
    files: list[Path] = []

    def fail(error: OSError) -> None:
        raise error

    for relative in _DIRECTORIES:
        root = workspace / relative
        # Check parents too: wiki itself might be an escaping directory symlink.
        for component in (root.parent, root):
            if component.is_symlink():
                raise StorageMigrationError(f"链接审计拒绝知识目录软链: {relative}")
        if not root.exists():
            continue
        if not root.is_dir() or not _inside(root, workspace):
            raise StorageMigrationError(f"无效知识目录: {relative}")
        for directory, dirs, names in os.walk(root, followlinks=False, onerror=fail):
            for name in sorted(dirs + names):
                path = Path(directory) / name
                if path.is_symlink():
                    target = path.resolve(strict=True)
                    if name in dirs or not target.is_relative_to(workspace) or not target.is_file():
                        raise StorageMigrationError(
                            f"链接审计拒绝目录、越界或非常规文件软链: "
                            f"{path.relative_to(workspace).as_posix()}"
                        )
            for name in names:
                if name.endswith(".md"):
                    path = Path(directory) / name
                    if not path.is_file():
                        raise StorageMigrationError(
                            f"链接审计拒绝非常规文件: {path.relative_to(workspace).as_posix()}"
                        )
                    files.append(path)
    return sorted(files, key=lambda path: path.relative_to(workspace).as_posix())


def _target_status(
    target: str, *, wiki: bool, source: Path, workspace: Path, files: list[Path]
) -> tuple[str, str]:
    if not target or target.startswith("#"):
        return "skipped", "anchor_only"
    if _SCHEME.match(target) or target.startswith("//"):
        return "skipped", "external_or_uri"
    if any(char in target for char in ("\\", "?", "(", ")", "<", ">", "\x00")):
        return "skipped", "unsupported_syntax"
    file_part = unquote(target.split("#", 1)[0])
    if "\x00" in file_part or "\\" in file_part:
        return "skipped", "unsupported_syntax"
    if not file_part:
        return "skipped", "anchor_only"
    if Path(file_part).is_absolute():
        return "skipped", "outside_workspace"
    if wiki:
        if Path(file_part).suffix not in ("", ".md"):
            return "skipped", "unsupported_file_type"
        name = file_part if file_part.endswith(".md") else f"{file_part}.md"
        if "/" not in file_part:
            matches = [path for path in files if path.name == name]
            if len(matches) > 1:
                return "ambiguous", "multiple_note_targets"
            return ("ok", "file_exists") if matches else ("missing", "note_not_found")
        candidate = workspace / name
    else:
        if Path(file_part).suffix != ".md":
            return "skipped", "unsupported_file_type"
        candidate = source.parent / file_part
    if not _inside(candidate, workspace):
        return "skipped", "outside_workspace"
    return ("ok", "file_exists") if candidate.is_file() else ("missing", "file_not_found")


def _inline_code_spans(line: str) -> list[tuple[int, int]]:
    """Pair equal-length backtick runs, including double-backtick code spans."""
    tokens = list(re.finditer(r"`+", line))
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(tokens):
        opening = tokens[index]
        closing = next(
            (
                position
                for position in range(index + 1, len(tokens))
                if len(tokens[position][0]) == len(opening[0])
            ),
            None,
        )
        if closing is None:
            index += 1
        else:
            spans.append((opening.start(), tokens[closing].end()))
            index = closing + 1
    return spans


def audit_links(workspace: Path | str) -> dict[str, Any]:
    """Check limited link syntax, following only contained regular-file aliases."""
    root = Path(workspace).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise StorageMigrationError("工作区必须是已存在的目录")
    files = _scan_files(root)
    findings: list[dict[str, Any]] = []
    for source in files:
        text = source.read_text(encoding="utf-8")
        fence: tuple[str, int] | None = None
        for number, line in enumerate(text.splitlines(), 1):
            marker = _FENCE.match(line)
            if marker:
                token = marker[1]
                if fence is None:
                    fence = (token[0], len(token))
                elif (
                    token[0] == fence[0]
                    and len(token) >= fence[1]
                    and not line[marker.end() :].strip()
                ):
                    fence = None
                continue
            if fence is not None:
                continue
            code_spans = _inline_code_spans(line)
            for match in _LINK.finditer(line):
                wiki = match[1] is not None
                original = match[1] if wiki else match[2]
                assert original is not None
                target = original.split("|", 1)[0].strip() if wiki else original.strip()
                # Inline code and non-simple destinations are deliberately unsupported.
                inline_code = any(start <= match.start() < end for start, end in code_spans)
                complex_target = not wiki and (bool(re.search(r"\s", target)) or "](" in target)
                if inline_code or complex_target or match[0].startswith("!"):
                    status, reason = "skipped", "unsupported_syntax"
                else:
                    status, reason = _target_status(
                        target, wiki=wiki, source=source, workspace=root, files=files
                    )
                findings.append(
                    {
                        "source": source.relative_to(root).as_posix(),
                        "line": number,
                        "target": original,
                        "status": status,
                        "reason": reason,
                    }
                )
    counts = Counter(item["status"] for item in findings)
    return {
        "schema_version": 1,
        "scope": list(_DIRECTORIES),
        "scanned_files": len(files),
        "counts": {status: counts[status] for status in ("ok", "missing", "ambiguous", "skipped")},
        "findings": findings,
    }
