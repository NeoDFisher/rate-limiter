"""
rate_limiter
-------------
A rate limiting library with three algorithms, per-key limiting,
and pluggable storage backends.
"""

from rate_limiter.core.limiter import Algorithm, RateLimitExceeded, RateLimiter
from rate_limiter.models import RateLimitConfig, RateLimitResult
from rate_limiter.storage.backends import InMemoryStorage, RedisStorage

__all__ = [
    "RateLimiter",
    "RateLimitConfig",
    "RateLimitResult",
    "RateLimitExceeded",
    "Algorithm",
    "InMemoryStorage",
    "RedisStorage",
]

__version__ = "1.0.0"
