"""Central configuration: model names, budgets, and pricing constants.

All values are plain constants (no side effects at import time other than
loading environment variables), so this module is safe to import from
anywhere, including tests, without requiring network access.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# --- Paths -------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
OUTPUTS_DIR = BASE_DIR / "outputs"
STORY_STATE_PATH = OUTPUTS_DIR / "story_state.json"
ARC_PLAN_PATH = OUTPUTS_DIR / "arc_plan.json"
EPISODES_MD_PATH = OUTPUTS_DIR / "episodes.md"

# --- Groq credentials ----------------------------------------------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

# --- Models ----------------------------------------------------------------
# NOTE: llama-3.3-70b-versatile / llama-3.1-8b-instant have been retired from
# this Groq account's model catalog (confirmed via client.models.list()); the
# closest available large/small pair is substituted below. See DECISIONS.md.
# Planner & Writer need strong long-form reasoning/prose quality.
WRITER_MODEL = "openai/gpt-oss-120b"
PLANNER_MODEL = "openai/gpt-oss-120b"
# Critic/Summarizer/Reconciler are cheap, high-throughput, structured tasks.
CRITIC_MODEL = "openai/gpt-oss-20b"
SUMMARIZER_MODEL = "openai/gpt-oss-20b"
RECONCILER_MODEL = "openai/gpt-oss-20b"

# Free-tier daily token caps (TPD) are scoped per-model. If a structured-task
# model exhausts its daily cap mid-run, fall back to a different model on the
# same account rather than blocking the whole run until the next day.
MODEL_FALLBACKS: dict[str, str] = {
    "openai/gpt-oss-20b": "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b": "qwen/qwen3.8-27b",
}

# --- Story shape -----------------------------------------------------------
TOTAL_EPISODES = 200
EPISODE_MIN_WORDS = 400
EPISODE_MAX_WORDS = 700
ROLLING_SUMMARY_MAX_WORDS = 250

# --- Layered memory / context budget ---------------------------------------
# Hard ceiling for the assembled Tier 1-5 context passed to the writer node.
MAX_CONTEXT_TOKENS = 3500
# Number of prior episodes folded into the rolling summary window (N-4..N-2).
ROLLING_WINDOW_SIZE = 3

# --- Retry / resilience policy ----------------------------------------------
MAX_WRITER_RETRIES = 1  # one corrective retry on word-count/critic failure
MAX_LLM_CALL_RETRIES = 3  # transient network/API error retries
LLM_CALL_BACKOFF_SECONDS = 2.0

# Groq free tier enforces an 8k-30k TPM cap; 429s are the most likely failure
# mode in a batch run, so they get their own longer exponential backoff budget.
MAX_RATE_LIMIT_RETRIES = 6
RATE_LIMIT_BACKOFF_BASE_SECONDS = 5.0  # 5s, 10s, 20s, 40s, 80s, 160s

# Spacing between sequential episode calls in --batch-demo mode, to stay well
# under the TPM cap rather than relying solely on reactive 429 backoff.
BATCH_DEMO_INTER_EPISODE_DELAY_SECONDS = 2.0

# --- Output token budgets ----------------------------------------------------
# gpt-oss models are reasoning models: "reasoning_tokens" are billed out of the
# completion budget before the visible answer, so budgets must be generous
# enough to survive reasoning overhead (verified empirically against Groq).
PLANNER_MAX_COMPLETION_TOKENS = 24000  # must fit all TOTAL_EPISODES beats as JSON
WRITER_MAX_COMPLETION_TOKENS = 2000
CRITIC_MAX_COMPLETION_TOKENS = 800
RECONCILER_MAX_COMPLETION_TOKENS = 1200

# Structured/deterministic tasks don't need deep reasoning; cutting effort to
# "low" reduces reasoning-token overhead ~10x with no quality loss observed.
REASONING_EFFORT_CREATIVE = "medium"  # planner, writer
REASONING_EFFORT_STRUCTURED = "low"  # critic, reconciler

# --- Cost tracking (USD per 1M tokens, verified Groq rates) -----------------
# Used only for displaying estimated cost in the CLI; not billing-accurate.
# Fallback models (see MODEL_FALLBACKS) without a verified rate show as $0.00
# rather than a guessed number -- see DECISIONS.md.
MODEL_PRICING_PER_1M_TOKENS: dict[str, dict[str, float]] = {
    "openai/gpt-oss-120b": {"prompt": 0.15, "completion": 0.60},
    "openai/gpt-oss-20b": {"prompt": 0.075, "completion": 0.30},
}

# --- Misc --------------------------------------------------------------
LLM_REQUEST_TIMEOUT_SECONDS = 60
DEFAULT_TEMPERATURE_WRITER = 0.9
DEFAULT_TEMPERATURE_PLANNER = 0.7
DEFAULT_TEMPERATURE_CRITIC = 0.0
DEFAULT_TEMPERATURE_RECONCILER = 0.0
