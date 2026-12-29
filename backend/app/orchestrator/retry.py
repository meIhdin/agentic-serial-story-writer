"""Bounded retries with exponential backoff + jitter, for transient LLM/provider errors."""
from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from app.agents.provider import LLMProviderError

T = TypeVar("T")


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 4  # total tries, including the first
    base_delay_s: float = 2.0
    max_delay_s: float = 30.0


def backoff_delay(attempt: int, policy: RetryPolicy, rng: random.Random) -> float:
    """Delay before retry number `attempt` (1-based): "equal jitter" — half the
    exponential step is guaranteed, the other half is random, so retries from
    concurrent workflows spread out but never collapse to ~0."""
    step = min(policy.max_delay_s, policy.base_delay_s * (2 ** (attempt - 1)))
    return step / 2 + rng.uniform(0, step / 2)


def is_retryable_provider_error(exc: BaseException) -> bool:
    return isinstance(exc, LLMProviderError) and exc.retryable


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    is_retryable: Callable[[BaseException], bool] = is_retryable_provider_error,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    rng: random.Random | None = None,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> T:
    """Call `fn` up to `policy.max_attempts` times. Non-retryable errors, and the
    last attempt's error, propagate unchanged."""
    rng = rng or random.Random()
    for attempt in range(1, policy.max_attempts + 1):
        try:
            return await fn()
        except Exception as exc:
            if attempt >= policy.max_attempts or not is_retryable(exc):
                raise
            delay = backoff_delay(attempt, policy, rng)
            if on_retry is not None:
                on_retry(attempt, exc, delay)
            await sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover
