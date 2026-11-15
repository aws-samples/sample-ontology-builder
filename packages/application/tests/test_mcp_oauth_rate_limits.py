from concurrent.futures import ThreadPoolExecutor

import pytest

from application.mcp_oauth.rate_limits import Limit, RateLimited, RateLimits
from application.mcp_oauth.state import MemoryStateStore


def test_two_instances_share_the_same_budget_and_return_a_real_retry_delay():
    now = [1000]
    store = MemoryStateStore()
    first, second = RateLimits(store, lambda: now[0]), RateLimits(store, lambda: now[0])
    limit = Limit("token-ip", "ip-fingerprint", 2, 60, 2)
    first.charge([limit])
    second.charge([limit])
    with pytest.raises(RateLimited) as failure:
        first.charge([limit])
    assert failure.value.retry_after == 30
    now[0] += 30
    second.charge([limit])
    with pytest.raises(RateLimited):
        second.charge([limit])


def test_a_client_limit_failure_does_not_charge_an_unrelated_ip():
    limiter = RateLimits(MemoryStateStore(), lambda: 1000)
    client, ip = Limit("client", "app", 1, 60, 1), Limit("ip", "shared-network", 1, 60, 1)
    limiter.charge([client])
    with pytest.raises(RateLimited):
        limiter.charge([ip, client])
    limiter.charge([ip])


def test_parallel_requests_cannot_each_spend_the_last_token():
    store = MemoryStateStore()
    limit = Limit("token", "client", 1, 60, 1)

    def attempt(_):
        try:
            RateLimits(store, lambda: 1000).charge([limit])
            return True
        except RateLimited:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(20))) == 1


def test_clock_moving_backwards_does_not_refill_the_bucket():
    now = [1000]
    limiter = RateLimits(MemoryStateStore(), lambda: now[0])
    limit = Limit("token", "client", 1, 60, 1)
    limiter.charge([limit])
    now[0] = 900
    with pytest.raises(RateLimited):
        limiter.charge([limit])
