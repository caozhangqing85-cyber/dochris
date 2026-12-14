"""python examples/portfolio_eval.py 在临时空库上运行十道离线评测题。

依赖项目的 api 扩展，无需前端构建。默认将报告保存在当前目录的 reports 下。
加 --baseline 可复现首条摘录基线。加 --strict 后，任一题未通过都将触发非零退出。
"""

from __future__ import annotations

import argparse
import asyncio
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from examples.portfolio_demo import ROOT, OfflineReader, demo_workspace
else:
    from portfolio_demo import ROOT, OfflineReader, demo_workspace

if TYPE_CHECKING:
    from dochris.eval.schemas import RAGEvalReport

LIBRARY = "北岸图书馆借阅规则.md"
ROOM = "活动室随手记.md"

# 最后一列是需要核对的原文片段。两道与资料主题相近的难题也保留在基线中。
CASES = [
    ("可答", "图书能续借几次？", LIBRARY, "可以续借一次"),
    ("可答", "读者证的外借额度是多少？", LIBRARY, "同时可借六本"),
    ("可答", "到馆后的预约留书能保留几天？", LIBRARY, "三个开放日"),
    ("可答", "活动室的投影转接线放在哪里？", ROOM, "服务台抽屉"),
    ("易混", "馆内参考书也可以借六本吗？", LIBRARY, "参考书只供阅览"),
    ("易混", "闭馆还书以什么时间为准？", LIBRARY, "投递回执上的时间"),
    ("易混", "活动室周末读书会已经确认了吗？", ROOM, "还没有收到场地确认单"),
    ("拒答", "火星气候如何？", None, None),
    ("拒答", "停车费怎么收？", None, None),
    ("拒答", "借阅逾期一天罚款多少钱？", None, None),
]


async def evaluate(workspace: Path, reader: OfflineReader) -> RAGEvalReport:
    from fastapi import UploadFile

    from dochris.api.routes.files import upload_files
    from dochris.eval.runner import RAGEvaluator
    from dochris.eval.schemas import RAGEvalSample
    from dochris.manifest import get_all_manifests
    from dochris.phases.phase2_compilation import compile_all

    folder = ROOT / "examples" / "portfolio"
    files = [
        UploadFile(file=BytesIO((folder / name).read_bytes()), filename=name)
        for name in (LIBRARY, ROOM)
    ]
    uploaded = await upload_files(files)
    if not isinstance(uploaded, dict) or uploaded.get("ingested") != len(files):
        raise RuntimeError("两份示例笔记未完整入库")
    await compile_all(max_concurrent=1)
    docs = get_all_manifests(workspace, status="compiled")
    ids = {m["title"]: m["id"] for m in docs}
    if set(ids) != {LIBRARY, ROOM}:
        raise RuntimeError("两份示例笔记未全部编译完成")

    samples = [
        RAGEvalSample(
            f"{i:02d}-{kind}",
            question,
            [ids[source]] if source else [],
            quote,
            expected_abstention=kind == "拒答",
        )
        for i, (kind, question, source, quote) in enumerate(CASES, 1)
    ]
    report = await RAGEvaluator(k=3).evaluate_dataset(samples)
    report.dataset = "北岸图书馆 · 十道离线合成题"
    report.config.update(
        llm_provider="本地摘录，无模型",
        vector_store="关闭",
        embedding_model="关闭",
        evaluation_scope="启发式核对关键词检索、原文摘录和引用。摘录命中不代表回答正确。",
        excerpt_strategy="首条摘录（基线）"
        if reader.baseline
        else "中文双字和英文单词，覆盖至少 40% 且命中两项，单个词须完全匹配。",
        cited_excerpt="指定来源的证据和摘录均须含预期片段，并引用该证据。",
        correct_abstention="预期拒答题在无候选或明确主动拒答且没有错误时通过，不计入检索命中率。",
        intentional_abstention="有候选且管线明确拒答。生成异常或无标记的空回答仍算失败。",
        offline_pass="逐题核对检索、引用和拒答。通过率与 --strict 使用同一份失败清单。",
    )
    for doc in docs:
        report.config[doc["id"]] = f"{doc['title']}（SHA-256 {doc['content_hash']}）"
    for sample, row in zip(samples, report.results, strict=True):
        quote = sample.ground_truth
        report.config[f"预期 {sample.id}"] = quote or "无摘录"
        if quote is not None and not any(
            reason.startswith("query_error:") for reason in row.failures
        ):
            matched = quote in row.answer and any(
                e.manifest_id in sample.expected_source_ids
                and quote in e.text
                and f"[S{i}]" in row.answer
                for i, e in enumerate(row.evidence, 1)
            )
            row.metrics["cited_excerpt"] = float(matched)
            if not matched:
                row.failures.append(f"excerpt_miss: 未从指定来源引用“{quote}”")
        row.metrics["offline_pass"] = float(not row.failures)
    report.compute_summary()
    failed = int(report.summary["failed_samples"])
    report.config["结果说明"] = (
        f"离线摘录与拒答通过 {report.sample_count - failed}/{report.sample_count} 题，失败 {failed} 题。"
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="复现首条摘录基线")
    parser.add_argument("--strict", action="store_true", help="存在失败样本时返回非零状态")
    parser.add_argument("--output-dir", type=Path, default=Path("reports"), help="报告输出目录")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    stem = "portfolio-eval-baseline" if args.baseline else "portfolio-eval"
    markdown = output / f"{stem}.md"
    reader = OfflineReader(baseline=args.baseline)
    print("离线评测使用两篇虚构笔记。其中一篇是未整理的速记，编译时会触发低分提示。", flush=True)
    with demo_workspace(reader=reader) as workspace:
        from dochris.eval.runner import RAGEvaluator

        report = asyncio.run(evaluate(workspace, reader))
        RAGEvaluator.save_report(report, output / f"{stem}.json", include_details=True)
        RAGEvaluator.save_report_markdown(report, markdown, include_details=True)

    print("离线关键词检索和原文摘录，仅验证流程与引用，不衡量真实模型回答质量。")
    for row in report.results:
        result = " / ".join(row.failures) or "通过"
        if row.metrics.get("intentional_abstention"):
            result = "通过（有候选，证据不足，主动拒答）"
        print(f"{row.sample_id}  {row.question}  {result}")
    failed = int(report.summary["failed_samples"])
    print(report.config["结果说明"])
    print(f"逐题复核见 {markdown}")
    return int(report.summary["query_error_count"] > 0 or (args.strict and failed > 0))


if __name__ == "__main__":
    raise SystemExit(main())
