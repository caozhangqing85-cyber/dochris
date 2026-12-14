#!/usr/bin/env python3
"""
Promote 脚本 — 将编译产物从 outputs/ 晋升到 wiki/ 或 curated/

两级晋升流程：
  1. outputs/ → wiki/      (status: compiled → promoted_to_wiki)
  2. wiki/   → curated/   (status: promoted_to_wiki → promoted)

用法:
  python scripts/promote_artifact.py <workspace> wiki <src-id>
  python scripts/promote_artifact.py <workspace> curated <src-id>
  python scripts/promote_artifact.py <workspace> status <src-id>
"""

import logging
import os
import re
import shutil
import sys
import tempfile
from filecmp import cmp as files_equal
from pathlib import Path
from typing import Any

# 确保 scripts 包可导入
from dochris.core.utils import sanitize_filename
from dochris.log import append_log
from dochris.manifest import get_manifest, update_manifest_status

logger = logging.getLogger(__name__)

# 文件复制重名冲突最大重试次数
MAX_COPY_RETRIES = 999


def _ensure_dirs(*paths: Path) -> None:
    """确保目录存在"""
    for p in paths:
        p.mkdir(parents=True, exist_ok=True)


def _copy_file(src: Path, dst_dir: Path) -> Path:
    """原子复制文件到目标目录，处理重名冲突

    使用临时文件 + rename 实现原子操作，避免中断导致文件损坏。

    Args:
        src: 源文件路径
        dst_dir: 目标目录

    Returns:
        复制后的文件路径

    Raises:
        ValueError: 当重名冲突超过 MAX_COPY_RETRIES 时
    """
    dst = dst_dir / src.name
    counter = 1
    while dst.exists():
        try:
            if files_equal(src, dst, shallow=False):
                return dst
        except OSError:
            # 读取失败时继续走现有冲突保护，绝不覆盖未知目标。
            pass
        if counter > MAX_COPY_RETRIES:
            raise ValueError(f"文件复制重名冲突超过上限 ({MAX_COPY_RETRIES}): {src.name}")
        stem = src.stem
        suffix = src.suffix
        dst = dst_dir / f"{stem}_{counter}{suffix}"
        counter += 1
    # 原子操作：先写临时文件，再 rename
    fd, tmp_path = tempfile.mkstemp(suffix=src.suffix, dir=dst_dir)
    try:
        os.close(fd)
        shutil.copy2(src, tmp_path)
        os.rename(tmp_path, dst)
    except Exception:
        # 清理临时文件（rename 失败时 tmp_path 仍存在）
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return dst


def summary_stems(src_id: str, title: str) -> tuple[str, ...]:
    """编译器以来源 ID 为主键，同时兼容已有库按标题命名的摘要。"""
    stems = [src_id]
    if title:
        safe = sanitize_filename(title, max_length=80)
        if safe.lower().endswith(".md"):
            stems.append(safe[:-3])
        stems.extend([safe, re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title)[:80]])
    # 别名不能指向另一来源的编号文件或它的重名副本。
    return tuple(
        stem
        for stem in dict.fromkeys(stems)
        if stem and (stem == src_id or not re.fullmatch(r"SRC-\d+(?:_\d+)?", stem, re.I))
    )


def _find_output_file(base_dir: Path, src_id: str, ext: str, title: str = "") -> Path | None:
    """优先查找编号摘要，仅在缺失时回退到旧标题格式。"""
    for stem in summary_stems(src_id, title):
        path = base_dir / f"{stem}{ext}"
        if path.is_file():
            return path
    return None


def concept_stems(src_id: str, concept_name: str) -> tuple[str, ...]:
    """同名概念优先读取编译器保存的带来源编号的版本。"""
    name = concept_name.strip()
    cleaned = re.sub(r'[<>:"/\\|?*]', "", name)
    current = cleaned.replace(" ", "_")[:60]
    variants = [
        f"{current}_{src_id}" if current and src_id else "",
        current,
        name.replace("/", "_").replace("\\", "_"),
        sanitize_filename(name, max_length=50),
        cleaned[:50],
    ]
    return tuple(dict.fromkeys(stem for stem in variants if stem))


