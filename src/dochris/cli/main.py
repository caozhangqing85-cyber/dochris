#!/usr/bin/env python3
"""
dochris CLI 主入口

提供统一的命令行接口访问所有知识库功能。

Usage:
    kb init                       # 初始化工作区
    kb doctor                     # 环境诊断
    kb ingest [path]              # Phase 1: 摄入文件
    kb compile [limit]            # Phase 2: 编译
    kb query "关键词" [options]    # Phase 3: 查询
    kb status                     # 显示状态概览
    kb promote <src_id> --to <target>  # Promote 操作
    kb quality [--report]         # 质量检查
    kb vault <subcommand>         # Obsidian 联动
    kb config                     # 显示当前配置
    kb version                    # 显示版本
    kb --completion bash          # 生成 shell 补全脚本
"""

import argparse
import atexit
import logging
import sys
import traceback
from typing import Any

from dochris import __version__
from dochris.cli.cli_clean import cmd_clean
from dochris.cli.cli_compile import cmd_compile
from dochris.cli.cli_completion import completion_script
from dochris.cli.cli_config import cmd_version
from dochris.cli.cli_doctor import cmd_doctor
from dochris.cli.cli_export import cmd_export
from dochris.cli.cli_graph import cmd_graph
from dochris.cli.cli_ingest import cmd_ingest
from dochris.cli.cli_init import cmd_init
from dochris.cli.cli_plugin import cmd_plugin, setup_plugin_parser
from dochris.cli.cli_query import cmd_query
from dochris.cli.cli_review import cmd_promote, cmd_quality, cmd_status
from dochris.cli.cli_serve import cmd_serve
from dochris.cli.cli_storage import cmd_storage
from dochris.cli.cli_utils import (
    EXIT_CONFIG_ERROR,
    EXIT_FAILURE,
    EXIT_NETWORK_ERROR,
    EXIT_USAGE_ERROR,
    format_error,
)
from dochris.cli.cli_vault import cmd_vault
from dochris.exceptions import (
    APIKeyError,
    ConfigurationError,
    FileProcessingError,
    KnowledgeBaseError,
    LLMConnectionError,
    LLMContentFilterError,
    LLMError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from dochris.log_config import setup_logging
from dochris.settings import get_settings

logger = logging.getLogger(__name__)


def _setup_logging(settings: Any, log_format: str = "text") -> None:
    """配置统一的日志格式和级别

    Args:
        settings: Settings 实例
        log_format: 日志格式 ("text" 或 "json")
    """
    setup_logging(
        level=settings.log_level,
        log_format=log_format,
    )


def main() -> int:
    """主入口函数

    Returns:
        退出码（0 表示成功，非 0 表示错误）
    """
    # Explicit read-only audits must not load .env, configure logs or initialize LLMs.
    from dochris.cli.offline_audit import offline_audit_args

    offline_args = offline_audit_args(sys.argv[1:])
    if offline_args is not None:
        return cmd_storage(offline_args)

    # 注册资源清理函数（在程序退出时自动调用）
    from dochris.core.llm_client import cleanup_all_clients

    atexit.register(cleanup_all_clients)

    # 获取配置
    settings = get_settings()

    # 临时解析器：只解析 --log-format 参数（在完整解析之前需要配置日志）
    temp_parser = argparse.ArgumentParser(add_help=False)
    temp_parser.add_argument(
        "--log-format",
        choices=["text", "json"],
        default="text",
    )
    temp_args, _ = temp_parser.parse_known_args()
    log_format = temp_args.log_format

    # 配置日志
    _setup_logging(settings, log_format=log_format)

    # 自举/信息命令必须能在尚未配置 LLM 时运行。
    raw_args = sys.argv[1:]
    skip_config_validation = (
        not raw_args
        or any(arg in {"-h", "--help", "--version", "--completion"} for arg in raw_args)
        or any(arg in {"init", "doctor", "version"} for arg in raw_args)
    )
    if not skip_config_validation:
        try:
            warnings = settings.validate()
            for warning in warnings:
                logger.warning(f"配置警告: {warning}")
        except ValueError as e:
            print(format_error("配置验证", str(e), hint="运行 'kb init' 重新配置"))
            return EXIT_CONFIG_ERROR

    parser = argparse.ArgumentParser(
        prog="kb",
        description="dochris: 个人知识库编译系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  kb init                             # 初始化工作区
  kb ingest                           # 摄入文件（使用默认源目录）
  kb ingest /path/to/materials        # 从指定目录摄入
  kb compile                          # 编译所有待编译文档
  kb compile 10                       # 编译前 10 个
  kb compile --concurrency 4          # 使用 4 个并发编译
  kb query "费曼技巧"                 # 查询知识库
  kb query "深度学习" --mode concept  # 仅搜索概念
  kb status                           # 显示系统状态
  kb promote SRC-0001 --to wiki       # 晋升到 wiki
  kb quality --report                 # 生成质量报告
  kb storage audit                    # 审计存储重复文件
  kb vault seed "财富自由"            # 从 Obsidian 拉取笔记
  kb config                           # 显示当前配置
  kb version                          # 显示版本
        """,
    )

    parser.add_argument("--verbose", "-v", action="store_true", help="显示详细输出")
    parser.add_argument("--quiet", "-q", action="store_true", help="静默模式，仅输出错误信息")
    parser.add_argument(
        "--log-format",
        choices=["text", "json"],
        default="text",
        help="日志格式（默认: text，json 便于 ELK/Datadog 集成）",
    )
    parser.add_argument("--version", action="store_true", help="显示版本信息")
    parser.add_argument(
        "--completion",
        choices=["bash", "zsh", "fish"],
        help="生成 shell 补全脚本",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        title="可用命令",
        description="知识库管理命令",
        help="使用 <command> -h 查看具体帮助",
    )

    # init 命令
    parser_init = subparsers.add_parser(
        "init",
        help="初始化工作区",
        description="初始化知识库工作区，创建目录结构和配置文件",
    )
    parser_init.add_argument(
        "path",
        nargs="?",
        default=None,
        help="工作区路径（可选，默认 ~/.dochris/knowledge-base）",
    )
    parser_init.add_argument(
        "--non-interactive",
        "-n",
        action="store_true",
        help="非交互模式（跳过所有 input 提示，适合 CI/CD）",
    )
    parser_init.add_argument(
        "--api-key",
        default=None,
        help="API Key（非交互模式下使用，也可通过 OPENAI_API_KEY 环境变量设置）",
    )

    # doctor 命令
    subparsers.add_parser(
        "doctor",
        help="环境诊断",
        description="检查系统环境、配置和依赖，诊断潜在问题",
    )

    # ingest 命令
    parser_ingest = subparsers.add_parser(
        "ingest",
        help="Phase 1: 摄入文件",
        description="扫描源目录，创建 manifest，将文件链接到 raw/",
    )
    parser_ingest.add_argument(
        "path", nargs="?", default=None, help="源目录路径（默认使用配置中的 SOURCE_PATH）"
    )
    parser_ingest.add_argument(
        "--dry-run",
        action="store_true",
        help="模拟运行，只显示将要执行的操作",
    )

    # compile 命令
    parser_compile = subparsers.add_parser(
        "compile",
        help="Phase 2: 编译文档",
        description="使用 LLM 编译已摄入的文档，输出到 outputs/",
    )
    parser_compile.add_argument(
        "limit",
        nargs="?",
        type=int,
        default=None,
        help="[已弃用，请使用 --limit] 编译数量限制（默认编译所有）",
    )
    parser_compile.add_argument(
        "--limit",
        "-n",
        type=int,
        default=None,
        dest="named_limit",
        help="编译数量限制（默认编译所有）",
    )
    parser_compile.add_argument(
        "--concurrency",
        type=int,
        default=settings.max_concurrency,
        help=f"并发数（默认: {settings.max_concurrency}）",
    )
    parser_compile.add_argument(
        "--openrouter", action="store_true", help="使用 OpenRouter 免费模型"
    )
    parser_compile.add_argument(
        "--dry-run",
        action="store_true",
        help="模拟运行，只显示将要执行的操作",
    )

    # query 命令
    parser_query = subparsers.add_parser(
        "query", help="Phase 3: 查询知识库", description="在 wiki/ 和 outputs/ 中搜索相关内容"
    )
    parser_query.add_argument("query", nargs="?", help="查询关键词（不提供则进入交互模式）")
    parser_query.add_argument(
        "--mode",
        choices=["concept", "summary", "vector", "combined", "all"],
        default="combined",
        help="查询模式（默认: combined）",
    )
    parser_query.add_argument("--top-k", type=int, default=5, help="返回结果数量（默认: 5）")
    parser_query.add_argument(
        "--rerank", action="store_true", default=False, help="启用 Reranker 重排序"
    )
    parser_query.add_argument(
        "--contribute",
        action="store_true",
        default=False,
        help="启用 Query-as-Contribution，将高质量回答写回知识库",
    )

    # status 命令
    parser_status = subparsers.add_parser(
        "status", help="显示系统状态", description="显示工作区、manifest、API 配置等状态概览"
    )
    parser_status.add_argument("--workspace", help="指定工作区路径（默认使用环境变量或默认路径）")

    # promote 命令
    parser_promote = subparsers.add_parser(
        "promote", help="Promote 操作", description="将内容晋升到更高信任层级"
    )
    parser_promote.add_argument("src_id", help="来源 ID（如 SRC-0001）")
    parser_promote.add_argument(
        "--to", choices=["wiki", "curated", "obsidian"], required=True, help="目标层级"
    )

    # quality 命令
    parser_quality = subparsers.add_parser(
        "quality", help="质量管理", description="检查和报告知识库质量"
    )
    parser_quality.add_argument("--report", action="store_true", help="生成详细报告")
    parser_quality.add_argument("--fix", action="store_true", help="自动修复可修复的问题")
    parser_quality.add_argument("--check-pollution", action="store_true", help="检查 wiki 污染")
    parser_quality.add_argument("--src-id", type=str, help="指定来源 ID 进行质量门禁检查")

    # vault 命令
    parser_vault = subparsers.add_parser(
        "vault", help="Obsidian 联动", description="与 Obsidian vault 同步"
    )
    vault_subparsers = parser_vault.add_subparsers(dest="vault_command")
    parser_vault_seed = vault_subparsers.add_parser("seed", help="从 Obsidian 拉取笔记")
    parser_vault_seed.add_argument("topic", help="主题关键词")
    parser_vault_seed.add_argument("--limit", type=int, default=5, help="拉取数量")
    parser_vault_promote = vault_subparsers.add_parser("promote", help="推送知识到 Obsidian")
    parser_vault_promote.add_argument("src_id", help="manifest ID (如 SRC-0001)")
    parser_vault_list = vault_subparsers.add_parser("list", help="列出关联笔记")
    parser_vault_list.add_argument("src_id", help="manifest ID (如 SRC-0001)")

    # config 命令（子命令组）
    parser_config = subparsers.add_parser("config", help="配置管理", description="查看和修改配置")
    config_subparsers = parser_config.add_subparsers(dest="config_command")
    parser_config_set = config_subparsers.add_parser("set", help="设置配置项（写入 .env）")
    parser_config_set.add_argument("key", help="配置项名称")
    parser_config_set.add_argument("value", help="配置项值")
    parser_config_get = config_subparsers.add_parser("get", help="查看单个配置项")
    parser_config_get.add_argument("key", help="配置项名称")

    # version 命令
    subparsers.add_parser("version", help="显示版本", description="显示版本信息")

    # serve 命令
    parser_serve = subparsers.add_parser(
        "serve",
        help="启动 API 服务器",
        description="启动 FastAPI HTTP API 服务器",
    )
    parser_serve.add_argument("--host", default="127.0.0.1", help="监听地址（默认: 127.0.0.1）")
    parser_serve.add_argument("--port", type=int, default=8000, help="API 监听端口（默认: 8000）")
    parser_serve.add_argument("--reload", action="store_true", help="开发模式（自动重载）")

    # plugin 命令
    setup_plugin_parser(subparsers)

    # export 命令
    parser_export = subparsers.add_parser(
        "export",
        help="导出知识库",
        description="将知识库内容打包为 ZIP 归档",
    )
    parser_export.add_argument(
        "--type",
        "-t",
        choices=["summaries", "concepts", "all"],
        default="all",
        help="导出类型（默认: all）",
    )
    parser_export.add_argument(
        "--output",
        "-o",
        default="knowledge-export.zip",
        help="输出 ZIP 文件路径（默认: knowledge-export.zip）",
    )

    # list 命令
    parser_list = subparsers.add_parser(
        "list",
        help="列出 manifest",
        description="列出所有 manifest 记录，支持按状态、类型过滤和排序",
    )
    parser_list.add_argument("--status", type=str, help="按状态过滤（如 ingested, compiled）")
    parser_list.add_argument("--type", type=str, help="按文件类型过滤（如 pdf, audio, videos）")
    parser_list.add_argument("--limit", "-n", type=int, default=20, help="显示数量（默认: 20）")
    parser_list.add_argument(
        "--sort", type=str, default="id", help="排序方式（默认: id，可选: quality, size, time）"
    )

    # clean 命令
    parser_clean = subparsers.add_parser(
        "clean",
        help="清理工作区",
        description="清理缓存、旧日志和失败记录",
    )
    clean_group = parser_clean.add_mutually_exclusive_group()
    clean_group.add_argument(
        "--cache",
        action="store_true",
        help="清理 .cache/ 目录",
    )
    clean_group.add_argument(
        "--logs",
        action="store_true",
        help="清理 30 天前的日志",
    )
    clean_group.add_argument(
        "--failed",
        action="store_true",
        help="清理失败的 manifest 记录",
    )
    parser_clean.add_argument(
        "--all",
        action="store_true",
        help="全部清理（需确认）",
    )

    # graph 命令
    parser_graph = subparsers.add_parser(
        "graph",
        help="知识图谱操作",
        description="构建和查询知识图谱",
    )
    graph_subparsers = parser_graph.add_subparsers(dest="graph_command")
    graph_subparsers.add_parser("stats", help="显示图谱统计")
    parser_graph_export = graph_subparsers.add_parser("export", help="导出图谱为 JSON")
    parser_graph_export.add_argument("--output", "-o", default="graph.json", help="输出文件路径")
    parser_graph_search = graph_subparsers.add_parser("search", help="搜索图谱节点")
    parser_graph_search.add_argument("query", help="搜索关键词")

    # storage 命令
    parser_storage = subparsers.add_parser(
        "storage",
        help="存储审计与安全迁移",
        description="审计精确重复文件，默认 dry-run；应用迁移时生成可回滚备份",
    )
    storage_subparsers = parser_storage.add_subparsers(dest="storage_command")
    parser_storage_audit = storage_subparsers.add_parser("audit", help="只读审计存储重复")
    parser_storage_audit.add_argument("--workspace", help="指定工作区路径")
    parser_storage_audit.add_argument("--json", action="store_true", help="输出 JSON")
    parser_storage_audit.add_argument(
        "--check-links", action="store_true", help="只读检查本地笔记链接（须指定 --workspace）"
    )
    parser_storage_migrate = storage_subparsers.add_parser("migrate", help="预览或应用安全迁移")
    parser_storage_migrate.add_argument("--workspace", help="指定工作区路径")
    parser_storage_migrate.add_argument(
        "--apply", action="store_true", help="实际移动安全副本；省略时仅 dry-run"
    )
    parser_storage_migrate.add_argument("--backup-dir", help="指定备份目录")
    parser_storage_migrate.add_argument("--json", action="store_true", help="输出 JSON")
    parser_storage_rollback = storage_subparsers.add_parser(
        "rollback", help="从迁移 manifest 恢复文件"
    )
    parser_storage_rollback.add_argument("manifest", help="迁移 manifest.json 路径")
    parser_storage_rollback.add_argument("--workspace", help="指定工作区路径")
    parser_storage_rollback.add_argument("--json", action="store_true", help="输出 JSON")

    # 解析参数
    args = parser.parse_args()

    # 处理 --completion 参数（在 --version 之前，因为这会直接退出）
    if hasattr(args, "completion") and args.completion:
        print(completion_script(args.completion))
        return 0

    # 处理 --version 参数
    if args.version:
        print(f"dochris {__version__}")
        return 0

    # 如果没有提供命令，显示帮助
    if not args.command:
        parser.print_help()
        return 0

    # 路由到对应的命令处理器
    try:
        if args.command == "init":
            return cmd_init(args)
        elif args.command == "doctor":
            return cmd_doctor(args)
        elif args.command == "ingest":
            return cmd_ingest(args)
        elif args.command == "compile":
            return cmd_compile(args)
        elif args.command == "query":
            return cmd_query(args)
        elif args.command == "status":
            return cmd_status(args)
        elif args.command == "promote":
            return cmd_promote(args)
        elif args.command == "quality":
            return cmd_quality(args)
        elif args.command == "vault":
            return cmd_vault(args)
        elif args.command == "config":
            from dochris.cli.cli_config import cmd_config

            return cmd_config(args)
        elif args.command == "version":
            return cmd_version(args)
        elif args.command == "plugin":
            return cmd_plugin(args)
        elif args.command == "serve":
            return cmd_serve(args)
        elif args.command == "graph":
            return cmd_graph(args)
        elif args.command == "storage":
            return cmd_storage(args)
        elif args.command == "export":
            return cmd_export(args)
        elif args.command == "clean":
            return cmd_clean(args)
        elif args.command == "list":
            from dochris.cli.cli_list import cmd_list

            return cmd_list(args)
        else:
            print(
                format_error(
                    "命令", f"未知命令: {args.command}", hint="运行 'kb --help' 查看所有可用命令"
                )
            )
            return EXIT_USAGE_ERROR
    except KeyboardInterrupt:
        print("\n操作已取消")
        return 130
    except APIKeyError as e:
        print(
            format_error(
                "API 配置", str(e), hint="请检查 OPENAI_API_KEY 环境变量或运行 'kb init' 重新配置"
            )
        )
        return EXIT_CONFIG_ERROR
    except ConfigurationError as e:
        print(
            format_error(
                "配置错误", str(e), hint="运行 'kb config' 查看当前配置，或 'kb init' 重新配置"
            )
        )
        return EXIT_CONFIG_ERROR
    except (LLMConnectionError, LLMTimeoutError) as e:
        print(format_error("网络连接", str(e), hint="请检查网络连接和 API_BASE 配置"))
        return EXIT_NETWORK_ERROR
    except LLMRateLimitError as e:
        print(format_error("API 限流", str(e), hint="请稍后重试或调整并发数"))
        return EXIT_NETWORK_ERROR
    except LLMContentFilterError as e:
        print(format_error("内容过滤", str(e), hint="源内容可能包含敏感词，请检查源文件"))
        return EXIT_FAILURE
    except LLMError as e:
        print(format_error("LLM 调用", str(e), hint="请检查 API 配置和网络连接"))
        return EXIT_FAILURE
    except FileProcessingError as e:
        print(format_error("文件处理", str(e), hint="请检查文件是否存在且可读"))
        return EXIT_FAILURE
    except KnowledgeBaseError as e:
        print(format_error("知识库系统", str(e)))
        return EXIT_FAILURE
    except AttributeError as e:
        print(format_error("命令参数", str(e), hint="这可能是命令行参数注册错误，请提交 issue"))
        if args.verbose:
            traceback.print_exc()
        return EXIT_FAILURE
    except Exception as e:
        print(format_error("未知错误", str(e)))
        if args.verbose:
            traceback.print_exc()
        return EXIT_FAILURE


if __name__ == "__main__":
    sys.exit(main())
