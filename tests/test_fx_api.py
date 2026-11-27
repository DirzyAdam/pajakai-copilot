"""Unit test wrapper Frankfurter FX API: mock sukses, cache TTL, retry 500/429, & timeout."""

from __future__ import annotations

import httpx
import pytest

from src.tools.fx_api import clear_fx_cache, convert_to_idr


@pytest.fixture(autouse=True)
def _reset_cache() -> None:
    clear_fx_cache()


class TestFXAPISuccessAndCache:
    """Pengujian konversi valas Frankfurter API, passthrough IDR, & TTL cache 6 jam."""

    async def test_usd_conversion_and_6h_ttl_cache_hit(self) -> None:
        call_count = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            assert request.url.params["base"] == "USD"
            assert request.url.params["symbols"] == "IDR"
            return httpx.Response(
                200,
                json={
                    "amount": 1.0,
                    "base": "USD",
                    "date": "2026-11-20",
                    "rates": {"IDR": 16000.5},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first = await convert_to_idr(1500, "usd", client=client, retry_wait_multiplier=0.0)
            second = await convert_to_idr(2000, "USD", client=client, retry_wait_multiplier=0.0)

        assert call_count == 1
        assert first.success is True
        assert first.from_cache is False
        assert first.amount_idr == 24_000_750
        assert first.rate_date == "2026-11-20"

        assert second.success is True
        assert second.from_cache is True
        assert second.amount_idr == 32_001_000

    async def test_ttl_cache_expires_and_refetches(self) -> None:
        call_count = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            rate = 12000.0 if call_count == 1 else 12100.0
            return httpx.Response(
                200,
                json={"amount": 1.0, "base": "SGD", "date": "2026-11-20", "rates": {"IDR": rate}},
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            r1 = await convert_to_idr(
                1000, "SGD", cache_ttl_seconds=-1.0, client=client, retry_wait_multiplier=0.0
            )
            r2 = await convert_to_idr(
                1000, "SGD", cache_ttl_seconds=3600.0, client=client, retry_wait_multiplier=0.0
            )

        assert call_count == 2
        assert r1.amount_idr == 12_000_000
        assert r2.amount_idr == 12_100_000

    async def test_idr_passthrough_uses_zero_http_calls(self) -> None:
        called = False

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(500)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            res = await convert_to_idr(10_500_000, "IDR", client=client)

        assert called is False
        assert res.success is True
        assert res.exchange_rate == 1.0
        assert res.amount_idr == 10_500_000


class TestFXAPIRetryAndGracefulDegradation:
    """Pengujian retry transient 5xx/429, fail-fast 404, timeout, & degradasi anggun."""

    async def test_retries_transient_500_and_succeeds(self) -> None:
        attempts = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                return httpx.Response(503, text="Service Unavailable")
            return httpx.Response(
                200,
                json={
                    "amount": 1.0,
                    "base": "EUR",
                    "date": "2026-11-20",
                    "rates": {"IDR": 17000.0},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            res = await convert_to_idr(1200, "EUR", client=client, retry_wait_multiplier=0.0)

        assert attempts == 3
        assert res.success is True
        assert res.amount_idr == 20_400_000

    async def test_graceful_degradation_on_persistent_500_and_429(self) -> None:
        attempts = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            return httpx.Response(429, text="Too Many Requests")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            res = await convert_to_idr(1500, "USD", client=client, retry_wait_multiplier=0.0)

        assert attempts == 3
        assert res.success is False
        assert res.amount_idr is None
        assert res.error_message is not None and "429" in res.error_message
        assert res.fallback_instruction is not None and "kurs manual" in res.fallback_instruction

    async def test_graceful_degradation_on_timeout(self) -> None:
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            raise httpx.ReadTimeout("Timed out", request=request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            res = await convert_to_idr(1500, "USD", client=client, retry_wait_multiplier=0.0)

        assert attempts == 3
        assert res.success is False
        assert res.fallback_instruction is not None

    async def test_permanent_404_fails_fast_without_retrying(self) -> None:
        attempts = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            return httpx.Response(404, json={"message": "not found"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            res = await convert_to_idr(1000, "XYZ", client=client, retry_wait_multiplier=0.0)

        assert attempts == 1
        assert res.success is False
        assert res.error_message is not None and "XYZ" in res.error_message

    async def test_invalid_inputs_return_structured_failure(self) -> None:
        for bad_amount in (-100, float("nan"), float("inf"), float("-inf"), True):
            res = await convert_to_idr(bad_amount, "USD")  # type: ignore[arg-type]
            assert res.success is False

        bad_code = await convert_to_idr(100, "US1")
        assert bad_code.success is False

    async def test_graceful_degradation_on_malformed_json_and_non_positive_rate(self) -> None:
        def bad_json_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="<html>not json</html>")

        async with httpx.AsyncClient(transport=httpx.MockTransport(bad_json_handler)) as client:
            res_json = await convert_to_idr(1000, "USD", client=client, retry_wait_multiplier=0.0)
        assert res_json.success is False

        def zero_rate_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"base": "USD", "date": "2026-11-20", "rates": {"IDR": 0}},
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(zero_rate_handler)) as client:
            res_zero = await convert_to_idr(1000, "USD", client=client, retry_wait_multiplier=0.0)
        assert res_zero.success is False
