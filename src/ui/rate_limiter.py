"""Rate limiter tahan spoofing (per-IP & global budget) serta validasi ketat BYOK."""

from __future__ import annotations

import ipaddress
import math
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RateLimitStatus:
    """Hasil pemeriksaan kuota permintaan pada jendela waktu berjalan."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int
    client_ip: str


class SlidingWindowRateLimiter:
    """Pembatas laju per IP berbasis sliding window berbatas memori (tahan banjir IP acak)."""

    def __init__(
        self,
        *,
        window_seconds: int = 3600,
        max_buckets: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds harus > 0.")
        if max_buckets <= 0:
            raise ValueError("max_buckets harus > 0.")
        self._window = float(window_seconds)
        self._max_buckets = max_buckets
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def check_and_consume(self, client_ip: str, *, limit: int) -> RateLimitStatus:
        """Periksa kuota IP dan konsumsi 1 token bila masih tersedia."""
        if limit <= 0:
            raise ValueError("limit harus > 0.")
        ip_key = (client_ip or "unknown").strip() or "unknown"
        now = self._clock()
        cutoff = now - self._window

        with self._lock:
            # Bersihkan IP yang seluruh hit-nya kedaluwarsa agar memori tetap terkendali
            stale_ips = [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]
            for k in stale_ips:
                self._hits.pop(k, None)

            bucket = self._hits.get(ip_key)
            if bucket is None:
                while len(self._hits) >= self._max_buckets:
                    self._hits.popitem(last=False)
                bucket = deque()
                self._hits[ip_key] = bucket
            else:
                self._hits.move_to_end(ip_key)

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


class GlobalBudgetRateLimiter:
    """Pembatas kuota global lintas-IP (per jam & per hari) untuk kunci LLM demo server."""

    def __init__(
        self,
        *,
        hourly_limit: int = 120,
        daily_limit: int = 400,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if hourly_limit <= 0 or daily_limit <= 0:
            raise ValueError("hourly_limit dan daily_limit harus > 0.")
        self._hourly_limit = hourly_limit
        self._daily_limit = daily_limit
        self._clock = clock
        self._lock = threading.Lock()
        self._hourly_hits: deque[float] = deque()
        self._daily_hits: deque[float] = deque()

    def check_and_consume(self) -> RateLimitStatus:
        """Periksa kuota global per jam & per hari secara atomik lalu konsumsi 1 slot."""
        now = self._clock()
        hour_cutoff = now - 3600.0
        day_cutoff = now - 86400.0

        with self._lock:
            while self._hourly_hits and self._hourly_hits[0] <= hour_cutoff:
                self._hourly_hits.popleft()
            while self._daily_hits and self._daily_hits[0] <= day_cutoff:
                self._daily_hits.popleft()

            if len(self._daily_hits) >= self._daily_limit:
                retry_after = max(1, math.ceil((self._daily_hits[0] + 86400.0) - now))
                return RateLimitStatus(
                    allowed=False,
                    limit=self._daily_limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                    client_ip="global_daily",
                )

            if len(self._hourly_hits) >= self._hourly_limit:
                retry_after = max(1, math.ceil((self._hourly_hits[0] + 3600.0) - now))
                return RateLimitStatus(
                    allowed=False,
                    limit=self._hourly_limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                    client_ip="global_hourly",
                )

            self._hourly_hits.append(now)
            self._daily_hits.append(now)
            remaining = min(
                max(0, self._hourly_limit - len(self._hourly_hits)),
                max(0, self._daily_limit - len(self._daily_hits)),
            )
            return RateLimitStatus(
                allowed=True,
                limit=self._hourly_limit,
                remaining=remaining,
                retry_after_seconds=0,
                client_ip="global",
            )

    def reset(self) -> None:
        """Kosongkan riwayat kuota global (berguna untuk pengujian)."""
        with self._lock:
            self._hourly_hits.clear()
            self._daily_hits.clear()


def _normalize_ip(raw: str | None) -> str | None:
    """Validasi dan normalisasi alamat IPv4/IPv6; kembalikan None bila bukan IP sah."""
    if not isinstance(raw, str):
        return None
    candidate = raw.strip()
    if not candidate:
        return None
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1 : candidate.index("]")]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def extract_client_ip(
    request_obj: Any,
    *,
    trust_proxy: bool = False,
    trust_proxy_hops: int = 1,
) -> str:
    """Ekstrak IP klien tahan spoofing dari FastAPI Request maupun Gradio Request.

    Saat `trust_proxy=True` (mis. di balik Google Cloud Run GFE), header `X-Forwarded-For`
    dibaca dari KANAN ke KIRI sebanyak `trust_proxy_hops` agar header palsu yang disisipkan
    penyerang di sisi kiri tidak pernah bisa mem-bypass rate limiter.
    """
    if request_obj is None:
        return "unknown"

    headers = getattr(request_obj, "headers", None)
    if headers is None and hasattr(request_obj, "request"):
        headers = getattr(request_obj.request, "headers", None)

    if trust_proxy and headers is not None:
        xff = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
        if isinstance(xff, str) and xff.strip():
            valid_ips = [
                normalized
                for part in xff.split(",")
                if (normalized := _normalize_ip(part)) is not None
            ]
            if valid_ips:
                hops = max(1, int(trust_proxy_hops))
                target_idx = max(0, len(valid_ips) - hops)
                return valid_ips[target_idx]

        xri = headers.get("x-real-ip") or headers.get("X-Real-IP")
        normalized_xri = _normalize_ip(xri)
        if normalized_xri:
            return normalized_xri

    client = getattr(request_obj, "client", None)
    if client is None and hasattr(request_obj, "request"):
        client = getattr(request_obj.request, "client", None)

    host = getattr(client, "host", None)
    if isinstance(host, str) and host.strip():
        return _normalize_ip(host) or host.strip()
    return "unknown"


_CTRL_RE = re.compile(r"[\x00-\x1f\x7f\s]")
_GOOGLE_BYOK_RE = re.compile(r"^AIza[0-9A-Za-z_-]{16,128}$")
_GROQ_BYOK_RE = re.compile(r"^gsk_[0-9A-Za-z_-]{16,128}$")


def build_api_key_overrides(
    google_api_key: str | None = None,
    groq_api_key: str | None = None,
) -> dict[str, str] | None:
    """Validasi format prefix & bersihkan kunci BYOK di memori sesi tanpa menulis ke disk/log."""
    overrides: dict[str, str] = {}
    if isinstance(google_api_key, str):
        cleaned_google = _CTRL_RE.sub("", google_api_key)
        if _GOOGLE_BYOK_RE.match(cleaned_google):
            overrides["google_genai"] = cleaned_google
    if isinstance(groq_api_key, str):
        cleaned_groq = _CTRL_RE.sub("", groq_api_key)
        if _GROQ_BYOK_RE.match(cleaned_groq):
            overrides["groq"] = cleaned_groq
    return overrides or None
