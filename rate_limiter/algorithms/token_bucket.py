"""
rate_limiter/algorithms/token_bucket.py
-----------------------------------------
Token bucket rate limiting algorithm.

How it works:
  - Each key has a "bucket" that holds tokens.
  - Tokens are added to the bucket at a constant rate (refill_rate).
  - Each request consumes one token.
  - If the bucket is empty, the request is denied.
  - The bucket has a maximum capacity (limit + burst).

Characteristics:
  - Allows short bursts above the average rate.
  - Smooth rate limiting — doesn't reset abruptly at window boundaries.
  - Good for: APIs that want to be lenient about occasional traffic spikes.

Example: limit=10, window=60s, burst=5
  → 10 requests/minute average, up to 15 in a burst.
"""

from __future__ import annotations

import time

from rate_limiter.models import RateLimitConfig, RateLimitResult
from rate_limiter.storage.backends import StorageBackend

_ALGORITHM = "token_bucket"


class TokenBucketLimiter:
    """
    Token bucket rate limiter.

    Thread-safe when used with InMemoryStorage (the storage layer
    holds the lock). For distributed use, pair with RedisStorage.

    Args:
        config:  Rate limit configuration.
        storage: Storage backend for bucket state.
    """

    def __init__(self, config: RateLimitConfig, storage: StorageBackend) -> None:
        self._config  = config
        self._storage = storage
        self._capacity = config.limit + config.burst
        self._refill_rate = config.limit / config.window  # tokens per second

    def check(self, key: str) -> RateLimitResult:
        """
        Check whether a request for key is allowed.

        Refills the bucket based on elapsed time since last check,
        then attempts to consume one token.

        Args:
            key: Identifier for the entity being rate-limited
                 (e.g. user ID, IP address).

        Returns:
            RateLimitResult with the allow/deny decision and context.
        """
        storage_key = f"{self._config.key_prefix}:tb:{key}"
        now         = time.monotonic()

        # Load or initialise bucket state
        state = self._storage.get(storage_key)
        if state is None:
            state = {"tokens": float(self._capacity), "last_refill": now}

        # Refill tokens based on elapsed time
        elapsed       = now - state["last_refill"]
        new_tokens    = elapsed * self._refill_rate
        tokens        = min(self._capacity, state["tokens"] + new_tokens)
        last_refill   = now

        # Attempt to consume one token
        if tokens >= 1:
            tokens  -= 1
            allowed  = True
        else:
            allowed  = False

        # Persist updated state
        self._storage.set(
            storage_key,
            {"tokens": tokens, "last_refill": last_refill},
            ttl=self._config.window * 2,
        )

        remaining   = int(tokens)
        reset_after = (1 - tokens) / self._refill_rate if not allowed else 0.0
        retry_after = reset_after if not allowed else None

        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            limit=self._config.limit,
            reset_after=reset_after,
            retry_after=retry_after,
            key=key,
            algorithm=_ALGORITHM,
        )
