"""
rate_limiter/algorithms/sliding_window.py
-------------------------------------------
Sliding window rate limiting algorithm.

How it works:
  - Maintains a list of timestamps for recent requests per key.
  - On each request, old timestamps (outside the window) are pruned.
  - Request allowed if the number of remaining timestamps < limit.
  - New timestamp appended for allowed requests.

Characteristics:
  - No boundary spike problem — the window always looks back exactly
    `window` seconds from now.
  - More memory-intensive than fixed window (stores all timestamps).
  - Most accurate rate limiting of the three algorithms.
  - Good for: APIs where precise rate limiting is critical.

Example: limit=10, window=60s
  → At any given moment, at most 10 requests in the past 60 seconds.
"""

from __future__ import annotations

import time

from rate_limiter.models import RateLimitConfig, RateLimitResult
from rate_limiter.storage.backends import StorageBackend

_ALGORITHM = "sliding_window"


class SlidingWindowLimiter:
    """
    Sliding window rate limiter.

    Stores a list of request timestamps per key in the storage backend.
    Old timestamps outside the window are pruned on each check.

    Args:
        config:  Rate limit configuration.
        storage: Storage backend for timestamp lists.
    """

    def __init__(self, config: RateLimitConfig, storage: StorageBackend) -> None:
        self._config  = config
        self._storage = storage

    def check(self, key: str) -> RateLimitResult:
        """
        Check whether a request for key is within the sliding window limit.

        Args:
            key: Identifier for the entity being rate-limited.

        Returns:
            RateLimitResult with the allow/deny decision and context.
        """
        storage_key = f"{self._config.key_prefix}:sw:{key}"
        now         = time.monotonic()
        cutoff      = now - self._config.window

        # Load existing timestamps and prune expired ones
        timestamps: list[float] = self._storage.get(storage_key) or []
        timestamps = [ts for ts in timestamps if ts > cutoff]

        count     = len(timestamps)
        allowed   = count < self._config.limit
        remaining = max(0, self._config.limit - count - (1 if allowed else 0))

        if allowed:
            timestamps.append(now)

        # Store updated timestamps with TTL to auto-expire idle keys
        self._storage.set(
            storage_key,
            timestamps,
            ttl=self._config.window + 1,
        )

        # Time until the oldest request falls outside the window
        if timestamps and not allowed:
            oldest      = min(timestamps)
            reset_after = oldest + self._config.window - now
        else:
            reset_after = 0.0

        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            limit=self._config.limit,
            reset_after=max(0.0, reset_after),
            retry_after=max(0.0, reset_after) if not allowed else None,
            key=key,
            algorithm=_ALGORITHM,
        )
