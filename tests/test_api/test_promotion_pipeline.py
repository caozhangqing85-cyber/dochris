"""从真实编译产物到 Wiki、精选和临时 Obsidian 库的离线回归。"""

import argparse
import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dochris.cli.cli_review import cmd_promote
from dochris.manifest import create_manifest, get_manifest, update_manifest_status
from dochris.promote import promote_to_curated, promote_to_wiki
from dochris.quality.quality_gate import check_pollution
from dochris.workers.compiler_worker import CompilerWorker

pytestmark = pytest.mark.fast


@pytest.fixture
def compiled_doc(tmp_workspace: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ws = tmp_workspace
    vault = ws / "vault"
    vault.mkdir()
    monkeypatch.chdir(ws)
    monkeypatch.setenv("WORKSPACE", str(ws))
    monkeypatch.setenv("OBSIDIAN_VAULTS", str(vault))
    monkeypatch.setenv("INDEX_RAW_CHUNKS", "false")
    monkeypatch.setenv("MIN_QUALITY_SCORE", "85")
    create_manifest(
        ws, "SRC-0001", "读书笔记.md", "article", ws / "读书笔记.md", "raw/读书笔记.md", "hash1"
    )
    worker = CompilerWorker(workspace=ws, enable_fallback=False)
    monkeypatch.setattr(worker, "_embed_to_vector_store", lambda *_: None)
    result = {
        "one_line": "读书摘要",
        "concepts": [{"name": "RAG 评测", "explanation": "区分检索失败和生成失败"}],
    }
    asyncio.run(worker._save_result("SRC-0001", result, quality_score=95))
    return ws


@pytest.mark.parametrize("via_curated", [False, True])
def test_cli_promotes_reviewed_summary_to_vault(compiled_doc: Path, via_curated: bool) -> None:
    ws = compiled_doc
    steps = ["wiki", "curated", "obsidian"] if via_curated else ["wiki", "obsidian"]
    for target in steps:
        assert cmd_promote(argparse.Namespace(src_id="SRC-0001", to=target)) == 0
    note = ws / "vault/06-知识库/读书笔记.md"
    assert "读书摘要" in note.read_text(encoding="utf-8")
    assert get_manifest(ws, "SRC-0001")["promoted_to"] == "obsidian:06-知识库/读书笔记.md"


def test_cli_preserves_first_review_gate(compiled_doc: Path) -> None:
    update_manifest_status(compiled_doc, "SRC-0001", "compiled", quality_score=20)
    for target in ("wiki", "curated", "obsidian"):
        assert cmd_promote(argparse.Namespace(src_id="SRC-0001", to=target)) == 1
    assert get_manifest(compiled_doc, "SRC-0001")["status"] == "compiled"
    assert not list((compiled_doc / "vault").rglob("*.md"))


def test_curated_preview_and_copy_match_compiler_filenames(
    compiled_doc: Path, client: TestClient
) -> None:
    url = "/api/v1/promote/SRC-0001"
    assert client.post(url, json={"target": "wiki"}).json()["success"]
    preview = client.post(f"{url}/preview", json={"target": "curated"}).json()
    assert preview["blockers"] == []
    planned = {change["path"] for change in preview["changes"]}
    assert planned == {"curated/promoted/SRC-0001.md", "curated/promoted/RAG_评测.md"}
    assert client.post(url, json={"target": "curated"}).json()["success"]
    for path in planned:
        assert (compiled_doc / path).is_file()


def test_quality_report_accepts_only_promoted_sources(compiled_doc: Path) -> None:
    assert promote_to_wiki(compiled_doc, "SRC-0001")
    assert not check_pollution(compiled_doc)["polluted"]
    rogue = compiled_doc / "wiki/summaries/SRC-9999.md"
    rogue.write_text("未知文档", encoding="utf-8")
    assert check_pollution(compiled_doc)["polluted_files"] == ["wiki/summaries/SRC-9999.md"]


def test_concept_alone_cannot_promote_missing_summary(compiled_doc: Path) -> None:
    assert promote_to_wiki(compiled_doc, "SRC-0001")
    (compiled_doc / "wiki/summaries/SRC-0001.md").unlink()
    (compiled_doc / "wiki/concepts/RAG 评测.md").write_text("独立概念", encoding="utf-8")
    assert not promote_to_curated(compiled_doc, "SRC-0001")
    assert get_manifest(compiled_doc, "SRC-0001")["status"] == "promoted_to_wiki"
    assert not list((compiled_doc / "curated/promoted").iterdir())


def test_title_alias_cannot_select_another_source(compiled_doc: Path) -> None:
    ws = compiled_doc
    create_manifest(ws, "SRC-0002", "SRC-0001.md", "article", ws / "other.md", "raw/other.md", "h2")
    update_manifest_status(ws, "SRC-0002", "compiled", quality_score=95, summary={"one_line": "B"})
    assert not promote_to_wiki(ws, "SRC-0002")
    assert not list((ws / "wiki/summaries").iterdir())


def test_promote_prefers_concept_owned_by_this_source(compiled_doc: Path) -> None:
    ws = compiled_doc
    owned = "RAG_评测_SRC-0001.md"
    (ws / "outputs/concepts" / owned).write_text("本篇的解释", encoding="utf-8")
    assert promote_to_wiki(ws, "SRC-0001")
    assert not check_pollution(ws)["polluted"]
    assert promote_to_curated(ws, "SRC-0001")
    assert (ws / "curated/promoted" / owned).read_text(encoding="utf-8") == "本篇的解释"
    assert not (ws / "curated/promoted/RAG_评测.md").exists()
