#!/usr/bin/env python3
"""
Phase 1: 数据摄入（v2 - manifest 集成版）
扫描资料文件夹，按文件类型分类到 raw/，提取元数据，使用符号链接
支持增量处理和文件去重
新增：为每个来源创建 manifest 并追加到 source_index.csv
"""

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import cast

from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn

# 导入统一配置
from dochris.log import append_log
from dochris.manifest import (
    create_manifest,
)
from dochris.settings import (
    LOG_DATE_FORMAT,
    LOG_FORMAT_SIMPLE,
    MAX_FILE_SIZE,
    OBSIDIAN_PATHS,
    SOURCE_PATH,
    get_default_workspace,
    get_file_category,
    get_logs_dir,
    get_progress_file,
    get_raw_dir,
)

# 路径配置（从 config 导入）
KB_PATH = get_default_workspace()
RAW_PATH = get_raw_dir()
LOGS_PATH = get_logs_dir()
PROGRESS_FILE = get_progress_file()


def setup_logging() -> logging.Logger:
    """设置日志系统

    Returns:
        配置好的 logger 实例
    """
    LOGS_PATH.mkdir(parents=True, exist_ok=True)
    log_file = LOGS_PATH / f"phase1_{datetime.now().strftime(LOG_DATE_FORMAT)}.log"
    logger = logging.getLogger("phase1")
    logger.setLevel(logging.DEBUG)

    # 避免重复添加 handler
    if not logger.handlers:
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fmt = logging.Formatter(LOG_FORMAT_SIMPLE)
        fh.setFormatter(fmt)
        logger.addHandler(fh)
        # 不再添加 StreamHandler，CLI 层通过 main.py 的日志配置输出到控制台
    return logger


def load_progress() -> dict:
    """加载 Phase 1 进度

    Returns:
        包含 phase1/phase2/phase3 进度的字典
    """
    default = {
        "phase1": {
            "ingested_files": {},
            "hash_index": {},
            "stats": {"total": 0, "linked": 0, "skipped": 0, "failed": 0},
            "last_update": None,
        },
        "phase2": {},
        "phase3": {},
    }
    if PROGRESS_FILE.exists():
        try:
            data = json.loads(PROGRESS_FILE.read_text(encoding="utf-8"))
            # Merge with defaults to ensure phase1 key exists
            for key, val in default.items():
                if key not in data:
                    data[key] = val
            if "ingested_files" not in data["phase1"]:
                data["phase1"]["ingested_files"] = {}
            if "hash_index" not in data["phase1"]:
                data["phase1"]["hash_index"] = {}
            if "stats" not in data["phase1"]:
                data["phase1"]["stats"] = {"total": 0, "linked": 0, "skipped": 0, "failed": 0}
            return cast(dict, data)
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            pass
    return default


