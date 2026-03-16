"""
tests/test_rate_limiter.py
---------------------------
Tests for all three algorithms, storage backend, and public API.

All tests use InMemoryStorage with controllable time via mocking.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from rate_limiter import (
    Algorithm,
    InMemoryStorage,
    RateLimitConfig,
    RateLimitExceeded,
    RateLimiter,
)
from rate_limiter.algorithms.fixed_window import FixedWindowLimiter
from rate_limiter.algorithms.sliding_window import SlidingWindowLimiter
from rate_limiter.algorithms.token_bucket import TokenBucketLimiter
from rate_limiter.models import RateLimitResult


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def storage():
    s = InMemoryStorage()
    yield s
    s.clear()


def make_config(limit=5, window=60.0, burst=0):
    return RateLimitConfig(limit=limit, window=window, burst=burst)


# ---------------------------------------------------------------------------
# RateLimitConfig tests
# ---------------------------------------------------------------------------

class TestRateLimitConfig:
    def test_valid_config(self):
        config = RateLimitConfig(limit=10, window=60)
        assert config.limit  == 10
        assert config.window == 60

    def test_rejects_zero_limit(self):
        with pytest.raises(ValueError, match="limit"):
            RateLimitConfig(limit=0, window=60)

    def test_rejects_negative_window(self):
        with pytest.raises(ValueError, match="window"):
            RateLimitConfig(limit=10, window=-1)

    def test_rejects_negative_burst(self):
        with pytest.raises(ValueError, match="burst"):
            RateLimitConfig(limit=10, window=60, burst=-1)


# ---------------------------------------------------------------------------
# RateLimitResult tests
# ---------------------------------------------------------------------------

class TestRateLimitResult:
    def make_result(self, allowed=True, remaining=5, retry_after=None):
        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            limit=10,
            reset_after=30.0,
            retry_after=retry_after,
            key="test",
            algorithm="test_algo",
        )

    def test_denied_is_inverse_of_allowed(self):
        assert self.make_result(allowed=True).denied  is False
        assert self.make_result(allowed=False).denied is True

    def test_to_headers_contains_standard_keys(self):
        result  = self.make_result()
        headers = result.to_headers()
        assert "X-RateLimit-Limit"     in headers
        assert "X-RateLimit-Remaining" in headers
        assert "X-RateLimit-Reset"     in headers

    def test_to_headers_includes_retry_after_when_denied(self):
        result  = self.make_result(allowed=False, retry_after=30.0)
        headers = result.to_headers()
        assert "Retry-After" in headers

    def test_to_headers_no_retry_after_when_allowed(self):
        result  = self.make_result(allowed=True)
        headers = result.to_headers()
        assert "Retry-After" not in headers


# ---------------------------------------------------------------------------
# InMemoryStorage tests
# ---------------------------------------------------------------------------

class TestInMemoryStorage:
    def test_set_and_get(self, storage):
        storage.set("key", "value")
        assert storage.get("key") == "value"

    def test_get_missing_returns_none(self, storage):
        assert storage.get("nonexistent") is None

    def test_delete(self, storage):
        storage.set("key", "value")
        storage.delete("key")
        assert storage.get("key") is None

    def test_increment_from_zero(self, storage):
        assert storage.increment("counter") == 1
        assert storage.increment("counter") == 2
        assert storage.increment("counter") == 3

    def test_ttl_expiry(self, storage):
        storage.set("key", "value", ttl=0.05)
        assert storage.get("key") == "value"
        time.sleep(0.1)
        assert storage.get("key") is None

    def test_thread_safety(self, storage):
        """Concurrent increments should produce correct final count."""
        results = []
        def increment_many():
            for _ in range(100):
                results.append(storage.increment("counter"))

        threads = [threading.Thread(target=increment_many) for _ in range(5)]
        for t in threads: t.start()
        for t in threads: t.join()

        assert storage.get("counter") == 500


# ---------------------------------------------------------------------------
# Token Bucket tests
# ---------------------------------------------------------------------------

class TestTokenBucket:
    def test_allows_requests_within_limit(self, storage):
        config  = make_config(limit=5, window=60)
        limiter = TokenBucketLimiter(config, storage)
        for _ in range(5):
            assert limiter.check("user1").allowed is True

    def test_denies_when_bucket_empty(self, storage):
        config  = make_config(limit=3, window=60)
        limiter = TokenBucketLimiter(config, storage)
        for _ in range(3):
            limiter.check("user1")
        result = limiter.check("user1")
        assert result.denied is True

    def test_burst_allows_extra_requests(self, storage):
        config  = make_config(limit=3, window=60, burst=2)
        limiter = TokenBucketLimiter(config, storage)
        # Should allow up to limit + burst = 5 requests
        allowed = sum(1 for _ in range(5) if limiter.check("user1").allowed)
        assert allowed == 5

    def test_different_keys_are_independent(self, storage):
        config  = make_config(limit=2, window=60)
        limiter = TokenBucketLimiter(config, storage)
        for _ in range(2):
            limiter.check("user1")
        # user1 is exhausted, user2 should still be allowed
        assert limiter.check("user2").allowed is True

    def test_result_contains_algorithm_name(self, storage):
        config  = make_config()
        limiter = TokenBucketLimiter(config, storage)
        result  = limiter.check("user1")
        assert result.algorithm == "token_bucket"

    def test_denied_result_has_retry_after(self, storage):
        config  = make_config(limit=1, window=60)
        limiter = TokenBucketLimiter(config, storage)
        limiter.check("user1")  # consume token
        result = limiter.check("user1")
        assert result.denied
        assert result.retry_after is not None
        assert result.retry_after > 0


# ---------------------------------------------------------------------------
# Fixed Window tests
# ---------------------------------------------------------------------------

class TestFixedWindow:
    def test_allows_requests_within_limit(self, storage):
        config  = make_config(limit=5, window=60)
        limiter = FixedWindowLimiter(config, storage)
        for _ in range(5):
            assert limiter.check("user1").allowed is True

    def test_denies_over_limit(self, storage):
        config  = make_config(limit=3, window=60)
        limiter = FixedWindowLimiter(config, storage)
        for _ in range(3):
            limiter.check("user1")
        assert limiter.check("user1").denied is True

    def test_remaining_decrements(self, storage):
        config  = make_config(limit=5, window=60)
        limiter = FixedWindowLimiter(config, storage)
        r1 = limiter.check("user1")
        r2 = limiter.check("user1")
        assert r2.remaining < r1.remaining

    def test_different_keys_isolated(self, storage):
        config  = make_config(limit=1, window=60)
        limiter = FixedWindowLimiter(config, storage)
        limiter.check("user1")
        assert limiter.check("user2").allowed is True

    def test_result_contains_algorithm_name(self, storage):
        config  = make_config()
        limiter = FixedWindowLimiter(config, storage)
        assert limiter.check("u").algorithm == "fixed_window"

    def test_reset_after_is_positive(self, storage):
        config  = make_config(limit=5, window=60)
        limiter = FixedWindowLimiter(config, storage)
        result  = limiter.check("user1")
        assert result.reset_after > 0


# ---------------------------------------------------------------------------
# Sliding Window tests
# ---------------------------------------------------------------------------

class TestSlidingWindow:
    def test_allows_requests_within_limit(self, storage):
        config  = make_config(limit=5, window=60)
        limiter = SlidingWindowLimiter(config, storage)
        for _ in range(5):
            assert limiter.check("user1").allowed is True

    def test_denies_over_limit(self, storage):
        config  = make_config(limit=3, window=60)
        limiter = SlidingWindowLimiter(config, storage)
        for _ in range(3):
            limiter.check("user1")
        assert limiter.check("user1").denied is True

    def test_old_requests_expire(self, storage):
        config  = make_config(limit=2, window=0.1)
        limiter = SlidingWindowLimiter(config, storage)
        limiter.check("user1")
        limiter.check("user1")
        time.sleep(0.15)  # wait for window to pass
        assert limiter.check("user1").allowed is True

    def test_different_keys_isolated(self, storage):
        config  = make_config(limit=1, window=60)
        limiter = SlidingWindowLimiter(config, storage)
        limiter.check("user1")
        assert limiter.check("user2").allowed is True

    def test_result_contains_algorithm_name(self, storage):
        config  = make_config()
        limiter = SlidingWindowLimiter(config, storage)
        assert limiter.check("u").algorithm == "sliding_window"

    def test_remaining_is_zero_when_denied(self, storage):
        config  = make_config(limit=2, window=60)
        limiter = SlidingWindowLimiter(config, storage)
        limiter.check("u")
        limiter.check("u")
        result = limiter.check("u")
        assert result.remaining == 0


# ---------------------------------------------------------------------------
# RateLimiter facade tests
# ---------------------------------------------------------------------------

class TestRateLimiter:
    def test_default_algorithm_is_sliding_window(self):
        limiter = RateLimiter(make_config())
        assert limiter.algorithm == Algorithm.SLIDING_WINDOW

    def test_is_allowed_convenience_method(self):
        limiter = RateLimiter(make_config(limit=5))
        assert limiter.is_allowed("key") is True

    def test_check_returns_result(self):
        limiter = RateLimiter(make_config())
        result  = limiter.check("key")
        assert isinstance(result, RateLimitResult)

    def test_all_algorithms_work(self):
        for algo in Algorithm:
            limiter = RateLimiter(make_config(limit=3), algorithm=algo)
            for _ in range(3):
                assert limiter.check("key").allowed is True

    def test_decorator_allows_within_limit(self):
        limiter = RateLimiter(make_config(limit=5))

        @limiter.limit(key="global")
        def handler():
            return "ok"

        assert handler() == "ok"

    def test_decorator_raises_when_exceeded(self):
        limiter = RateLimiter(make_config(limit=2))

        @limiter.limit(key="global")
        def handler():
            return "ok"

        handler()
        handler()
        with pytest.raises(RateLimitExceeded) as exc_info:
            handler()
        assert exc_info.value.result.denied is True

    def test_decorator_with_key_func(self):
        limiter = RateLimiter(make_config(limit=1))

        @limiter.limit(key_func=lambda user_id: user_id)
        def handler(user_id: str):
            return user_id

        assert handler("alice") == "alice"
        assert handler("bob")   == "bob"  # different key — not limited

        with pytest.raises(RateLimitExceeded):
            handler("alice")  # alice is now limited

    def test_decorator_requires_key_or_key_func(self):
        limiter = RateLimiter(make_config())
        with pytest.raises(ValueError):
            @limiter.limit()
            def handler(): pass

    def test_rate_limit_exceeded_carries_result(self):
        limiter = RateLimiter(make_config(limit=1))

        @limiter.limit(key="k")
        def handler(): pass

        handler()
        with pytest.raises(RateLimitExceeded) as exc_info:
            handler()
        assert hasattr(exc_info.value, "result")
        assert exc_info.value.result.key == "k"

    def test_custom_storage_backend(self):
        storage = InMemoryStorage()
        limiter = RateLimiter(make_config(limit=3), storage=storage)
        for _ in range(3):
            limiter.check("key")
        assert limiter.check("key").denied is True
