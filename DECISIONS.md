# DECISIONS.md

## 1. How does the system remember the story at Episode 150?

Context is a fixed **5-tier layered memory** assembled fresh per episode (`engine.assemble_writer_context`), never a dump of prior episodes. Its size is bounded by *cast size + open-thread count + 1 episode + directive count* — **not** by N:

- **Tier 1 — Target Beat**: the single approved arc beat for episode N (title, conflict, required hook).
- **Tier 2 — Story Bible**: every character with `ALIVE/DEAD/MISSING` status, location, relationships, secrets. Full cast, not full history.
- **Tier 3 — Open Plot Threads**: only threads still `OPEN`; resolved ones drop out of context permanently.
- **Tier 4 — Immediate Context**: verbatim text of Episode N-1, plus a rolling ≤250-word summary that the Reconciler re-compresses after every episode (folds in the newest, drops the oldest).
- **Tier 5 — Active Human Directives**: steering feedback still in force.

Everything before N-1 is either **compressed** (rolling summary) or **structurally retrieved** (bible/threads), never replayed verbatim. Measured: ~2,800-3,800 prompt tokens/episode at episode 15 — this does not grow with N, so episode 150 costs the same as episode 5.

## 2. Where does the human step in, and why there?

Two gates, chosen because they are the only points where a wrong turn is expensive to undo later:

- **Gate 1 (arc approval)**: before any prose exists, since re-planning after 50 episodes are already written wastes everything downstream.
- **Gate 2 (per-episode)**: `[A]pprove | [R]ewrite w/ Feedback | [M]anual Edit | [Q]uit`. Feedback becomes a `HumanDirective` appended to Tier 5, so it's re-injected into *every future* writer call until cleared — not just a one-off patch to the current draft. Verified live: a "kill off Vikram" directive at Ep10 propagated correctly through Ep11-15 (character flipped to `DEAD`, never resurrected).
- Retroactive edits to a past episode flag all downstream episodes `DIRTY` (not auto-regenerated) — a third, lower-frequency intervention point for when a human changes their mind about history.

## 3. How do you detect inconsistency/repetition before a human sees it?

An automated **Critic node** (`openai/gpt-oss-20b`, `temperature=0`) runs after every draft, checking: word count (deterministic in Python, not LLM-trusted), cliffhanger presence, dead/missing character misuse, contradictions vs. the Story Bible, and **repetition against Episode N-1 verbatim**. Failures return structured, actionable feedback that's fed back into one bounded writer retry; if still failing, the draft is escalated to the human rather than looping forever.

**Real bug caught during this run**: Episode 12 verbatim-repeated Episode 11's death scene. Root cause: a satisfied `HumanDirective` ("kill Vikram...") never expires, so the writer kept re-executing an already-fulfilled instruction. Fix applied: (a) an explicit negative constraint telling the writer to treat directive-driven events as DONE once they've occurred and never re-stage them, (b) the Critic now diffs the draft against Episode N-1 verbatim and reports `repetition_violations`. Re-verified on Episode 13: the patched critic correctly caught a real repeated line and forced a retry — proving the guard works, though a single retry isn't always sufficient, which is why bounded-retry-then-escalate (not infinite correction) is the right design.

## 4. What breaks first as the story grows, and how would you fix it?

Not the memory design — that's O(1) by construction. What actually broke first in practice, live, during this build: **Groq free-tier daily token caps (TPD), not per-minute limits**. Measured: Writer (`gpt-oss-120b`) uses ~8,900 tokens/episode, Critic+Reconciler (`gpt-oss-20b`) ~8,700 tokens/episode. At a 200k-token/day/model free-tier cap, that's **approx. 22 episodes/day/model** — we hit both caps mid-run generating just 15 episodes plus testing. At this rate, 200 episodes would take approx. 9-10 calendar days on free tier alone.
Mitigations implemented: exponential backoff on transient 429s, and automatic model failover (`config.MODEL_FALLBACKS`) to a differently-quota'd model when a daily cap is hit (used live to unblock the Critic/Reconciler mid-run). Longer-term fix: paid tier (removes TPD caps; estimated cost for all 200 episodes is only **approx. $0.86** at current per-token rates, so cost is a non-issue — throughput is), or spread generation across multiple API keys/providers.
The second-order risk as N grows further: `HumanDirective`s never expire (see #3) — with many steering interventions over 200 episodes, stale directives would accumulate in Tier 5 and could bias the writer toward repeatedly re-litigating old instructions. Fix: expire a directive once the Reconciler detects its target state change has occurred (e.g. character status flips to match the directive's intent).
