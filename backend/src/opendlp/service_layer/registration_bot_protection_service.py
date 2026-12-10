# ABOUTME: Redis-based rate limiting for registration form submissions
# ABOUTME: Tracks registration attempts by IP and email address to prevent bot abuse

import structlog
from redis import Redis

from opendlp.config import RedisCfg
from opendlp.log_redaction import hash_email
from opendlp.service_layer.exceptions import RateLimitExceeded
from opendlp.translations import gettext as _

logger = structlog.get_logger(__name__)

_KEY_PREFIX_IP = "reg_ratelimit:ip:"
_KEY_PREFIX_EMAIL = "reg_ratelimit:email:"
# A page in test mode is counted apart from live pages, so testing a form never
# uses up the allowance a tester or their office has on a live one.
_KEY_PREFIX_TEST_IP = "reg_ratelimit:test:ip:"
_KEY_PREFIX_TEST_EMAIL = "reg_ratelimit:test:email:"

# A page in test mode allows this many times the live limits. A project manager
# may submit the form many times to check what comes in, and what a spammer
# submits there is a test submission, which no selection includes.
TEST_PAGE_LIMIT_MULTIPLIER = 10

DEFAULT_MAX_PER_IP = 30
DEFAULT_MAX_PER_EMAIL = 5
DEFAULT_IP_WINDOW_MINUTES = 60
DEFAULT_EMAIL_WINDOW_MINUTES = 1440


def _get_redis() -> Redis:
    return RedisCfg.from_env().create_client(decode_responses=True)


def _ip_key(ip_address: str, is_test_page: bool = False) -> str:
    prefix = _KEY_PREFIX_TEST_IP if is_test_page else _KEY_PREFIX_IP
    return f"{prefix}{ip_address}"


def _email_key(email: str, is_test_page: bool = False) -> str:
    prefix = _KEY_PREFIX_TEST_EMAIL if is_test_page else _KEY_PREFIX_EMAIL
    return f"{prefix}{email.strip().lower()}"


def _has_email(email: str) -> bool:
    """Whether there is an address to count against.

    A submission without one is limited by IP alone. Counting every such
    submission under one blank address would let a handful of them lock out
    everyone else who registers without an email address.
    """
    return bool(email.strip())


def check_registration_rate_limit(
    ip_address: str,
    email: str,
    url_slug: str = "",
    max_per_ip: int = DEFAULT_MAX_PER_IP,
    max_per_email: int = DEFAULT_MAX_PER_EMAIL,
    ip_window_minutes: int = DEFAULT_IP_WINDOW_MINUTES,
    email_window_minutes: int = DEFAULT_EMAIL_WINDOW_MINUTES,
    redis_client: Redis | None = None,
    is_test_page: bool = False,
) -> None:
    """Check whether a registration submission is allowed under rate limits.

    Raises RateLimitExceeded if either the per-IP or per-email limit has been
    reached within their respective sliding windows. A blank email skips the
    per-email check. A page in test mode is checked against its own counters,
    with both limits multiplied by TEST_PAGE_LIMIT_MULTIPLIER.

    Args:
        ip_address: The IP address of the request.
        email: The email address being registered; blank when there is none.
        url_slug: The registration page slug, for log correlation.
        max_per_ip: Maximum submissions allowed per IP within the IP window.
        max_per_email: Maximum submissions allowed per email within the email window.
        ip_window_minutes: Time window in minutes for the IP counter.
        email_window_minutes: Time window in minutes for the email counter.
        redis_client: Optional Redis client (for testing). If None, creates one.
        is_test_page: Whether the registration page is in test mode.

    Raises:
        RateLimitExceeded: If either rate limit is exceeded.
    """
    r = redis_client or _get_redis()
    if is_test_page:
        max_per_ip *= TEST_PAGE_LIMIT_MULTIPLIER
        max_per_email *= TEST_PAGE_LIMIT_MULTIPLIER

    raw_ip_count: bytes | str | None = r.get(_ip_key(ip_address, is_test_page))
    ip_count = int(raw_ip_count) if raw_ip_count else 0
    if ip_count >= max_per_ip:
        logger.warning(
            "Bot protection: IP rate limit exceeded",
            ip_address=ip_address,
            slug=url_slug,
            is_test_page=is_test_page,
        )
        raise RateLimitExceeded(
            operation=_("registration"),
            retry_after_seconds=ip_window_minutes * 60,
        )

    if not _has_email(email):
        return

    raw_email_count: bytes | str | None = r.get(_email_key(email, is_test_page))
    email_count = int(raw_email_count) if raw_email_count else 0
    if email_count >= max_per_email:
        # Log a stable HMAC of the email (not the address itself) so we can count
        # how many unique emails are being rate limited without storing PII.
        logger.warning(
            "Bot protection: email rate limit exceeded",
            email_hash=hash_email(email),
            slug=url_slug,
            is_test_page=is_test_page,
        )
        raise RateLimitExceeded(
            operation=_("registration"),
            retry_after_seconds=email_window_minutes * 60,
        )


def record_registration_submission(
    ip_address: str,
    email: str,
    ip_window_minutes: int = DEFAULT_IP_WINDOW_MINUTES,
    email_window_minutes: int = DEFAULT_EMAIL_WINDOW_MINUTES,
    redis_client: Redis | None = None,
    is_test_page: bool = False,
) -> None:
    """Record a registration submission, incrementing both IP and email counters.

    Each counter uses a TTL equal to its own rate limit window so that counters
    automatically expire without needing manual cleanup. A blank email
    increments only the IP counter. A page in test mode increments its own
    counters, never the live ones.

    Args:
        ip_address: The IP address of the request.
        email: The email address being registered; blank when there is none.
        ip_window_minutes: Time window in minutes for the IP counter (used as TTL).
        email_window_minutes: Time window in minutes for the email counter (used as TTL).
        redis_client: Optional Redis client (for testing). If None, creates one.
        is_test_page: Whether the registration page is in test mode.
    """
    r = redis_client or _get_redis()

    ip_ttl_seconds = ip_window_minutes * 60
    email_ttl_seconds = email_window_minutes * 60

    pipe = r.pipeline()

    ik = _ip_key(ip_address, is_test_page)
    pipe.incr(ik)
    pipe.expire(ik, ip_ttl_seconds)

    if _has_email(email):
        ek = _email_key(email, is_test_page)
        pipe.incr(ek)
        pipe.expire(ek, email_ttl_seconds)

    pipe.execute()
