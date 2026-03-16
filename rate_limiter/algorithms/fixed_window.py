"""
rate_limiter/algorithms/fixed_window.py
-----------------------------------------
Fixed window rate limiting algorithm.

How it works:
  - Time is divided into fixed windows (e.g. each minute).
  - Each key gets a counter per window.
  - Counter increments on each request.
  - Request denied if counter exceeds the limit.
  - Counter resets at the start of each new window.

Characteristics:
  - Simple and memory-efficient.
  - Known weakness: allows 2× the rate at window boundaries.
    (e.g. 100 requests at the end of window 1 + 100 at the start of window 2
    = 200 requests in a short period)
  - Good for: simple use cases where boundary spikes are acceptable.

Example: limit=100, window=60s
  → At most 100 requests per 60-second window, resetting on the minute.
"""

from __future__ import annotations

import time

from rate_limiter.models import RateLimitConfig, RateLimitResult
from rate_limiter.storage.backends import StorageBackend

_ALGORITHM = "fixed_window"


class FixedWindowLimiter:
    """
    Fixed window rate limiter.

    Args:
        config:  Rate limit configuration.
        storage: Storage backend for window counters.
    """

    def __init__(self, config: RateLimitConfig, storage: StorageBackend) -> None:
        self._config  = config
        self._storage = storage

    def _window_key(self, key: str) -> tuple[str, int]:
        """
        Return (storage_key, window_start_timestamp) for the current window.

        The window start is the floor of (now / window) * window,
        giving consistent boundaries regardless of when requests arrive.
        """
        now          = time.time()
        window_start = int(now // self._config.window) * int(self._config.window)
        storage_key  = (
            f"{self._config.key_prefix}:fw:{key}:{window_start}"
        )
        return storage_key, window_start

    def check(self, key: str) -> RateLimitResult:
        """
        Check whether a request for key is allowed in the current window.

        Args:
            key: Identifier for the entity being rate-limited.

        Returns:
            RateLimitResult with the allow/deny decision and context.
        """
        storage_key, window_start = self._window_key(key)
        now         = time.time()
        window_end  = window_start + self._config.window
        reset_after = window_end - now

        # Increment counter (initialises to 0 if missing)
        count = self._storage.increment(storage_key)

        # Set TTL on first increment to auto-expire old windows
        if count == 1:
            self._storage.set(
                storage_key,
                count,
                ttl=self._config.window + 1,
            )

        allowed   = count <= self._config.limit
        remaining = max(0, self._config.limit - count)

        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            limit=self._config.limit,
            reset_after=reset_after,
            retry_after=reset_after if not allowed else None,
            key=key,
            algorithm=_ALGORITHM,
        )
