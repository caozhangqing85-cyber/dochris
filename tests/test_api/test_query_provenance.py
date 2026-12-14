"""用编译器实际的编号文件和标题软链接布局核对问答来源。"""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from dochris.phases import phase3_query, query_engine, query_utils
from dochris.phases.query_engine import vector_search
from dochris.settings import reset_settings

pytestmark = pytest.mark.fast


@pytest.fixture
def library(tmp_workspace: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("WORKSPACE", str(tmp_workspace))
    monkeypatch.setenv("MIN_QUALITY_SCORE", "80")
    reset_settings()
    for module in (query_utils, query_engine):
        monkeypatch.setattr(module, "MANIFESTS_PATH", tmp_workspace / "manifests/sources")
    for module in (phase3_query, query_engine):
        monkeypatch.setattr(module, "create_query_provider", lambda _logger: None)
    monkeypatch.setattr(query_utils, "_manifest_index_cache", None)
    for layer in ("wiki", "outputs"):
        for channel in ("summaries", "concepts"):
            attr = f"{layer}_{channel}_path".upper()
            monkeypatch.setattr(query_engine, attr, tmp_workspace / layer / channel)
    monkeypatch.setattr(query_engine, "vector_search", lambda *_args, **_kwargs: [])
    return tmp_workspace


def _add_manifest(root: Path, src_id: str, title: str, **fields) -> None:
    path = root / "manifests/sources" / f"{src_id}.json"
    path.write_text(json.dumps({"id": src_id, "title": title, **fields}), encoding="utf-8")


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("rerank", [False, True])
def test_query_cites_one_document_for_summary_and_alias(
    client, library, monkeypatch, stream, rerank
):
    source_hash = "a" * 64
    _add_manifest(library, "SRC-0001", "太空手册.md", status="compiled", content_hash=source_hash)
    summary = library / "outputs/summaries/SRC-0001.md"
    summary.write_text("# 太空手册\n\n## Key Points\n- 月球绕地球运行", encoding="utf-8")
    (summary.parent / "太空手册.md").symlink_to(summary)

    async def answer(*_args, context):
        assert "月球绕地球运行" in context
        return "月球绕地球运行 [S1]"

    async def chunks(*args, context):
        yield await answer(*args, context=context)

    for module in (phase3_query, query_engine):
        monkeypatch.setattr(module, "create_query_provider", lambda _logger: object())
    monkeypatch.setattr(phase3_query, "generate_answer_async", answer)
    monkeypatch.setattr(query_engine, "generate_answer_stream_async", chunks)
    endpoint = "/api/v1/query/stream" if stream else "/api/v1/query"
    response = client.get(endpoint, params={"q": "月球", "rerank": rerank})
    assert response.status_code == 200
    if stream:
        events = {
            name: json.loads(data)
            for block in response.text.strip().split("\n\n")
            for name, data in [block.removeprefix("event: ").split("\ndata: ", 1)]
            if name in {"retrieval", "done"}
        }
        result = {**events["retrieval"], **events["done"]}
    else:
        result = response.json()

    [hit] = result["summaries"]
    assert hit["title"] == "太空手册"
    assert hit["file_path"] == "outputs/summaries/SRC-0001.md"
    [citation] = result["citations"]
    assert citation["ref"] == "S1"
    assert citation["manifest_id"] == hit["manifest_id"] == "SRC-0001"
    assert citation["source"] == hit["source"] == "outputs"
    assert citation["source_hash"] == hit["source_hash"] == source_hash
    assert citation["text_hash"] != source_hash


def test_quality_reset_hides_compiled_files_and_manifest_fallback(client, library):
    _add_manifest(
        library,
        "SRC-0002",
        "活动室",
        status="compiled",
        quality_score=50,
        content_hash="b" * 64,
        compiled_summary={"concepts": [{"name": "设备", "explanation": "投影转接线"}]},
    )
    (library / "outputs/summaries/SRC-0002.md").write_text(
        "# 活动室\n## Key Points\n- 投影转接线", encoding="utf-8"
    )
    (library / "outputs/concepts/设备.md").write_text("# 设备\n投影转接线", encoding="utf-8")
    assert query_engine.search_summaries("投影转接线")
    assert query_engine.search_concepts("投影转接线")
    assert client.post("/api/v1/quality/reset").json()["reset_count"] == 1
    result = client.get("/api/v1/query", params={"q": "投影转接线"}).json()
    assert result["summaries"] == result["concepts"] == result["citations"] == []


@pytest.mark.parametrize("promote", [False, True])
def test_cleaned_source_cannot_return_as_legacy_hit(client, library, monkeypatch, promote):
    from dochris.cli.cli_clean import _clean_failed_manifests
    from dochris.manifest import create_manifest, update_manifest_status
    from dochris.promote import promote_to_wiki
    from dochris.workers.compiler_worker import CompilerWorker

    create_manifest(
        library, "SRC-0002", "活动室随手记", "article", library / "原文.md", "raw/原文.md", "h2"
    )
    worker = CompilerWorker(workspace=library, enable_fallback=False)
    monkeypatch.setattr(worker, "_embed_to_vector_store", lambda *_: None)
    result = {
        "one_line": "投影转接线在服务台",
        "concepts": [{"name": "设备保管", "explanation": "投影转接线在服务台"}],
    }
    asyncio.run(worker._save_result("SRC-0002", result, quality_score=95))
    if promote:
        assert promote_to_wiki(library, "SRC-0002")
    assert query_engine.search_summaries("投影转接线")
    assert query_engine.search_concepts("投影转接线")

    update_manifest_status(library, "SRC-0002", "failed")
    assert _clean_failed_manifests(library) == 1
    assert (library / "outputs/summaries/活动室随手记.md").is_symlink()
    assert (library / "outputs/concepts/设备保管.md").is_file()
    for query in ("投影转接线", "活动室随手记", "设备保管"):
        response = client.get("/api/v1/query", params={"q": query})
        assert response.status_code == 200
        data = response.json()
        assert data["summaries"] == data["concepts"] == data["citations"] == []

    # 编号相似的手写笔记，未关联清单，也没有编译器的章节结构。
    (library / "outputs/summaries/SRC-0001.md").write_text(
        "# 借阅笔记\n## Key Points\n- 纸质书", encoding="utf-8"
    )
    [manual] = query_engine.search_summaries("纸质书")
    assert manual["manifest_id"] is None


@pytest.mark.parametrize("status", ["failed", "compile_failed", "compiling", "ingested"])
def test_unavailable_source_does_not_displace_legacy_hit(library, status):
    _add_manifest(library, "SRC-0001", "轨道", status=status)
    summaries = library / "wiki/summaries"
    (summaries / "SRC-0001.md").write_text("# 轨道\n## Key Points\n- 轨道轨道", encoding="utf-8")
    (summaries / "手册.md").write_text("# 月球\n## Key Points\n- 轨道", encoding="utf-8")
    [legacy] = query_engine.search_summaries("轨道", top_k=1)
    assert legacy["title"] == "手册"
    assert legacy["manifest_id"] is None
    assert not legacy.get("source_hash")


def test_reused_id_cannot_claim_old_title_or_compiled_summary(library):
    _add_manifest(
        library,
        "SRC-0001",
        "新手册",
        status="compiled",
        content_hash="c" * 64,
        compiled_summary={"one_line": "新手册的内容"},
    )
    old = "# 旧手册的内容\n## Key Points\n- 月球轨道"
    for layer in ("wiki", "outputs"):
        summary = library / layer / "summaries/SRC-0001.md"
        summary.write_text(old, encoding="utf-8")
    (summary.parent / "旧手册.md").symlink_to(summary)
    assert query_engine.search_summaries("月球轨道") == []
    assert query_engine.search_summaries("旧手册") == []


def test_current_alias_wins_over_leftover_symlink(library):
    _add_manifest(library, "SRC-0001", "新手册", status="compiled")
    summary = library / "outputs/summaries/SRC-0001.md"
    summary.write_text("# 一句话\n## Key Points\n- 月球轨道", encoding="utf-8")
    old = summary.parent / "旧手册.md"
    old.symlink_to(summary)
    assert query_engine.search_summaries("月球轨道") == []
    (summary.parent / "新手册.md").symlink_to(summary)
    [hit] = query_engine.search_summaries("月球轨道")
    assert hit["title"] == "新手册"


@pytest.mark.parametrize("backend", ["chromadb", "faiss"])
def test_stale_vectors_cannot_claim_reused_or_unavailable_sources(library, monkeypatch, backend):
    monkeypatch.setenv("VECTOR_STORE", backend)
    reset_settings()
    _add_manifest(library, "SRC-0001", "手册", status="failed")
    _add_manifest(library, "SRC-0002", "新文档", status="compiled", content_hash="d" * 64)
    rows = [
        {"id": "SRC-0003_summary", "metadata": {"source": "SRC-0003", "title": "已清理资料"}},
        {"id": "SRC-0001_summary", "metadata": {"source": "SRC-0001", "title": "手册"}},
        {"id": "SRC-0002_chunk_0001", "metadata": {"source": "SRC-0002", "title": "旧文档"}},
        {"id": "SRC-0002_chunk_0002", "metadata": {"source": "SRC-0002", "source_hash": "旧版本"}},
        {"id": "SRC-0002_summary", "metadata": {"source": "SRC-0002", "title": "新文档"}},
    ]
    store = SimpleNamespace(list_collections=lambda: ["summaries"], query=lambda **kwargs: rows)
    monkeypatch.setattr(query_engine, "get_vector_store", lambda: store)
    chroma_rows = {
        "ids": [[item["id"] for item in rows]],
        "metadatas": [[item["metadata"] for item in rows]],
        "documents": [["文档"] * len(rows)],
        "distances": [[0.1] * len(rows)],
    }
    collection = SimpleNamespace(count=lambda: len(rows), query=lambda **kwargs: chroma_rows)
    chroma = SimpleNamespace(list_collections=lambda: [collection])
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace())
    monkeypatch.setattr(query_engine, "_chromadb_client_cache", chroma)
    [hit] = vector_search("文档", raise_on_error=True)
    assert hit["manifest_id"] == "SRC-0002"
    assert hit["source_hash"] == "d" * 64
    assert hit["text"] == ("文档" if backend == "chromadb" else "")


