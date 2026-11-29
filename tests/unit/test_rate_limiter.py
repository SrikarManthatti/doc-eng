from doceng.application.rate_limiter import SlidingWindowRateLimiter


def test_sliding_window_limits_each_key_independently() -> None:
    now = 100.0
    limiter = SlidingWindowRateLimiter(
        limit=2,
        window_seconds=60,
        clock=lambda: now,
    )

    assert limiter.check("requestor-a").allowed
    assert limiter.check("requestor-a").allowed
    blocked = limiter.check("requestor-a")
    assert not blocked.allowed
    assert blocked.remaining == 0
    assert blocked.retry_after == 60
    assert limiter.check("requestor-b").allowed

    now += 60
    assert limiter.check("requestor-a").allowed
