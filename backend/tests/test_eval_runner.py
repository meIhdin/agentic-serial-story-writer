from __future__ import annotations

from app.evals.runner import render_report, run_eval


def test_eval_dataset_passes_all_deterministic_cases(tmp_path):
    outcomes = run_eval()
    assert len(outcomes) >= 10
    assert all(o.passed for o in outcomes), [o for o in outcomes if not o.passed]
    assert all(o.llm_judge_score is None for o in outcomes)

    report = render_report(outcomes)
    assert "Deterministic pass rate:** 100.0%" in report
    out = tmp_path / "EVAL_REPORT.md"
    out.write_text(report, encoding="utf-8")
    assert out.exists()