def test_source_map_refreshes_after_ingest_and_delete(library):
    _add_manifest(library, "SRC-0001", "旧手册")
    assert query_utils._get_manifest_id("wiki/summaries/旧手册.md") == "SRC-0001"
    _add_manifest(library, "SRC-0002", "新手册")
    assert query_utils._get_manifest_id("wiki/summaries/新手册.md") == "SRC-0002"
    (library / "manifests/sources/SRC-0001.json").unlink()
    assert query_utils._get_manifest_id("wiki/summaries/旧手册.md") is None


def test_promoted_summaries_with_same_title_keep_distinct_ids(library):
    for src_id in ("SRC-0001", "SRC-0002"):
        _add_manifest(library, src_id, "同名文档")
        path = library / "wiki/summaries" / f"{src_id}.md"
        path.write_text(f"# 资料 {src_id}\n## Key Points\n- 证据", encoding="utf-8")

    hits = query_engine.search_summaries("证据")
    assert {item["manifest_id"] for item in hits} == {"SRC-0001", "SRC-0002"}
    assert query_utils._get_manifest_id("wiki/summaries/同名文档.md") is None


def test_alias_is_searchable_by_id_and_title_but_cannot_override_a_source_id(library):
    _add_manifest(library, "SRC-0001", "月球指南")
    _add_manifest(library, "SRC-0002", "SRC-0001.md")
    summary = library / "outputs/summaries/SRC-0001.md"
    summary.write_text("# 太空手册\n## Key Points\n- 轨道", encoding="utf-8")
    (summary.parent / "月球指南.md").symlink_to(summary)
    for query in ("SRC-0001", "月球指南"):
        [hit] = query_engine.search_summaries(query)
        assert hit["manifest_id"] == "SRC-0001"
        assert hit["title"] == "月球指南"