def save_progress(data: dict) -> None:
    """保存进度到文件

    Args:
        data: 进度数据字典
    """
    data["phase1"]["last_update"] = datetime.now().isoformat()
    PROGRESS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def file_hash(filepath: Path) -> str | None:
    """计算文件 SHA256 哈希

    Args:
        filepath: 文件路径

    Returns:
        十六进制哈希字符串，文件不存在或读取失败时返回 None
    """
    try:
        h = hashlib.sha256()
        with open(filepath, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
        return h.hexdigest()
    except (FileNotFoundError, OSError):
        return None


def get_audio_duration(filepath: Path) -> float | None:
    """获取音频/视频时长（秒）

    Args:
        filepath: 音视频文件路径

    Returns:
        时长（秒），失败时返回 None
    """
    import logging

    _logger = logging.getLogger(__name__)
    # 安全验证：确保文件路径存在
    try:
        if not filepath.exists():
            return None
        # 符号链接指向外部路径时仍然允许（源文件可能通过符号链接组织）
    except (OSError, RuntimeError) as e:
        _logger.warning(f"Path validation failed for {filepath}: {e}")
        return None

    try:
        result = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(filepath)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            info = json.loads(result.stdout)
            return float(info.get("format", {}).get("duration", 0))
    except (
        subprocess.TimeoutExpired,
        json.JSONDecodeError,
        FileNotFoundError,
        ValueError,
        KeyError,
    ):
        pass
    return None


def scan_obsidian_vault(vault_path: Path, logger: logging.Logger) -> list[dict]:
    """扫描 Obsidian vault 中的 markdown 文件

    Args:
        vault_path: Obsidian vault 目录路径
        logger: 日志记录器

    Returns:
        文件信息字典列表
    """
    files: list[dict] = []
    if not vault_path.exists():
        return files

    for md_file in vault_path.rglob("*.md"):
        try:
            stat = md_file.stat()
            files.append(
                {
                    "path": str(md_file),
                    "name": md_file.name,
                    "size": stat.st_size,
                    "ext": ".md",
                    "category": "articles",
                    "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                    "type": "obsidian",
                    "source_vault": str(vault_path),
                }
            )
        except OSError as e:
            logger.warning(f"Cannot stat {md_file}: {e}")
    return files


def scan_source_dir(source_path: Path, logger: logging.Logger) -> list[dict]:
    """扫描源目录中的所有文件

    Args:
        source_path: 源目录路径
        logger: 日志记录器

    Returns:
        文件信息字典列表
    """
    files: list[dict] = []
    if not source_path.exists():
        logger.warning(f"Source path does not exist: {source_path}")
        return files

    # 解析源目录绝对路径，用于符号链接边界检查（防路径遍历）
    source_resolved = source_path.resolve()

    for filepath in source_path.rglob("*"):
        # 防御路径遍历：跳过指向源目录外的符号链接
        if filepath.is_symlink():
            try:
                target = filepath.resolve()
                # 检查解析后的目标是否仍在源目录内
                if source_resolved not in target.parents and target != source_resolved:
                    logger.warning(f"跳过指向源目录外的符号链接: {filepath} -> {target}")
                    continue
            except OSError:
                logger.warning(f"无法解析符号链接，跳过: {filepath}")
                continue

        if not filepath.is_file():
            continue

        ext = filepath.suffix.lower()
        category = get_file_category(ext)

        if category is None:
            continue

        try:
            stat = filepath.stat()
            if stat.st_size > MAX_FILE_SIZE:
                logger.debug(f"Skipping large file: {filepath} ({stat.st_size} bytes)")
                continue
            if stat.st_size == 0:
                continue

            entry: dict = {
                "path": str(filepath),
                "name": filepath.name,
                "size": stat.st_size,
                "ext": ext,
                "category": category,
                "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                "type": "file",
            }

            # 音视频获取时长
            if category in ("audio", "videos"):
                duration = get_audio_duration(filepath)
                if duration:
                    entry["duration_seconds"] = duration
                    mins = int(duration // 60)
                    entry["duration_display"] = f"{mins // 60}h{mins % 60}m"

            files.append(entry)
        except OSError as e:
            logger.warning(f"Cannot stat {filepath}: {e}")

    return files


def resolve_path_conflict(
    target_dir: Path, filename: str, logger: logging.Logger, max_attempts: int = 1000
) -> Path | None:
    """解决文件名冲突，生成唯一的目标路径

    如果目标文件已存在，则在文件名后添加递增数字后缀。

    Args:
        target_dir: 目标目录
        filename: 原始文件名
        logger: 日志记录器
        max_attempts: 最大尝试次数

    Returns:
        唯一的目标路径，如果无法解决冲突则返回 None
    """
    dst_path = target_dir / filename
    counter = 1

    # 悬空软链仍占用文件名，不能让复制回退写入它指向的路径。
    while os.path.lexists(dst_path) and counter < max_attempts:
        stem = Path(filename).stem
        suffix = Path(filename).suffix
        dst_name = f"{stem}_{counter}{suffix}"
        dst_path = target_dir / dst_name
        counter += 1

    if counter >= max_attempts and os.path.lexists(dst_path):
        logger.error(f"无法解决文件名冲突: {filename} (尝试了 {max_attempts} 次)")
        return None

    return dst_path


def ingest_file(entry: dict, progress: dict, logger: logging.Logger) -> bool:
    """使用符号链接将文件摄入到 raw/

    Args:
        entry: 文件信息字典
        progress: 进度数据字典
        logger: 日志记录器

    Returns:
        成功返回 True，失败返回 False
    """
    src = Path(entry["path"])
    if not src.exists():
        logger.warning(f"源文件不存在: {src}")
        progress["phase1"]["stats"]["failed"] += 1
        return False

    category = entry["category"]
    hash_val = file_hash(src)

    phase1 = progress["phase1"]

    # hash 计算失败时必须跳过该文件，否则 None 进入 hash_index 会把后续
    # 所有 hash 失败的文件误判为重复而静默丢弃
    if hash_val is None:
        logger.warning(f"无法计算文件哈希（读取失败）: {src}，跳过")
        phase1["stats"]["failed"] += 1
        return False

    # 去重检查
    if hash_val in phase1["hash_index"]:
        existing = phase1["hash_index"][hash_val]
        logger.debug(f"Duplicate: {entry['name']} == {existing}")
        phase1["stats"]["skipped"] += 1
        return True

    # 创建目标路径
    cat_dir = RAW_PATH / category
    cat_dir.mkdir(parents=True, exist_ok=True)

    # 避免文件名冲突
    dst_path = resolve_path_conflict(cat_dir, entry["name"], logger)
    if dst_path is None:
        phase1["stats"]["failed"] += 1
        return False

    rel_dst = str(dst_path.relative_to(KB_PATH))
    created = None
    try:
        try:
            os.symlink(str(src.resolve()), str(dst_path))
        except OSError as e:
            logger.warning(f"无法创建软链，尝试复制 {src}: {e}")
            # 即使其他进程刚刚占用同名路径，也不会覆盖其内容。
            with src.open("rb") as source, dst_path.open("xb") as target:
                created = os.fstat(target.fileno())
                shutil.copyfileobj(source, target)
            shutil.copystat(src, dst_path)
        else:
            created = dst_path.lstat()

        # 来源记录及其索引写入成功，才能计入进度并参与下次去重。
        manifest = create_manifest(
            workspace_path=KB_PATH,
            src_id=None,
            title=entry["name"],
            file_type=category,
            source_path=src.resolve(),
            file_path=rel_dst,
            content_hash=hash_val,
            size_bytes=entry.get("size", 0),
        )
    except (OSError, ValueError, KeyError) as e:
        logger.error(f"写入原始文件或 manifest 失败: {entry['name']}: {e}")
        phase1["stats"]["failed"] += 1
        if created is not None:
            try:
                if os.path.samestat(created, dst_path.lstat()):
                    dst_path.unlink()
                else:
                    logger.warning(f"文件已被替换，保留 {rel_dst}")
            except FileNotFoundError:
                pass
            except OSError as cleanup_error:
                logger.warning(f"无法清理未入库文件 {rel_dst}: {cleanup_error}")
        return False

    phase1["ingested_files"][rel_dst] = {
        "source": str(src),
        "hash": hash_val,
        "category": category,
        "name": entry["name"],
        "size": entry["size"],
        "ingested_at": datetime.now().isoformat(),
    }
    if "duration_seconds" in entry:
        phase1["ingested_files"][rel_dst]["duration_seconds"] = entry["duration_seconds"]
        phase1["ingested_files"][rel_dst]["duration_display"] = entry.get("duration_display", "")

    phase1["hash_index"][hash_val] = entry["name"]
    phase1["stats"]["linked"] += 1

    logger.info(f"  [{category}] {entry['name']} -> {rel_dst} [{manifest['id']}]")
    return True


def run_phase1(
    logger: logging.Logger, dry_run: bool = False, source_path: Path | None = None
) -> dict:
    """执行 Phase 1 数据摄入

    Args:
        logger: 日志记录器
        dry_run: 模拟运行，只显示将要执行的操作
        source_path: 可选的自定义源目录路径（覆盖 SOURCE_PATH 配置）

    Returns:
        total 为累计文件数，linked、skipped 和 failed 仅统计本次执行
    """
    logger.info("=" * 60)
    logger.info("Phase 1: 数据摄入开始")
    if dry_run:
        logger.info("⚠ DRY-RUN 模式: 不会实际执行任何操作")
    logger.info("=" * 60)

    progress = load_progress()

    # 扫描所有源
    all_files: list[dict] = []

    # 确定实际使用的源目录
    effective_source = source_path or SOURCE_PATH

    # 扫描主源目录（如果配置了或传入了）
    if effective_source:
        logger.info(f"扫描源目录: {effective_source}")
        files = scan_source_dir(effective_source, logger)
        logger.info(f"  发现 {len(files)} 个文件")
        all_files.extend(files)
    else:
        logger.info("未配置源目录 (SOURCE_PATH)，跳过扫描")

    # 扫描 Obsidian vaults（如果配置了）
    if OBSIDIAN_PATHS:
        for vault in OBSIDIAN_PATHS:
            logger.info(f"扫描 Obsidian vault: {vault}")
            files = scan_obsidian_vault(vault, logger)
            logger.info(f"  发现 {len(files)} 个 markdown 文件")
            all_files.extend(files)
    else:
        logger.info("未配置 Obsidian vault (OBSIDIAN_PATHS)，跳过扫描")

    # 去重（基于文件名）
    seen_names = {v["name"] for v in progress["phase1"]["ingested_files"].values()}
    new_files = []
    for f in all_files:
        if f["name"] not in seen_names:
            new_files.append(f)

    logger.info(f"已存在 {len(seen_names)} 个文件, 新发现 {len(new_files)} 个文件")

    # 按类别统计
    from collections import Counter

    cat_counts = Counter(f["category"] for f in new_files)
    for cat, count in cat_counts.most_common():
        logger.info(f"  {cat}: {count} 个文件")

    # Dry-run 模式：只显示将要处理的文件
    if dry_run:
        logger.info("=" * 60)
        logger.info("将要处理的文件列表:")
        for i, entry in enumerate(new_files, 1):
            logger.info(
                f"  [{i}] [{entry['category']}] {entry['name']} ({entry.get('size', 0)} bytes)"
            )
        logger.info("=" * 60)
        return {
            "total": len(new_files),
            "linked": len(new_files),
            "skipped": 0,
            "failed": 0,
        }

    # 进度文件保留累计计数；命令只报告本次新增、重复和失败。
    previous = progress["phase1"]["stats"].copy()

    # 使用 rich 进度条（仅在交互模式且有文件时）
    console = Console()
    if new_files and sys.stdout.isatty():
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            console=console,
            transient=False,
        ) as pbar:
            task = pbar.add_task("[cyan]摄入文件...", total=len(new_files))
            for i, entry in enumerate(new_files):
                pbar.update(task, description=f"[cyan]处理: {entry['name'][:40]}")
                ingest_file(entry, progress, logger)
                pbar.advance(task)

                # 每100个文件保存一次进度
                if (i + 1) % 100 == 0:
                    save_progress(progress)
    else:
        # 非交互模式或空列表：使用简单循环
        for i, entry in enumerate(new_files):
            logger.info(f"[{i + 1}/{len(new_files)}] 处理: {entry['name']}")
            ingest_file(entry, progress, logger)

            # 每100个文件保存一次进度
            if (i + 1) % 100 == 0:
                save_progress(progress)

    # 最终保存
    progress["phase1"]["stats"]["total"] = len(progress["phase1"]["ingested_files"])
    save_progress(progress)

    # 输出统计（仅写日志文件，CLI 层在 cmd_ingest 中负责打印）
    cumulative = progress["phase1"]["stats"]
    stats = {key: cumulative[key] - previous[key] for key in ("linked", "skipped", "failed")}
    stats["total"] = cumulative["total"]
    logger.debug(
        f"Phase 1 完成: 总计={stats['total']}, 新增={stats['linked']}, 跳过={stats['skipped']}, 失败={stats['failed']}"
    )

    append_log(
        KB_PATH,
        "ingest",
        f"Phase 1 完成: 新增 {stats['linked']} 文件, 跳过 {stats['skipped']} 文件, 失败 {stats['failed']} 文件, 总计 {stats['total']} 文件",
    )

    return stats


if __name__ == "__main__":
    logger = setup_logging()
    try:
        if run_phase1(logger)["failed"]:
            sys.exit(1)
    except KeyboardInterrupt:
        logger.info("用户中断执行")
        sys.exit(130)
    except OSError as e:
        logger.exception(f"Phase 1 failed (系统错误): {e}")
        sys.exit(1)
    except RuntimeError as e:
        logger.exception(f"Phase 1 failed (runtime error): {e}")
        sys.exit(1)
