"""ABOUTME: Tests that the BDD suite clears the rate-limit counters kept in its Redis
ABOUTME: Covers every limiter's keys being removed, and everything else in that database being left alone"""

import pytest
import redis

from opendlp.service_layer.exceptions import RateLimitExceeded
from opendlp.service_layer.login_rate_limit_service import check_login_rate_limit, record_failed_login
from opendlp.service_layer.registration_bot_protection_service import (
    check_registration_rate_limit,
    record_registration_submission,
)
from opendlp.service_layer.signup_rate_limit_service import check_signup_rate_limit, record_signup

from .conftest import clear_rate_limit_counters

# Not 127.0.0.1 or an address a scenario uses, so this cannot disturb one
IP_ADDRESS = "203.0.113.7"
EMAIL = "rate-limit-counters@opendlp.example"
UNRELATED_KEY = "bdd_rate_limit_counters_test:unrelated"


def _check_every_limiter(redis_client: redis.Redis, email: str, ip_address: str) -> list[str]:
    """Return the name of each limiter that refuses one more attempt, at a limit of one"""
    checks = {
        "login email": lambda: check_login_rate_limit(
            email, "198.51.100.1", max_per_email=1, max_per_ip=1, redis_client=redis_client
        ),
        "login ip": lambda: check_login_rate_limit(
            "someone-else@opendlp.example", ip_address, max_per_email=1, max_per_ip=1, redis_client=redis_client
        ),
        "signup ip": lambda: check_signup_rate_limit(ip_address, max_per_ip=1, redis_client=redis_client),
        "registration email": lambda: check_registration_rate_limit(
            "198.51.100.1", email, max_per_ip=1, max_per_email=1, redis_client=redis_client
        ),
        "registration ip": lambda: check_registration_rate_limit(
            ip_address, "someone-else@opendlp.example", max_per_ip=1, max_per_email=1, redis_client=redis_client
        ),
    }
    refused = []
    for name, check in checks.items():
        try:
            check()
        except RateLimitExceeded:
            refused.append(name)
    return refused


@pytest.fixture
def unrelated_key(bdd_redis_client: redis.Redis):
    bdd_redis_client.set(UNRELATED_KEY, "kept", ex=60)
    yield UNRELATED_KEY
    bdd_redis_client.delete(UNRELATED_KEY)


def test_clearing_removes_every_limiters_counters_and_nothing_else(bdd_redis_client: redis.Redis, unrelated_key: str):
    record_failed_login(EMAIL, IP_ADDRESS, redis_client=bdd_redis_client)
    record_signup(IP_ADDRESS, redis_client=bdd_redis_client)
    record_registration_submission(IP_ADDRESS, EMAIL, redis_client=bdd_redis_client)
    assert _check_every_limiter(bdd_redis_client, EMAIL, IP_ADDRESS) == [
        "login email",
        "login ip",
        "signup ip",
        "registration email",
        "registration ip",
    ]

    clear_rate_limit_counters(bdd_redis_client)

    assert _check_every_limiter(bdd_redis_client, EMAIL, IP_ADDRESS) == []
    assert bdd_redis_client.get(unrelated_key) == "kept"


def test_every_bdd_test_starts_with_the_counters_cleared(request: pytest.FixtureRequest):
    # This test asks for no fixture that clears the counters, so it only has
    # one if every test in the suite is given it.
    assert "fresh_rate_limit_counters" in request.fixturenames
