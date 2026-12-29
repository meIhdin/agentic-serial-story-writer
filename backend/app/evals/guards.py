"""Deterministic pre-critic guard: pure Python, no LLM, no I/O.

Runs before the LLM Critic so cheap, exactly-measurable failures (V1's 7/15
over-length drafts and the Ep 12 replayed scene) go straight back to the
Writer with precise feedback instead of burning a Critic call.

Checks: exact word count, dead/missing character acting on stage, and
repetition vs. episode N-1 (n-gram overlap, longest verbatim run, similarity).
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.config import Settings, get_settings
from app.schemas.domain import CharacterCreate, EvaluationIssue
from app.schemas.enums import CharacterStatus, IssueSeverity


@dataclass(frozen=True)
class GuardConfig:
    min_words: int = 400
    max_words: int = 700
    ngram_size: int = 5
    max_overlap: float = 0.12  # share of draft n-grams that also occur in episode N-1
    max_verbatim_run: int = 15  # longest identical word run shared with N-1
    max_similarity: float = 0.5  # difflib ratio over word sequences

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> GuardConfig:
        s = settings or get_settings()
        return cls(
            min_words=s.episode_min_words,
            max_words=s.episode_max_words,
            ngram_size=s.repetition_ngram_size,
            max_overlap=s.repetition_max_overlap,
            max_verbatim_run=s.repetition_max_verbatim_run,
            max_similarity=s.repetition_max_similarity,
        )


@dataclass
class GuardResult:
    word_count: int
    issues: list[EvaluationIssue] = field(default_factory=list)
    metrics: dict[str, float | int] = field(default_factory=dict)

    @property
    def errors(self) -> list[EvaluationIssue]:
        return [i for i in self.issues if i.severity == IssueSeverity.ERROR]

    @property
    def passed(self) -> bool:
        return not self.errors

    def feedback(self) -> str:
        """Writer-facing rewrite instructions built from the failed checks."""
        return "\n".join(f"- {i.message}" for i in self.errors)


# --- word count -------------------------------------------------------------------


def count_words(text: str) -> int:
    return len(text.split())


def check_word_count(text: str, cfg: GuardConfig) -> EvaluationIssue | None:
    n = count_words(text)
    if n > cfg.max_words:
        return EvaluationIssue(
            code="WORD_COUNT",
            message=f"The draft is {n} words; the maximum is {cfg.max_words}. "
            f"Cut at least {n - cfg.max_words} words (target {cfg.min_words}-{cfg.max_words}).",
        )
    if n < cfg.min_words:
        return EvaluationIssue(
            code="WORD_COUNT",
            message=f"The draft is {n} words; the minimum is {cfg.min_words}. "
            f"Add at least {cfg.min_words - n} words (target {cfg.min_words}-{cfg.max_words}).",
        )
    return None


# --- dead / missing characters ---------------------------------------------------------

_TITLES = {"the", "mr", "mrs", "ms", "dr", "sir", "lady", "lord", "detective", "officer",
           "captain", "sergeant", "agent", "professor"}
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
# Sentences framed as memory / aftermath are references, not the character acting now.
_REFERENCE_MARKERS = re.compile(
    r"\b(remember\w*|memor(?:y|ies)|flashback|vision|dream\w*|recall\w*|used to|had been|"
    r"late|body|corpse|ghost|died|dead|death|killed|murder\w*|funeral|grave|missing|disappear\w*)\b",
    re.IGNORECASE,
)
_SPEECH_BEFORE = re.compile(
    r"\b(said|asked|replied|whispered|shouted|muttered|called|answered|snapped|growled|"
    r"barked|hissed|yelled)\s+$",
    re.IGNORECASE,
)
_IRREGULAR_VERBS = {
    "said", "says", "ran", "went", "came", "took", "sat", "stood", "held", "saw", "got", "gave",
    "made", "knew", "felt", "left", "fell", "grew", "threw", "shook", "spoke", "began", "drove",
    "wrote", "stepped", "slid", "rose", "swung", "caught", "led", "met", "kept", "put", "set",
    "cut", "hit", "let", "shut", "read", "heard", "told", "thought", "found", "brought", "won",
}
_NOT_VERBS = {"dead", "named", "wicked", "naked", "red", "bed", "hundred", "sacred", "indeed"}
_FOLLOWING_WORD = re.compile(r"^\s+(?:[a-z]+ly\s+)?([a-z]+)\b")


def _aliases(name: str) -> list[str]:
    parts = re.findall(r"[A-Za-z][A-Za-z'’\-]+", name)
    out = [name] + [p for p in parts if len(p) >= 3 and p.lower() not in _TITLES]
    return sorted(dict.fromkeys(out), key=len, reverse=True)


def _is_acting(sentence: str, start: int, end: int) -> bool:
    after = sentence[end:]
    if after.startswith(("'s", "’s")):  # possessive: "Vikram's radio"
        return False
    if _SPEECH_BEFORE.search(sentence[:start]):  # "said Vikram"
        return True
    m = _FOLLOWING_WORD.match(after)
    if not m:
        return False
    word = m.group(1)
    return word in _IRREGULAR_VERBS or (word.endswith("ed") and word not in _NOT_VERBS)


def check_dead_characters(
    text: str, characters: Sequence[CharacterCreate]
) -> tuple[list[EvaluationIssue], dict[str, int]]:
    """Flag DEAD/MISSING characters who appear to act (speak, move, ...) in the present scene.

    Heuristic by design: a bare mention ("Vikram's radio", "the late Vikram") is allowed; a
    flagged character is one that is the grammatical subject of an action verb or a speaker
    outside memory/aftermath framing. The LLM Critic still judges the borderline cases."""
    sentences = [s for s in _SENTENCES.split(text) if s.strip()]
    issues: list[EvaluationIssue] = []
    mentions: dict[str, int] = {}
    for char in characters:
        if char.status == CharacterStatus.ALIVE:
            continue
        patterns = [re.compile(rf"(?<!\w){re.escape(a)}(?!\w)") for a in _aliases(char.name)]
        offending: list[str] = []
        total = 0
        for sentence in sentences:
            spans = [m.span() for p in patterns for m in p.finditer(sentence)]
            if not spans:
                continue
            total += 1
            if _REFERENCE_MARKERS.search(sentence):
                continue
            if any(_is_acting(sentence, s, e) for s, e in spans):
                offending.append(sentence.strip())
        mentions[char.name] = total
        if offending:
            code = "DEAD_CHARACTER_ACTING" if char.status == CharacterStatus.DEAD else "MISSING_CHARACTER_PRESENT"
            quote = offending[0][:160]
            issues.append(
                EvaluationIssue(
                    code=code,
                    message=f"{char.name} is {char.status.value} but acts in the present scene "
                    f'({len(offending)} sentence(s)), e.g. "{quote}". Remove them or frame it '
                    "explicitly as a flashback/vision/memory.",
                )
            )
    return issues, mentions


# --- repetition vs N-1 -----------------------------------------------------------------

_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def repetition_metrics(draft: str, previous: str, ngram_size: int) -> dict[str, float | int | str]:
    a, b = tokenize(draft), tokenize(previous)
    if not a or not b:
        return {"overlap": 0.0, "verbatim_run": 0, "similarity": 0.0, "quote": ""}
    grams_a = [tuple(a[i : i + ngram_size]) for i in range(len(a) - ngram_size + 1)]
    grams_b = {tuple(b[i : i + ngram_size]) for i in range(len(b) - ngram_size + 1)}
    overlap = sum(g in grams_b for g in grams_a) / len(grams_a) if grams_a else 0.0
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    blocks = matcher.get_matching_blocks()
    longest = max(blocks, key=lambda blk: blk.size)
    quote = " ".join(a[longest.a : longest.a + min(longest.size, 25)])
    return {
        "overlap": round(overlap, 4),
        "verbatim_run": longest.size,
        "similarity": round(matcher.ratio(), 4),
        "quote": quote,
    }


def check_repetition(
    draft: str, previous_text: str, cfg: GuardConfig
) -> tuple[EvaluationIssue | None, dict[str, float | int | str]]:
    if not previous_text.strip():
        return None, {}
    m = repetition_metrics(draft, previous_text, cfg.ngram_size)
    reasons = []
    if m["overlap"] >= cfg.max_overlap:
        reasons.append(f"{m['overlap']:.0%} of its {cfg.ngram_size}-word phrases already appear in the previous episode")
    if m["verbatim_run"] >= cfg.max_verbatim_run:
        reasons.append(f"it repeats a {m['verbatim_run']}-word passage verbatim")
    if m["similarity"] >= cfg.max_similarity:
        reasons.append(f"overall similarity to the previous episode is {m['similarity']:.0%}")
    if not reasons:
        return None, m
    issue = EvaluationIssue(
        code="REPETITION",
        message="The draft re-narrates the previous episode: " + "; ".join(reasons)
        + f'. Repeated text, e.g. "{m["quote"]}". Advance the story with new events instead.',
    )
    return issue, m


# --- entry point --------------------------------------------------------------------------


def run_guard(
    draft: str,
    previous_episode_text: str,
    characters: Sequence[CharacterCreate],
    cfg: GuardConfig | None = None,
) -> GuardResult:
    cfg = cfg or GuardConfig.from_settings()
    result = GuardResult(word_count=count_words(draft))
    if (issue := check_word_count(draft, cfg)) is not None:
        result.issues.append(issue)
    dead_issues, mentions = check_dead_characters(draft, characters)
    result.issues.extend(dead_issues)
    rep_issue, rep_metrics = check_repetition(draft, previous_episode_text, cfg)
    if rep_issue is not None:
        result.issues.append(rep_issue)
    result.metrics = {
        "word_count": result.word_count,
        **{f"repetition_{k}": v for k, v in rep_metrics.items() if k != "quote"},
        **{f"mentions_{name}": n for name, n in mentions.items()},
    }
    return result
