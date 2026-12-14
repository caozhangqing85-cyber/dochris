"""Answer provenance must lead to the original import, never a generated summary."""

import hashlib
import json

import pytest

pytestmark = pytest.mark.fast
URL = "/api/v1/manifests/SRC-0001/source"


@pytest.fixture
def uploaded(tmp_workspace, client, monkeypatch):
    monkeypatch.chdir(tmp_workspace)
    monkeypatch.setenv("WORKSPACE", str(tmp_workspace))
    data = "# 借阅须知\n\n图书可续借一次。".encode()
    res = client.post("/api/v1/files/upload", files={"files": ("借阅.md", data, "text/markdown")})
    assert res.json()["ingested"] == 1
    record = tmp_workspace / "manifests/sources/SRC-0001.json"
    return record, tmp_workspace / json.loads(record.read_text())["file_path"], data


def test_preview_uploaded_text_requires_access_key_and_returns_verified_bytes(
    client, uploaded, monkeypatch
):
    _, _, data = uploaded
    monkeypatch.setenv("DOCHRIS_API_KEY", "test-only")
    assert client.get(URL).status_code == 401
    res = client.get(URL, headers={"X-API-Key": "test-only"})
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    assert res.json() == {
        "id": "SRC-0001",
        "filename": "借阅.md",
        "text": data.decode(),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


@pytest.mark.parametrize(
    "case", ["changed", "missing", "linked", "outside", "malformed", "binary", "large"]
)
def test_unavailable_source_never_leaks_other_text_or_paths(client, uploaded, case):
    record, raw, data = uploaded
    info = json.loads(record.read_text())
    other = record.parents[2] / "private.md"
    other.write_bytes(data)
    if case == "changed":
        raw.write_text("新版内容")
    elif case == "missing":
        raw.unlink()
    elif case == "linked":
        raw.unlink()
        raw.symlink_to(other)
    elif case == "outside":
        info["file_path"] = "raw/../private.md"
        record.write_text(json.dumps(info))
    elif case == "malformed":
        record.write_text("{")
    else:
        content = b"\x00\xff" if case == "binary" else b"x" * (2 * 1024 * 1024 + 1)
        raw.write_bytes(content)
        info["content_hash"] = hashlib.sha256(content).hexdigest()
        record.write_text(json.dumps(info))
    res = client.get(URL)
    expected = {"changed": 409, "binary": 415, "large": 413, "malformed": 409}
    assert res.status_code == expected.get(case, 404)
    assert "图书" not in res.text and "新版" not in res.text and str(record.parent) not in res.text


@pytest.mark.parametrize("flag", [{"llm_unavailable": True}, {"unresolved_refs": ["S99"]}])
def test_invalid_answer_cannot_enter_review_queue(client, tmp_workspace, monkeypatch, flag):
    monkeypatch.setenv("WORKSPACE", str(tmp_workspace))
    payload = {"query": "续借", "answer": "不可信的回答" * 30, **flag}
    assert client.post("/api/v1/query/contribution", json=payload).status_code == 422
    assert not (tmp_workspace / "outputs/candidates").exists()


def test_status_counts_only_compiled_documents_awaiting_review(client, uploaded):
    record, _, _ = uploaded
    item = json.loads(record.read_text())
    for index, status in enumerate(
        ["ingested", "compiled", "compile_failed", "promoted_to_wiki", "promoted"], start=1
    ):
        src_id = f"SRC-{index:04d}"
        record.with_name(f"{src_id}.json").write_text(
            json.dumps(dict(item, id=src_id, status=status, quality_score=3))
        )
    counts = client.get("/api/v1/status").json()["manifests"]
    assert counts["total"] == 5
    assert counts["failed"] == 1
    assert counts["below_threshold"] == 1


def test_source_preview_rejects_a_reused_id_across_versions(client, uploaded):
    record, raw, data = uploaded
    source_hash = hashlib.sha256(data).hexdigest()
    params = {"source_hash": source_hash}
    assert client.get(URL, params=params).status_code == 200
    info = json.loads(record.read_text())
    newer = "另一份资料".encode()
    raw.write_bytes(newer)
    info["content_hash"] = hashlib.sha256(newer).hexdigest()
    record.write_text(json.dumps(info))
    res = client.get(URL, params=params)
    assert res.status_code == 409
    assert "另一份资料" not in res.text
