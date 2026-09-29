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
# Planner & Writer need strong long-form reasoning/prose quality.
WRITER_MODEL = "llama-3.3-70b-versatile"
PLANNER_MODEL = "llama-3.3-70b-versatile"
# Critic/Summarizer/Reconciler are cheap, high-throughput, structured tasks.
CRITIC_MODEL = "llama-3.1-8b-instant"
SUMMARIZER_MODEL = "llama-3.1-8b-instant"
RECONCILER_MODEL = "llama-3.1-8b-instant"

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

# --- Cost tracking (USD per 1M tokens, Groq published pricing) -------------
# Used only for displaying estimated cost in the CLI; not billing-accurate.
MODEL_PRICING_PER_1M_TOKENS: dict[str, dict[str, float]] = {
    "llama-3.3-70b-versatile": {"prompt": 0.59, "completion": 0.79},
    "llama-3.1-8b-instant": {"prompt": 0.05, "completion": 0.08},
}

# --- Misc --------------------------------------------------------------
LLM_REQUEST_TIMEOUT_SECONDS = 60
DEFAULT_TEMPERATURE_WRITER = 0.9
DEFAULT_TEMPERATURE_PLANNER = 0.7
DEFAULT_TEMPERATURE_CRITIC = 0.0
DEFAULT_TEMPERATURE_RECONCILER = 0.0
