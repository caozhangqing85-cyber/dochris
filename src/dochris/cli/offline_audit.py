"""Parse explicit storage audits before settings, logging or LLM initialization."""

from __future__ import annotations

import argparse


def offline_audit_args(argv: list[str]) -> argparse.Namespace | None:
    """Return only for explicit offline audits; leave other CLI behavior alone."""
    global_parser = argparse.ArgumentParser(add_help=False)
    global_parser.add_argument("--verbose", "-v", action="store_true")
    global_parser.add_argument("--quiet", "-q", action="store_true")
    global_parser.add_argument("--log-format", choices=("text", "json"))
    _, remaining = global_parser.parse_known_args(argv)
    if remaining[:2] != ["storage", "audit"]:
        return None
    explicit = any(arg == "--workspace" or arg.startswith("--workspace=") for arg in remaining)
    if not explicit and "--check-links" not in remaining:
        return None
    parser = argparse.ArgumentParser(prog="kb storage audit", parents=[global_parser])
    parser.add_argument("--workspace", required=True, help="显式工作区；不读取默认配置")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--check-links", action="store_true", help="只读检查本地笔记链接")
    args = parser.parse_args(remaining[2:])
    args.storage_command = "audit"
    return args