def _find_concept_file(base_dir: Path, src_id: str, concept_name: str) -> Path | None:
    """兼容编译器现有产物及旧版按来源分目录、按序号命名的概念。"""
    candidates = concept_stems(src_id, concept_name)
    src_dir = base_dir / src_id
    for directory in (src_dir, base_dir):
        for stem in candidates:
            path = directory / f"{stem}.md"
            if path.is_file():
                return path

    title_pattern = re.compile(rf"^#\s+{re.escape(concept_name.strip())}\s*$")
    for directory in (src_dir, base_dir):
        if not directory.is_dir():
            continue
        paths = sorted(directory.glob("*.md"))
        for path in paths:
            if path.is_file() and re.sub(r"^\d+_", "", path.stem) in candidates:
                return path
        for path in paths:
            # 其他来源的同名概念不可作为此文档的依据。
            if re.search(r"_SRC-\d+$", path.stem):
                continue
            try:
                with path.open(encoding="utf-8", errors="ignore") as stream:
                    if title_pattern.match(stream.readline()):
                        return path
            except OSError:
                continue
    return None


def promotion_files(
    workspace: Path, src_id: str, manifest: dict[str, Any], target: str
) -> list[tuple[Path, Path]]:
    """预览、执行共用的来源文件和目标目录。缺少摘要时禁止单独晋升概念。"""
    source = workspace / ("outputs" if target == "wiki" else "wiki")
    summary = _find_output_file(source / "summaries", src_id, ".md", manifest.get("title", ""))
    if summary is None:
        return []

    curated = workspace / "curated" / "promoted"
    summary_dir = workspace / "wiki/summaries" if target == "wiki" else curated
    concept_dir = workspace / "wiki/concepts" if target == "wiki" else curated
    files = [(summary, summary_dir)]
    compiled = manifest.get("compiled_summary")
    concepts = compiled.get("concepts") if isinstance(compiled, dict) else None
    if isinstance(concepts, list):
        for item in concepts:
            name = item.get("name") if isinstance(item, dict) else item
            if not isinstance(name, str) or not name.strip():
                continue
            concept = _find_concept_file(source / "concepts", src_id, name)
            if concept is not None:
                files.append((concept, concept_dir))
    return files


def _copy_promoted_files(workspace: Path, files: list[tuple[Path, Path]]) -> list[str]:
    _ensure_dirs(*(directory for _, directory in files))
    return [f"  {_copy_file(src, directory).relative_to(workspace)}" for src, directory in files]


def promote_to_wiki(workspace_path: Path, src_id: str) -> bool:
    """将来源从 outputs/ 晋升到 wiki/

    前置条件：manifest status == "compiled"
    操作：复制 outputs/summaries/ 和 outputs/concepts/ 到 wiki/
    """
    workspace_path = Path(workspace_path)
    manifest = get_manifest(workspace_path, src_id)

    if manifest is None:
        print(f"错误：未找到 manifest {src_id}")
        return False

    if manifest["status"] != "compiled":
        print(f"错误：{src_id} 当前状态为 '{manifest['status']}'，需要 'compiled' 才能晋升")
        return False

    title = manifest.get("title", "")
    if not title:
        print(f"错误：{src_id} 缺少 title 字段")
        return False

    files = promotion_files(workspace_path, src_id, manifest, "wiki")
    if not files:
        print(f"错误：未找到 {src_id} 的编译摘要，晋升中止")
        return False
    promoted_files = _copy_promoted_files(workspace_path, files)

    # 更新 manifest 状态
    update_manifest_status(
        workspace_path,
        src_id,
        status="promoted_to_wiki",
        promoted_to="wiki",
    )

    # 同步更新该文档所有 chunks 的 trust_level（使信任层过滤生效）
    _update_chunks_trust_level(workspace_path, src_id, "wiki")

    # 记录日志
    append_log(
        workspace_path,
        "PROMOTE_TO_WIKI",
        f"{src_id} | {title} | 文件数: {len(promoted_files)}",
    )

    print(f"晋升成功：{src_id} → wiki/")
    for f in promoted_files:
        print(f"  {f}")
    return True


def promote_to_curated(workspace_path: Path, src_id: str) -> bool:
    """将来源从 wiki/ 晋升到 curated/

    前置条件：manifest status == "promoted_to_wiki"
    操作：复制 wiki/ 中认可的文件到 curated/promoted/
    """
    workspace_path = Path(workspace_path)
    manifest = get_manifest(workspace_path, src_id)

    if manifest is None:
        print(f"错误：未找到 manifest {src_id}")
        return False

    if manifest["status"] != "promoted_to_wiki":
        print(f"错误：{src_id} 当前状态为 '{manifest['status']}'，需要 'promoted_to_wiki' 才能晋升")
        return False

    title = manifest.get("title", "")
    files = promotion_files(workspace_path, src_id, manifest, "curated")
    if not files:
        print(f"错误：未找到 {src_id} 的 Wiki 摘要，晋升中止")
        return False
    promoted_files = _copy_promoted_files(workspace_path, files)

    # 更新 manifest 状态
    update_manifest_status(
        workspace_path,
        src_id,
        status="promoted",
        promoted_to="curated",
    )

    # 同步更新该文档所有 chunks 的 trust_level
    _update_chunks_trust_level(workspace_path, src_id, "curated")

    # 记录日志
    append_log(
        workspace_path,
        "PROMOTE_TO_CURATED",
        f"{src_id} | {title} | 文件数: {len(promoted_files)}",
    )

    print(f"晋升成功：{src_id} → curated/")
    for f in promoted_files:
        print(f"  {f}")
    return True


