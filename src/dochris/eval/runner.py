"""RAG 评估执行器

批量执行查询、收集上下文、计算指标、生成报告。

用法：
    from dochris.eval.runner import RAGEvaluator
    from dochris.eval.datasets import load_dataset

    samples = load_dataset("eval/rag_golden.jsonl", strict=True)
    evaluator = RAGEvaluator()
    report = await evaluator.evaluate_dataset(samples)
    evaluator.save_report(report, "reports/rag-eval-20260610.json")
    # 仅供本地复核。详细报告包含完整答案和证据原文，请勿直接公开。
    evaluator.save_report_markdown(report, "reports/review.md", include_details=True)
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dochris.core.error_sanitizer import error_summary, sanitize_error_text
from dochris.eval.rag_metrics import aggregate_metrics, evaluate_sample
from dochris.eval.schemas import QueryEvidence, RAGEvalReport, RAGEvalResult, RAGEvalSample

logger = logging.getLogger(__name__)


def _export_config(report: RAGEvalReport) -> dict[str, Any]:
    return {key: value for key, value in report.config.items() if key != "workspace"}


def _export_result(result: RAGEvalResult, include_details: bool) -> dict[str, Any]:
    answer = sanitize_error_text(result.answer)
    row: dict[str, Any] = {
        "sample_id": result.sample_id,
        "question": sanitize_error_text(result.question),
        "answer": answer if include_details else answer[:200],
        "answer_truncated": not include_details and len(answer) > 200,
        "metrics": result.metrics,
        "failures": [sanitize_error_text(reason) for reason in result.failures],
        "expected_source_ids": result.expected_source_ids,
        "retrieved_source_ids": [e.manifest_id for e in result.evidence],
        "evidence_count": len(result.evidence),
    }
    if include_details:
        row["evidence"] = [
            {
                "ref": f"S{index}",
                "manifest_id": e.manifest_id,
                "source": sanitize_error_text(e.source),
                "channel": e.channel,
                "rank": e.rank,
                "score": e.score,
                "text": sanitize_error_text(e.text),
            }
            for index, e in enumerate(result.evidence, 1)
        ]
    return row


class RAGEvaluator:
    """RAG 评估执行器。

    批量执行查询、收集证据、计算检索指标、生成汇总报告。

    Args:
        k: 检索指标截断位置（默认 5）
        rerank: 是否启用 Reranker
        mode: 查询模式
        concurrency: 有界并发数（1 = 串行；受 Provider 限流约束不应设过大）
    """

    def __init__(
        self,
        k: int = 5,
        rerank: bool = False,
        mode: str = "combined",
        concurrency: int = 1,
    ) -> None:
        self.k = k
        self.rerank = rerank
        self.mode = mode
        self.concurrency = max(1, concurrency)

    async def evaluate_sample(
        self,
        sample: RAGEvalSample,
    ) -> RAGEvalResult:
        """执行一次查询并评估检索指标。

        Args:
            sample: 评估样本

        Returns:
            RAGEvalResult 含指标和失败归因
        """
        from dochris.phases.phase3_query import query_async

        try:
            result = await query_async(
                sample.question,
                mode=self.mode,
                top_k=self.k,
                rerank=self.rerank,
            )
        except Exception as e:
            message = error_summary(e)
            logger.warning("样本 %s 查询失败: %s", sample.id, message)
            return RAGEvalResult(
                sample_id=sample.id,
                question=sample.question,
                answer="",
                evidence=[],
                metrics={},
                failures=[f"query_error: {message}"],
                expected_source_ids=list(sample.expected_source_ids),
            )

        # 将检索结果转为 QueryEvidence
        evidence = self._extract_evidence(result)

        # 计算检索指标 + 生成质量指标
        answer = "" if result.get("llm_unavailable") else (result.get("answer") or "").strip()
        eval_result = evaluate_sample(sample, evidence, k=self.k, answer=answer)
        if result.get("llm_unavailable"):
            eval_result.failures.append("llm_unavailable: 模型不可用，仅评估检索")
        if result.get("unresolved_refs"):
            eval_result.failures.append("invalid_citation: " + ", ".join(result["unresolved_refs"]))

        if self.mode in ("combined", "all"):
            # 无检索结果时不会调用生成器。有候选时，必须由本次管线明确拒答。
            expected = sample.expected_abstention is True
            declined = result.get("abstained") is True
            intentional = (
                expected and declined and bool(evidence) and not answer and not eval_result.failures
            )
            if (
                not answer
                and (evidence or declined)
                and not intentional
                and not result.get("llm_unavailable")
            ):
                eval_result.failures.append("empty_answer: 未返回回答且不满足主动拒答条件")
            if expected:
                if answer:
                    eval_result.failures.append("unexpected_answer: 预期拒答，却返回了回答")
                eval_result.metrics["intentional_abstention"] = float(intentional)
                eval_result.metrics["correct_abstention"] = float(not eval_result.failures)
        return eval_result

    async def evaluate_dataset(
        self,
        samples: list[RAGEvalSample],
    ) -> RAGEvalReport:
        """批量评估并输出汇总报告。

        使用有界并发（semaphore）执行样本查询，避免打爆 Provider 限流。

        Args:
            samples: 评估样本列表

        Returns:
            RAGEvalReport 含逐条结果和汇总指标
        """
        import asyncio

        results: list[RAGEvalResult] = [None] * len(samples)  # type: ignore[list-item]
        semaphore = asyncio.Semaphore(self.concurrency)

        async def _bounded(idx: int, sample: RAGEvalSample) -> None:
            async with semaphore:
                logger.info("评估样本 %d/%d: %s", idx + 1, len(samples), sample.id)
                results[idx] = await self.evaluate_sample(sample)

        await asyncio.gather(*(_bounded(i, s) for i, s in enumerate(samples)))

        # 汇总
        summary = aggregate_metrics(results)
        # 按评分实际使用的输入计算指纹，避免将题数相同的不同数据集误作同一基线。
        inputs = [
            (s.id, s.question, s.expected_source_ids, s.ground_truth, s.expected_abstention)
            for s in samples
        ]
        config = {
            "k": self.k,
            "rerank": self.rerank,
            "mode": self.mode,
            "concurrency": self.concurrency,
            "sample_count": len(samples),
            "dataset_sha256": hashlib.sha256(json.dumps(inputs).encode()).hexdigest(),
            **self._environment_metadata(),
        }

        report = RAGEvalReport(
            dataset=f"eval_{len(samples)}_samples",
            timestamp=datetime.now(tz=UTC).isoformat(),
            sample_count=len(samples),
            results=results,
            summary=summary,
            config=config,
        )

        logger.info("评估完成: %d 样本, 指标: %s", len(samples), summary)
        return report

    @staticmethod
    def _environment_metadata() -> dict[str, Any]:
        """捕获评测环境元数据（RAG-06）：模型、provider、语料版本、commit。

        每次评测报告都保存这些字段，保证结果可复现、可对比。
        """
        import subprocess

        meta: dict[str, Any] = {}
        try:
            from dochris.settings import get_settings

            settings = get_settings()
            meta["model"] = settings.query_model
            meta["llm_provider"] = settings.llm_provider
            meta["embedding_model"] = settings.embedding_model
            meta["vector_store"] = settings.vector_store
            # settings.workspace 是 Path，统一转 str 保证报告可 JSON 序列化
            meta["workspace"] = str(settings.workspace)
        except Exception:
            logger.debug("无法读取 settings 元数据", exc_info=True)

        try:
            sha = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if sha.returncode == 0:
                meta["commit_sha"] = sha.stdout.strip()
        except Exception:
            logger.debug("无法读取 git commit SHA", exc_info=True)
        return meta

    def _extract_evidence(self, query_result: dict[str, Any]) -> list[QueryEvidence]:
        """从查询结果中提取证据列表。

        将 concepts、summaries、vector_results 转为统一的 QueryEvidence 列表。
        """
        from dochris.phases.query_engine import summary_evidence_text

        evidence: list[QueryEvidence] = []
        # 按 build_answer_context 的引用顺序排列，同时保留通道内的原始名次。
        for group in ("concepts", "summaries", "vector_results"):
            for rank, item in enumerate(query_result.get(group, []), 1):
                if group == "summaries":
                    text = summary_evidence_text(item)
                elif group == "concepts":
                    text = item.get("definition") or item.get("explanation") or item.get("content")
                else:
                    text = item.get("text") or item.get("definition") or item.get("content")
                    text = (text or "")[:300]
                evidence.append(
                    QueryEvidence(
                        text=text or "",
                        source=item.get("source") or "",
                        manifest_id=item.get("manifest_id"),
                        score=item.get("score", 0.0),
                        rank=rank,
                        channel="vector" if group == "vector_results" else "keyword",
                    )
                )

        return evidence

    @staticmethod
    def save_report(
        report: RAGEvalReport, path: str | Path, *, include_details: bool = False
    ) -> None:
        """将评估报告保存为 JSON 文件。

        Args:
            report: 评估报告
            path: 输出路径
            include_details: 导出完整答案与证据正文。默认保留 200 字预览和来源编号。
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        data = {
            "dataset": report.dataset,
            "timestamp": report.timestamp,
            "sample_count": report.sample_count,
            "summary": report.summary,
            "config": _export_config(report),
            "results": [_export_result(r, include_details) for r in report.results],
        }

        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        logger.info("评估报告已保存: %s", path)

    @staticmethod
    def save_report_markdown(
        report: RAGEvalReport, path: str | Path, *, include_details: bool = False
    ) -> None:
        """将评估报告保存为 Markdown 文件。

        Args:
            report: 评估报告
            path: 输出路径
            include_details: 导出全部样本及完整答案、证据正文，仅供本地复核。
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        errors = int(report.summary.get("query_error_count", 0))
        rate = report.summary.get("query_error_rate", 0)
        lines = [
            "# RAG 评估报告",
            "",
            f"- **数据集**: {report.dataset}",
            f"- **时间**: {report.timestamp}",
            f"- **样本数**: {report.sample_count}",
            f"- **查询异常**: {errors}/{report.sample_count} ({rate:.2%})",
            "",
            "## 配置",
            "",
        ]
        for key, value in _export_config(report).items():
            lines.append(f"- {key}: {value}")

        lines.extend(
            [
                "",
                "## 汇总指标",
                "",
                "均值只统计实际获得该项评分的样本。未评分的样本不计为零分。",
                "",
                "| 指标 | 均值 | 评分样本数 |",
                "|------|-----:|-----------:|",
            ]
        )
        for key, value in report.summary.items():
            if key.startswith("avg_"):
                count = report.summary.get("count_" + key[4:], "—")
                lines.append(f"| {key} | {value:.4f} | {count} |")

        # 失败样本
        failed = [r for r in report.results if r.failures]
        lines.extend(["", f"## 失败样本 ({len(failed)})", ""])
        for key, value in report.summary.items():
            if key.endswith("_count") and value:
                lines.append(f"- {key[:-6]}: {value}")

        if include_details:
            lines.extend(["", "## 逐题复核", ""])
        elif len(failed) > 10:
            lines.extend(["", "下列仅展示前 10 条，全部失败原因见 JSON 报告。"])

        for r in report.results if include_details else failed[:10]:
            row = _export_result(r, include_details)
            lines.extend(
                [
                    "",
                    f"### {row['sample_id']}: {row['question']}",
                    "",
                    f"- 指标: {row['metrics']}",
                    f"- 预期来源: {row['expected_source_ids']}",
                    f"- 实际来源（按顺序）: {row['retrieved_source_ids']}",
                ]
            )
            if row["failures"]:
                lines.append(f"- 失败: {', '.join(row['failures'])}")
            if include_details:
                lines.extend(["", "回答", ""])
                lines.extend("    " + line for line in row["answer"].splitlines())
                for e in row["evidence"]:
                    lines.extend(["", f"[{e['ref']}] {e['manifest_id']} · {e['source']}", ""])
                    lines.extend("    " + line for line in e["text"].splitlines())

        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        logger.info("Markdown 报告已保存: %s", path)
