import urllib.parse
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
    - Protocol downgrade / MitM via HSTS (Strict-Transport-Security on HTTPS only)
    - Cross-Site Request Forgery (CSRF Origin/Referer validation on state-changing requests)
    """

    EXEMPT_PATHS = (
        "/api/woocommerce/webhook",
        "/api/bank-sms",
        "/api/crypto/callback",
    )

    async def dispatch(self, request: Request, call_next) -> Response:
        # 1. CSRF Protection for state-changing requests
        method = request.method.upper()
        path = request.url.path.lower()

        if method in ("POST", "PUT", "DELETE", "PATCH"):
            is_exempt = any(path.startswith(exempt) for exempt in self.EXEMPT_PATHS)
            if not is_exempt:
                # Check Origin / Referer
                origin = request.headers.get("origin")
                referer = request.headers.get("referer")
                host = request.headers.get("host") or request.url.netloc

                # Extract request host without port for comparison if needed
                host_domain = host.split(":")[0].lower()

                if origin:
                    parsed_origin = urllib.parse.urlparse(origin)
                    origin_domain = (parsed_origin.netloc or "").split(":")[0].lower()
                    if (
                        origin_domain
                        and origin_domain != host_domain
                        and origin_domain
                        not in ("localhost", "127.0.0.1", "testserver")
                    ):
                        return Response(
                            content="CSRF verification failed: Cross-site Origin forbidden",
                            status_code=403,
                            media_type="text/plain",
                        )
                elif referer:
                    parsed_referer = urllib.parse.urlparse(referer)
                    referer_domain = (parsed_referer.netloc or "").split(":")[0].lower()
                    if (
                        referer_domain
                        and referer_domain != host_domain
                        and referer_domain
                        not in ("localhost", "127.0.0.1", "testserver")
                    ):
                        return Response(
                            content="CSRF verification failed: Cross-site Referer forbidden",
                            status_code=403,
                            media_type="text/plain",
                        )

        response = await call_next(request)
        headers = response.headers

        # 2. Prevent MIME sniffing
        headers["X-Content-Type-Options"] = "nosniff"

        # 3. XSS Filter protection
        headers["X-XSS-Protection"] = "1; mode=block"

        # 4. Referrer Policy
        headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        # 5. Permissions Policy (Allow geolocation for self origin to support courier delivery location picker)
        headers["Permissions-Policy"] = "geolocation=(self), camera=(), microphone=()"

        # 6. HSTS (Strict-Transport-Security) only on HTTPS requests
        is_https = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "").lower() == "https"
        )
        if is_https:
            headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        # 7. Clickjacking / Frame Ancestors
        # Telegram Mini App (/webapp) MUST allow embedding in Telegram iframes (web.telegram.org)
        if path.startswith("/webapp") or path.startswith("/api/webapp"):
            headers["Content-Security-Policy"] = (
                "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org;"
            )
            if "X-Frame-Options" in headers:
                del headers["X-Frame-Options"]
        else:
            headers["X-Frame-Options"] = "SAMEORIGIN"

        return response
