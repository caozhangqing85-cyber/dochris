"""合成评测场景，覆盖失败分母、来源复核与报告脱敏，不请求模型。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from dochris.eval.datasets import load_dataset, save_dataset
from dochris.eval.rag_metrics import compute_generation_metrics, evaluate_sample
from dochris.eval.runner import RAGEvaluator
from dochris.eval.schemas import QueryEvidence, RAGEvalSample

pytestmark = pytest.mark.fast


@pytest.mark.asyncio
async def test_abstention_is_opt_in_and_scoped_to_one_query() -> None:
    expected = RAGEvalSample("q", "今天开放吗？", expected_abstention=True)
    normal = RAGEvalSample("q", expected.question)
    candidate = {"concepts": [{"manifest_id": "A", "definition": "昨天开放"}], "answer": ""}
    declined = {**candidate, "abstained": True}
    runner = RAGEvaluator()
    with patch(
        "dochris.phases.phase3_query.query_async",
        side_effect=[declined, candidate, declined, {"answer": None}],
    ):
        ok = await runner.evaluate_dataset([expected])
        missing_signal = await runner.evaluate_sample(expected)
        missing_opt_in = await runner.evaluate_dataset([normal])
        no_hits = await runner.evaluate_sample(expected)

    assert ok.summary["failed_samples"] == 0 and ok.results[0].evidence
    assert ok.results[0].metrics["intentional_abstention"] == 1
    assert ok.results[0].metrics["correct_abstention"] == 1
    assert "avg_recall@5" not in ok.summary
    assert ok.config["dataset_sha256"] != missing_opt_in.config["dataset_sha256"]
    for row in (missing_signal, missing_opt_in.results[0]):
        assert any(reason.startswith("empty_answer:") for reason in row.failures)
        assert not row.metrics.get("intentional_abstention")
    assert no_hits.metrics["correct_abstention"] == 1
    assert no_hits.metrics["intentional_abstention"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "failure"),
    [
        ({"abstained": "true"}, "empty_answer"),
        ({"concepts": []}, "empty_answer"),
        ({"answer": "正常开放 [S1]"}, "unexpected_answer"),
        ({"llm_unavailable": True}, "llm_unavailable"),
        ({"unresolved_refs": ["S9"]}, "invalid_citation"),
    ],
)
async def test_abstention_cannot_hide_failures(changes: dict, failure: str) -> None:
    sample = RAGEvalSample("q", "今天开放吗？", expected_abstention=True)
    response = {"concepts": [{"manifest_id": "A"}], "abstained": True, "answer": None, **changes}
    with patch("dochris.phases.phase3_query.query_async", return_value=response):
        row = await RAGEvaluator().evaluate_sample(sample)
    assert any(reason.startswith(f"{failure}:") for reason in row.failures)
    assert row.metrics["intentional_abstention"] == row.metrics["correct_abstention"] == 0


@pytest.mark.asyncio
async def test_expected_abstention_never_hides_query_error_or_missed_source() -> None:
    sample = RAGEvalSample("q", "今天开放吗？", ["B"], expected_abstention=True)
    response = {"concepts": [{"manifest_id": "A"}], "abstained": True}
    with patch("dochris.phases.phase3_query.query_async", side_effect=[TimeoutError(), response]):
        report = await RAGEvaluator().evaluate_dataset([sample, sample])
    assert report.summary["failed_samples"] == 2
    assert report.summary["query_error_count"] == report.summary["retrieval_miss_count"] == 1
    assert not any(r.metrics.get("intentional_abstention") for r in report.results)


def test_dataset_abstention_flag_is_boolean_and_defaults_off(tmp_path: Path) -> None:
    path = tmp_path / "questions.jsonl"
    samples = [
        RAGEvalSample("old", "未标注"),
        RAGEvalSample("new", "明确拒答", expected_abstention=True),
    ]
    save_dataset(samples, path)
    assert "expected_abstention" not in json.loads(path.read_text().splitlines()[0])
    assert load_dataset(path, strict=True) == samples
    path.write_text(
        '{"id":"q","question":"问题","expected_abstention":"false"}\n', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="expected_abstention"):
        load_dataset(path, strict=True)
    assert load_dataset(path) == []


@pytest.mark.asyncio
async def test_failed_queries_and_missing_generation_are_visible(tmp_path: Path) -> None:
    samples = [
        RAGEvalSample("ok", "检索", ["A"]),
        RAGEvalSample("error", "查询异常", ["B"]),
        RAGEvalSample("offline", "模型不可用", ["A"]),
        RAGEvalSample("miss", "一次漏掉两个来源", ["B", "C"]),
    ]
    results = [
        {"summaries": [{"one_line": "检索资料", "manifest_id": "A"}], "answer": "检索 [S1]"},
        RuntimeError("api_key=hidden /Users/demo/key"),
        {"concepts": [{"manifest_id": "A"}], "llm_unavailable": True, "answer": "占位提示"},
        {"summaries": [{"manifest_id": "A"}], "answer": None},
    ]
    runner = RAGEvaluator(k=1)
    with patch("dochris.phases.phase3_query.query_async", side_effect=results):
        report = await runner.evaluate_dataset(samples)

    assert report.summary["query_error_count"] == 1
    assert report.summary["query_error_rate"] == 0.25
    assert report.summary["failed_samples"] == 3
    assert report.summary["retrieval_miss_count"] == 1
    assert report.summary["llm_unavailable_count"] == 1
    assert report.summary["empty_answer_count"] == 1
    assert report.summary["count_recall@1"] == 3
    assert report.summary["avg_recall@1"] == 0.6667
    assert report.summary["count_faithfulness"] == 1
    assert report.summary["avg_faithfulness"] == 1.0
    assert "hidden" not in str(report.results[1].failures)
    assert "占位提示" not in report.results[2].answer
    original = report.summary.copy()
    report.compute_summary()
    assert report.summary == original

    runner.save_report_markdown(report, tmp_path / "report.md")
    markdown = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "1/4" in markdown and "25.00%" in markdown
    assert "hidden" not in markdown and "/Users/" not in markdown


@pytest.mark.asyncio
async def test_all_failed_queries_keep_their_denominator() -> None:
    runner = RAGEvaluator()
    with patch("dochris.phases.phase3_query.query_async", side_effect=TimeoutError):
        report = await runner.evaluate_dataset([RAGEvalSample("q", "问题", ["A"])])

    assert report.summary["query_error_rate"] == 1
    assert report.summary["failed_samples"] == 1
    assert "avg_recall@5" not in report.summary


@pytest.mark.asyncio
async def test_retrieval_only_does_not_require_an_answer() -> None:
    runner = RAGEvaluator(mode="concept")
    with patch(
        "dochris.phases.phase3_query.query_async",
        return_value={"concepts": [{"manifest_id": "A"}], "answer": None},
    ):
        report = await runner.evaluate_dataset([RAGEvalSample("q", "问题", ["A"])])
    assert report.results[0].failures == []
    assert report.summary["failed_samples"] == 0


@pytest.mark.parametrize("first", [None, "A"])
def test_rank_and_failure_use_the_same_top_k(first: str | None) -> None:
    evidence = [
        QueryEvidence("文档", "wiki", first, 1, 1, "keyword"),
        QueryEvidence("文档", "wiki", "B", 1, 2, "keyword"),
    ]
    sample = RAGEvalSample("q", "问题", ["B"])
    result = evaluate_sample(sample, evidence, k=1)
    assert result.metrics["recall@1"] == 0
    assert result.failures == ["retrieval_miss: B 未命中"]
    assert evaluate_sample(sample, evidence, k=2).metrics["mrr"] == 0.5


def test_a_citation_alone_does_not_support_an_answer() -> None:
    evidence = [QueryEvidence("苹果", "wiki", "A", 1, 1, "keyword")]
    metrics = compute_generation_metrics("问题", "银河系 [S99]。无关内容 [S1]。", evidence)
    assert metrics["faithfulness"] == 0
    assert metrics["citation_correctness"] == 0.5


def test_summary_and_vector_evidence_match_the_model_context() -> None:
    evidence = RAGEvaluator()._extract_evidence(
        {
            "summaries": [
                {"title": "笔记", "key_points": ["要点"], "content": "被结构化要点替代"},
                {"content": "重排摘要"},
            ],
            "vector_results": [{"text": "摘" * 300 + "超出上下文"}],
        }
    )
    assert "要点" in evidence[0].text and "被结构化要点替代" not in evidence[0].text
    assert "重排摘要" in evidence[1].text
    assert evidence[2].text == "摘" * 300


def test_lenient_dataset_retains_valid_rows_and_strict_mode_rejects_empty(tmp_path: Path) -> None:
    path = tmp_path / "questions.jsonl"
    path.write_text('{"id":"ok","question":"有效题"}\n{\n', encoding="utf-8")
    assert [s.id for s in load_dataset(path)] == ["ok"]
    path.write_text("# 暂无样本\n", encoding="utf-8")
    with pytest.raises(ValueError, match="为空"):
        load_dataset(path, strict=True)


@pytest.mark.asyncio
async def test_report_details_are_opt_in_and_dataset_id_is_stable(tmp_path: Path) -> None:
    sample = RAGEvalSample("q", "问题", ["A"])
    result = {
        "answer": "内容" * 110 + "结尾 [S1]",
        "concepts": [{"manifest_id": "A", "source": "/Users/demo/foo", "definition": "证据原文"}],
    }
    runner = RAGEvaluator()
    with patch("dochris.phases.phase3_query.query_async", return_value=result):
        report = await runner.evaluate_dataset([sample])
        repeat = await runner.evaluate_dataset([sample])
        other = await runner.evaluate_dataset([RAGEvalSample("q", "问题", ["B"])])
    assert report.config["dataset_sha256"] == repeat.config["dataset_sha256"]
    assert report.config["dataset_sha256"] != other.config["dataset_sha256"]

    path = tmp_path / "report.json"
    runner.save_report(report, path)
    preview = json.loads(path.read_text(encoding="utf-8"))
    row = preview["results"][0]
    assert row["answer"] == result["answer"][:200]
    assert row["answer_truncated"] is True
    assert row["retrieved_source_ids"] == ["A"]
    assert "证据原文" not in str(row)
    assert "workspace" not in preview["config"]

    runner.save_report(report, path, include_details=True)
    row = json.loads(path.read_text(encoding="utf-8"))["results"][0]
    assert row["answer"] == result["answer"] and not row["answer_truncated"]
    assert row["evidence"][0]["text"] == "证据原文"
    assert "/Users/" not in str(row)

    runner.save_report_markdown(report, path, include_details=True)
    details = path.read_text(encoding="utf-8")
    assert "结尾 [S1]" in details and "证据原文" in details
    assert "/Users/" not in details


@pytest.mark.parametrize(
    "bad_row",
    [
        "{",
        '{"id":"q","question":"重复"}',
        '{"id":"q2","question":"问题","expected_source_ids":"A"}',
    ],
)
def test_strict_dataset_reports_bad_or_duplicate_samples(tmp_path: Path, bad_row: str) -> None:
    path = tmp_path / "questions.jsonl"
    path.write_text('{"id":"q","question":"问题"}\n' + bad_row, encoding="utf-8")
    with pytest.raises(ValueError, match="第 2 行"):
        load_dataset(path, strict=True)
