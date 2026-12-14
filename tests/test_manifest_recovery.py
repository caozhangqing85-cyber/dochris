"""工作区出现单个损坏记录、I/O 故障时，健康的资料仍可读且不会被误删。"""

from __future__ import annotations

import csv
import json
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from dochris.manifest import (
    create_manifest,
    delete_manifest,
    get_all_manifests,
    get_next_src_id,
    rebuild_index,
)

pytestmark = pytest.mark.fast


def _add(workspace: Path, name: str) -> str:
    manifest = create_manifest(
        workspace, None, name, "article", workspace / name, f"raw/{name}", f"hash-{name}"
    )
    return manifest["id"]


@pytest.mark.parametrize(
    "bad_content",
    [b"[]", b"\xff\xfe", b"{broken", b"{}", b'{"id": "SRC-0001"}'],
)
def test_damaged_record_keeps_readers_available_and_blocks_partial_index(
    tmp_path: Path, bad_content: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    valid_id = _add(tmp_path, "我的笔记.md")
    damaged_id = _add(tmp_path, "旧笔记.md")
    manifests = tmp_path / "manifests"
    index = manifests / "source_index.csv"
    source = manifests / "sources" / f"{valid_id}.json"
    damaged = manifests / "sources" / f"{damaged_id}.json"
    damaged.write_bytes(bad_content)
    original_index, original_source = index.read_bytes(), source.read_bytes()

    assert [m["id"] for m in get_all_manifests(tmp_path)] == [valid_id]
    assert [m["id"] for m in get_all_manifests(tmp_path, status="ingested")] == [valid_id]
    assert damaged.name in caplog.text
    with pytest.raises(ValueError, match=damaged.name):
        rebuild_index(tmp_path)
    assert not delete_manifest(tmp_path, valid_id)
    assert source.read_bytes() == original_source
    assert index.read_bytes() == original_index
    assert damaged.read_bytes() == bad_content
    assert not list(manifests.glob("*.tmp"))


def test_delete_preserves_legacy_records_with_missing_columns(tmp_path: Path) -> None:
    valid_id = _add(tmp_path, "新笔记.md")
    manifests = tmp_path / "manifests"
    legacy = manifests / "sources" / "SRC-0010.json"
    original = b'{"id": "SRC-0010", "status": "compiled"}'
    legacy.write_bytes(original)

    assert delete_manifest(tmp_path, valid_id)
    assert legacy.read_bytes() == original
    with (manifests / "source_index.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [(row["id"], row["status"], row["title"]) for row in rows] == [
        ("SRC-0010", "compiled", "")
    ]


def test_rebuild_refuses_to_publish_empty_index_if_sources_are_missing(tmp_path: Path) -> None:
    _add(tmp_path, "important.md")
    manifests = tmp_path / "manifests"
    index = manifests / "source_index.csv"
    original = index.read_bytes()
    (manifests / "sources").rename(manifests / "unmounted")
    with pytest.raises(FileNotFoundError):
        rebuild_index(tmp_path)
    assert index.read_bytes() == original


@pytest.mark.parametrize("failure", ["replace", "unlink"])
def test_failed_delete_preserves_source_and_index(
    tmp_path: Path, failure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    valid_id = _add(tmp_path, "保留,记录.md")
    _add(tmp_path, "另一条.md")
    manifests = tmp_path / "manifests"
    source = manifests / "sources" / f"{valid_id}.json"
    index = manifests / "source_index.csv"
    original_index, original_source = index.read_bytes(), source.read_bytes()
    unlink = Path.unlink

    def reject_source_delete(path: Path, **kwargs: bool) -> None:
        if path == source:
            raise PermissionError("read only")
        unlink(path, **kwargs)

    if failure == "unlink":
        monkeypatch.setattr(Path, "unlink", reject_source_delete)
        assert not delete_manifest(tmp_path, valid_id)
    else:
        with patch("dochris.manifest.os.replace", side_effect=OSError("disk full")):
            assert not delete_manifest(tmp_path, valid_id)

    assert source.read_bytes() == original_source
    assert index.read_bytes() == original_index
    assert not list(manifests.glob("*.tmp"))


def test_concurrent_create_delete_keeps_csv_in_sync(tmp_path: Path) -> None:
    removed = [_add(tmp_path, f"old{i}.md") for i in range(4)]
    retained = _add(tmp_path, "retained.md")
    with ThreadPoolExecutor(max_workers=4) as pool:
        deletes = [pool.submit(delete_manifest, tmp_path, sid) for sid in removed]
        creates = [pool.submit(_add, tmp_path, f"new{i}.md") for i in range(4)]
        assert all(f.result(timeout=5) for f in deletes)
        expected = {retained, *(f.result(timeout=5) for f in creates)}

    assert len(expected) == 5
    with (tmp_path / "manifests/source_index.csv").open(encoding="utf-8", newline="") as stream:
        csv_ids = [row["id"] for row in csv.DictReader(stream)]
    assert (
        sorted(csv_ids) == sorted(m["id"] for m in get_all_manifests(tmp_path)) == sorted(expected)
    )


def test_automatic_ids_outlive_deleted_manifests_without_migrating_legacy_data(
    tmp_path: Path,
) -> None:
    sequence = tmp_path / "manifests/source_sequence.json"
    sid = _add(tmp_path, "旧笔记.md")
    create_manifest(tmp_path, "SRC-9999", "旧库", "other", tmp_path / "a", "raw/a", "a")
    assert get_next_src_id(tmp_path) == "SRC-10000"
    assert not sequence.exists()
    assert delete_manifest(tmp_path, "SRC-9999")
    assert delete_manifest(tmp_path, sid)
    assert get_all_manifests(tmp_path) == []
    assert _add(tmp_path, "新笔记.md") == "SRC-10000"
    assert delete_manifest(tmp_path, "SRC-10000")
    assert get_next_src_id(tmp_path) == "SRC-10001"


@pytest.mark.parametrize(
    "broken", [b"{broken", b"[]", b"{}", b'{"max_deleted":true}', b'{"max_deleted":-1}']
)
def test_bad_sequence_refuses_reuse_and_preserves_files(tmp_path: Path, broken: bytes) -> None:
    sid = _add(tmp_path, "保留.md")
    manifests = tmp_path / "manifests"
    sequence = manifests / "source_sequence.json"
    sequence.write_bytes(broken)
    index = manifests / "source_index.csv"
    source = manifests / "sources" / f"{sid}.json"
    before = source.read_bytes(), index.read_bytes()
    with pytest.raises(ValueError, match=sequence.name):
        _add(tmp_path, "新资料.md")
    assert not delete_manifest(tmp_path, sid)
    assert (source.read_bytes(), index.read_bytes()) == before
    assert sequence.read_bytes() == broken


def test_edited_sequence_cannot_silently_reissue_an_id(tmp_path: Path) -> None:
    sid = _add(tmp_path, "旧笔记.md")
    assert delete_manifest(tmp_path, _add(tmp_path, "旧引用.md"))
    sequence = tmp_path / "manifests/source_sequence.json"
    metadata = json.loads(sequence.read_text())
    metadata["max_deleted"] = 1
    sequence.write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match=sequence.name):
        _add(tmp_path, "新资料.md")
    assert [m["id"] for m in get_all_manifests(tmp_path)] == [sid]


def test_failed_sequence_write_leaves_original_manifest_and_index(tmp_path: Path) -> None:
    sid = _add(tmp_path, "旧笔记.md")
    index = tmp_path / "manifests/source_index.csv"
    before = index.read_bytes()
    with patch("dochris.manifest._atomic_write_json", side_effect=OSError("disk full")):
        assert not delete_manifest(tmp_path, sid)
    assert [m["id"] for m in get_all_manifests(tmp_path)] == [sid]
    assert index.read_bytes() == before


def test_failed_index_update_after_reserving_id_can_be_retried(tmp_path: Path) -> None:
    sid = _add(tmp_path, "保留.md")
    index = tmp_path / "manifests/source_index.csv"
    before = index.read_bytes()
    with patch("dochris.manifest._rebuild_index_unlocked", side_effect=OSError("disk full")):
        assert not delete_manifest(tmp_path, sid)
    assert (tmp_path / "manifests/source_sequence.json").is_file()
    assert [m["id"] for m in get_all_manifests(tmp_path)] == [sid]
    assert index.read_bytes() == before
    assert delete_manifest(tmp_path, sid)
    assert _add(tmp_path, "新资料.md") == "SRC-0002"


def test_processes_do_not_reassign_deleted_ids(tmp_path: Path) -> None:
    retired = [_add(tmp_path, f"old{i}.md") for i in range(4)]
    with ProcessPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(delete_manifest, [tmp_path] * 4, reversed(retired)))
        assigned = list(pool.map(_add, [tmp_path] * 6, [f"new{i}.md" for i in range(6)]))
    assert sorted(assigned) == [f"SRC-{n:04d}" for n in range(5, 11)]
