# V2 Evaluation Report

Automated regression suite (`python -m app.evals.runner`) over `backend/app/evals/dataset.json`.

## Summary

- **Total cases:** 11
- **Passed:** 11
- **Failed:** 0
- **Deterministic pass rate:** 100.0%
- **LLM-judge score:** N/A (offline CI mode; zero live LLM calls)

## Results

| Case ID | Category | Deterministic | LLM Judge | Result | Detail |
|---|---|---|---|---|---|
| `pass_normal_ep1` | normal_pass | 1 | N/A (offline) | **PASS** | passed=True issues=[] (expected passed=True issues=[]) |
| `pass_normal_ep2_with_dead_reference` | normal_pass | 1 | N/A (offline) | **PASS** | passed=True issues=[] (expected passed=True issues=[]) |
| `fail_word_count_too_short` | word_count | 1 | N/A (offline) | **PASS** | passed=False issues=['WORD_COUNT'] (expected passed=False issues=['WORD_COUNT']) |
| `fail_word_count_too_long` | word_count | 1 | N/A (offline) | **PASS** | passed=False issues=['WORD_COUNT'] (expected passed=False issues=['WORD_COUNT']) |
| `fail_dead_character_acting` | dead_character | 1 | N/A (offline) | **PASS** | passed=False issues=['DEAD_CHARACTER_ACTING'] (expected passed=False issues=['DEAD_CHARACTER_ACTING']) |
| `fail_missing_character_present` | missing_character | 1 | N/A (offline) | **PASS** | passed=False issues=['MISSING_CHARACTER_PRESENT'] (expected passed=False issues=['MISSING_CHARACTER_PRESENT']) |
| `pass_dead_character_memory_framing` | dead_character | 1 | N/A (offline) | **PASS** | passed=True issues=[] (expected passed=True issues=[]) |
| `fail_repetition_verbatim_n_minus_1` | repetition | 1 | N/A (offline) | **PASS** | passed=False issues=['REPETITION'] (expected passed=False issues=['REPETITION']) |
| `fail_combined_length_and_repetition` | combined | 1 | N/A (offline) | **PASS** | passed=False issues=['REPETITION', 'WORD_COUNT'] (expected passed=False issues=['REPETITION', 'WORD_COUNT']) |
| `directive_fulfilled_auto_expires` | directive_expiry | 1 | N/A (offline) | **PASS** | status=FULFILLED (expected FULFILLED) |
| `directive_ttl_auto_expires` | directive_expiry | 1 | N/A (offline) | **PASS** | status=EXPIRED (expected EXPIRED) |
