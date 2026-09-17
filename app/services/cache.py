import os
import json
import logging
from typing import Any, Optional
import redis.asyncio as redis

from app.config import settings

logger = logging.getLogger("store_bot.cache")

# Read from settings, fallback to env or localhost
REDIS_URL = getattr(settings, "REDIS_URL", None) or os.getenv(
    "REDIS_URL", "redis://localhost:6379/0"
)

_redis_client: Optional[redis.Redis] = None


async def init_redis():
    global _redis_client
    try:
        _redis_client = redis.from_url(REDIS_URL, decode_responses=True)
        # Test connection
        await _redis_client.ping()
        logger.info("Connected to Redis successfully.")
    except Exception as e:
        logger.warning(f"Could not connect to Redis: {e}")
        _redis_client = None


async def close_redis():
    global _redis_client
    if _redis_client:
        await _redis_client.close()
        _redis_client = None


def get_redis() -> Optional[redis.Redis]:
    return _redis_client


async def cache_get(key: str) -> Optional[Any]:
    if not _redis_client:
        return None
    try:
        val = await _redis_client.get(key)
        if val:
            return json.loads(val)
    except Exception as e:
        logger.debug(f"Redis get error for {key}: {e}")
    return None


async def cache_set(key: str, value: Any, expire: int = 3600):
    if not _redis_client:
        return
    try:
        await _redis_client.set(key, json.dumps(value), ex=expire)
    except Exception as e:
        logger.debug(f"Redis set error for {key}: {e}")


async def cache_delete(key: str):
    if not _redis_client:
        return
    try:
        await _redis_client.delete(key)
    except Exception as e:
        logger.debug(f"Redis delete error for {key}: {e}")


async def cache_clear_pattern(pattern: str):
    if not _redis_client:
        return
    try:
        keys = await _redis_client.keys(pattern)
        if keys:
            await _redis_client.delete(*keys)
    except Exception as e:
        logger.debug(f"Redis clear pattern error for {pattern}: {e}")
