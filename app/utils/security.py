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


def validate_iranian_phone(phone: Optional[str]) -> Optional[str]:
    """
    Validates and normalizes Iranian mobile numbers.
    Accepts formats: 09123456789, +989123456789, 00989123456789, 9123456789
    Returns normalized 11-digit format: 09XXXXXXXXX or None if invalid.
    """
    if not phone:
        return None
    # Strip non-digits except '+'
    cleaned = re.sub(r"[^\d+]", "", str(phone).strip())
    # Handle Persian/Arabic numerals if present
    persian_digits = "۰۱۲۳۴۵۶۷۸۹"
    arabic_digits = "٠١٢٣٤٥٦٧٨٩"
    for i in range(10):
        cleaned = cleaned.replace(persian_digits[i], str(i)).replace(arabic_digits[i], str(i))

    if cleaned.startswith("+98"):
        cleaned = "0" + cleaned[3:]
    elif cleaned.startswith("0098"):
        cleaned = "0" + cleaned[4:]
    elif len(cleaned) == 10 and cleaned.startswith("9"):
        cleaned = "0" + cleaned

    # Valid Iranian mobile pattern: 09 followed by 9 digits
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
