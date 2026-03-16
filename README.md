Python Rate Limiter

A Python rate limiting library with three algorithms, per-key limiting, a function decorator, and pluggable storage backends. Zero external dependencies for the default in-memory backend.
Usage would be to limit login attempts per IP.


Installing::
```bash
# Core library (no dependencies)
pip install -e .

# With Redis support
pip install -e ".[redis]"
```

---

Using::
```python
from rate_limiter import RateLimiter, RateLimitConfig, Algorithm

# Create a limiter — 10 requests per 60 seconds, sliding window
limiter = RateLimiter(
    config=RateLimitConfig(limit=10, window=60),
    algorithm=Algorithm.SLIDING_WINDOW,
)

# Check a key
result = limiter.check("user:123")
if result.denied:
    print(f"Rate limited. Retry after {result.retry_after:.1f}s")
    print(result.to_headers())  # → X-RateLimit-* headers
else:
    process_request()

# Convenience method
if limiter.is_allowed("user:123"):
    process_request()
```

---

Decorator::
```python
# Static key — all callers share one limit
@limiter.limit(key="global")
def my_endpoint():
    return "ok"

# Dynamic per-user key
@limiter.limit(key_func=lambda user_id, **kw: user_id)
def per_user_endpoint(user_id: str):
    return f"Hello {user_id}"

# Handle rate limit exceeded
from rate_limiter import RateLimitExceeded

try:
    my_endpoint()
except RateLimitExceeded as e:
    headers = e.result.to_headers()
    return 429, headers
```

---

Options:

| Algorithm | Best for | Burst support | Boundary spike |
|---|---|---|---|
| `SLIDING_WINDOW` | Precise, fair limiting | No | None |
| `TOKEN_BUCKET` | Allowing short bursts | Yes (burst=N) | None |
| `FIXED_WINDOW` | Simple, low memory | No | Yes (2×) |

```python
# Token bucket with burst
limiter = RateLimiter(
    config=RateLimitConfig(limit=10, window=60, burst=5),
    algorithm=Algorithm.TOKEN_BUCKET,
)
# → 10 req/min average, up to 15 in a burst

# Fixed window
limiter = RateLimiter(
    config=RateLimitConfig(limit=100, window=60),
    algorithm=Algorithm.FIXED_WINDOW,
)
```

---

Backend Storage::

```python
from rate_limiter import InMemoryStorage, RedisStorage

# Default: in-memory (single process)
limiter = RateLimiter(config, storage=InMemoryStorage())

# Redis (distributed / multi-process)
import redis
client  = redis.Redis(host="localhost", port=6379)
storage = RedisStorage(client, prefix="myapp")
limiter = RateLimiter(config, storage=storage)
```

---

HTTP Headers::

`result.to_headers()` returns standard rate limit headers:

```
X-RateLimit-Limit: 10
X-RateLimit-Remaining: 7
X-RateLimit-Reset: 45
Retry-After: 12   ← only present when denied
```

---

Testing::

```bash
pytest
```
