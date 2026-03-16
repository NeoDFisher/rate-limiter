"""
rate_limiter/core/limiter.py
------------------------------
Public API — RateLimiter facade and function decorator.

RateLimiter is the single entry point for library users.
It wraps any algorithm with a consistent interface and provides
a decorator for easy integration with any function or endpoint.

Usage:
    from rate_limiter import RateLimiter, RateLimitConfig, Algorithm

    limiter = RateLimiter(
        config=RateLimitConfig(limit=10, window=60),
        algorithm=Algorithm.SLIDING_WINDOW,
    )

    # Check a key directly
    result = limiter.check("user:123")
    if result.denied:
        raise TooManyRequests(headers=result.to_headers())

    # Or use as a decorator
    @limiter.limit(key_func=lambda req: req.user_id)
    def my_api_handler(req):
        ...
"""

from __future__ import annotations

import functools
from enum import Enum
from typing import Any, Callable

from rate_limiter.algorithms.fixed_window import FixedWindowLimiter
from rate_limiter.algorithms.sliding_window import SlidingWindowLimiter
from rate_limiter.algorithms.token_bucket import TokenBucketLimiter
from rate_limiter.models import RateLimitConfig, RateLimitResult
from rate_limiter.storage.backends import InMemoryStorage, StorageBackend


class Algorithm(str, Enum):
    TOKEN_BUCKET   = "token_bucket"
    FIXED_WINDOW   = "fixed_window"
    SLIDING_WINDOW = "sliding_window"


class RateLimitExceeded(Exception):
    """
    Raised by the decorator when a rate limit is exceeded.

    Carries the full RateLimitResult so callers can access
    headers, retry_after, and other context.
    """

    def __init__(self, result: RateLimitResult) -> None:
        self.result = result
        super().__init__(
            f"Rate limit exceeded for key '{result.key}'. "
            f"Retry after {result.retry_after:.1f}s."
            if result.retry_after else
            f"Rate limit exceeded for key '{result.key}'."
        )


class RateLimiter:
    """
    Facade that wraps a rate limiting algorithm with a clean public API.

    Args:
        config:    Rate limit configuration (limit, window, burst).
        algorithm: Which algorithm to use (default: sliding window).
        storage:   Storage backend (default: in-memory).

    Example:
        limiter = RateLimiter(RateLimitConfig(limit=100, window=60))

        result = limiter.check("user:42")
        if result.allowed:
            process_request()
        else:
            return 429, result.to_headers()
    """

    def __init__(
        self,
        config:    RateLimitConfig,
        algorithm: Algorithm = Algorithm.SLIDING_WINDOW,
        storage:   StorageBackend | None = None,
    ) -> None:
        self._config    = config
        self._algorithm = algorithm
        self._storage   = storage or InMemoryStorage()
        self._impl      = self._build_impl()

    def _build_impl(self):
        """Instantiate the configured algorithm."""
        if self._algorithm == Algorithm.TOKEN_BUCKET:
            return TokenBucketLimiter(self._config, self._storage)
        if self._algorithm == Algorithm.FIXED_WINDOW:
            return FixedWindowLimiter(self._config, self._storage)
        return SlidingWindowLimiter(self._config, self._storage)

    def check(self, key: str) -> RateLimitResult:
        """
        Check whether a request for key is within the rate limit.

        Args:
            key: Any string identifying the entity to rate-limit.
                 Common choices: user ID, IP address, API key, session ID.

        Returns:
            RateLimitResult — check .allowed or .denied on the result.
        """
        return self._impl.check(key)

    def is_allowed(self, key: str) -> bool:
        """Convenience method — returns True if the request is allowed."""
        return self.check(key).allowed

    def limit(
        self,
        key:      str | None = None,
        key_func: Callable[..., str] | None = None,
    ) -> Callable:
        """
        Decorator that applies rate limiting to a function.

        Args:
            key:      Static key to use for all calls to the decorated function.
            key_func: Callable that extracts the key from the function's arguments.
                      Receives the same args/kwargs as the decorated function.

        Raises:
            RateLimitExceeded: If the rate limit is exceeded.
            ValueError:        If neither key nor key_func is provided.

        Example:
            # Static key — all callers share one limit
            @limiter.limit(key="global")
            def endpoint():
                ...

            # Dynamic key — per-user limit
            @limiter.limit(key_func=lambda user_id, **kw: user_id)
            def endpoint(user_id: str):
                ...
        """
        if key is None and key_func is None:
            raise ValueError("Provide either key or key_func to @limiter.limit()")

        def decorator(func: Callable) -> Callable:
            @functools.wraps(func)
            def wrapper(*args, **kwargs) -> Any:
                resolved_key = key or key_func(*args, **kwargs)
                result       = self.check(resolved_key)
                if result.denied:
                    raise RateLimitExceeded(result)
                return func(*args, **kwargs)
            return wrapper
        return decorator

    @property
    def config(self) -> RateLimitConfig:
        return self._config

    @property
    def algorithm(self) -> Algorithm:
        return self._algorithm
