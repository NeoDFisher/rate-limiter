"""
rate_limiter/models.py
-----------------------
Domain models for rate limit decisions and configuration.

RateLimitResult is returned by every algorithm's check() method.
It carries not just the allow/deny decision but enough context for
the caller to implement retry logic, set response headers, or log.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class RateLimitResult:
    """
    The result of a single rate limit check.

    Attributes:
        allowed:        True if the request is within the rate limit.
        remaining:      Number of requests remaining in the current window.
        limit:          The configured maximum requests per window.
        reset_after:    Seconds until the limit resets (approximate).
        retry_after:    Seconds to wait before retrying (None if allowed).
        key:            The key that was checked (e.g. user ID, IP address).
        algorithm:      Name of the algorithm that produced this result.
    """
    allowed:     bool
    remaining:   int
    limit:       int
    reset_after: float
    retry_after: Optional[float]
    key:         str
    algorithm:   str

    @property
    def denied(self) -> bool:
        return not self.allowed

    def to_headers(self) -> dict[str, str]:
        """
        Return standard rate limit HTTP headers.

        These follow the IETF draft standard for RateLimit headers,
        making the result drop-in compatible with any HTTP framework.
        """
        headers = {
            "X-RateLimit-Limit":     str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset":     str(int(self.reset_after)),
        }
        if self.retry_after is not None:
            headers["Retry-After"] = str(int(self.retry_after) + 1)
        return headers


@dataclass(frozen=True)
class RateLimitConfig:
    """
    Configuration for a rate limiter instance.

    Attributes:
        limit:       Maximum number of requests allowed per window.
        window:      Time window in seconds.
        burst:       Extra requests allowed above the limit (token bucket only).
        key_prefix:  Prefix for storage keys — use different prefixes to
                     isolate limiters sharing the same storage backend.
    """
    limit:      int
    window:     float
    burst:      int   = 0
    key_prefix: str   = "rl"

    def __post_init__(self) -> None:
        if self.limit <= 0:
            raise ValueError(f"limit must be positive, got {self.limit}")
        if self.window <= 0:
            raise ValueError(f"window must be positive, got {self.window}")
        if self.burst < 0:
            raise ValueError(f"burst must be non-negative, got {self.burst}")
