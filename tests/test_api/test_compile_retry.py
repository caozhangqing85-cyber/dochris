"""Real upload, worker and durable job boundaries for targeted compilation retries."""

from __future__ import annotations

import hashlib
import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from dochris.api.app import create_app
from dochris.api.compile_jobs import CompileJob
from dochris.api.routes.compile import _retry_targets
from dochris.manifest import (
    create_manifest,
    delete_manifest,
    get_all_manifests,
    update_manifest_status,
)
from dochris.phases.phase2_compilation import compile_all
from dochris.quality.quality_gate import quality_gate
from dochris.workers.compiler_worker import CompilerWorker

pytestmark = pytest.mark.fast


def _upload(client: TestClient, title: str) -> None:
    response = client.post(
        "/api/v1/files/upload",
        files={"files": (title, (title + " 资料内容。") * 30, "text/markdown")},
    )
    assert response.json()["ingested"] == 1


def _wait(client: TestClient, submitted: dict) -> dict:
    assert submitted["status"] == "accepted", submitted
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/compile/jobs/{submitted['job_id']}").json()
        if job["status"] not in {"queued", "running", "cancelling"}:
            return job
        time.sleep(0.01)
    pytest.fail(f"Job did not finish: {submitted}")


@pytest.fixture
def generation(tmp_workspace, monkeypatch):
    monkeypatch.setenv("WORKSPACE", str(tmp_workspace))
    monkeypatch.setenv("DOCHRIS_PRELOAD_EMBEDDING", "false")
    monkeypatch.setattr(CompilerWorker, "_get_vector_store", lambda _self: None)
    generate = AsyncMock(
        side_effect=[
            RuntimeError("provider offline"),
            {
                "one_line": "知识库重试时只执行原任务中尚未完成的文档以避免重复处理",
                "key_points": ["记录范围", "隔离上传", "检查状态", "校验版本", "清除错误"],
                "detailed_summary": (
                    "学习重试策略需要理解任务的核心机制，在实践中应用并持续优化。"
                    "利用监控工具和数据库检查任务的执行范围、配置、操作步骤和结果。"
                    "使用缓存时，先掌握框架的版本校验流程。"
                )
                * 18,
                "concepts": [
                    {"name": "快照", "explanation": "提交时保存本次任务要处理的文档。"},
                    {"name": "版本校验", "explanation": "对比文档当前内容与提交时的哈希。"},
                    {"name": "重试", "explanation": "对之前未完成的任务发起新的执行尝试。"},
                    {"name": "隔离", "explanation": "避免其他任务里的文档被错误处理。"},
                ],
            },
        ]
    )
    monkeypatch.setattr(CompilerWorker, "_generate_with_fallback", generate)
    return generate


@pytest.mark.parametrize("add_new", [False, True])
@pytest.mark.parametrize("store", ["sqlite", "json"])
def test_retry_compiles_only_original_failed_file_after_restart(
    tmp_workspace, monkeypatch, generation, store, add_new
) -> None:
    monkeypatch.setenv("DOCHRIS_JOB_STORE", store)
    with TestClient(create_app()) as client:
        _upload(client, "A.md")
        first = _wait(client, client.post("/api/v1/compile", json={"limit": 1}).json())
        assert first["status"] == "completed_with_errors"
        assert first["failed_files"] == ["SRC-0001"]
        assert get_all_manifests(tmp_workspace)[0]["status"] == "failed"

    with TestClient(create_app()) as client:
        if add_new:
            _upload(client, "B.md")
        retry_url = f"/api/v1/compile/jobs/{first['job_id']}/retry"
        retry = _wait(client, client.post(retry_url).json())
        assert retry["status"] == "completed"
        assert retry["retry_of"] == first["job_id"]
        assert retry["total"] == retry["compiled"] == 1
        assert [call.args[1] for call in generation.await_args_list] == ["A.md", "A.md"]
        manifests = get_all_manifests(tmp_workspace)
        assert manifests[0]["status"] == "compiled"
        gate = quality_gate(tmp_workspace, "SRC-0001", min_score=85)
        assert gate["passed"], gate["reason"]
        assert manifests[0]["error_message"] is None
        if add_new:
            assert manifests[1]["status"] == "ingested"
        assert client.post(retry_url).json()["status"] == "no_work"


def test_retry_does_not_process_reused_source_id(tmp_workspace, generation) -> None:
    with TestClient(create_app()) as client:
        _upload(client, "A.md")
        first = _wait(client, client.post("/api/v1/compile", json={}).json())
        assert delete_manifest(tmp_workspace, "SRC-0001")
        # 自动分配不会复用已删除的编号，但旧库恢复或显式导入仍可指定同一编号。
        replacement = tmp_workspace / "raw/replacement.md"
        replacement.write_text("与前一个编译任务无关的新资料。" * 20, encoding="utf-8")
        create_manifest(
            tmp_workspace,
            "SRC-0001",
            replacement.name,
            "article",
            replacement,
            "raw/replacement.md",
            hashlib.sha256(replacement.read_bytes()).hexdigest(),
        )
        assert get_all_manifests(tmp_workspace)[0]["id"] == "SRC-0001"
        retry = client.post(f"/api/v1/compile/jobs/{first['job_id']}/retry").json()
        assert retry["status"] == "no_work"
        assert generation.await_count == 1


def test_legacy_retry_only_accepts_confirmed_failures(tmp_workspace, monkeypatch) -> None:
    monkeypatch.setenv("WORKSPACE", str(tmp_workspace))
    monkeypatch.setenv("DOCHRIS_PRELOAD_EMBEDDING", "false")
    with TestClient(create_app()) as client:
        _upload(client, "A.md")
        _upload(client, "B.md")
    # Older records have no hash snapshot. Never treat an unrelated upload as a retry.
    legacy = CompileJob.from_record({"total": 1, "status": "failed"})
    assert _retry_targets(legacy) == {}
    legacy.failed_files = ["SRC-0001"]
    assert _retry_targets(legacy) == {}
    failed = update_manifest_status(tmp_workspace, "SRC-0001", "failed")
    assert _retry_targets(legacy) == {"SRC-0001": failed["content_hash"]}


@pytest.mark.asyncio
async def test_batch_revalidates_queued_files_before_calling_model(
    tmp_workspace, generation
) -> None:
    with TestClient(create_app()) as client:
        _upload(client, "A.md")
    progress = []
    await compile_all(
        source_hashes={"SRC-0001": "replaced", "SRC-0002": "deleted"},
        progress_callback=lambda **data: progress.append(data),
    )
    assert progress[-1]["failed_files"] == ["SRC-0001", "SRC-0002"]
    assert get_all_manifests(tmp_workspace)[0]["status"] == "ingested"
    generation.assert_not_awaited()
