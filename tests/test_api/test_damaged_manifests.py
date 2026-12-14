"""错误记录不应导致整个工作区的首页和上传入口不可用。"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.fast


def test_routes_remain_usable_with_a_damaged_record(
    client: TestClient, tmp_workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_workspace)
    monkeypatch.setenv("WORKSPACE", str(tmp_workspace))
    sources = tmp_workspace / "manifests/sources"
    (sources / "SRC-0001.json").write_bytes(b"[]")
    (sources / "SRC-0002.json").write_bytes(b'{"id":"SRC-0002","status":[]}')
    (sources / "SRC-0003.json").write_bytes(b'{"id":"SRC-0003","content_hash":{}}')
    (sources / "SRC-0004.json").write_bytes(b'{"id":"SRC-0004","type":null}')

    files = {"files": ("fresh.md", b"new note", "text/markdown")}
    upload = client.post("/api/v1/files/upload", files=files)
    assert upload.status_code == 200
    assert upload.json()["saved"] == 1
    duplicate = client.post("/api/v1/files/upload", files=files)
    assert duplicate.json()["skipped"] == 1
    listing = client.get("/api/v1/manifests")
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == ["SRC-0005"]
    status = client.get("/api/v1/status")
    assert status.status_code == 200
    assert status.json()["manifests"]["total"] == 1
    assert len(list(sources.glob("SRC-*.json"))) == 5
