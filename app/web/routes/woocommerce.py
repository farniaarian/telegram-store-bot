import logging
from typing import Optional
from pathlib import Path
from fastapi import APIRouter, Depends, Request, Form, Header
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.database import get_db
from app.web.auth import require_developer
from app.models.admin_user import AdminUser
from app.models.setting import AppSetting
from app.models.product import Product
from app.services.woocommerce import (
    get_wc_config,
    test_wc_connection,
    sync_products_from_wc,
    push_all_products_to_wc,
    handle_wc_webhook,
)
from app.config import settings
import hmac
import hashlib
import base64

logger = logging.getLogger("store_bot.routes.woocommerce")
router = APIRouter(tags=["WooCommerce"])

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@router.post("/api/woocommerce/webhook")
async def receive_wc_webhook(
    request: Request,
    x_wc_webhook_topic: Optional[str] = Header(None),
    x_wc_webhook_id: Optional[str] = Header(None),
    x_wc_webhook_signature: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
):
    """
    Public webhook receiver for WooCommerce real-time events.
    Topics: action.woocommerce_webhook_should_deliver, ping, product.created, product.updated, product.deleted, order.created
    """
    topic = x_wc_webhook_topic or "unknown"
    logger.info(f"Incoming WC webhook. Topic: {topic}, ID: {x_wc_webhook_id}")

    raw_body = await request.body()

    # Detect WooCommerce ping verification request
    is_ping = (
        "ping" in topic.lower()
        or "should_deliver" in topic.lower()
        or topic == "unknown"
    )

    payload = {}
    if raw_body:
        try:
            payload = await request.json()
        except Exception:
            try:
                import urllib.parse

                decoded = raw_body.decode("utf-8", errors="ignore")
                payload = dict(urllib.parse.parse_qsl(decoded))
            except Exception:
                payload = {}

    # If it's a ping or test delivery from WooCommerce upon saving webhook
    if is_ping or (
        "webhook_id" in payload and "name" not in payload and "id" not in payload
    ):
        logger.info(
            f"WooCommerce webhook ping test accepted: topic={topic}, payload={payload}"
        )
        return JSONResponse(
            content={
                "received": True,
                "message": "WooCommerce Webhook ping accepted successfully",
            },
            status_code=200,
        )

    if not payload:
        return JSONResponse(
            content={"received": False, "error": "Invalid or empty payload"},
            status_code=400,
        )

    # Check if WooCommerce integration is enabled
    wc_config = await get_wc_config(db)
    if not wc_config.get("enabled"):
        logger.warning(
            "Rejected WooCommerce webhook: WooCommerce integration is disabled."
        )
        return JSONResponse(
            content={"received": False, "error": "WooCommerce integration is disabled"},
            status_code=403,
        )

    # Check HMAC signature — secret MUST be configured; reject if missing
    secret = (
        wc_config.get("webhook_secret") or settings.WOOCOMMERCE_WEBHOOK_SECRET or ""
    ).strip()
    if not secret:
        logger.warning(
            "WooCommerce webhook rejected: WOOCOMMERCE_WEBHOOK_SECRET is not configured. "
            "Set a strong secret in the admin panel or .env to enable webhook processing."
        )
        return JSONResponse(
            content={
                "received": False,
                "error": "Webhook secret not configured — contact administrator",
            },
            status_code=403,
        )
    if secret:
        if not x_wc_webhook_signature:
            logger.warning("WooCommerce webhook missing signature.")
            return JSONResponse(
                content={"received": False, "error": "Missing signature"},
                status_code=401,
            )

        expected_sig = base64.b64encode(
            hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
        ).decode("utf-8")

        if not hmac.compare_digest(expected_sig, x_wc_webhook_signature):
            logger.warning("WooCommerce webhook signature mismatch.")
            return JSONResponse(
                content={"received": False, "error": "Invalid signature"},
                status_code=401,
            )

    res = await handle_wc_webhook(topic, payload, db)
    return JSONResponse(content={"received": True, "result": res})


