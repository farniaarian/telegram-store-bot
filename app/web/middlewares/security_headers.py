from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Applies comprehensive HTTP security headers to protect against:
    - Clickjacking (X-Frame-Options: SAMEORIGIN on web/admin, frame-ancestors on webapp)
    - MIME-type sniffing (X-Content-Type-Options: nosniff)
    - Cross-Site Scripting (X-XSS-Protection: 1; mode=block)
    - Referrer leakage (Referrer-Policy: strict-origin-when-cross-origin)
    - Hardware/API feature exploitation (Permissions-Policy)
    """
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        
        path = request.url.path.lower()
        headers = response.headers

        # 1. Prevent MIME sniffing
        headers["X-Content-Type-Options"] = "nosniff"

        # 2. XSS Filter protection
        headers["X-XSS-Protection"] = "1; mode=block"

        # 3. Referrer Policy
        headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        # 4. Permissions Policy
        headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"

        # 5. Clickjacking / Frame Ancestors
        # Telegram Mini App (/webapp) MUST allow embedding in Telegram iframes (web.telegram.org)
        if path.startswith("/webapp") or path.startswith("/api/webapp"):
            headers["Content-Security-Policy"] = "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org;"
            # Do NOT set X-Frame-Options: SAMEORIGIN for Telegram Mini App
            if "X-Frame-Options" in headers:
                del headers["X-Frame-Options"]
        else:
            # For public storefront and admin panel, prevent clickjacking
            headers["X-Frame-Options"] = "SAMEORIGIN"

        return response
