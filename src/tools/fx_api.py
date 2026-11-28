"""API Wrapper tangguh untuk konversi valas ke IDR via Frankfurter API v1."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from decimal import Decimal

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from src.schemas import FXConversionResult

FRANKFURTER_LATEST_URL = "https://api.frankfurter.dev/v1/latest"
DEFAULT_TIMEOUT_SECONDS = 5.0
DEFAULT_CACHE_TTL_SECONDS = 6 * 60 * 60  # 6 jam
DEFAULT_MAX_ATTEMPTS = 3  # 1 percobaan awal + maksimal 2 kali ulang
MAX_FX_CACHE_ENTRIES = 64


@dataclass(frozen=True)
class _CachedFXRate:
    rate: float
    rate_date: str
    expires_at: float


class _TransientFXError(RuntimeError):
    """Error transien (HTTP 429 / 5xx) yang layak diulang oleh tenacity."""


class _PermanentFXError(RuntimeError):
    """Error permanen (mis. HTTP 400/404 mata uang tidak didukung) tanpa retry."""


_FX_CACHE: dict[str, _CachedFXRate] = {}


def clear_fx_cache() -> None:
    """Bersihkan seluruh cache kurs in-memory (berguna untuk pengujian)."""
    _FX_CACHE.clear()


async def _fetch_idr_rate_from_api(
    base_currency: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    client: httpx.AsyncClient | None = None,
    retry_wait_multiplier: float = 0.5,
) -> tuple[float, str]:
    """Ambil kurs terbaru `base_currency -> IDR` dengan retry exponential backoff."""
    params = {"base": base_currency, "symbols": "IDR"}

    async def _single_request(http_client: httpx.AsyncClient) -> tuple[float, str]:
        """Eksekusi satu panggilan HTTP GET ke Frankfurter API dan validasi kurs IDR."""
        resp = await http_client.get(FRANKFURTER_LATEST_URL, params=params)
        if resp.status_code == 429 or resp.status_code >= 500:
            raise _TransientFXError(f"Frankfurter API mengembalikan HTTP {resp.status_code}.")
        if resp.status_code >= 400:
            raise _PermanentFXError(
                f"Mata uang '{base_currency}' tidak didukung oleh Frankfurter API "
                f"(HTTP {resp.status_code})."
            )
        payload = resp.json()
        rates = payload.get("rates") or {}
        if "IDR" not in rates:
            raise _PermanentFXError(
                f"Respons Frankfurter API tidak memuat nilai kurs IDR untuk '{base_currency}'."
            )
        rate = float(rates["IDR"])
        if not math.isfinite(rate) or rate <= 0:
            raise _PermanentFXError(
                f"Nilai kurs IDR tidak valid dari Frankfurter API untuk '{base_currency}': {rate}."
            )
        return rate, str(payload.get("date", ""))

    retrying = AsyncRetrying(
        stop=stop_after_attempt(DEFAULT_MAX_ATTEMPTS),
        wait=wait_exponential(
            multiplier=retry_wait_multiplier,
            min=retry_wait_multiplier,
            max=max(retry_wait_multiplier * 8, 0.0),
        ),
        retry=retry_if_exception_type(
            (_TransientFXError, httpx.TimeoutException, httpx.NetworkError)
        ),
        reraise=True,
    )

    if client is not None:
        async for attempt in retrying:
            with attempt:
                return await _single_request(client)

    async with httpx.AsyncClient(timeout=timeout) as owned_client:
        async for attempt in retrying:
            with attempt:
                return await _single_request(owned_client)

    raise _TransientFXError("Gagal mengambil kurs setelah seluruh percobaan ulang.")


async def convert_to_idr(
    amount: int | float,
    currency_code: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
    client: httpx.AsyncClient | None = None,
    retry_wait_multiplier: float = 0.5,
) -> FXConversionResult:
    """Konversi nominal valas ke IDR dengan TTL cache 6 jam dan graceful degradation.

    Args:
        amount: Nominal penghasilan dalam mata uang asal (>= 0, terbatas/finite).
        currency_code: Kode mata uang ISO 4217 3 huruf (mis. `'USD'`, `'SGD'`, `'EUR'`, `'IDR'`).
        timeout: Batas waktu permintaan HTTP ke Frankfurter API (detik).
        cache_ttl_seconds: Masa berlaku cache kurs in-memory (default 6 jam).
        client: Instance `httpx.AsyncClient` opsional (mis. untuk mock unit test).
        retry_wait_multiplier: Faktor jeda backoff eksponensial untuk retry 429/5xx.

    Returns:
        FXConversionResult dengan nilai konversi IDR, tanggal kurs ECB, dan status cache,
        atau `success=False` disertai instruksi kurs manual saat API tidak terjangkau.
    """
    if (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or not math.isfinite(amount)
        or amount < 0
    ):
        safe_orig = (
            float(amount)
            if isinstance(amount, (int, float))
            and not isinstance(amount, bool)
            and math.isfinite(amount)
            else 0.0
        )
        return FXConversionResult(
            success=False,
            base_currency=str(currency_code or "").strip().upper(),
            amount_original=safe_orig,
            error_message=f"Nominal valas tidak valid (harus angka terbatas >= 0): {amount}.",
            fallback_instruction=(
                "Mohon masukkan nominal penghasilan non-negatif dalam mata uang yang valid."
            ),
        )

    code = (currency_code or "").strip().upper()
    if len(code) != 3 or not code.isalpha():
        return FXConversionResult(
            success=False,
            base_currency=code,
            amount_original=float(amount),
            error_message=f"Kode mata uang ISO 4217 tidak valid: '{currency_code}'.",
            fallback_instruction=(
                "Gunakan kode mata uang 3 huruf (mis. USD, SGD, EUR) atau masukkan kurs manual."
            ),
        )

    # Passthrough instan tanpa HTTP call jika sudah IDR
    if code == "IDR":
        idr_val = math.floor(Decimal(str(amount)))
        return FXConversionResult(
            success=True,
            base_currency="IDR",
            amount_original=float(amount),
            exchange_rate=1.0,
            amount_idr=idr_val,
            rate_date="N/A",
            from_cache=True,
            source="Tanpa konversi (sudah dalam IDR)",
        )

    now = time.monotonic()
    cached = _FX_CACHE.get(code)
    if cached is not None and cached.expires_at > now:
        converted = math.floor(Decimal(str(amount)) * Decimal(str(cached.rate)))
        return FXConversionResult(
            success=True,
            base_currency=code,
            amount_original=float(amount),
            exchange_rate=cached.rate,
            amount_idr=converted,
            rate_date=cached.rate_date,
            from_cache=True,
        )

    try:
        rate, rate_date = await _fetch_idr_rate_from_api(
            code,
            timeout=timeout,
            client=client,
            retry_wait_multiplier=retry_wait_multiplier,
        )
    except (
        _PermanentFXError,
        _TransientFXError,
        httpx.HTTPError,
        ValueError,
    ) as exc:
        return FXConversionResult(
            success=False,
            base_currency=code,
            amount_original=float(amount),
            error_message=str(exc),
            fallback_instruction=(
                f"Layanan kurs otomatis Frankfurter API sedang tidak tersedia untuk {code}/IDR. "
                "Mohon sebutkan nilai kurs manual ke Rupiah (mis. 'kurs 1 USD = Rp 16.000') "
                "agar simulasi PPh 21 dapat langsung dilanjutkan."
            ),
        )

    expired_keys = [k for k, v in _FX_CACHE.items() if v.expires_at <= now]
    for k in expired_keys:
        _FX_CACHE.pop(k, None)
    while len(_FX_CACHE) >= MAX_FX_CACHE_ENTRIES:
        oldest_key = next(iter(_FX_CACHE))
        _FX_CACHE.pop(oldest_key, None)

    _FX_CACHE[code] = _CachedFXRate(
        rate=rate,
        rate_date=rate_date,
        expires_at=now + cache_ttl_seconds,
    )
    converted = math.floor(Decimal(str(amount)) * Decimal(str(rate)))

    return FXConversionResult(
        success=True,
        base_currency=code,
        amount_original=float(amount),
        exchange_rate=rate,
        amount_idr=converted,
        rate_date=rate_date,
        from_cache=False,
    )