@router.get("/admin/woocommerce", response_class=HTMLResponse)
async def wc_settings_page(
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(require_developer),
):
    """Render WooCommerce integration dashboard and settings"""
    wc_config = await get_wc_config(db)

    # Count synced products
    res = await db.execute(select(Product).where(Product.wc_product_id.isnot(None)))
    synced_products = res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="woocommerce.html",
        context={
            "active_page": "woocommerce",
            "current_admin": admin,
            "wc": wc_config,
            "synced_count": len(synced_products),
            "msg": request.query_params.get("msg"),
            "error": request.query_params.get("error"),
        },
    )


@router.post("/admin/woocommerce/settings")
async def save_wc_settings(
    request: Request,
    wc_enabled: Optional[str] = Form(None),
    wc_url: str = Form(""),
    wc_consumer_key: str = Form(""),
    wc_consumer_secret: str = Form(""),
    wc_webhook_secret: str = Form(""),
    wc_sync_prices_to_wc: Optional[str] = Form(None),
    wc_usd_meta_key: str = Form("_usd_price"),
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(require_developer),
):
    """Save WooCommerce configuration to AppSetting table"""
    is_enabled = "true" if wc_enabled else "false"
    sync_prices = "true" if wc_sync_prices_to_wc else "false"

    clean_wc_url = wc_url.strip().rstrip("/")
    if clean_wc_url:
        import re

        clean_wc_url = re.sub(
            r"/wp-json(/wc/v[1-3])?/?$", "", clean_wc_url, flags=re.IGNORECASE
        )
        clean_wc_url = re.sub(r"/wp-admin/?$", "", clean_wc_url, flags=re.IGNORECASE)
        if not clean_wc_url.startswith("http://") and not clean_wc_url.startswith(
            "https://"
        ):
            clean_wc_url = f"https://{clean_wc_url}"

    pairs = {
        "wc_enabled": is_enabled,
        "wc_url": clean_wc_url,
        "wc_consumer_key": wc_consumer_key.strip(),
        "wc_consumer_secret": wc_consumer_secret.strip(),
        "wc_webhook_secret": wc_webhook_secret.strip(),
        "wc_sync_prices_to_wc": sync_prices,
        "wc_usd_meta_key": wc_usd_meta_key.strip() or "_usd_price",
    }

    for k, v in pairs.items():
        res = await db.execute(select(AppSetting).where(AppSetting.key == k))
        row = res.scalar_one_or_none()
        if row:
            row.value = v
        else:
            db.add(AppSetting(key=k, value=v, description=f"WooCommerce {k}"))

    await db.commit()
    logger.info("Updated WooCommerce settings in database.")
    return RedirectResponse(
        url="/admin/woocommerce?msg=تنظیمات ووکامرس با موفقیت ذخیره شد.",
        status_code=302,
    )


@router.post("/admin/woocommerce/sync")
async def trigger_wc_sync(
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(require_developer),
):
    """Trigger full product and category sync from WooCommerce"""
    result = await sync_products_from_wc(db)
    if result.get("success"):
        msg = (
            result.get("message")
            or f"همگام‌سازی کامل شد: {result.get('created', 0)} کالای جدید و {result.get('updated', 0)} کالای به‌روزرسانی‌شده."
        )
        return RedirectResponse(url=f"/admin/woocommerce?msg={msg}", status_code=302)
    else:
        err = result.get("message", "خطا در همگام‌سازی با ووکامرس.")
        return RedirectResponse(url=f"/admin/woocommerce?error={err}", status_code=302)


@router.post("/admin/woocommerce/push")
async def trigger_wc_push(
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(require_developer),
):
    """Trigger full product and image push from local database to WooCommerce"""
    result = await push_all_products_to_wc(db, force_images=True)
    if result.get("success"):
        msg = result.get("message") or "ارسال محصولات به ووکامرس با موفقیت انجام شد."
        return RedirectResponse(url=f"/admin/woocommerce?msg={msg}", status_code=302)
    else:
        err = result.get("message", "خطا در ارسال محصولات به ووکامرس.")
        return RedirectResponse(url=f"/admin/woocommerce?error={err}", status_code=302)


@router.post("/admin/woocommerce/test")
async def test_connection_ajax(
    wc_url: str = Form(""),
    wc_consumer_key: str = Form(""),
    wc_consumer_secret: str = Form(""),
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(require_developer),
):
    """AJAX test connection endpoint"""
    success, message, info = await test_wc_connection(
        wc_url, wc_consumer_key, wc_consumer_secret, db
    )
    return JSONResponse(content={"success": success, "message": message, "info": info})