def test_source_specific_concepts_remain_searchable_across_same_name(library):
    for src_id in ("SRC-0001", "SRC-0002"):
        manifest = {"id": src_id, "compiled_summary": {"concepts": [{"name": "云 服务"}]}}
        path = library / "manifests/sources" / f"{src_id}.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
    concepts = library / "outputs/concepts"
    (concepts / "云_服务.md").write_text("# 云 服务\n计算资源", encoding="utf-8")
    (concepts / "云_服务_SRC-0002.md").write_text("# 云 服务\n弹性伸缩", encoding="utf-8")

    [specific] = query_engine.search_concepts("弹性伸缩")
    assert specific["manifest_id"] == "SRC-0002"
    [ambiguous] = query_engine.search_concepts("计算资源")
    assert ambiguous["manifest_id"] is None


def test_atomic_manifest_replacement_updates_legacy_titles(library):
    _add_manifest(library, "SRC-0001", "旧标题")
    assert query_utils._get_manifest_id("wiki/summaries/旧标题.md") == "SRC-0001"
    staged = library / "new.json"
    staged.write_text(json.dumps({"id": "SRC-0001", "title": "新标题"}), encoding="utf-8")
    staged.replace(library / "manifests/sources/SRC-0001.json")
    assert query_utils._get_manifest_id("wiki/summaries/新标题.md") == "SRC-0001"
    assert query_utils._get_manifest_id("wiki/summaries/旧标题.md") is None


