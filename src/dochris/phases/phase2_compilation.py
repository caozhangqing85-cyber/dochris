#!/usr/bin/env python3
"""
PDF 编译系统 - v7 (模块化重构版)
Dochris 知识库编译系统的核心模块

优化版本：v7
优化日期：2026-04-08

核心改进：
- 引入 SHA256 缓存 (避免重复编译相同内容)
- 设置 temperature=0.1 (确保稳定输出)
- 模块化设计 (职责分离)
- 分类文件处理 (代码/PDF/文档)
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable
from datetime import datetime
from typing import Any

from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
)

# 导入核心模块
from dochris.core.cache import cache_dir, clear_cache
from dochris.manifest import get_all_manifests, get_manifest
from dochris.settings import (
    BATCH_SIZE,
    CACHE_RETENTION_DAYS,
    DEFAULT_API_KEY,
    DEFAULT_CONCURRENCY,
    LOG_DATE_FORMAT,
    LOG_FORMAT,
    OPENROUTER_API_BASE,
    OPENROUTER_MODEL,
    get_default_workspace,
    get_logs_dir,
    get_settings,
)
from dochris.workers.compiler_worker import CompilerWorker
from dochris.workers.monitor_worker import MonitorWorker

# ============================================================
# 日志设置
# ============================================================


def setup_logging() -> logging.Logger:
    """设置日志系统

    Returns:
        配置好的 logger 实例
    """
    log_dir = get_logs_dir()
    log_dir.mkdir(parents=True, exist_ok=True)

    log_file = log_dir / f"phase2_{datetime.now().strftime(LOG_DATE_FORMAT)}.log"

    logging.basicConfig(
        level=logging.INFO,
        format=LOG_FORMAT,
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )

    return logging.getLogger()


# ============================================================
# 主编译函数
# ============================================================


async def compile_all(
    max_concurrent: int = DEFAULT_CONCURRENCY,
    limit: int | None = None,
    use_openrouter: bool = False,
    dry_run: bool = False,
    api_base: str | None = None,
    model: str | None = None,
    progress_callback: Callable[..., None] | None = None,
    *,
    source_hashes: dict[str, str] | None = None,
) -> None:
    """编译所有待编译的文档

    Args:
        max_concurrent: 最大并发数
        limit: 限制编译数量（用于测试）
        use_openrouter: 是否使用 OpenRouter API
        dry_run: 模拟运行，只显示将要执行的操作
        progress_callback: 编译进度更新回调
        source_hashes: API 提交时选定的文档 ID 与内容哈希，未指定时只扫描待编译文档
    """
    settings = get_settings()
    workspace = get_default_workspace()
    logger = logging.getLogger(__name__)

    # 检测是否使用 OpenRouter
    if use_openrouter:
        selected_api_base = api_base or OPENROUTER_API_BASE
        selected_model = model or OPENROUTER_MODEL
        logger.info(f"✓ 使用 OpenRouter (免费模型: {selected_model})")
    else:
        selected_api_base = api_base or settings.api_base
        selected_model = model or settings.model
        logger.info(f"✓ 使用默认 API ({selected_model})")

    # 获取待编译的 manifest
    all_manifests = (
        get_all_manifests(workspace, status="ingested")
        if source_hashes is None
        else [{"id": src_id} for src_id in source_hashes]
    )

    if limit:
        all_manifests = all_manifests[:limit]
        logger.info(f"⚠ 限制编译数量: {limit}")

    logger.info(f"📊 待编译文档: {len(all_manifests)} 个")

    if not all_manifests:
        logger.info("✅ 没有待编译的文档")
        return

    # Dry-run 模式
    if dry_run:
        logger.info("=" * 60)
        logger.info("⚠ DRY-RUN 模式: 不会实际执行任何操作")
        logger.info("=" * 60)
        logger.info("将要编译的文档:")
        total_estimated_calls = 0
        for i, m in enumerate(all_manifests, 1):
            file_size = m.get("size_bytes", 0)
            # 估算 API 调用次数（基于文件大小）
            if file_size > 100000:  # > 100KB 可能需要多次调用
                estimated_calls = 3
            elif file_size > 50000:  # > 50KB 可能需要 2 次
                estimated_calls = 2
            else:
                estimated_calls = 1
            total_estimated_calls += estimated_calls
            logger.info(
                f"  [{i}] {m['id']}: {m.get('title', 'N/A')} "
                f"({file_size} bytes, ~{estimated_calls} API calls)"
            )
        logger.info("=" * 60)
        logger.info(f"总计: {len(all_manifests)} 个文档")
        logger.info(f"预估 API 调用次数: ~{total_estimated_calls} 次")
        # 粗略估算费用（假设每次调用 0.001 元）
        estimated_cost = total_estimated_calls * 0.001
        logger.info(f"预估费用: ~¥{estimated_cost:.2f}")
        logger.info("=" * 60)
        return

    # 创建 worker（显式传入 workspace，避免全局 Settings 缓存导致路径不一致）
    worker = CompilerWorker(
        api_key=settings.api_key or DEFAULT_API_KEY or "",
        base_url=selected_api_base,
        model=selected_model,
        workspace=workspace,
    )

    # 创建监控（显式传入 workspace）
    monitor = MonitorWorker(workspace=workspace)

    # 并发编译
    semaphore = asyncio.Semaphore(max_concurrent)
    active_files: set[str] = set()
    processed_count = 0
    success_count = 0
    fail_count = 0
    failed_files: list[str] = []
    failure_details: list[dict[str, Any]] = []

    logger.info(f"🚀 开始编译 (并发数: {max_concurrent})")

    def emit_progress() -> None:
        if progress_callback is None:
            return
        progress_callback(
            processed=processed_count,
            compiled=success_count,
            failed=fail_count,
            current_files=sorted(active_files),
            failed_files=sorted(failed_files),
            failures=list(failure_details),
        )

    def record_failure(src_id: str, exc: BaseException | None, reason: str) -> None:
        """记录单个失败文档，附脱敏错误摘要。"""
        from dochris.core.error_sanitizer import error_summary

        failed_files.append(src_id)
        failure_details.append(
            {
                "src_id": src_id,
                "error": error_summary(exc) if exc is not None else reason,
            }
        )

    async def compile_one(src_id: str) -> dict[str, Any] | None:
        nonlocal processed_count, success_count, fail_count

        async with semaphore:
            active_files.add(src_id)
            emit_progress()
            completed = False
            try:
                if source_hashes is not None:
                    # 排队时资料可能被删除、更换或已由其他进程处理，不能改写新状态。
                    current = get_manifest(workspace, src_id)
                    if (
                        not current
                        or current.get("status") not in {"ingested", "failed"}
                        or (current.get("content_hash") or "") != source_hashes[src_id]
                    ):
                        raise RuntimeError("文档已被删除、替换或处理，请刷新文件列表")
                result = await worker.compile_document(src_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                fail_count += 1
                completed = True
                record_failure(src_id, exc, "编译异常")
                logger.error(f"文档 {src_id} 编译异常: {type(exc).__name__}: {exc}")
                return None
            else:
                if result:
                    success_count += 1
                else:
                    fail_count += 1
                    record_failure(src_id, None, "编译返回空结果")
                completed = True
                return result
            finally:
                if completed:
                    processed_count += 1
                active_files.discard(src_id)
                emit_progress()

    # 分批处理 (避免一次性创建太多任务)
    batch_size = BATCH_SIZE

    # 使用 rich 进度条（仅在交互模式时）
    console = Console()
    if sys.stdout.isatty():
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TimeRemainingColumn(),
            console=console,
        ) as pbar:
            task = pbar.add_task("[cyan]编译文档...", total=len(all_manifests))

            for i in range(0, len(all_manifests), batch_size):
                batch = all_manifests[i : i + batch_size]

                tasks = [compile_one(m["id"]) for m in batch]
                await asyncio.gather(*tasks, return_exceptions=True)

                # 更新进度条
                pbar.update(task, completed=processed_count)
    else:
        # 非交互模式：使用简单日志
        for i in range(0, len(all_manifests), batch_size):
            batch = all_manifests[i : i + batch_size]
            logger.info(f"📦 处理批次 {i // batch_size + 1}: {len(batch)} 个文档")

            tasks = [compile_one(m["id"]) for m in batch]
            await asyncio.gather(*tasks, return_exceptions=True)

            # 打印进度
            percentage = (processed_count / len(all_manifests)) * 100
            logger.info(f"📈 进度: {processed_count}/{len(all_manifests)} ({percentage:.1f}%)")

    # 打印最终报告
    logger.info(f"\n{'=' * 60}")
    if fail_count:
        logger.info("⚠️ 编译完成（部分失败）")
    else:
        logger.info("✅ 编译完成")
    logger.info(f"{'=' * 60}")
    logger.info(f"成功: {success_count} 个")
    logger.info(f"失败: {fail_count} 个")
    if failed_files:
        logger.warning(f"失败文档: {', '.join(sorted(failed_files))}")
    logger.info(f"总计: {len(all_manifests)} 个")

    # 打印详细报告
    monitor.print_report()

    # 清理旧缓存
    logger.info("🧹 清理旧缓存...")
    cleaned = clear_cache(cache_dir(workspace), older_than_days=CACHE_RETENTION_DAYS)
    logger.info(f"✓ 清理了 {cleaned} 个缓存文件")


# ============================================================
# 主函数
# ============================================================


def main() -> None:
    """主函数入口"""
    setup_logging()
    logger = logging.getLogger(__name__)

    parser = argparse.ArgumentParser(
        description="知识库编译系统 v7 (模块化重构版)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 使用默认配置编译所有文档
  python phase2_compilation.py

  # 编译前 10 个文档
  python phase2_compilation.py --limit 10

  # 使用 OpenRouter 免费模型
  python phase2_compilation.py --openrouter

  # 使用 4 个并发编译
  python phase2_compilation.py --concurrency 4

  # 清理缓存
  python phase2_compilation.py --clear-cache
        """,
    )

    parser.add_argument(
        "--concurrency",
        type=int,
        default=DEFAULT_CONCURRENCY,
        help=f"并发数 (默认: {DEFAULT_CONCURRENCY})",
    )

    parser.add_argument("--limit", type=int, default=None, help="限制编译数量")

    parser.add_argument("--openrouter", action="store_true", help="使用 OpenRouter 免费模型 (推荐)")

    parser.add_argument("--clear-cache", action="store_true", help="清理旧缓存 (保留最近 30 天)")

    parser.add_argument("--clear-all-cache", action="store_true", help="清理所有缓存")

    parser.add_argument("--model", type=str, default=None, help="指定模型名称")

    parser.add_argument("--api-base", type=str, default=None, help="指定 API 基础 URL")

    args = parser.parse_args()

    # 验证 API 密钥（编译命令需要）
    settings = get_settings()
    if (
        not args.clear_cache
        and not args.clear_all_cache
        and not (settings.api_key or DEFAULT_API_KEY)
    ):
        logger.error("❌ 错误: OPENAI_API_KEY 环境变量未设置")
        logger.error("请设置: export OPENAI_API_KEY='your-api-key'")
        sys.exit(1)

    # 清理缓存命令
    if args.clear_cache or args.clear_all_cache:
        workspace = get_default_workspace()
        if args.clear_all_cache:
            logger.info("🗑️ 清理所有缓存...")
            cleared = clear_cache(cache_dir(workspace), older_than_days=0)
            logger.info(f"✓ 清理了 {cleared} 个缓存文件")
        else:
            logger.info(f"🧹 清理旧缓存 (保留最近 {CACHE_RETENTION_DAYS} 天)...")
            cleared = clear_cache(cache_dir(workspace), older_than_days=CACHE_RETENTION_DAYS)
            logger.info(f"✓ 清理了 {cleared} 个缓存文件")
        return

    # 编译命令
    logger.info(f"\n{'=' * 60}")
    logger.info("🚀 知识库编译系统 v7 启动")
    logger.info(f"{'=' * 60}")

    asyncio.run(
        compile_all(
            max_concurrent=args.concurrency,
            limit=args.limit,
            use_openrouter=args.openrouter,
            api_base=args.api_base,
            model=args.model,
        )
    )

    logger.info(f"\n{'=' * 60}")
    logger.info("✅ 任务完成")
    logger.info(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
