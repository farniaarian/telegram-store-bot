import re
import html
import time
import logging
from typing import Optional, Tuple, Dict
from starlette.requests import Request
from app.services.cache import get_redis

logger = logging.getLogger("store_bot.security")

# In-memory rate limiting fallback: {key: [(timestamp, ...)]}
_memory_rate_limit_store: Dict[str, list] = {}

def is_valid_image(file_bytes: bytes) -> bool:
    """
    Check if the uploaded file is a valid image (JPEG, PNG, WEBP) by reading its magic bytes.
    """
    if not file_bytes:
        return False
    # JPEG magic bytes: FF D8 FF
    if file_bytes.startswith(b'\xff\xd8\xff'):
        return True
    
    # PNG magic bytes: 89 50 4E 47 0D 0A 1A 0A
    if file_bytes.startswith(b'\x89PNG\r\n\x1a\n'):
        return True
        
    # WEBP magic bytes: RIFF .... WEBP
    if file_bytes.startswith(b'RIFF') and len(file_bytes) >= 12 and file_bytes[8:12] == b'WEBP':
        return True
        
    return False


def sanitize_text(text: Optional[str], max_length: int = 1000) -> str:
    """
    Sanitizes user-provided string against Stored XSS attacks:
    - Strips all raw HTML tags
    - Escapes special characters
    - Truncates to max_length
    """
    if not text:
        return ""
    # Strip HTML tags
    clean = re.sub(r"<[^>]*?>", "", str(text))
    # Escape HTML special entities
    clean = html.escape(clean.strip())
    return clean[:max_length]


def validate_phone(phone: Optional[str]) -> Optional[str]:
    """
    Validates and normalizes international phone numbers (E.164 compatible).
    Accepts numbers with 7 to 16 digits (optional leading +).
    """
    if not phone:
        return None
    cleaned = re.sub(r"[^\d+]", "", str(phone).strip())
    digits_only = re.sub(r"[^\d]", "", cleaned)
    if 7 <= len(digits_only) <= 16:
        return cleaned
    return None


def validate_iranian_phone(phone: Optional[str]) -> Optional[str]:
    """Compatibility helper for Iranian phone numbers: normalizes +98, 0098, or local digits to 0"""
    if not phone:
        return None
    trans = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    norm = str(phone).strip().translate(trans)
    cleaned = re.sub(r"[^\d+]", "", norm)
    if cleaned.startswith("+98"):
        cleaned = "0" + cleaned[3:]
    elif cleaned.startswith("0098"):
        cleaned = "0" + cleaned[4:]
    elif re.match(r"^9\d{9}$", cleaned):
        cleaned = "0" + cleaned
    if re.match(r"^09\d{9}$", cleaned):
        return cleaned
    return None


def get_client_ip(request: Request) -> str:
    """
    Extracts true client IP address honoring trusted reverse proxy headers (X-Real-IP, X-Forwarded-For).
    """
    if not request:
        return "127.0.0.1"
    
    # 1. Check X-Real-IP
    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip().split(",")[0].strip()
    
    # 2. Check X-Forwarded-For (first IP is the originating client)
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for and forwarded_for.strip():
        return forwarded_for.split(",")[0].strip()
    
    # 3. Fallback to direct client host
    if request.client and request.client.host:
        return request.client.host.strip()
    
    return "127.0.0.1"


async def check_rate_limit(key: str, limit: int, period_seconds: int) -> Tuple[bool, int]:
    """
    Checks whether an action identified by `key` exceeds `limit` requests within `period_seconds`.
    Uses Redis if connected, otherwise falls back to a sliding window in-memory dictionary.
    Returns: (is_allowed: bool, remaining_requests: int)
    """
    redis_client = get_redis()
    if redis_client:
        try:
            r_key = f"rate_limit:{key}"
            current_count = await redis_client.incr(r_key)
            if current_count == 1:
                await redis_client.expire(r_key, period_seconds)
            
            if current_count > limit:
                return False, 0
            return True, max(0, limit - current_count)
        except Exception as e:
            logger.debug(f"Redis rate limit check failed: {e}. Falling back to memory.")

    # In-memory sliding window fallback
    now = time.time()
    cutoff = now - period_seconds
    timestamps = _memory_rate_limit_store.get(key, [])
    # Prune old timestamps
    timestamps = [t for t in timestamps if t > cutoff]
    
    if len(timestamps) >= limit:
        _memory_rate_limit_store[key] = timestamps
        return False, 0
    
    timestamps.append(now)
    _memory_rate_limit_store[key] = timestamps
    return True, max(0, limit - len(timestamps))


def clear_rate_limits():
    """Helper for unit tests to reset in-memory rate limits."""
    _memory_rate_limit_store.clear()
