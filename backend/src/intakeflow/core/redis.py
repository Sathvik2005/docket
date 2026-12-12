from functools import lru_cache

from redis import Redis

from intakeflow.core.config import get_settings


@lru_cache
def get_redis() -> Redis:
    s = get_settings()
    return Redis.from_url(
        s.redis_url, socket_timeout=s.redis_timeout_s, socket_connect_timeout=s.redis_timeout_s
    )


@lru_cache
def get_blocking_redis(block_s: float) -> Redis:
    """Client for blocking reads (BLPOP): its socket timeout must exceed the block time,
    otherwise every wait ends in a socket timeout instead of a wake-up."""
    s = get_settings()
    return Redis.from_url(
        s.redis_url,
        socket_timeout=block_s + s.redis_timeout_s,
        socket_connect_timeout=s.redis_timeout_s,
    )
