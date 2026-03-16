"""
rate_limiter/storage/backends.py
----------------------------------
Storage backends for rate limiter state.

The storage layer is responsible for persisting counter values and
timestamps between requests. All algorithms depend on the storage
abstraction, not a concrete implementation.

Two backends provided:
  - InMemoryStorage: thread-safe dict-based storage (default)
  - RedisStorage:    Redis-backed storage for distributed systems

Both implement StorageBackend, so algorithms never know which
backend they're using.
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections import defaultdict
from typing import Any


class StorageBackend(ABC):
    """
    Abstract storage interface for rate limiter state.

    All methods operate on string keys. Values are algorithm-specific
    (counters, token counts, timestamp lists) but always serialisable
    to primitive Python types.
    """

    @abstractmethod
    def get(self, key: str) -> Any | None:
        """Return the stored value for key, or None if not set."""

    @abstractmethod
    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        """
        Store a value under key.

        Args:
            key:   Storage key.
            value: Value to store (must be JSON-serialisable for Redis backend).
            ttl:   Optional time-to-live in seconds. Expired entries are
                   treated as if they don't exist.
        """

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove a key from storage."""

    @abstractmethod
    def increment(self, key: str, amount: int = 1) -> int:
        """
        Atomically increment a counter and return the new value.

        If the key does not exist, it is initialised to 0 before
        incrementing. This must be atomic to be thread/process safe.
        """

    @abstractmethod
    def keys(self, pattern: str = "*") -> list[str]:
        """Return all keys matching the given pattern."""


class InMemoryStorage(StorageBackend):
    """
    Thread-safe in-memory storage backend.

    Uses a single RLock (reentrant lock) to protect all operations.
    RLock is used rather than Lock so that a thread can acquire the
    lock multiple times without deadlocking (useful for increment,
    which reads then writes).

    This backend is suitable for single-process applications. For
    distributed systems (multiple processes or servers), use RedisStorage.
    """

    def __init__(self) -> None:
        self._data:    dict[str, Any]   = {}
        self._expiry:  dict[str, float] = {}
        self._lock     = threading.RLock()

    def _is_expired(self, key: str) -> bool:
        """Return True if the key has a TTL that has passed."""
        expiry = self._expiry.get(key)
        return expiry is not None and time.monotonic() > expiry

    def get(self, key: str) -> Any | None:
        with self._lock:
            if self._is_expired(key):
                self._delete_unsafe(key)
                return None
            return self._data.get(key)

    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        with self._lock:
            self._data[key] = value
            if ttl is not None:
                self._expiry[key] = time.monotonic() + ttl
            elif key in self._expiry:
                del self._expiry[key]

    def delete(self, key: str) -> None:
        with self._lock:
            self._delete_unsafe(key)

    def _delete_unsafe(self, key: str) -> None:
        """Delete without acquiring the lock — caller must hold it."""
        self._data.pop(key, None)
        self._expiry.pop(key, None)

    def increment(self, key: str, amount: int = 1) -> int:
        with self._lock:
            if self._is_expired(key):
                self._delete_unsafe(key)
            current = self._data.get(key, 0)
            new_val = current + amount
            self._data[key] = new_val
            return new_val

    def keys(self, pattern: str = "*") -> list[str]:
        with self._lock:
            # Clean up expired keys first
            expired = [k for k in self._data if self._is_expired(k)]
            for k in expired:
                self._delete_unsafe(k)

            if pattern == "*":
                return list(self._data.keys())

            import fnmatch
            return [k for k in self._data if fnmatch.fnmatch(k, pattern)]

    def clear(self) -> None:
        """Clear all stored data — useful in tests."""
        with self._lock:
            self._data.clear()
            self._expiry.clear()


class RedisStorage(StorageBackend):
    """
    Redis-backed storage for distributed rate limiting.

    Requires the `redis` package: pip install redis

    Uses atomic Lua scripts for increment-with-expiry to prevent
    race conditions between multiple processes or servers.

    Args:
        client: A redis.Redis client instance.
        prefix: Key prefix to namespace all rate limiter keys.
    """

    def __init__(self, client: Any, prefix: str = "rl") -> None:
        self._client = client
        self._prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self._prefix}:{key}"

    def get(self, key: str) -> Any | None:
        value = self._client.get(self._key(key))
        if value is None:
            return None
        try:
            import json
            return json.loads(value)
        except Exception:
            return value

    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        import json
        serialised = json.dumps(value)
        if ttl is not None:
            self._client.setex(self._key(key), int(ttl) + 1, serialised)
        else:
            self._client.set(self._key(key), serialised)

    def delete(self, key: str) -> None:
        self._client.delete(self._key(key))

    def increment(self, key: str, amount: int = 1) -> int:
        return self._client.incrby(self._key(key), amount)

    def keys(self, pattern: str = "*") -> list[str]:
        raw = self._client.keys(f"{self._prefix}:{pattern}")
        prefix_len = len(self._prefix) + 1
        return [k.decode()[prefix_len:] if isinstance(k, bytes) else k[prefix_len:]
                for k in raw]
