"""候选的出处和拟晋升概念须与用户在问答页核对的引用一致。"""

from __future__ import annotations

import hashlib

import pytest

from dochris.quality.query_contribution import auto_contribute_from_query

pytestmark = pytest.mark.fast
URL = "/api/v1/query/contribution"


@pytest.fixture
def answer(tmp_workspace, monkeypatch):
    monkeypatch.chdir(tmp_workspace)
    monkeypatch.setenv("WORKSPACE", str(tmp_workspace))
    return {
        "query": "如何续借？",
        "answer": "普通图书到期前可以续借一次，已被预约的图书除外。" * 6,
        "concepts": [
            {"title": "无关概念", "content": "无关定义", "manifest_id": "SRC-0001"},
            {"title": "续借", "content": "延长借期", "manifest_id": "SRC-0001"},
        ],
        "summaries": [{"title": "留书政策", "manifest_id": "SRC-0002"}],
        "vector_results": [{"content": "可续借一次。", "manifest_id": "SRC-0003"}],
    }


def test_candidate_detail_and_promotion_plan_keep_only_cited_evidence(client, answer):
    answer["answer"] += "[S4] [S2] [S4]"
    answer["citations"] = [
        {"ref": "S4", "manifest_id": "SRC-0003", "channel": "vector"},
        {"ref": "S2", "manifest_id": "SRC-0001", "channel": "concept"},
    ]
    created = client.post(URL, json=answer)
    assert created.status_code == 201, created.text
    detail = client.get(f"/api/v1/candidates/{created.json()['id']}").json()
    assert detail["source_manifest_ids"] == ["SRC-0003", "SRC-0001"]
    assert [c["name"] for c in detail["concepts_extracted"]] == ["续借"]
    assert "SRC-0003" in detail["full_text"] and "SRC-0002" not in detail["full_text"]
    assert "无关概念" not in detail["full_text"]
    plan = detail["promote_plan"]["changes"]
    assert [c["path"] for c in plan if "concepts/" in c["path"]] == ["wiki/concepts/续借.md"]


@pytest.mark.parametrize(
    ("refs", "citations"),
    [
        ("[S99]", []),
        ("[S4]", [{"ref": "S4", "manifest_id": "SRC-0001"}]),
        ("[S4]", [{"ref": "S4", "channel": "summary", "manifest_id": "SRC-0003"}]),
        ("[S4]", [{"ref": "S3", "manifest_id": "SRC-0002"}]),
        ("[S3] [S4]", [{"ref": "S3", "manifest_id": "SRC-0002"}]),
        ("", [{"ref": "S3", "manifest_id": "SRC-0002"}]),
    ],
)
def test_inconsistent_refs_never_reach_disk(client, tmp_workspace, answer, refs, citations):
    answer["answer"] += refs
    answer["citations"] = citations
    assert client.post(URL, json=answer).status_code == 422
    assert not (tmp_workspace / "outputs/candidates").exists()


def test_old_reference_cannot_follow_a_reused_source_id(client, tmp_workspace, answer):
    upload = client.post(
        "/api/v1/files/upload", files={"files": ("新文件.md", b"new data", "text/markdown")}
    )
    assert upload.json()["ingested"] == 1
    answer["answer"] += "[S2]"
    answer["citations"] = [{"ref": "S2", "manifest_id": "SRC-0001", "source_hash": "a" * 64}]
    assert client.post(URL, json=answer).status_code == 422
    assert not (tmp_workspace / "outputs/candidates").exists()


def test_verified_vector_citation_can_be_saved_without_concepts(client, answer):
    data = b"source data"
    uploaded = client.post(
        "/api/v1/files/upload", files={"files": ("规则.md", data, "text/markdown")}
    )
    assert uploaded.json()["ingested"] == 1
    digest = hashlib.sha256(data).hexdigest()
    answer["vector_results"][0].update(manifest_id="SRC-0001", source_hash=digest)
    answer["answer"] += "[S4]"
    answer["citations"] = [
        {"ref": "S4", "manifest_id": "SRC-0001", "source_hash": digest, "channel": "vector"}
    ]
    created = client.post(URL, json=answer)
    assert created.status_code == 201, created.text
    detail = client.get(f"/api/v1/candidates/{created.json()['id']}").json()
    assert detail["source_manifest_ids"] == ["SRC-0001"]
    assert detail["concepts_extracted"] == []
    assert len(detail["promote_plan"]["changes"]) == 1


def test_numbered_answer_without_structured_citations_uses_pipeline_order(tmp_workspace, answer):
    answer["answer"] += "[S3] [S4]"
    detail = auto_contribute_from_query(tmp_workspace, answer)
    assert detail["source_manifest_ids"] == ["SRC-0002", "SRC-0003"]
    assert detail["concepts_extracted"] == []


def test_legacy_unnumbered_submission_keeps_previous_behavior(tmp_workspace, answer):
    detail = auto_contribute_from_query(tmp_workspace, answer)
    assert detail["source_manifest_ids"] == ["SRC-0001", "SRC-0002"]
    assert len(detail["concepts_extracted"]) == 2


def test_legacy_string_concepts_do_not_break_unnumbered_contributions(tmp_workspace, answer):
    answer["concepts"].insert(0, "旧版概念名")
    detail = auto_contribute_from_query(tmp_workspace, answer)
    assert detail["source_manifest_ids"] == ["SRC-0001", "SRC-0002"]
    assert len(detail["concepts_extracted"]) == 2
