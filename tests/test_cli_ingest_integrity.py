"""真实 CLI + 临时资料，验证限额、写入失败和重试的可见结果。"""

import logging
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from dochris import manifest
from dochris.cli import main as cli
from dochris.phases import phase1_ingestion as phase1
from dochris.vault import bridge

pytestmark = pytest.mark.fast


@pytest.fixture
def workspace(temp_workspace: Path, monkeypatch: pytest.MonkeyPatch, mock_api_key: str) -> Path:
    ws = temp_workspace
    monkeypatch.chdir(ws)
    monkeypatch.setenv("WORKSPACE", str(ws))
    monkeypatch.setenv("OBSIDIAN_VAULTS", str(ws / "vault"))
    monkeypatch.setattr(cli, "_setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(phase1, "KB_PATH", ws)
    monkeypatch.setattr(phase1, "RAW_PATH", ws / "raw")
    monkeypatch.setattr(phase1, "PROGRESS_FILE", ws / "data/progress.json")
    monkeypatch.setattr(phase1, "OBSIDIAN_PATHS", [])
    monkeypatch.setattr(phase1, "setup_logging", lambda: logging.getLogger("phase1-test"))
    (ws / "vault").mkdir()
    return ws


def _run(*args: str) -> int:
    with patch.object(sys, "argv", ["kb", *args]):
        return cli.main()


@pytest.mark.parametrize(("args", "expected"), [((), 5), (("--limit", "2"), 2)])
def test_seed_limits_actual_imports(
    workspace: Path, args: tuple[str, ...], expected: int, capsys: pytest.CaptureFixture[str]
) -> None:
    for i in range(8):
        (workspace / f"vault/资料-{i}.md").write_text(f"正文 {i}", encoding="utf-8")
    assert _run("vault", "seed", "资料", *args) == 0
    assert f"导入 {expected} 个笔记" in capsys.readouterr().out
    assert len(manifest.get_all_manifests(workspace)) == expected
    assert len(list((workspace / "raw/inbox").glob("*.md"))) == expected
    assert _run("vault", "seed", "资料", "--limit", "2") == 0
    assert len(manifest.get_all_manifests(workspace)) == expected + 2


def test_seed_duplicate_content_does_not_consume_quota(workspace: Path) -> None:
    for name in ("资料甲", "资料乙"):
        (workspace / f"vault/{name}.md").write_text("相同正文", encoding="utf-8")
    (workspace / "vault/其他.md").write_text("资料补充", encoding="utf-8")
    assert _run("vault", "seed", "资料", "--limit", "2") == 0
    records = manifest.get_all_manifests(workspace)
    assert len(records) == len({m["content_hash"] for m in records}) == 2
    assert "其他" in {m["title"] for m in records}


@pytest.mark.parametrize("limit", ["0", "-1"])
def test_invalid_seed_limit_does_not_scan(
    workspace: Path, limit: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with patch.object(bridge, "_search_obsidian_notes", return_value=[]) as search:
        assert _run("vault", "seed", "资料", "--limit", limit) != 0
        search.assert_not_called()
    assert "--limit" in capsys.readouterr().out
    assert not (workspace / "raw/inbox").exists()


def test_seed_help_explains_default(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        _run("vault", "seed", "--help")
    assert exc.value.code == 0
    assert "默认 5" in capsys.readouterr().out


@pytest.mark.parametrize("copy_only", [False, True])
def test_failed_manifest_does_not_block_cli_retry(
    workspace: Path,
    capsys: pytest.CaptureFixture[str],
    copy_only: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = workspace / "vault/资料.md"
    source.write_text("原始资料", encoding="utf-8")
    old = workspace / "raw/articles/资料.md"
    old.parent.mkdir()
    old.write_text("原有文件", encoding="utf-8")
    if copy_only:
        monkeypatch.setattr(phase1.os, "symlink", _deny_symlink)
    with patch.object(phase1, "create_manifest", side_effect=OSError("磁盘已满")):
        assert _run("ingest", str(source.parent)) == 1
    output = capsys.readouterr().out
    assert "失败" in output and "✓ Phase 1" not in output
    failed = phase1.load_progress()["phase1"]
    assert failed["ingested_files"] == failed["hash_index"] == {}
    assert failed["stats"]["failed"] == 1 and failed["stats"]["linked"] == 0
    assert list(old.parent.iterdir()) == [old]
    assert source.read_text(encoding="utf-8") == "原始资料"
    assert old.read_text(encoding="utf-8") == "原有文件"

    assert _run("ingest", str(source.parent)) == 0
    assert "本次新增: 1 文件" in capsys.readouterr().out
    assert _run("ingest", str(source.parent)) == 0
    assert "本次新增: 0 文件" in capsys.readouterr().out
    records = manifest.get_all_manifests(workspace)
    assert [m["file_path"] for m in records] == ["raw/articles/资料_1.md"]


def _deny_symlink(*args: str) -> None:
    raise OSError("无符号链接权限")


@pytest.mark.parametrize("existing", [False, True])
def test_partial_index_append_rolls_back_and_allows_retry(workspace: Path, existing: bool) -> None:
    source = workspace / "vault/资料.md"
    source.write_text("原始资料", encoding="utf-8")
    index = workspace / "manifests/source_index.csv"
    if existing:
        manifest.create_manifest(workspace, None, "保留", "article", source, "raw/old.md", "old")
    before = index.read_bytes() if existing else None
    original = manifest.get_all_manifests(workspace)

    def partial_append(*args: object) -> None:
        with index.open("ab") as stream:
            stream.write(b"SRC-00")
        raise OSError("中途写入失败")

    with patch.object(manifest, "append_to_index", partial_append):
        assert _run("ingest", str(source.parent)) == 1
    assert manifest.get_all_manifests(workspace) == original
    assert (index.read_bytes() if index.exists() else None) == before
    assert not list((workspace / "raw/articles").iterdir())
    assert _run("ingest", str(source.parent)) == 0
    assert len(manifest.get_all_manifests(workspace)) == len(original) + 1


def test_duplicate_explicit_id_does_not_replace_source_or_index(workspace: Path) -> None:
    record = manifest.create_manifest(
        workspace, None, "旧", "article", workspace, "raw/旧.md", "old"
    )
    index = workspace / "manifests/source_index.csv"
    before = index.read_bytes()
    with pytest.raises(FileExistsError):
        manifest.create_manifest(
            workspace, record["id"], "新", "article", workspace, "raw/新.md", "new"
        )
    assert manifest.get_all_manifests(workspace) == [record]
    assert index.read_bytes() == before


def test_failed_manifest_rollback_keeps_referenced_raw(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = workspace / "vault/资料.md"
    source.write_text("不能丢", encoding="utf-8")
    unlink = Path.unlink

    def reject_manifest_delete(path: Path, **kwargs: bool) -> None:
        if path.parent == workspace / "manifests/sources":
            raise PermissionError("拒绝删除")
        unlink(path, **kwargs)

    monkeypatch.setattr(Path, "unlink", reject_manifest_delete)
    with patch.object(manifest, "append_to_index", side_effect=OSError("无法追加")):
        assert _run("ingest", str(source.parent)) == 1
    assert "回滚" in capsys.readouterr().out
    (record,) = manifest.get_all_manifests(workspace)
    assert (workspace / record["file_path"]).read_text(encoding="utf-8") == "不能丢"


def test_ingest_file_skips_dangling_link_and_reports_manifest_failure(workspace: Path) -> None:
    source = workspace / "vault/笔记.md"
    source.write_text("笔记", encoding="utf-8")
    dangling = workspace / "raw/articles/笔记.md"
    dangling.parent.mkdir()
    target = workspace / "尚未创建.md"
    dangling.symlink_to(target)
    logger = logging.getLogger("phase1-test")
    (entry,) = phase1.scan_source_dir(source.parent, logger)
    progress = phase1.load_progress()
    with patch.object(phase1, "create_manifest", side_effect=ValueError("无效来源")):
        assert not phase1.ingest_file(entry, progress, logger)
    assert dangling.is_symlink() and not target.exists()
    assert progress["phase1"]["stats"]["failed"] == 1
    assert phase1.ingest_file(entry, progress, logger)
    assert (dangling.parent / "笔记_1.md").read_text(encoding="utf-8") == "笔记"


def test_rollback_does_not_unlink_replacement(workspace: Path) -> None:
    source = workspace / "vault/笔记.md"
    source.write_text("原始资料", encoding="utf-8")
    destination = workspace / "raw/articles/笔记.md"
    replacement = workspace / "replacement.md"
    replacement.write_text("后来写入的资料", encoding="utf-8")

    def failure_during_write(**kwargs: object) -> None:
        replacement.replace(destination)
        raise OSError("索引写入失败")

    with patch.object(phase1, "create_manifest", failure_during_write):
        assert _run("ingest", str(source.parent)) == 1
    assert destination.read_text(encoding="utf-8") == "后来写入的资料"
    assert source.read_text(encoding="utf-8") == "原始资料"


def test_interrupted_fallback_copy_leaves_no_partial_file(workspace: Path) -> None:
    source = workspace / "vault/笔记.md"
    source.write_text("原始资料", encoding="utf-8")
    with (
        patch.object(phase1.os, "symlink", _deny_symlink),
        patch("shutil.copyfileobj", side_effect=OSError("磁盘已满")),
    ):
        assert _run("ingest", str(source.parent)) == 1
    assert not list((workspace / "raw/articles").iterdir())
    assert not manifest.get_all_manifests(workspace)
