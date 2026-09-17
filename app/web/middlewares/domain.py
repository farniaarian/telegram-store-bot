from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from app.config import settings


class DomainRoutingMiddleware(BaseHTTPMiddleware):
    """
    Host-aware domain routing middleware.
    Detects whether the incoming request is arriving on the dedicated Storefront domain
    or the Admin/Bot domain, enabling seamless multi-domain or single-domain hosting.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        host = request.headers.get("host", "").split(":")[0].strip().lower()

        sf_domain = (
            settings.STOREFRONT_DOMAIN.strip().lower()
            if settings.STOREFRONT_DOMAIN
            else ""
        )
        adm_domain = (
            settings.ADMIN_DOMAIN.strip().lower() if settings.ADMIN_DOMAIN else ""
        )

        request.state.is_storefront_domain = bool(sf_domain) and host == sf_domain
        request.state.is_admin_domain = bool(adm_domain) and host == adm_domain

        # If incoming request is on the admin domain and requests root '/', redirect to admin dashboard unless explicitly requesting storefront
        if (
            request.state.is_admin_domain
            and request.url.path == "/"
            and not request.query_params.get("storefront")
        ):
            return RedirectResponse("/admin/dashboard", status_code=302)

        response = await call_next(request)
        return response


def get_storefront_base_url(request: Request) -> str:
    """
    Return canonical storefront base URL (e.g. 'https://shop.yourdomain.com' or current request scheme + host).
    """
    if settings.STOREFRONT_URL and settings.STOREFRONT_URL.strip():
        return settings.STOREFRONT_URL.strip().rstrip("/")
    if settings.STOREFRONT_DOMAIN and settings.STOREFRONT_DOMAIN.strip():
        scheme = request.url.scheme or "https"
        return f"{scheme}://{settings.STOREFRONT_DOMAIN.strip()}"

    scheme = request.headers.get("x-forwarded-proto", request.url.scheme or "http")
    host = request.headers.get("host", f"{settings.WEB_HOST}:{settings.WEB_PORT}")
    return f"{scheme}://{host}".rstrip("/")
