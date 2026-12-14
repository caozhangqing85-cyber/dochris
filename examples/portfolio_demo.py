"""从仓库根目录运行 python examples/portfolio_demo.py，使用临时空库演示。

先在 frontend 执行 npm ci 和 npm run build。仅需安装项目的 api 可选依赖。
上传 examples/portfolio 中的两份虚构笔记，编译后查询“续借规则”和“火星气候”。
真实执行解析、任务、评分、关键词检索和引用映射。生成使用本地摘录，向量检索关闭。
"""

from __future__ import annotations

import os
import re
import signal
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import chdir, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend" / "dist"


async def extract_sections(_worker: object, text: str, title: str) -> dict:
    """摘取导语和每个小节首段，保留原文供真实评分和溯源检查。"""
    lines = [
        line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")
    ]
    sections = re.findall(r"^## (.+)\n\s*([^\n]+)", text, re.MULTILINE)
    return {
        "one_line": lines[0] if lines else title,
        "key_points": [body for _, body in sections],
        "detailed_summary": "\n\n".join(lines),
        "concepts": [{"name": name, "explanation": body} for name, body in sections],
    }


class OfflineReader:
    """在已有证据中选择词组覆盖度较高的原文，沿用上下文中的引用编号。"""

    def __init__(self, *, baseline: bool = False) -> None:
        self.baseline = baseline

    @staticmethod
    def _terms(text: str) -> set[str]:
        """中文按相邻两字，英文和数字按完整词。重复出现不累加。"""
        terms = set(re.findall(r"[a-z0-9]+", text.casefold()))
        terms.difference_update({"a", "an", "the", "is", "are", "what", "where", "how", "to"})
        for token in re.findall(r"[\u4e00-\u9fff]+", text):
            terms.update(token[i : i + 2] for i in range(len(token) - 1))
        return terms

    def excerpt(self, prompt: str) -> str:
        context, _, tail = prompt.partition("\n用户问题：")
        if self.baseline:
            match = re.search(r"^(\[S\d+\]) \*\*(.+?)\*\*: (.+)$", context, re.MULTILINE)
            if not match:
                return "离线摘录未找到可引用的内容。"
            ref, title, body = match.groups()
            return f"**{title}** · 离线摘录\n\n{body} {ref}"

        question = tail.partition("\n\n")[0].strip()
        terms = self._terms(question)
        best = 0
        excerpt = ""
        # 对每条概念定义、摘要导语及其下属要点分别打分，同分沿用检索顺序。
        pattern = r"^(\[S\d+\]) \*\*(.+?)\*\*:[ \t]*([^\n]*)((?:\n  - [^\n]+)*)"
        for ref, title, lead, points in re.findall(pattern, context, re.MULTILINE):
            for body in [lead, *re.findall(r"\n  - (.+)", points)]:
                hits = len(terms & self._terms(f"{title} {body}"))
                if body and hits > best:
                    best = hits
                    excerpt = f"**{title}** · 离线摘录\n\n{body} {ref}"

        # 只问一个词时可直接命中。较长问题至少要有两个匹配词且覆盖四成。
        if best and best >= min(2, len(terms)) and best / len(terms) >= 0.4:
            return excerpt
        return ""

    def _answer(self, prompt: str) -> str:
        if excerpt := self.excerpt(prompt):
            return excerpt
        # 启动演示工作区后再导入应用，避免加载用户的持久库配置。
        from dochris.phases.query_pipeline import InsufficientEvidence

        raise InsufficientEvidence()

    async def generate_with_messages(self, messages: list[dict], **kwargs: object) -> str:
        return self._answer(messages[-1]["content"])

    async def generate_stream(self, prompt: str, **kwargs: object) -> AsyncIterator[str]:
        yield self._answer(prompt)


@contextmanager
def demo_workspace(*, reader: OfflineReader | None = None) -> Iterator[Path]:
    """在独立进程中先隔离配置，再导入会缓存工作区路径的模块。"""
    with TemporaryDirectory(prefix="dochris-demo-") as temp, chdir(temp):
        workspace = Path(temp)
        for directory in ("manifests/sources", "outputs", "raw", "wiki", "curated"):
            (workspace / directory).mkdir(parents=True, exist_ok=True)

        env = {
            "HOME": temp,
            "WORKSPACE": temp,
            "MODEL": "offline-demo",
            "QUERY_MODEL": "offline-demo",
            "OPENAI_API_BASE": "http://127.0.0.1:8765",
            "DOCHRIS_CORS_ORIGINS": "http://127.0.0.1:8765",
            "HF_HUB_OFFLINE": "1",
            "DOCHRIS_PRELOAD_EMBEDDING": "false",
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(sys, "path", [str(ROOT / "src"), *sys.path]),
        ):
            from dochris.phases import phase3_query, query_engine
            from dochris.workers.compiler_worker import CompilerWorker

            reader = reader or OfflineReader()
            with (
                patch.object(CompilerWorker, "_generate_with_fallback", extract_sections),
                patch.object(CompilerWorker, "_get_vector_store", return_value=None),
                patch.object(query_engine, "vector_search", return_value=[]),
                patch.object(query_engine, "create_query_provider", return_value=reader),
                patch.object(phase3_query, "create_query_provider", return_value=reader),
            ):
                yield workspace


def serve() -> None:
    import uvicorn
    from fastapi import Request, Response
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles

    from dochris.api.app import app

    index = (
        (DIST / "index.html")
        .read_text(encoding="utf-8")
        .replace("<head>", '<head><meta name="dochris-demo" content="offline">', 1)
    )
    app.mount("/assets", StaticFiles(directory=DIST / "assets"))

    @app.middleware("http")
    async def demo_routes(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        if path.rstrip("/") == "/api/v1/config" and request.method == "PUT":
            return JSONResponse({"detail": "离线演示使用临时配置，不支持修改。"}, status_code=403)
        if path in ("/favicon.svg", "/icons.svg"):
            return FileResponse(DIST / path[1:])
        if request.method == "GET" and not path.startswith(
            ("/api/", "/assets/", "/health", "/ready", "/docs", "/openapi.json", "/redoc")
        ):
            return HTMLResponse(index, headers={"Cache-Control": "no-store"})
        return await call_next(request)

    print("离线示例使用关键词检索和原文摘录。按 Ctrl+C 退出后临时工作区会被清除。")
    print(f"上传 {ROOT / 'examples/portfolio'} 中的两份笔记，编译后查询“续借规则”。")
    uvicorn.run(app, host="127.0.0.1", port=8765)


if __name__ == "__main__":
    if not (DIST / "index.html").is_file():
        raise SystemExit("请先在 frontend 目录执行 npm ci 和 npm run build。")
    # Uvicorn 优雅关停后会重发原信号。由 Python 展开上下文，清理临时资料。
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    with demo_workspace():
        serve()
