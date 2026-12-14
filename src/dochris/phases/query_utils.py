"""
Phase 3 查询工具函数：日志、manifest 索引、关键词搜索、内容提取
"""

import json
import logging
import re

# 导入统一配置
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import openai

from dochris.settings import (
    LOG_DATE_FORMAT,
    LOG_FORMAT_SIMPLE,
    QUERY_MODEL,
    get_data_dir,
    get_default_workspace,
    get_logs_dir,
    get_manifests_dir,
    get_outputs_dir,
    get_wiki_concepts_dir,
    get_wiki_dir,
    get_wiki_summaries_dir,
)

# 路径配置（从 config 导入）
KB_PATH = get_default_workspace()
WIKI_PATH = get_wiki_dir()
WIKI_SUMMARIES_PATH = get_wiki_summaries_dir()
WIKI_CONCEPTS_PATH = get_wiki_concepts_dir()
OUTPUTS_PATH = get_outputs_dir()
OUTPUTS_SUMMARIES_PATH = OUTPUTS_PATH / "summaries"
OUTPUTS_CONCEPTS_PATH = OUTPUTS_PATH / "concepts"
DATA_PATH = get_data_dir()
LOGS_PATH = get_logs_dir()
MANIFESTS_PATH = get_manifests_dir()

# LLM 配置
MODEL = QUERY_MODEL


# 全局缓存
@dataclass(frozen=True, slots=True)
class _SourceInfo:
    """只缓存检索需要的字段，避免为每个匹配项重新读取完整清单。"""

    title: str
    summary_stems: tuple[str, ...]
    one_line: str
    source_hash: str | None
    available: bool


_llm_client_cache: openai.OpenAI | None = None
_chromadb_client_cache: object | None = None
_manifest_index_cache: dict[str, str] | None = None  # file_path → src_id 映射
_source_info_cache: dict[str, _SourceInfo] = {}
_manifest_index_stamp: tuple[Path, int] | None = None
_manifest_index_lock = threading.Lock()  # 保护 manifest 索引缓存的锁


def setup_logging(logs_path: Path | None = None) -> logging.Logger:
    """设置日志系统

    Args:
        logs_path: 日志目录；未提供时从当前 Settings 调用时解析

    Returns:
        配置好的 logger 实例
    """
    resolved_logs_path = get_logs_dir() if logs_path is None else Path(logs_path)
    resolved_logs_path.mkdir(parents=True, exist_ok=True)
    log_file = resolved_logs_path / f"phase3_{datetime.now().strftime(LOG_DATE_FORMAT)}.log"
    logger = logging.getLogger("phase3")
    logger.setLevel(logging.DEBUG)
    for handler in list(logger.handlers):
        if getattr(handler, "_dochris_phase3_handler", False):
            logger.removeHandler(handler)
            handler.close()
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    fmt = logging.Formatter(LOG_FORMAT_SIMPLE)
    fh.setFormatter(fmt)
    ch.setFormatter(fmt)
    fh._dochris_phase3_handler = True  # type: ignore[attr-defined]
    ch._dochris_phase3_handler = True  # type: ignore[attr-defined]
    logger.addHandler(fh)
    logger.addHandler(ch)
    logger.propagate = False
    return logger


# ============================================================
# Manifest 来源追踪
# ============================================================


def _iter_manifest_concepts(manifest: dict) -> Iterator[tuple[str, str]]:
    """兼容旧版字符串概念。损坏的条目既不参与检索，也不占用来源映射。"""
    compiled = manifest.get("compiled_summary")
    if not isinstance(compiled, dict) or not isinstance(compiled.get("concepts"), list):
        return
    for concept in compiled["concepts"]:
        if isinstance(concept, dict):
            name = concept.get("name")
            explanation = concept.get("explanation", "")
        else:
            name, explanation = concept, ""
        if isinstance(name, str) and name.strip() and isinstance(explanation, str):
            yield name.strip(), explanation.strip()


def _source_available(manifest: dict) -> bool:
    """旧库可能没有状态，只有明确未完成编译的记录才屏蔽其残留产物。"""
    return manifest.get("status") not in {"ingested", "compiling", "failed", "compile_failed"}