def test_summary_evidence_survives_rerank_and_changes_citation_hash():
    summary = {"title": "太空手册", "content": "月球绕地球运行", "manifest_id": "SRC-0001"}
    context, refs = query_engine.build_answer_context([], [summary], [])
    assert "月球绕地球运行" in context
    assert refs["S1"].manifest_id == "SRC-0001"

    def fingerprint(point):
        structured = {"title": "手册", "one_line": "轨道", "key_points": [point]}
        _, sources = query_engine.build_answer_context([], [structured], [])
        return sources["S1"].text_hash

    assert fingerprint("月球") != fingerprint("地球")


@pytest.mark.parametrize("stream", [False, True])
def test_no_hit_survives_invalid_manifest_shapes(client, library, stream):
    sources = library / "manifests/sources"
    for index, record in enumerate(([], None, "损坏", 52), 1):
        (sources / f"SRC-{index:04}.json").write_text(json.dumps(record), encoding="utf-8")

    endpoint = "/api/v1/query/stream" if stream else "/api/v1/query"
    response = client.get(endpoint, params={"q": "暂无此内容", "mode": "concept"})
    assert response.status_code == 200
    if stream:
        assert "event: error" not in response.text
        assert "event: done" in response.text
        assert "未找到相关内容" in response.text
    else:
        assert response.json()["concepts"] == []


def test_manifest_fallback_rejects_invalid_fields_but_keeps_valid_concepts(client, library):
    sources = library / "manifests/sources"
    malformed = [
        {"id": ["SRC-0001"]},
        {"id": "SRC-0003"},
        {"status": []},
        {"type": None},
        {"content_hash": {}},
        {"trust_level": 3},
        {"compiled_summary": {"concepts": "错误"}},
        {"compiled_summary": []},
    ]
    for index, overrides in enumerate(malformed, 1):
        src_id = f"SRC-{index:04}"
        record = {"id": src_id, "compiled_summary": {"concepts": ["错误"]}, **overrides}
        (sources / f"{src_id}.json").write_text(json.dumps(record), encoding="utf-8")
    valid = {
        "id": "SRC-0010",
        "compiled_summary": {
            "concepts": [
                {"name": ["错误"]},
                {"name": "错误说明", "explanation": {"menu": "错误"}},
                {"name": "月球", "explanation": "地球的天然卫星"},
                "火星",
            ]
        },
    }
    (sources / "SRC-0010.json").write_text(json.dumps(valid), encoding="utf-8")

    def query(term):
        response = client.get("/api/v1/query", params={"q": term, "mode": "concept"})
        assert response.status_code == 200
        return response.json()["concepts"]

    assert query("错误") == []
    [moon] = query("卫星")
    assert (moon["title"], moon["manifest_id"]) == ("月球", "SRC-0010")
    [mars] = query("火星")
    assert (mars["title"], mars["manifest_id"]) == ("火星", "SRC-0010")


def test_damaged_manifest_cannot_claim_a_summary_or_mask_a_valid_title(library):
    broken = {"id": "SRC-0001", "status": [], "title": "月球指南"}
    path = library / "manifests/sources/SRC-0001.json"
    path.write_text(json.dumps(broken), encoding="utf-8")
    _add_manifest(library, "SRC-0002", "月球指南")

    assert query_utils._get_manifest_id("wiki/summaries/SRC-0001.md") is None
    assert query_utils._get_manifest_id("wiki/summaries/月球指南.md") == "SRC-0002"
