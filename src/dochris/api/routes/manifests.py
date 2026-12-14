"""Manifest 路由 — GET /api/v1/manifests"""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response

from dochris.api.preview import preview_envelope
from dochris.manifest import get_all_manifests, get_manifest, update_manifest_status
from dochris.settings import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["manifests"])


@router.get("/manifests")
async def list_manifests(
    limit: int = 100, offset: int = 0, status: str | None = None
) -> list[dict[str, Any]]:
    """获取 manifest 列表（支持分页和状态过滤）

    Args:
        limit: 返回数量上限（默认 100，最大 1000）
        offset: 偏移量
        status: 按状态过滤（如 compiled, ingested, failed）
    """
    settings = get_settings()
    all_manifests = get_all_manifests(settings.workspace, status=status)
    manifests = all_manifests[offset : offset + min(limit, 1000)]
    # 清理不可序列化的字段
    result = []
    for m in manifests:
        item: dict[str, Any] = {
            "id": m.get("id", ""),
            "title": m.get("title", ""),
            "type": m.get("type", "unknown"),
            "status": m.get("status", "unknown"),
            "quality_score": m.get("quality_score"),
            "trust_level": m.get("trust_level"),
            "file_path": m.get("file_path", ""),
            "size_bytes": m.get("size_bytes", 0),
            "original_filename": m.get("original_filename", m.get("title", "")),
            "error_message": m.get("error_message", ""),
        }
        # 保留编译摘要
        summary = m.get("compiled_summary") or m.get("summary")
        if isinstance(summary, dict):
            item["compiled_summary"] = {
                "one_line": summary.get("one_line", ""),
                "key_points": summary.get("key_points", []),
                "detailed_summary": summary.get("detailed_summary", ""),
                "concepts": summary.get("concepts", []),
                "quality_score": summary.get("quality_score"),
                "provenance": summary.get("provenance"),
                "lint": summary.get("lint"),
            }
        result.append(item)
    return result


@router.post("/manifests/reset-failed")
async def reset_failed_manifests(
    preview: bool = Query(default=False, description="SEC-05：仅返回预览，不执行重置"),
) -> dict[str, Any]:
    """将所有失败文件重置为待编译状态

    SEC-05：``preview=true`` 时不执行重置，返回将被重置的 manifest 清单。
    """
    settings = get_settings()
    workspace = settings.workspace
    manifests = get_all_manifests(workspace)
    resettable = [
        m for m in manifests if m.get("status") in ("failed", "compile_failed") and m.get("id")
    ]
    if preview:
        return preview_envelope(
            "reset_failed",
            f"将把 {len(resettable)} 个失败 manifest 重置为 ingested",
            [
                {
                    "id": m.get("id"),
                    "title": m.get("title", ""),
                    "from_status": m.get("status"),
                    "to_status": "ingested",
                }
                for m in resettable
            ],
        )
    for m in resettable:
        update_manifest_status(workspace, str(m["id"]), "ingested")
    return {"reset_count": len(resettable)}


_PREVIEW_MAX_BYTES = 2 * 1024 * 1024


@router.get("/manifests/{src_id}/source")
def preview_source(
    src_id: str, response: Response, source_hash: str | None = None
) -> dict[str, str]:
    """只读预览已导入的托管文本。不接受路径，也不回退读取外部 source_path。"""
    missing = HTTPException(status_code=404, detail="无法打开托管原文。请在本机核对源文件。")
    if not re.fullmatch(r"SRC-[0-9]{4,}", src_id):
        raise missing
    workspace = get_settings().workspace.resolve()
    try:
        record = get_manifest(workspace, src_id)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail="来源记录已损坏，无法核对原文。") from exc
    if (
        not isinstance(record, dict)
        or record.get("id") != src_id
        or not isinstance(record.get("file_path"), str)
    ):
        raise missing
    if source_hash is not None and source_hash != record.get("content_hash"):
        raise HTTPException(status_code=409, detail="来源版本已变更，请重新查询后核对原文。")
    relative = Path(record["file_path"])
    if relative.is_absolute() or ".." in relative.parts or relative.parts[:1] != ("raw",):
        raise missing
    try:
        path = (workspace / relative).resolve(strict=True)
        if not path.is_relative_to(workspace / "raw") or not path.is_file():
            raise missing
        if path.suffix.lower() not in {".md", ".markdown", ".txt", ".rst"}:
            raise HTTPException(
                status_code=415, detail="暂不支持在线预览此格式，请打开本地原文件。"
            )
        with path.open("rb") as source:
            contents = source.read(_PREVIEW_MAX_BYTES + 1)
    except (OSError, RuntimeError, ValueError) as exc:
        raise missing from exc
    if len(contents) > _PREVIEW_MAX_BYTES:
        raise HTTPException(status_code=413, detail="原文超过 2 MiB，请在本机查看。")
    digest = hashlib.sha256(contents).hexdigest()
    if digest != record.get("content_hash"):
        raise HTTPException(
            status_code=409, detail="无法确认原文与导入时一致，请核对文件并重新导入。"
        )
    try:
        text = contents.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=415, detail="仅支持 UTF-8 编码的原文。") from exc
    response.headers["Cache-Control"] = "no-store"
    return {"id": src_id, "filename": path.name, "text": text, "sha256": digest}
