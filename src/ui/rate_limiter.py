"""Sliding-window IP rate limiter (thread-safe) & utilitas sanitasi BYOK tanpa kebocoran."""

from __future__ import annotations

import math
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RateLimitStatus:
    """Hasil pemeriksaan kuota permintaan per IP pada jendela waktu berjalan."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int
    client_ip: str


class SlidingWindowRateLimiter:
    """Pembatas laju permintaan per IP berbasis sliding window di memori (O(active_IPs))."""

    def __init__(
        self,
        *,
        window_seconds: int = 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds harus > 0.")
        self._window = float(window_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check_and_consume(self, client_ip: str, *, limit: int) -> RateLimitStatus:
        """Periksa kuota IP dan konsumsi 1 token bila masih tersedia."""
        if limit <= 0:
            raise ValueError("limit harus > 0.")
        ip_key = (client_ip or "unknown").strip() or "unknown"
        now = self._clock()
        cutoff = now - self._window

        with self._lock:
            # Bersihkan berkala IP yang seluruh hit-nya sudah kedaluwarsa agar RAM tetap ramping
            stale_ips = [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]
            for k in stale_ips:
                self._hits.pop(k, None)

            bucket = self._hits.get(ip_key)
            if bucket is None:
                bucket = deque()
                self._hits[ip_key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                oldest = bucket[0]
                retry_after = max(1, math.ceil((oldest + self._window) - now))
                return RateLimitStatus(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                    client_ip=ip_key,
                )

            bucket.append(now)
            remaining = max(0, limit - len(bucket))
            return RateLimitStatus(
                allowed=True,
                limit=limit,
                remaining=remaining,
                retry_after_seconds=0,
                client_ip=ip_key,
            )

    def reset(self) -> None:
        """Kosongkan seluruh riwayat hit (berguna untuk pengujian)."""
        with self._lock:
            self._hits.clear()


def extract_client_ip(request_obj: Any, *, trust_proxy: bool = False) -> str:
    """Ekstrak alamat IP klien secara aman dari FastAPI Request maupun Gradio Request."""
    if request_obj is None:
        return "unknown"

    headers = getattr(request_obj, "headers", None)
    if headers is None and hasattr(request_obj, "request"):
        headers = getattr(request_obj.request, "headers", None)

    if trust_proxy and headers is not None:
        xff = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
        if isinstance(xff, str) and xff.strip():
            first_ip = xff.split(",")[0].strip()
            if first_ip:
                return first_ip
        xri = headers.get("x-real-ip") or headers.get("X-Real-IP")
        if isinstance(xri, str) and xri.strip():
            return xri.strip()

    client = getattr(request_obj, "client", None)
    if client is None and hasattr(request_obj, "request"):
        client = getattr(request_obj.request, "client", None)

    host = getattr(client, "host", None)
    if isinstance(host, str) and host.strip():
        return host.strip()
    return "unknown"


_CTRL_RE = re.compile(r"[\x00-\x1f\x7f\s]")


def build_api_key_overrides(
    google_api_key: str | None = None,
    groq_api_key: str | None = None,
) -> dict[str, str] | None:
    """Bersihkan input BYOK di memori sesi tanpa pernah menulis ke log atau disk."""
    overrides: dict[str, str] = {}
    if isinstance(google_api_key, str):
        cleaned_google = _CTRL_RE.sub("", google_api_key)
        if len(cleaned_google) >= 12:
            overrides["google_genai"] = cleaned_google
    if isinstance(groq_api_key, str):
        cleaned_groq = _CTRL_RE.sub("", groq_api_key)
        if len(cleaned_groq) >= 12:
            overrides["groq"] = cleaned_groq
    return overrides or None
