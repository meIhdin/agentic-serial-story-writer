"""Regression evaluation runner for Serial Story Writer V2.

Run from `backend/`:
    python -m app.evals.runner
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Base
from app.db.repositories import (
    ArcBeatRepository,
    DirectiveRepository,
    EpisodeRepository,
    StoryRepository,
)
from app.db.session import session_scope
from app.evals.guards import GuardConfig, run_guard
from app.schemas.agents import ReconcilerOutput
from app.schemas.domain import (
    ArcBeatCreate,
    CharacterCreate,
    DirectiveCreate,
    EpisodeCreate,
    StoryCreate,
)
from app.schemas.enums import EpisodeStatus
from app.services.reconciliation import apply_reconciliation

DEFAULT_DATASET = Path(__file__).resolve().with_name("dataset.json")
DEFAULT_REPORT = Path(__file__).resolve().parents[3] / "docs" / "EVAL_REPORT.md"


@dataclass
class CaseOutcome:
    case_id: str
    category: str
    passed: bool
    deterministic_score: float
    llm_judge_score: float | None
    detail: str


def _build_prose(word_count: int, prefix: str, extra_sentences: list[str] | None = None) -> str:
    extra = " ".join(extra_sentences or [])
    extra_words = len(extra.split())
    needed = max(0, word_count - extra_words)
    filler = " ".join(f"{prefix}{i}" for i in range(needed))
    return f"{filler} {extra}".strip()


def _eval_guard_case(case: dict[str, Any], cfg: GuardConfig) -> CaseOutcome:
    prev_n = int(case.get("previous_word_count", 0))
    prev_text = _build_prose(prev_n, "prev") if prev_n > 0 else ""

    repeat_n = int(case.get("repeat_tail_words", 0))
    extra = list(case.get("extra_sentences", []))
    if repeat_n > 0 and prev_text:
        tail = " ".join(prev_text.split()[-repeat_n:])
        extra.append(tail)

    draft = _build_prose(int(case["word_count_target"]), "draft", extra)
    chars = [CharacterCreate(**c) for c in case.get("characters", [])]
    result = run_guard(draft, prev_text, chars, cfg)

    got_codes = sorted(i.code for i in result.issues)
    want_codes = sorted(case["expected_issue_codes"])
    ok = (result.passed == case["expected_passed"]) and (got_codes == want_codes)
    detail = f"passed={result.passed} issues={got_codes} (expected passed={case['expected_passed']} issues={want_codes})"
    return CaseOutcome(
        case_id=case["id"],
        category=case["category"],
        passed=ok,
        deterministic_score=1.0 if ok else 0.0,
        llm_judge_score=None,
        detail=detail,
    )


def _eval_directive_case(case: dict[str, Any]) -> CaseOutcome:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    ep_num = int(case["episode_num"])

    with session_scope(factory) as s:
        story = StoryRepository(s).create(StoryCreate(premise="Eval story"))
        ArcBeatRepository(s).replace_all(
            story.id,
            [
                ArcBeatCreate(
                    episode_num=ep_num,
                    title=f"Beat {ep_num}",
                    core_conflict="conflict",
                    cliffhanger_hook="hook",
                )
            ],
        )
        EpisodeRepository(s).save_draft(
            story.id,
            EpisodeCreate(
                episode_num=ep_num,
                title=f"Ep {ep_num}",
                content="Approved episode prose.",
                status=EpisodeStatus.APPROVED,
            ),
        )
        directive, _ = DirectiveRepository(s).create(
            story.id,
            DirectiveCreate(
                text=case["directive_text"],
                issued_at_ep=1,
                expires_after_ep=case.get("expires_after_ep"),
            ),
        )
        fulfilled_ids = [directive.id] if case.get("reconciler_fulfilled") else []
        apply_reconciliation(
            s,
            story.id,
            ep_num,
            ReconcilerOutput(
                episode_summary="Summary.",
                updated_rolling_summary="Rolling.",
                fulfilled_directive_ids=fulfilled_ids,
            ),
        )
        got_status = DirectiveRepository(s).get(story.id, directive.id).status.value

    engine.dispose()
    want_status = case["expected_directive_status"]
    ok = got_status == want_status
    return CaseOutcome(
        case_id=case["id"],
        category=case["category"],
        passed=ok,
        deterministic_score=1.0 if ok else 0.0,
        llm_judge_score=None,
        detail=f"status={got_status} (expected {want_status})",
    )


def run_eval(dataset_path: Path = DEFAULT_DATASET) -> list[CaseOutcome]:
    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    cfg = GuardConfig()
    outcomes: list[CaseOutcome] = []
    for case in data["cases"]:
        if case["category"] == "directive_expiry":
            outcomes.append(_eval_directive_case(case))
        else:
            outcomes.append(_eval_guard_case(case, cfg))
    return outcomes


def render_report(outcomes: list[CaseOutcome]) -> str:
    total = len(outcomes)
    passed = sum(1 for o in outcomes if o.passed)
    failed = total - passed
    rate = (passed / total * 100.0) if total else 0.0

    lines = [
        "# V2 Evaluation Report",
        "",
        "Automated regression suite (`python -m app.evals.runner`) over `backend/app/evals/dataset.json`.",
        "",
        "## Summary",
        "",
        f"- **Total cases:** {total}",
        f"- **Passed:** {passed}",
        f"- **Failed:** {failed}",
        f"- **Deterministic pass rate:** {rate:.1f}%",
        "- **LLM-judge score:** N/A (offline CI mode; zero live LLM calls)",
        "",
        "## Results",
        "",
        "| Case ID | Category | Deterministic | LLM Judge | Result | Detail |",
        "|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        det = f"{o.deterministic_score:.0f}"
        llm = f"{o.llm_judge_score:.2f}" if o.llm_judge_score is not None else "N/A (offline)"
        res = "PASS" if o.passed else "FAIL"
        lines.append(f"| `{o.case_id}` | {o.category} | {det} | {llm} | **{res}** | {o.detail} |")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run V2 deterministic regression evals.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args(argv)

    outcomes = run_eval(args.dataset)
    total = len(outcomes)
    passed = sum(1 for o in outcomes if o.passed)
    failed = total - passed
    rate = (passed / total * 100.0) if total else 0.0

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render_report(outcomes), encoding="utf-8")

    print(f"Eval complete: {passed}/{total} passed ({rate:.1f}%), {failed} failed.")
    print(f"Report written to {args.report}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
