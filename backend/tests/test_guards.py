from __future__ import annotations

import json
from pathlib import Path

from app.evals.guards import (
    GuardConfig,
    check_dead_characters,
    check_repetition,
    check_word_count,
    run_guard,
)
from app.schemas import CharacterCreate, CharacterStatus

from tests.fakes import words

CFG = GuardConfig(min_words=10, max_words=20)
SEED = Path(__file__).resolve().parents[1] / "seed" / "v1_story_state.json"

VIKRAM = CharacterCreate(name="Vikram", role="guard", status=CharacterStatus.DEAD)
WHISPER = CharacterCreate(name="The Whisper", role="entity", status=CharacterStatus.MISSING)
ALEX = CharacterCreate(name="Alex", role="hero")


def test_word_count_is_exact_with_actionable_feedback():
    assert check_word_count(words(10), CFG) is None
    assert check_word_count(words(20), CFG) is None
    too_long = check_word_count(words(26), CFG)
    assert too_long and "26 words" in too_long.message and "Cut at least 6" in too_long.message
    too_short = check_word_count(words(7), CFG)
    assert too_short and "Add at least 3" in too_short.message


def test_dead_character_acting_is_flagged_but_references_are_not():
    acting = "Vikram snarled at Alex and grabbed the radio."
    issues, _ = check_dead_characters(acting, [VIKRAM, ALEX])
    assert [i.code for i in issues] == ["DEAD_CHARACTER_ACTING"]

    speech = '"Hands up," said Vikram.'
    assert check_dead_characters(speech, [VIKRAM])[0]

    for allowed in (
        "Alex found Vikram's radio in the elevator.",  # possessive reference
        "Alex remembered how Vikram stepped out of the lift.",  # memory framing
        "Vikram's body lay in the shaft.",  # aftermath
        "Vikram, the old guard, was gone.",  # mention, not acting
    ):
        assert check_dead_characters(allowed, [VIKRAM])[0] == [], allowed


def test_missing_character_and_alive_character_rules():
    issues, _ = check_dead_characters("The Whisper spoke from the vents.", [WHISPER, ALEX])
    assert [i.code for i in issues] == ["MISSING_CHARACTER_PRESENT"]
    assert check_dead_characters("Alex stepped inside and looked around.", [ALEX])[0] == []


def test_repetition_vs_previous_episode():
    previous = " ".join(f"p{i}" for i in range(40)) + " the lights died and the elevator fell into the dark shaft below"
    replay = "intro words here " + previous + " and more new words follow after"
    issue, metrics = check_repetition(replay, previous, GuardConfig())
    assert issue and issue.code == "REPETITION" and metrics["verbatim_run"] >= 15

    fresh = words(60, "fresh")
    assert check_repetition(fresh, previous, GuardConfig())[0] is None
    assert check_repetition(fresh, "", GuardConfig())[0] is None  # episode 1 has no N-1


def test_run_guard_aggregates_and_formats_feedback():
    previous = words(30, "old")
    result = run_guard(words(26), previous, [VIKRAM], CFG)
    assert not result.passed and result.word_count == 26
    assert result.metrics["word_count"] == 26
    assert "Cut at least 6" in result.feedback()
    assert run_guard(words(15), previous, [VIKRAM], CFG).passed


def test_guard_catches_real_v1_failures():
    """V1's recorded problems: over-length episodes and an echoed ending (ep 5 repeats ep 4)."""
    episodes = json.loads(SEED.read_text())["completed_episodes"]
    cfg = GuardConfig()
    over = [e["episode_num"] for e in episodes if not run_guard(e["content"], "", [], cfg).passed]
    assert over == [4, 6, 10, 11, 12]  # exactly the episodes above 700 words
    echo = run_guard(episodes[4]["content"], episodes[3]["content"], [], cfg)
    assert any(i.code == "REPETITION" for i in echo.issues)
    assert not any(
        i.code == "REPETITION" for i in run_guard(episodes[1]["content"], episodes[0]["content"], [], cfg).issues
    )
