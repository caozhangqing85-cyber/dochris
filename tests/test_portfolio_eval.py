"""从空目录启动公开样例，验证临时库隔离和评测口径。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from examples.portfolio_demo import OfflineReader


def _prompt(question: str) -> str:
    return (
        "CONTEXT:\n[S1] **健身房**: 每周一开放。\n"
        "[S4] **实验室预约**: 参观需提前两天登记。\n"
        "  - 仪器故障请联系工程师。\n"
        "[S9] **Badges**: Return visitor badges to reception.\n\n"
        f"用户问题：{question}\n\n请严格基于 CONTEXT 回答。"
    )


@pytest.mark.fast
@pytest.mark.parametrize(
    ("question", "excerpt", "ref"),
    [
        ("登记", "提前两天登记", "[S4]"),
        ("实验室参观要提前几天登记？", "提前两天登记", "[S4]"),
        ("仪器故障联系谁？", "联系工程师", "[S4]"),
        ("Where to return visitor badges?", "reception", "[S9]"),
    ],
)
def test_reader_selects_evidence_and_keeps_original_id(
    question: str, excerpt: str, ref: str
) -> None:
    prompt = _prompt(question)
    answer = OfflineReader().excerpt(prompt)
    assert answer.endswith(ref) and excerpt in answer
    assert OfflineReader(baseline=True).excerpt(prompt).endswith("[S1]")


@pytest.mark.fast
@pytest.mark.asyncio
async def test_reader_abstains_consistently_on_weak_overlap() -> None:
    from dochris.phases.query_pipeline import InsufficientEvidence

    reader = OfflineReader()
    prompt = _prompt("参观保险赔偿额度是多少？")
    assert not reader.excerpt(prompt)
    with pytest.raises(InsufficientEvidence):
        await reader.generate_with_messages([{"content": prompt}])
    with pytest.raises(InsufficientEvidence):
        await anext(reader.generate_stream(prompt))
    assert not reader.excerpt(_prompt("visitor parking payment"))
    assert not reader.excerpt(_prompt("？"))


@pytest.mark.integration
def test_offline_portfolio_report(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    outside = tmp_path / "must-not-touch"
    target = tmp_path / "reports"
    env = {**os.environ, "WORKSPACE": str(outside), "OPENAI_API_KEY": "must-not-export"}
    # 在子进程阻止并记录联网，即使应用静默降级也能发现尝试。
    guard = """
import runpy, sys
from pathlib import Path
def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        print("unexpected-network", file=sys.stderr)
        raise RuntimeError(event)
sys.addaudithook(offline)
sys.argv.pop(0)
sys.path.insert(0, str(Path(sys.argv[0]).parent))
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    cmd = [sys.executable, "-c", guard, str(root / "examples/portfolio_eval.py")]
    run = subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert "unexpected-network" not in run.stderr
    assert not outside.exists()

    data = json.loads((target / "portfolio-eval.json").read_text(encoding="utf-8"))
    markdown = (target / "portfolio-eval.md").read_text(encoding="utf-8")
    assert "must-not-export" not in markdown + str(data)
    assert "离线" in markdown and "启发式" in markdown
    rows = data["results"]
    assert len(rows) == data["sample_count"] == 10
    assert len({row["sample_id"] for row in rows}) == 10
    assert {row["sample_id"].split("-")[1] for row in rows} == {"可答", "易混", "拒答"}
    summary = data["summary"]
    assert summary["query_error_count"] == 0
    assert summary["count_recall@3"] == summary["count_cited_excerpt"] == 7
    assert summary["count_correct_abstention"] == 3
    assert summary["avg_cited_excerpt"] == 1
    assert summary["avg_correct_abstention"] == 1
    assert summary["avg_intentional_abstention"] == round(1 / 3, 4)
    assert summary["failed_samples"] == 0
    assert "十四天" in rows[0]["answer"] and rows[0]["evidence"]

    for row in rows:
        if row["expected_source_ids"]:
            assert "correct_abstention" not in row["metrics"]
            if "读书会" in row["question"]:
                assert "还没有收到" in row["answer"] and "[S3]" in row["answer"]
                assert not row["failures"]
            continue
        assert "recall@3" not in row["metrics"]
        assert row["metrics"]["correct_abstention"] == (not row["answer"] and not row["failures"])
        if row["evidence"] and not row["answer"]:
            assert row["metrics"]["intentional_abstention"] == 1
            assert not row["failures"]
    assert summary["failed_samples"] == sum(bool(row["failures"]) for row in rows)
    assert summary["avg_offline_pass"] == 1

    strict = subprocess.run(
        [*cmd, "--strict"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30
    )
    assert "unexpected-network" not in strict.stderr
    assert strict.returncode == 0, strict.stderr
    rerun = json.loads((target / "portfolio-eval.json").read_text(encoding="utf-8"))
    assert rerun["config"]["dataset_sha256"] == data["config"]["dataset_sha256"]
    assert rerun["summary"] == summary

    baseline = subprocess.run(
        [*cmd, "--baseline", "--strict"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert baseline.returncode == 1, baseline.stderr
    assert "unexpected-network" not in baseline.stderr
    old = json.loads((target / "portfolio-eval-baseline.json").read_text(encoding="utf-8"))
    assert old["config"]["dataset_sha256"] == data["config"]["dataset_sha256"]
    assert old["summary"]["avg_offline_pass"] == 0.8
    assert old["summary"]["failed_samples"] == 2
    assert old["summary"]["unexpected_answer_count"] == 1
    assert old["summary"]["excerpt_miss_count"] == 1
    assert [r["evidence"] for r in old["results"]] == [r["evidence"] for r in rows]
    assert (target / "portfolio-eval-baseline.md").is_file()
