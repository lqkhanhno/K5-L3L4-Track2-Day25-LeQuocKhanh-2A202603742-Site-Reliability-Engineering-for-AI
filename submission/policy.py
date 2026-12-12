"""Reliability hooks for the streaming LLM gateway."""
from __future__ import annotations

import random
import threading
import time


CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 2,
    "request_timeout_s": 0.75,
    "max_inflight": 11,
    "tenant_rate_per_s": 9.5,
    "tenant_burst": 12,
    "breaker_failure_threshold": 4,
    "breaker_reset_s": 1.0,
}


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Add full jitter after any minimum wait supplied by the provider."""
    ceiling = min(0.16, 0.04 * 2 ** (attempt - 1))
    return max(0.0, retry_after_s or 0.0) + rng.uniform(0.0, ceiling)


def is_retryable(status: int) -> bool:
    """Retry transient upstream failures within the per-model attempt limit."""
    return status in (502, 503, 504)


class CircuitBreaker:
    """Open on consecutive failures and allow one probe request per recovery."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self._failures = 0
        self._opened_at = 0.0
        self._generation = 0
        self._admission = threading.local()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self.state == "half-open":
                return False
            if self.state == "open":
                if time.monotonic() - self._opened_at < self.reset_s:
                    return False
                self.state = "half-open"
            self._admission.generation = self._generation
            return True

    def record(self, success: bool) -> None:
        with self._lock:
            # Calls admitted before the circuit opened can still complete.
            if getattr(self._admission, "generation", None) != self._generation:
                return

            if success:
                self._failures = 0
                if self.state == "half-open":
                    self.state = "closed"
                    self._generation += 1
                return

            self._failures += 1
            if self.state == "half-open" or self._failures >= self.failure_threshold:
                self.state = "open"
                self._opened_at = time.monotonic()
                self._generation += 1


class TokenBucket:
    """Refill a tenant's request allowance using monotonic time."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self._tokens = float(burst)
        self._updated_at = time.monotonic()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            current = time.monotonic()
            elapsed = current - self._updated_at
            self._tokens = min(self.burst, self._tokens + elapsed * self.rate_per_s)
            self._updated_at = current
            if self._tokens < 1.0:
                return False
            self._tokens -= 1.0
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Bound the number of requests that can queue behind the decode slots."""
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