def _build_manifest_index(*, sources: dict[str, _SourceInfo] | None = None) -> dict[str, str]:
    """构建文件路径 → manifest ID 的索引缓存

    编号摘要以 SRC-ID 为准。旧版标题和概念名只有唯一来源时才可反查。

    Returns:
        文件路径到 manifest ID 的映射字典
    """
    from dochris.manifest import iter_source_manifests
    from dochris.promote import concept_stems, summary_stems

    index: dict[str, str] = {}
    ambiguous: set[str] = set()

    def register(path: str, src_id: str) -> None:
        if path in ambiguous:
            return
        if path in index and index[path] != src_id:
            ambiguous.add(path)
            del index[path]
            return
        index[path] = src_id

    for m in iter_source_manifests(MANIFESTS_PATH):
        src_id = m["id"]
        fp = m.get("file_path")
        if isinstance(fp, str) and fp:
            register(fp, src_id)
        title = m["title"].strip() if isinstance(m.get("title"), str) else ""
        stems = summary_stems(src_id, title)
        if sources is not None:
            compiled = m.get("compiled_summary")
            line = compiled.get("one_line") if isinstance(compiled, dict) else None
            sources[src_id] = _SourceInfo(
                title=title,
                summary_stems=stems,
                one_line=line.strip() if isinstance(line, str) else "",
                source_hash=m.get("content_hash") or None,
                available=_source_available(m),
            )
        for stem in stems:
            for layer in ("wiki", "outputs"):
                register(f"{layer}/summaries/{stem}.md", src_id)
        for name, _ in _iter_manifest_concepts(m):
            for stem in concept_stems(src_id, name):
                for layer in ("wiki", "outputs"):
                    register(f"{layer}/concepts/{stem}.md", src_id)
    return index


def _manifest_snapshot() -> tuple[dict[str, str], dict[str, _SourceInfo]]:
    """路径和来源身份一起更新，避免在生成引用时按复用的编号重新取哈希。"""
    global _manifest_index_cache, _manifest_index_stamp, _source_info_cache
    with _manifest_index_lock:
        # manifest.py 使用原子替换写入，新增、更新和删除均改变父目录时间。
        try:
            stamp = (MANIFESTS_PATH, MANIFESTS_PATH.stat().st_mtime_ns)
        except OSError:
            return {}, {}
        if _manifest_index_cache is None or _manifest_index_stamp != stamp:
            sources: dict[str, _SourceInfo] = {}
            _manifest_index_cache = _build_manifest_index(sources=sources)
            _source_info_cache = sources
            _manifest_index_stamp = stamp
        return _manifest_index_cache, _source_info_cache


def _get_manifest_id(file_path: str) -> str | None:
    """仅兼容明确的工作区路径，避免同名的原文件、摘要、概念相互冒认。"""
    index, _ = _manifest_snapshot()
    relative = Path(*Path(file_path).parts[-3:]).as_posix()
    return index.get(file_path) or index.get(relative)


def _get_manifest_status(src_id: str) -> str | None:
    """获取 manifest 状态

    Args:
        src_id: Manifest ID（如 "SRC-0001"）

    Returns:
        状态字符串，如果未找到则返回 None
    """
    if not src_id:
        return None
    manifest_file = MANIFESTS_PATH / f"{src_id}.json"
    if not manifest_file.exists():
        return None
    try:
        with open(manifest_file, encoding="utf-8") as f:
            m = json.load(f)
        status = m.get("status")
        return cast(str | None, status)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None


# ============================================================
# 关键词搜索（通用）
# ============================================================


def _search_files(search_dir: Path, sources: dict[str, _SourceInfo]) -> dict[str, Path]:
    """按实际文件归并标题软链接，保留标题供检索和展示。"""
    directory = search_dir.resolve()
    files: dict[str, Path] = {}
    for path in sorted(search_dir.glob("*.md")):
        if not path.is_symlink():
            files.setdefault(path.name, path)
            continue
        try:
            target = path.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if target.parent == directory and target.suffix == ".md":
            source = sources.get(target.stem)
            previous = files.get(target.name)
            if source and previous and previous.stem in source.summary_stems[1:]:
                continue
            files[target.name] = path
    return files


