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
    Check if the uploaded file is a valid image (JPEG, PNG, WEBP, GIF, HEIC/HEIF) by reading its magic bytes.
    Ensures full compatibility with iOS/iPhone photo library and camera uploads.
    """
    if not file_bytes or len(file_bytes) < 4:
        return False

    # JPEG magic bytes: FF D8 (SOI marker)
    if file_bytes.startswith(b"\xff\xd8"):
        return True

    # PNG magic bytes: 89 50 4E 47 0D 0A 1A 0A
    if file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return True

    # WEBP magic bytes: RIFF .... WEBP
    if (
        file_bytes.startswith(b"RIFF")
        and len(file_bytes) >= 12
        and file_bytes[8:12] == b"WEBP"
    ):
        return True

    # GIF magic bytes: GIF87a or GIF89a
    if file_bytes.startswith(b"GIF87a") or file_bytes.startswith(b"GIF89a"):
        return True

    # HEIC / HEIF / AVIF magic bytes (ISO Base Media File Format used by iOS iPhone photos):
    # Bytes 4-8 are 'ftyp', followed by major brand or compatible brand
    if len(file_bytes) >= 12 and file_bytes[4:8] == b"ftyp":
        brand = file_bytes[8:12].lower()
        heic_brands = (
            b"heic",
            b"heix",
            b"hevc",
            b"hevx",
            b"heim",
            b"heis",
            b"mif1",
            b"msf1",
            b"avif",
        )
        if brand in heic_brands:
            return True
        header_chunk = file_bytes[8 : min(len(file_bytes), 64)].lower()
        for hb in heic_brands:
            if hb in header_chunk:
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
        cleaned = cleaned.replace(persian_digits[i], str(i)).replace(
            arabic_digits[i], str(i)
        )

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


def validate_international_phone(phone: Optional[str]) -> Optional[str]:
    """
    Validates and normalizes international phone numbers (E.164 compatible or standard local format).
    Accepts 7 to 16 digits, optionally starting with '+'.
    """
    if not phone:
        return None
    cleaned = re.sub(r"[^\d+]", "", str(phone).strip())
    persian_digits = "۰۱۲۳۴۵۶۷۸۹"
    arabic_digits = "٠١٢٣٤٥٦٧۸۹"
    for i in range(10):
        cleaned = cleaned.replace(persian_digits[i], str(i)).replace(
            arabic_digits[i], str(i)
        )
    digits_only = re.sub(r"\D", "", cleaned)
    if 7 <= len(digits_only) <= 16:
        return cleaned
    return None


def _is_private_ip(ip: str) -> bool:
    """Returns True if IP is loopback or RFC-1918 private (trusted reverse proxy)."""
    import ipaddress

    try:
        addr = ipaddress.ip_address(ip)
        return addr.is_loopback or addr.is_private
    except ValueError:
        return False


def get_client_ip(request: Request) -> str:
    """
    Extracts true client IP address.
    Proxy headers (X-Real-IP, X-Forwarded-For) are ONLY trusted when the
    direct TCP client is a private/loopback address (i.e. a legitimate Nginx
    reverse proxy on the same host or internal network). If the direct
    connection is from a public IP, headers are ignored to prevent spoofing.
    """
    if not request:
        return "127.0.0.1"

    direct_host = (
        request.client.host.strip() if (request.client and request.client.host) else ""
    )
    proxy_is_trusted = _is_private_ip(direct_host) if direct_host else False

    if proxy_is_trusted:
        # 1. Check X-Real-IP (set by Nginx proxy_set_header X-Real-IP $remote_addr)
        real_ip = request.headers.get("x-real-ip")
        if real_ip and real_ip.strip():
            return real_ip.strip().split(",")[0].strip()

        # 2. Check X-Forwarded-For (first IP is the originating client)
        forwarded_for = request.headers.get("x-forwarded-for")
        if forwarded_for and forwarded_for.strip():
            return forwarded_for.split(",")[0].strip()

    # 3. Fallback to direct client host (public or no proxy)
    return direct_host or "127.0.0.1"


async def check_rate_limit(
    key: str, limit: int, period_seconds: int
) -> Tuple[bool, int]:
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


def sanitize_html_rich(html_content: Optional[str]) -> str:
    """
    Sanitize rich HTML descriptions by stripping scripts, objects, iframes, and dangerous event handlers
    while allowing safe formatting tags (p, br, b, i, ul, li, strong, em, table, h1-h6).

    Security hardening:
    - Handles spaces around '=' in event handlers (e.g., onerror ="...")
    - Strips javascript: and data: URIs from ALL attributes, not just href
    - Strips unquoted event handler values
    - Removes SVG/MathML animation event handlers (onbegin, onend, etc.)
    """
    if not html_content:
        return ""
    content = str(html_content)

    dangerous_tags = (
        r"script|iframe|object|embed|style|form|input|button|meta|link|"
        r"svg|math|base|applet|audio|video|source|body|head|html|details|keygen|template"
    )

    # Remove dangerous block elements entirely (including nested content)
    content = re.sub(
        rf"<({dangerous_tags})(?=[\s\/>]).*?</\1>",
        "",
        content,
        flags=re.IGNORECASE | re.DOTALL,
    )
    # Remove self-closing / unclosed dangerous tags
    content = re.sub(
        rf"<({dangerous_tags})(?=[\s\/>])[^>]*\/?>",
        "",
        content,
        flags=re.IGNORECASE,
    )

    # Remove ALL inline event handlers preceded by whitespace or forward slash
    content = re.sub(
        r"[\s\/]+on[a-z]\w*\s*=\s*(?:[\"'][^\"']*[\"']|[^\s>]*)",
        "",
        content,
        flags=re.IGNORECASE,
    )

    # Remove javascript: and data: URIs from ANY attribute value (not just href)
    content = re.sub(
        r"(\w[\w-]*\s*=\s*)[\"']?\s*(javascript|data):[^\"'\s>]*[\"']?",
        r'\1"#"',
        content,
        flags=re.IGNORECASE,
    )

    # Remove event handler attributes without '=' (e.g., <img onload>)
    content = re.sub(
        r"[\s\/]+on[a-z]\w*(?=[\s\/>]|$)",
        "",
        content,
        flags=re.IGNORECASE,
    )

    return content.strip()