def show_status(workspace_path: Path, src_id: str) -> None:
    """显示 manifest 状态"""
    workspace_path = Path(workspace_path)
    manifest = get_manifest(workspace_path, src_id)

    if manifest is None:
        print(f"未找到 manifest: {src_id}")
        return

    print(f"ID:     {manifest['id']}")
    print(f"标题:   {manifest['title']}")
    print(f"类型:   {manifest['type']}")
    print(f"状态:   {manifest['status']}")
    print(f"质量分: {manifest.get('quality_score', 0)}")
    print(f"晋升到: {manifest.get('promoted_to', '无')}")
    print(f"来源:   {manifest.get('source_path', '无')}")
    print(f"文件:   {manifest.get('file_path', '无')}")

    error = manifest.get("error_message")
    if error:
        print(f"错误:   {error}")


def main() -> None:
    if len(sys.argv) < 4:
        print(__doc__)
        print("用法:")
        print(f"  python {sys.argv[0]} <workspace> wiki <src-id>")
        print(f"  python {sys.argv[0]} <workspace> curated <src-id>")
        print(f"  python {sys.argv[0]} <workspace> status <src-id>")
        sys.exit(1)

    workspace = Path(sys.argv[1])
    action = sys.argv[2].lower()
    src_id = sys.argv[3]

    if action == "wiki":
        ok = promote_to_wiki(workspace, src_id)
        sys.exit(0 if ok else 1)
    elif action == "curated":
        ok = promote_to_curated(workspace, src_id)
        sys.exit(0 if ok else 1)
    elif action == "status":
        show_status(workspace, src_id)
    else:
        print(f"未知操作: {action}，支持: wiki / curated / status")
        sys.exit(1)


def _update_chunks_trust_level(workspace_path: Path, src_id: str, trust_level: str) -> None:
    """更新某文档所有 chunks 的 trust_level 元数据。

    chunks 的 id 格式为 {src_id}_chunk_NNNN，按前缀匹配查找并批量更新。
    若 chunks collection 不存在或后端不支持 update_metadata，静默跳过。

    Args:
        workspace_path: 工作区路径
        src_id: 文档 manifest ID
        trust_level: 新的信任层（wiki/curated/locked）
    """
    try:
        from dochris.settings import get_settings
        from dochris.vector import get_store

        settings = get_settings()
        # 只有启用了 chunk indexing 才尝试更新（否则无 chunks collection）
        if settings.index_raw_chunks == "true":
            store_cls = get_store(settings.vector_store)
            store = store_cls(persist_directory=str(workspace_path / "data"))  # type: ignore[call-arg]
            if "chunks" not in store.list_collections():
                return
            # 查找该 src_id 的所有 chunk id
            # 通过 metadata.source == src_id 过滤（chunks metadata 含 source 字段）
            # 这里用 get 风格查询获取所有 chunk 再过滤（chunks 量级通常不大）
            try:
                col_client = store._get_client() if hasattr(store, "_get_client") else None
            except Exception:
                col_client = None

            chunk_ids: list[str] = []
            chunk_metas: list[dict[str, Any]] = []
            if col_client is not None:
                try:
                    col = col_client.get_collection(name="chunks")
                    existing = col.get()
                    for i, mid in enumerate(existing.get("ids", [])):
                        meta = existing.get("metadatas", [{}] * len(existing.get("ids", [])))
                        m = meta[i] if i < len(meta) else {}
                        if m.get("source") == src_id:
                            new_meta = dict(m)
                            new_meta["trust_level"] = trust_level
                            chunk_ids.append(mid)
                            chunk_metas.append(new_meta)
                except Exception:
                    pass
            if chunk_ids:
                store.update_metadata("chunks", chunk_ids, chunk_metas)
    except ImportError:
        pass
    except Exception as e:
        logger.warning(f"更新 chunks trust_level 失败 {src_id}: {e}")


if __name__ == "__main__":
    main()