def _compiled_summary_concepts(text: str) -> list[str] | None:
    """仅识别 CompilerWorker 保存的完整章节顺序。空列表也是合法的编译产物。"""
    if not text.startswith("# "):
        return None
    for heading in ("Key Points", "Detailed Summary", "Concepts"):
        _, marker, text = text.partition(f"\n## {heading}\n")
        if not marker:
            return None
    return re.findall(r"^- \[\[(.+?)\]\]$", text, re.MULTILINE)


def _orphaned_concepts(search_dir: Path, sources: dict[str, _SourceInfo]) -> set[tuple[str, str]]:
    """只认同层孤立的编号摘要明确列出的概念，无清单的手工笔记仍可检索。"""
    from dochris.promote import concept_stems

    concepts: set[tuple[str, str]] = set()
    for path in (search_dir.parent / "summaries").glob("SRC-*.md"):
        match = re.fullmatch(r"(SRC-\d+)(?:_\d+)?", path.stem)
        if not match or match[1] in sources or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name in _compiled_summary_concepts(text) or []:
            concepts.update((stem, name) for stem in concept_stems(match[1], name))
    return concepts


def _keyword_search(
    query: str,
    search_dir: Path,
    top_k: int,
    extract_fn: Callable[[Path, str], dict],
    source_label: str,
) -> list[dict[str, Any]]:
    """通用关键词搜索

    Args:
        query: 搜索关键词
        search_dir: 搜索目录
        top_k: 最大返回数
        extract_fn: 提取函数，接收 (file_path, text) 返回 dict
        source_label: 来源标签（"wiki" / "outputs"）
    """
    if not search_dir.exists():
        return []

    results = []
    query_lower = query.lower()
    query_terms = _split_query_terms(query_lower)

    index, sources = _manifest_snapshot()
    orphaned: set[tuple[str, str]] | None = None
    for filename, md_file in _search_files(search_dir, sources).items():
        file_path = f"{source_label}/{search_dir.name}/{filename}"
        src_id = index.get(file_path)
        source = sources.get(src_id) if src_id else None
        if source and not source.available:
            continue
        # 编号重用后，残留的旧标题软链接可能仍指向这个编号。
        if (
            source
            and search_dir.name == "summaries"
            and source.title
            and md_file.name != filename
            and md_file.stem not in source.summary_stems
        ):
            continue
        if not src_id and search_dir.name == "concepts":
            suffix = re.search(r"_(SRC-\d+)\.md$", filename)
            if suffix and suffix.group(1) in sources:
                # 来源存在，但该编号的当前概念表中没有这个产物。
                continue
        try:
            text = (search_dir / filename).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text_lower = text.lower()

        score = 0
        stem = md_file.stem.lower()
        if filename != md_file.name and Path(filename).stem.lower() in query_lower:
            stem = Path(filename).stem.lower()

        # 文件名精确匹配
        if stem in query_lower:
            score += 10

        # 术语匹配
        for term in query_terms:
            if term in stem:
                score += 5
            count = text_lower.count(term)
            score += min(count, 3)

        if score > 0 and _has_strong_keyword_evidence(
            query_lower,
            stem,
            text_lower,
            query_terms,
        ):
            if not src_id and search_dir.name == "summaries":
                # 按软链接实际指向的编号判断。仅有编号或标题不能证明是编译产物。
                numbered = re.fullmatch(r"(SRC-\d+)(?:_\d+)?\.md", filename)
                if (
                    numbered
                    and numbered[1] not in sources
                    and _compiled_summary_concepts(text) is not None
                ):
                    continue
            if not src_id and search_dir.name == "concepts" and text.startswith("# "):
                name, separator, _ = text[2:].partition("\n\n")
                if separator and "\n" not in name:
                    if orphaned is None:
                        orphaned = _orphaned_concepts(search_dir, sources)
                    if (Path(filename).stem, name) in orphaned:
                        continue
            item = extract_fn(md_file, text)
            # 晋升时只复制编号文件，旧标题软链接可能不在 wiki 中。
            if (
                source
                and source.one_line
                and item.get("one_line") not in (None, "", source.one_line)
            ):
                continue
            item["score"] = score
            item["source"] = source_label
            item["file"] = str(md_file)
            item["file_path"] = file_path
            item["manifest_id"] = src_id
            item["source_hash"] = source.source_hash if source else None
            results.append(item)

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top_k]


