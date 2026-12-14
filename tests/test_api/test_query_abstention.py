"""HTTP 查询只将生成器明确报告的证据不足标为主动拒答。"""

import json

import pytest

from dochris.core import cache
from dochris.phases import phase3_query, query_engine
from dochris.settings import reset_settings

pytestmark = pytest.mark.fast


@pytest.fixture
def reader(tmp_workspace, monkeypatch):
    class Reader:
        calls = 0
        output = None
        prefix = ""

        async def generate_with_messages(self, **kwargs):
            self.calls += 1
            if isinstance(self.output, Exception):
                raise self.output
            return self.output

        async def generate_stream(self, **kwargs):
            if self.prefix:
                yield self.prefix
            output = await self.generate_with_messages()
            if output is not None:
                yield output

    provider = Reader()
    monkeypatch.setenv("WORKSPACE", str(tmp_workspace))
    reset_settings()
    monkeypatch.setattr(query_engine, "_get_all_concept_names", lambda: [])
    for module in (phase3_query, query_engine):
        monkeypatch.setattr(module, "create_query_provider", lambda logger: provider)
    monkeypatch.setattr(
        phase3_query,
        "retrieve_query_context",
        lambda *args, **kwargs: {"summaries": [{"title": "借阅手册", "content": "每次借六本"}]},
    )
    return provider


def _query(client, stream):
    endpoint = "/api/v1/query/stream" if stream else "/api/v1/query"
    response = client.get(endpoint, params={"q": "逾期收费吗"})
    assert response.status_code == 200
    if not stream:
        return response.json()
    assert "event: error" not in response.text
    events = {
        event: json.loads(data)
        for block in response.text.strip().split("\n\n")
        for event, data in [block.removeprefix("event: ").split("\ndata: ", 1)]
        if event in ("retrieval", "done")
    }
    if events["done"].get("abstained"):
        assert "event: answer_delta" not in response.text
    return {**events["retrieval"], **events["done"], "answer": events["done"]["final_answer"]}


@pytest.mark.parametrize("stream", [False, True])
def test_explicit_abstention_keeps_evidence_and_does_not_poison_cache(
    client, reader, tmp_workspace, stream
):
    from dochris.phases.query_pipeline import InsufficientEvidence

    reader.output = InsufficientEvidence()
    for _ in range(2):
        result = _query(client, stream)
        assert result["abstained"] is True
        assert not result["answer"]
        assert not result.get("llm_unavailable")
        assert result["citations"] == result["unresolved_refs"] == []
        assert result["summaries"][0]["title"] == "借阅手册"
    assert reader.calls == 2
    assert not list((tmp_workspace / "cache/query_answers").glob("*.json"))

    reader.output = "有依据的回答 [S1]"
    for mode in (stream, not stream):
        result = _query(client, mode)
        assert not result.get("abstained")
        assert result["answer"] == reader.output
        assert result["citations"][0]["ref"] == "S1"
    assert reader.calls == 3


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("output", [None, "", "   ", "[[ ]]"])
def test_empty_generation_is_neither_abstention_nor_cacheable(client, reader, stream, output):
    reader.output = output
    for _ in range(2):
        result = _query(client, stream)
        assert not result.get("abstained")
        assert not result["answer"]
    assert reader.calls == 2


@pytest.mark.parametrize("stream", [False, True])
def test_blank_legacy_cache_is_ignored(client, reader, stream, monkeypatch):
    monkeypatch.setattr(cache, "load_query_cache", lambda *args: "  ")
    reader.output = "新的回答 [S1]"
    assert _query(client, stream)["answer"] == reader.output


def test_provider_failure_is_not_abstention(client, reader):
    reader.output = RuntimeError("provider failed")
    result = _query(client, False)
    assert not result.get("abstained")
    assert not result["answer"]
    response = client.get("/api/v1/query/stream", params={"q": "逾期收费吗"})
    assert "event: error" in response.text
    assert "event: done" not in response.text


@pytest.mark.parametrize("stream", [False, True])
def test_no_candidates_keep_existing_response(client, reader, stream, monkeypatch):
    monkeypatch.setattr(phase3_query, "retrieve_query_context", lambda *args, **kwargs: {})
    result = _query(client, stream)
    assert not result.get("abstained")
    assert not result.get("llm_unavailable")
    assert reader.calls == 0
    if stream:
        assert "未找到相关内容" in result["answer"]
    else:
        assert result["answer"] is None


@pytest.mark.parametrize("stream", [False, True])
def test_missing_provider_is_not_abstention(client, reader, stream, monkeypatch):
    for module in (phase3_query, query_engine):
        monkeypatch.setattr(module, "create_query_provider", lambda logger: None)
    result = _query(client, stream)
    assert result["llm_unavailable"] is True
    assert not result.get("abstained")
    assert reader.calls == 0


def test_late_abstention_is_a_stream_error(client, reader, tmp_workspace):
    from dochris.phases.query_pipeline import InsufficientEvidence

    reader.prefix = "已经输出的文字"
    reader.output = InsufficientEvidence()
    response = client.get("/api/v1/query/stream", params={"q": "逾期收费吗"})
    assert reader.prefix in response.text
    assert "event: error" in response.text
    assert "event: done" not in response.text
    assert not list((tmp_workspace / "cache/query_answers").glob("*.json"))