def _split_query_terms(query: str) -> set[str]:
    """拆分查询词，兼容英文空格词和中文连续短语。"""
    terms: set[str] = set()
    for token in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", query.lower()):
        terms.add(token)
        if re.fullmatch(r"[\u4e00-\u9fff]+", token):
            terms.update(token[i : i + 2] for i in range(len(token) - 1))
            terms.update(token[i : i + 3] for i in range(len(token) - 2))
    return {term for term in terms if term}


def _has_strong_keyword_evidence(
    query: str,
    name: str,
    text: str,
    query_terms: set[str] | None = None,
) -> bool:
    """过滤多词查询中仅命中一个偶然短片段的假相关结果。"""
    terms = query_terms if query_terms is not None else _split_query_terms(query)
    if not terms:
        return False

    query_tokens = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", query.lower())
    name_lower = name.lower()
    text_lower = text.lower()
    matched_terms = {term for term in terms if term in name_lower or term in text_lower}
    if not matched_terms:
        return False

    compact_query = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", query.lower())
    compact_name = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", name_lower)
    compact_text = re.sub(r"\s+", "", text_lower)

    filename_or_name_match = bool(
        compact_name
        and (compact_name in compact_query or any(term in name_lower for term in matched_terms))
    )
    full_phrase_match = bool(
        len(compact_query) >= 2 and (compact_query in compact_name or compact_query in compact_text)
    )
    single_explicit_term = len(query_tokens) == 1
    multiple_terms_match = len(matched_terms) >= 2
    repeated_text_match = any(text_lower.count(term) >= 2 for term in matched_terms)

    return (
        filename_or_name_match
        or full_phrase_match
        or single_explicit_term
        or multiple_terms_match
        or repeated_text_match
    )


def _extract_concept(file_path: Path, text: str) -> dict:
    """从概念文件提取定义"""
    definition = ""
    for line in text.split("\n"):
        if line.startswith("## 定义"):
            continue
        if line.startswith("## "):
            break
        if line.strip() and not line.startswith("#"):
            definition += line + "\n"

    return {
        "name": file_path.stem,
        "title": file_path.stem,
        "definition": definition.strip(),
        "content": definition.strip(),
    }


def _extract_summary(file_path: Path, text: str) -> dict:
    """从摘要文件提取一句话摘要和要点"""
    one_line = ""
    key_points = []
    section = ""
    heading = ""
    has_structured_section = False

    for line in text.split("\n"):
        stripped = line.strip()
        lower = stripped.lower()

        if stripped.startswith("# ") and not heading:
            heading = stripped[2:].strip()

        if stripped.startswith("## 一句话摘要") or lower.startswith("## one-line"):
            section = "one_line"
            has_structured_section = True
            continue
        elif stripped.startswith("## 要点") or lower.startswith("## key points"):
            section = "key_points"
            has_structured_section = True
            continue
        elif lower.startswith("## detailed summary"):
            has_structured_section = True
            section = ""
            continue
        elif stripped.startswith("## "):
            section = ""

        if section == "one_line" and stripped:
            one_line = stripped
        elif section == "key_points" and stripped.startswith("- "):
            key_points.append(stripped[2:])

    if not one_line and heading and has_structured_section:
        one_line = heading

    content_parts = []
    if one_line:
        content_parts.append(one_line)
    for kp in key_points[:3]:
        content_parts.append(f"• {kp}")

    return {
        "title": file_path.stem,
        "one_line": one_line,
        "key_points": key_points[:3],
        "content": "\n".join(content_parts),
    }
